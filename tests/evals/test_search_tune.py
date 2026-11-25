"""Plan 7 Task 3: the offline search tuner (replay cached per-list rankings, no model calls)."""
import json
from pathlib import Path

import pytest

from app.search import Searcher, SearchWeights
from evals.schema import EvalQuestion
from evals.search_tune import (
    LegRankings,
    RankStats,
    SealedSetError,
    check_not_sealed,
    collect_legs,
    grid,
    load_legs,
    main,
    replay,
    save_legs,
)
from tests.search_golden_data import (
    GOLDEN_PIECES,
    GOLDEN_QUERIES,
    golden_embed,
    golden_vector_search,
)

BY_ID = {p.id: p for p in GOLDEN_PIECES}


def q(i, text, page, heading=None):
    return EvalQuestion(id=i, question=text, answerable=True, gold_page=page,
                        gold_heading=heading, source="synthetic", split="dev")


QUESTIONS = [
    q("t-1", "how do I join two sheets?", "join"),
    q("t-2", "how to hide a column", "cols"),
    q("t-3", "what does & do?", "join"),
    q("t-4", "&", "sort"),
    q("t-5", "what does `&` do?", "save", "P"),
]


def _searcher(calls=None):
    def embed(t):
        if calls is not None:
            calls.append(t)
        return golden_embed(t)
    return Searcher(GOLDEN_PIECES, embed_query=embed, vector_search=golden_vector_search)


def _stats_from_searcher(searcher, questions):
    """What a live eval would count, straight from Searcher.search (the reference)."""
    from evals.runner import is_hit
    page = {k: 0 for k in (1, 3, 5, 8, 10)}
    sect = 0
    for qq in questions:
        ids = [h.piece_id for h in searcher.search("hybrid", qq.question, 10)]
        pages = [BY_ID[i].page_slug for i in ids]
        for k in page:
            page[k] += qq.gold_page in pages[:k]
        sect += any(is_hit(BY_ID[i], qq) for i in ids[:5])
    return page, sect


def test_collect_embeds_once_per_question_and_replay_equals_the_live_searcher():
    calls = []
    legs = collect_legs(QUESTIONS, lambda: _searcher(calls))
    assert len(calls) == len(QUESTIONS)
    assert [lg.id for lg in legs] == [qq.id for qq in QUESTIONS]
    stats = replay(legs, QUESTIONS, BY_ID, SearchWeights(), rrf_k=60)
    page, sect = _stats_from_searcher(_searcher(), QUESTIONS)
    assert stats.n == len(QUESTIONS)
    assert stats.page_top == page
    assert stats.page_section_top5 == sect


def test_replayed_ranking_has_the_same_ids_and_scores_as_the_searcher():
    from app.search import fuse
    s = _searcher()
    for query in GOLDEN_QUERIES:
        if not query:
            continue
        legs = s.legs(query, 30)
        for k in (1, 5, 10):
            want = [(h.piece_id, h.score) for h in s.search("hybrid", query, k)]
            assert fuse(legs, k, 60, SearchWeights()) == want, (query, k)


def test_weighting_changes_the_order_as_expected():
    # BM25 has the gold page first, meaning has it third; equal weights put the other page first.
    leg = LegRankings(id="t-1", keys=[], bm25=["join:0", "cols:0"],
                      meaning=["cols:0", "sort:0", "join:0"])
    one = [q("t-1", "x", "join")]
    equal = replay([leg], one, BY_ID, SearchWeights(), rrf_k=60)
    more_bm25 = replay([leg], one, BY_ID, SearchWeights(bm25=3.0), rrf_k=60)
    assert equal.page_top[1] == 0 and equal.page_top[3] == 1
    assert more_bm25.page_top[1] == 1


