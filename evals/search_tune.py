"""Offline search tuner: collect each question's three ranked lists once, then replay any
fusion weights over them with no model calls (Plan 7, Task 3).

  collect:  question -> Searcher.legs (1 embedding call) -> legs.json (ids + page info only)
  grid:     legs.json -> fuse(legs, weights) for every weight setting -> table per question set

Sealed question sets (heldout, heldout2, refusal) are refused by file name and by id: tuning
on them would spend them.
"""
import argparse
import itertools
import json
import os
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from types import SimpleNamespace

from app.llm.base import ProviderError
from app.search import Legs, Searcher, SearchWeights, fuse
from evals.runner import is_hit
from evals.schema import EvalQuestion, load_questions

DEPTH = 30  # each list is collected this deep; the live search uses 20 (POOL)
TOP_KS = (1, 3, 5, 8, 10)
SEALED = ("heldout.jsonl", "heldout2.jsonl", "refusal.jsonl")
DATA_DIR = Path(__file__).parent / "data"
TUNING_SETS = ("evals/data/dev.jsonl", "evals/data/synthetic-checked.jsonl",
               "evals/data/commands.jsonl")


class SealedSetError(ValueError):
    pass


def check_not_sealed(path: Path, questions: list[EvalQuestion]) -> None:
    """Raise if the file is a sealed set by name, or carries any id of a sealed set."""
    if Path(path).name in SEALED:
        raise SealedSetError(f"{path} is a sealed set: never tune on it")
    sealed_ids: set[str] = set()
    for name in SEALED:
        sealed_ids |= {q.id for q in load_questions(DATA_DIR / name)}
    clash = sorted({q.id for q in questions} & sealed_ids)
    if clash:
        raise SealedSetError(f"{path} carries sealed ids ({', '.join(clash[:5])}): "
                             "never tune on a sealed set")


@dataclass(frozen=True)
class LegRankings:
    id: str
    keys: list[str]
    bm25: list[str]
    meaning: list[str]
    error: str | None = None  # the search failed (e.g. the embedding call): counted as a miss


@dataclass
class RankStats:
    n: int = 0  # answerable questions counted
    page_top: dict[int, int] = field(default_factory=lambda: {k: 0 for k in TOP_KS})
    page_section_top5: int = 0
    errors: int = 0


def collect_legs(questions: list[EvalQuestion],
                 searcher_factory: Callable[[], Searcher]) -> list[LegRankings]:
    searcher = searcher_factory()
    out = []
    for q in questions:
        try:
            legs = searcher.legs(q.question, DEPTH)
        except ProviderError as e:
            out.append(LegRankings(q.id, [], [], [], error=str(e)))
            continue
        out.append(LegRankings(q.id, legs.keys, legs.bm25, legs.meaning))
    return out


def _page_hit(piece, q: EvalQuestion) -> bool:
    return piece.page_slug == q.gold_page or piece.page_slug in q.also_gold_pages


def replay(legs: list[LegRankings], questions: list[EvalQuestion], pieces: dict,
           weights: SearchWeights, rrf_k: int) -> RankStats:
    """Right page in the top 1/3/5/8/10 and right page+section in the top 5, answerable
    questions only. Pure: no model or database calls."""
    by_id = {lg.id: lg for lg in legs}
    stats = RankStats()
    for q in questions:
        if not q.answerable:
            continue
        stats.n += 1
        lg = by_id.get(q.id)
        if lg is None or lg.error:
            stats.errors += 1
            continue
        ranked = [pieces[i] for i, _ in fuse(Legs(lg.keys, lg.bm25, lg.meaning),
                                             max(TOP_KS), rrf_k, weights) if i in pieces]
        for k in TOP_KS:
            stats.page_top[k] += any(_page_hit(p, q) for p in ranked[:k])
        stats.page_section_top5 += any(is_hit(p, q) for p in ranked[:5])
    return stats


def grid(sets: dict[str, tuple[list[LegRankings], list[EvalQuestion]]], pieces: dict,
         keys: list[float], bm25: list[float], meaning: list[float],
         rrf_k: int) -> list[tuple[SearchWeights, dict[str, RankStats]]]:
    out = []
    for wk, wb, wm in itertools.product(keys, bm25, meaning):
        w = SearchWeights(key=wk, bm25=wb, meaning=wm)
        out.append((w, {name: replay(lg, qs, pieces, w, rrf_k)
                        for name, (lg, qs) in sets.items()}))
    return out


