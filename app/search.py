"""Keyword search (BM25) that keeps single-key symbols, rank fusion, and search modes."""
import math
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass

from ingest.models import Piece

_TOKEN = re.compile(r"[A-Za-z0-9_]+|[^\sA-Za-z0-9_]")
_WORD = re.compile(r"[A-Za-z0-9_]+")
# One symbol standing alone in the question (`&`, `!`, `(`, `=`). `?` is the question mark and a
# backtick is only ever a wrapper. A key wrapped in backticks or quotes (`&`, "&") is read first,
# so the wrapper is never taken for the key (cold review #2).
_LONE_SYMBOL = re.compile(r"(?<![A-Za-z0-9_])([^\sA-Za-z0-9_?`])(?![A-Za-z0-9_])")
_WRAPPED_SYMBOL = re.compile(r"""(?<![A-Za-z0-9_])(['"`])([^\sA-Za-z0-9_?])\1(?![A-Za-z0-9_])""")
# How many candidates each search gives to the fusion, and how many exact-key pieces go first.
POOL = 20
KEY_FIRST = 2


def lone_symbol(query: str) -> str | None:
    m = _WRAPPED_SYMBOL.search(query)
    if m:
        return m.group(2)
    m = _LONE_SYMBOL.search(query)
    return m.group(1) if m else None


def tokenize_words(text: str) -> list[str]:
    return [t.lower() for t in _WORD.findall(text)]


def tokenize_symbols(text: str) -> list[str]:
    return [t.lower() for t in _TOKEN.findall(text)]


class Bm25:
    def __init__(self, docs: dict[str, str], tokenize=tokenize_symbols, k1=1.5, b=0.75):
        self.tokenize, self.k1, self.b = tokenize, k1, b
        self.tf = {i: Counter(tokenize(t)) for i, t in docs.items()}
        self.len = {i: sum(c.values()) for i, c in self.tf.items()}
        self.avg = (sum(self.len.values()) / len(docs)) if docs else 0.0
        df: Counter = Counter()
        for c in self.tf.values():
            df.update(c.keys())
        n = len(docs)
        self.idf = {t: math.log(1 + (n - d + 0.5) / (d + 0.5)) for t, d in df.items()}

    def search(self, query: str, k: int = 5) -> list[tuple[str, float]]:
        q = [t for t in self.tokenize(query.strip().rstrip("?")) if t in self.idf]
        scored = []
        for i, c in self.tf.items():
            s = 0.0
            for t in q:
                f = c.get(t, 0)
                if f:
                    denom = f + self.k1 * (1 - self.b + self.b * self.len[i] / (self.avg or 1))
                    s += self.idf[t] * f * (self.k1 + 1) / denom
            if s > 0:
                scored.append((i, s))
        scored.sort(key=lambda x: (-x[1], x[0]))
        return scored[:k]


def key_path(docs: dict[str, str], query: str) -> list[str]:
    """Sections that show the query's lone symbol in backticks, best first.

    A table row that starts with the key (a definition such as "`!`   pins the column")
    counts 3x, so a definition beats a mere mention (spike S2). No lone symbol, or the
    symbol in no backticks: empty list.
    """
    symbol = lone_symbol(query)
    if symbol is None:
        return []
    key = re.escape(symbol)
    anywhere = re.compile(r"`\s*" + key + r"\s*`")
    defined = re.compile(r"^\s*`\s*" + key + r"\s*`\s{2,}\S", re.MULTILINE)
    scored = [(len(anywhere.findall(t)) + 3 * len(defined.findall(t)), i)
              for i, t in docs.items() if anywhere.search(t)]
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [i for _, i in scored]


def rrf(rankings: list[list[str | None]], k: int = 60,
        weights: list[float] | None = None) -> list[tuple[str, float]]:
    """Reciprocal rank fusion: each list adds weight * 1/(k + rank) to the pieces in it.

    A None entry holds a rank position without scoring anyone (so BM25 can start after the
    exact-key sections, as it always has). A list with weight 0 adds nothing at all.
    """
    if weights is None:
        weights = [1.0] * len(rankings)
    if len(weights) != len(rankings):
        raise ValueError("rrf needs one weight per ranking")
    scores: dict[str, float] = {}
    for ranking, w in zip(rankings, weights):
        if w == 0:
            continue
        for rank, pid in enumerate(ranking, start=1):
            if pid is not None:
                scores[pid] = scores.get(pid, 0.0) + w * (1.0 / (k + rank))
    return sorted(scores.items(), key=lambda x: (-x[1], x[0]))