def test_a_failed_search_counts_as_a_miss_and_unanswerable_questions_are_left_out():
    legs = [LegRankings(id="t-1", keys=[], bm25=[], meaning=[], error="429"),
            LegRankings(id="u-1", keys=[], bm25=["join:0"], meaning=[])]
    qs = [q("t-1", "x", "join"),
          EvalQuestion(id="u-1", question="y", answerable=False, source="synthetic",
                       split="dev")]
    stats = replay(legs, qs, BY_ID, SearchWeights(), rrf_k=60)
    assert stats.n == 1 and stats.page_top[10] == 0 and stats.errors == 1


def test_grid_tries_every_combination_and_keeps_each_set_apart():
    legs = collect_legs(QUESTIONS, _searcher)
    sets = {"a": (legs[:2], QUESTIONS[:2]), "b": (legs[2:], QUESTIONS[2:])}
    out = grid(sets, BY_ID, keys=[1.0, 2.0], bm25=[0.0, 1.0], meaning=[1.0, 3.0], rrf_k=60)
    assert len(out) == 8
    w, per_set = out[0]
    assert isinstance(w, SearchWeights) and set(per_set) == {"a", "b"}
    assert all(isinstance(st, RankStats) for st in per_set.values())
    assert per_set["a"].n == 2 and per_set["b"].n == 3


def test_legs_file_round_trips_and_carries_page_info_for_offline_replay(tmp_path):
    legs = collect_legs(QUESTIONS, _searcher)
    path = tmp_path / "legs.json"
    save_legs(path, {"dev": ("evals/data/dev.jsonl", legs)}, BY_ID, meta={"ref": "x"})
    back, pieces, meta = load_legs(path)
    assert back["dev"][1] == legs and meta["ref"] == "x"
    # Only what is_hit needs is stored: the page and the heading path, never docs text.
    assert set(pieces) >= {i for lg in legs for i in lg.keys + lg.bm25 + lg.meaning}
    text = path.read_text(encoding="utf-8")
    assert "joins the selected sheets" not in text
    assert replay(legs, QUESTIONS, pieces, SearchWeights(), 60) == \
        replay(legs, QUESTIONS, BY_ID, SearchWeights(), 60)


@pytest.mark.parametrize("name", ["heldout.jsonl", "heldout2.jsonl", "refusal.jsonl"])
def test_the_sealed_files_are_refused_by_name(tmp_path, name):
    with pytest.raises(SealedSetError):
        check_not_sealed(Path("evals/data") / name, [])
    copy = tmp_path / name
    copy.write_text("", encoding="utf-8")
    with pytest.raises(SealedSetError):
        check_not_sealed(copy, [])


def test_a_file_carrying_a_sealed_id_is_refused():
    sealed_id = json.loads(Path("evals/data/heldout2.jsonl").read_text().splitlines()[0])["id"]
    with pytest.raises(SealedSetError):
        check_not_sealed(Path("mine.jsonl"), [q(sealed_id, "x", "join")])


def test_the_tuning_sets_are_allowed():
    from evals.schema import load_questions
    for name in ("dev.jsonl", "synthetic-checked.jsonl", "commands.jsonl"):
        path = Path("evals/data") / name
        check_not_sealed(path, load_questions(path))


def test_cli_collect_refuses_a_sealed_file_before_any_work(capsys):
    code = main(["collect", "--data", "evals/data/heldout2.jsonl", "--out", "/dev/null"])
    assert code == 1 and "sealed" in capsys.readouterr().err


def test_cli_grid_runs_offline_from_a_legs_file(tmp_path, capsys):
    legs = collect_legs(QUESTIONS, _searcher)
    data = tmp_path / "t.jsonl"
    data.write_text("".join(qq.model_dump_json() + "\n" for qq in QUESTIONS), encoding="utf-8")
    path = tmp_path / "legs.json"
    save_legs(path, {"t": (str(data), legs)}, BY_ID, meta={})
    code = main(["grid", "--legs", str(path), "--key", "1", "--bm25", "0,1", "--meaning", "1",
                 "--out", str(tmp_path / "g.json")])
    out = capsys.readouterr().out
    assert code == 0
    assert "bm25" in out and len(json.loads((tmp_path / "g.json").read_text())) == 2