def save_legs(path: Path, sets: dict[str, tuple[str, list[LegRankings]]], pieces: dict,
              meta: dict) -> None:
    """Write ids and the page info is_hit needs (page, heading path): never docs text."""
    used = {i for _, legs in sets.values() for lg in legs
            for i in lg.keys + lg.bm25 + lg.meaning}
    doc = {"meta": meta,
           "sets": {name: {"data": data, "legs": [asdict(lg) for lg in legs]}
                    for name, (data, legs) in sets.items()},
           "pieces": {i: {"page_slug": pieces[i].page_slug,
                          "heading_path": list(pieces[i].heading_path)}
                      for i in sorted(used) if i in pieces}}
    Path(path).write_text(json.dumps(doc, indent=1), encoding="utf-8")


def load_legs(path: Path):
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    sets = {name: (s["data"], [LegRankings(**lg) for lg in s["legs"]])
            for name, s in doc["sets"].items()}
    pieces = {i: SimpleNamespace(page_slug=p["page_slug"], heading_path=tuple(p["heading_path"]))
              for i, p in doc["pieces"].items()}
    return sets, pieces, doc["meta"]


def _floats(text: str) -> list[float]:
    return [float(x) for x in text.split(",") if x.strip()]


def _load_checked(path: str) -> list[EvalQuestion]:
    qs = load_questions(Path(path))
    check_not_sealed(Path(path), qs)
    return qs


def cmd_collect(args) -> int:
    try:
        loaded = {Path(p).stem: (p, _load_checked(p)) for p in args.data}
    except SealedSetError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1
    import httpx

    from app.cli import _store
    from app.config import load_config
    from app.llm.cloudflare import CloudflareClient, embed_texts
    cfg = load_config(args.config)
    store = _store(cfg)
    pieces = store.load_pieces(cfg.project.slug)
    if not pieces:
        print("no pieces in the database; run `ingest` first", file=sys.stderr)
        return 1
    cf = CloudflareClient(os.environ["CF_ACCOUNT_ID"], os.environ["CF_API_TOKEN"],
                          httpx.Client(timeout=60))

    def factory() -> Searcher:
        return Searcher(pieces,
                        embed_query=lambda t: embed_texts(cf, cfg.models.embedding, [t], 1)[0],
                        vector_search=lambda v, k: store.vector_search(cfg.project.slug, v, k),
                        rrf_k=cfg.search.rrf_k)

    by_id = {p.id: p for p in pieces}
    sets = {name: (path, collect_legs(qs, factory)) for name, (path, qs) in loaded.items()}
    meta = {"ref": cfg.project.ref, "docs_ref": pieces[0].docs_ref,
            "embedding_model": cfg.models.embedding, "rrf_k": cfg.search.rrf_k, "depth": DEPTH}
    save_legs(Path(args.out), sets, by_id, meta)
    errors = sum(lg.error is not None for _, legs in sets.values() for lg in legs)
    print(f"wrote {args.out}: " + ", ".join(f"{n} {len(lg)}" for n, (_, lg) in sets.items())
          + f" questions, {errors} search errors")
    return 0


def cmd_grid(args) -> int:
    sets, pieces, meta = load_legs(Path(args.legs))
    try:
        with_q = {name: (legs, _load_checked(data)) for name, (data, legs) in sets.items()}
    except SealedSetError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1
    rrf_k = args.rrf_k or meta.get("rrf_k", 60)
    rows = grid(with_q, pieces, _floats(args.key), _floats(args.bm25), _floats(args.meaning),
                rrf_k)
    names = list(with_q)
    head = "key  bm25  meaning | " + " | ".join(
        f"{n}: page@1/3/5/8/10 sect@5 (of N)" for n in names)
    print(head)
    for w, per in rows:
        cells = []
        for n in names:
            st = per[n]
            tops = "/".join(str(st.page_top[k]) for k in TOP_KS)
            cells.append(f"{n}: {tops} {st.page_section_top5} (of {st.n}, err {st.errors})")
        print(f"{w.key:<4} {w.bm25:<5} {w.meaning:<7} | " + " | ".join(cells))
    if args.out:
        Path(args.out).write_text(json.dumps(
            [{"weights": asdict(w), "sets": {n: asdict(st) for n, st in per.items()}}
             for w, per in rows], indent=1), encoding="utf-8")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m evals.search_tune")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect", help="cache each question's three ranked lists (1 embed each)")
    c.add_argument("--data", nargs="+", default=list(TUNING_SETS))
    c.add_argument("--out", required=True)
    c.add_argument("--config", default="config/visidata.yaml")
    g = sub.add_parser("grid", help="replay weight settings over a legs file (no model calls)")
    g.add_argument("--legs", required=True)
    g.add_argument("--key", default="1,2,3")
    g.add_argument("--bm25", default="0,0.25,0.5,0.75,1")
    g.add_argument("--meaning", default="1,1.5,2,3")
    g.add_argument("--rrf-k", type=int, default=None)
    g.add_argument("--out", default=None)
    args = p.parse_args(argv)
    return cmd_collect(args) if args.cmd == "collect" else cmd_grid(args)


if __name__ == "__main__":
    sys.exit(main())