@dataclass(frozen=True)
class SearchWeights:
    """Weights of the three hybrid lists. All 1.0 gives exactly the old two-list fusion."""
    key: float = 1.0
    bm25: float = 1.0
    meaning: float = 1.0

    @classmethod
    def from_cfg(cls, search_cfg) -> "SearchWeights":
        """From the config's `search` section (key_weight, bm25_weight, meaning_weight)."""
        return cls(search_cfg.key_weight, search_cfg.bm25_weight, search_cfg.meaning_weight)


@dataclass(frozen=True)
class Legs:
    """The three ranked lists hybrid search fuses, best first: exact-key sections (at most
    KEY_FIRST), the other BM25 hits, and the meaning hits."""
    keys: list[str]
    bm25: list[str]
    meaning: list[str]


def fuse(legs: Legs, k: int, rrf_k: int, weights: SearchWeights) -> list[tuple[str, float]]:
    """Hybrid ranking from the three lists, cut to k. Legs collected deeper than the search
    depth give the same result (the offline tuner relies on this)."""
    # Keep the old rank positions: BM25 hits start after the exact-key sections (None holds
    # those places), and every list is cut at the same depth as before.
    depth = max(k, POOL)
    bm25: list[str | None] = [None] * len(legs.keys) + list(legs.bm25)
    fused = rrf([list(legs.keys), bm25[:depth], list(legs.meaning[:depth])], rrf_k,
                [weights.key, weights.bm25, weights.meaning])
    return fused[:k]


@dataclass(frozen=True)
class Hit:
    piece_id: str
    score: float


class Searcher:
    def __init__(self, pieces: list[Piece],
                 embed_query: Callable[[str], list[float]] | None = None,
                 vector_search: Callable[[list[float], int], list[tuple[str, float]]] | None = None,
                 rrf_k: int = 60, weights: SearchWeights | None = None):
        self._docs = {p.id: p.search_text for p in pieces}
        self._bm25 = Bm25(self._docs)
        self._embed, self._vsearch, self._rrf_k = embed_query, vector_search, rrf_k
        self._weights = weights or SearchWeights()

    def _legs(self, query: str, k: int) -> tuple[list[str], list[tuple[str, float]]]:
        """The exact-key sections (at most KEY_FIRST) and the other BM25 hits, best first."""
        keys = key_path(self._docs, query)[:KEY_FIRST]
        return keys, [(i, s) for i, s in self._bm25.search(query, k) if i not in keys]

    def _keyword(self, query: str, k: int) -> list[tuple[str, float]]:
        """Exact-key sections first, then BM25. Scores here are only for ordering."""
        keys, rest = self._legs(query, k)
        top = [(i, float(len(keys) - n + max((s for _, s in rest), default=0.0)))
               for n, i in enumerate(keys)]
        return (top + rest)[:k]

    def search(self, mode: str, query: str, k: int = 5) -> list[Hit]:
        if mode not in {"keyword", "meaning", "hybrid"}:
            raise ValueError(f"unknown search mode {mode!r}")
        query = query.strip()
        # Nothing to search for (empty, or only "?"): no embedding call in any mode.
        if not _WORD.search(query) and lone_symbol(query) is None:
            return []
        if mode == "keyword":
            return [Hit(i, s) for i, s in self._keyword(query, k)]
        if self._embed is None or self._vsearch is None:
            raise ValueError("meaning/hybrid search needs embeddings")
        vhits = self._vsearch(self._embed(query), max(k, POOL))
        if mode == "meaning":
            return [Hit(i, s) for i, s in vhits[:k]]
        keys, rest = self._legs(query, max(k, POOL))
        legs = Legs(keys, [i for i, _ in rest], [i for i, _ in vhits])
        return [Hit(i, s) for i, s in fuse(legs, k, self._rrf_k, self._weights)]

    def legs(self, query: str, depth: int) -> Legs:
        """The three hybrid lists, each `depth` deep, with one embedding call (for the offline
        tuner). Nothing to search for: empty lists and no embedding call."""
        query = query.strip()
        if not _WORD.search(query) and lone_symbol(query) is None:
            return Legs([], [], [])
        if self._embed is None or self._vsearch is None:
            raise ValueError("meaning/hybrid search needs embeddings")
        keys, rest = self._legs(query, depth)
        vhits = self._vsearch(self._embed(query), depth)
        return Legs(keys, [i for i, _ in rest], [i for i, _ in vhits])
