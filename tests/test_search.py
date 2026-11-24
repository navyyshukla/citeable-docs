import tarfile
from pathlib import Path

import pytest

from app.search import Bm25, Hit, Searcher, key_path, rrf, tokenize_symbols, tokenize_words
from ingest.models import Piece
from ingest.pipeline import build_pieces


def mk(i, text, path=("P",)):
    return Piece(id=i, page_slug=i.split(":")[0], page_title="P", url="https://x/", anchor="",
                 heading_path=path, text=text, docs_ref="stable", docs_version=None,
                 last_updated=None)


PIECES = [
    mk("join:0", "How to join two datasets. Type `&` to open the join-chooser."),
    mk("cols:0", "Press `!` to pin the current column as a key column. Press `-` to hide a column."),
    mk("quit:0", "Press `Ctrl+Q` to quit at any time."),
]


def test_tokenizers():
    assert tokenize_words("Type & go") == ["type", "go"]
    assert tokenize_symbols("Type & go") == ["type", "&", "go"]


def test_symbol_query_finds_page_but_word_only_cannot():
    docs = {p.id: p.search_text for p in PIECES}
    assert Bm25(docs, tokenize_symbols).search("what does & do?", 1)[0][0] == "join:0"
    assert Bm25(docs, tokenize_words).search("&", 1) == []


def test_punctuation_only_question_returns_no_hits_not_error():
    s = Searcher(PIECES)
    assert s.search("keyword", "?", 5) == []
    assert s.search("keyword", "   ", 5) == []


def test_rrf_prefers_items_ranked_well_in_both_lists():
    fused = rrf([["a", "b", "c"], ["b", "a"]])
    assert [i for i, _ in fused][:2] in (["a", "b"], ["b", "a"])
    assert rrf([["a"], ["b"], ["b"]])[0][0] == "b"


def test_hybrid_combines_keyword_and_meaning():
    vec = lambda q: [1.0]  # noqa: E731
    vs = lambda e, k: [("cols:0", 0.9), ("join:0", 0.5)]  # noqa: E731
    s = Searcher(PIECES, embed_query=vec, vector_search=vs)
    out = s.search("hybrid", "what does & do", 2)
    assert {h.piece_id for h in out} == {"join:0", "cols:0"}
    assert all(isinstance(h, Hit) for h in out)


def test_meaning_mode_requires_embeddings_and_unknown_mode_fails():
    s = Searcher(PIECES)
    with pytest.raises(ValueError):
        s.search("meaning", "x", 3)
    with pytest.raises(ValueError):
        s.search("telepathy", "x", 3)


# --- exact backticked-key path (spike S2) ---

KEYS = {
    "join:0": "Join. Type `&` to open the join-chooser.",
    "cols:0": "Columns.\n\n`!`   pins the current column as a key column\n`(`   expands a column",
    "rows:0": "Rows. Use `!` to invert, and `(` to peek.",
    "calc:0": "Type `=` to make a derived column.",
    "bare:0": "Press & to join. Nothing here is in backticks.",
}


@pytest.mark.parametrize("query,first", [
    ("what does & do?", "join:0"),
    ("what does ! do?", "cols:0"),     # a definition row beats a plain mention (3x)
    ("what does ( do?", "cols:0"),
    ("how do I make a derived column with =", "calc:0"),
])
def test_key_path_puts_the_defining_section_first(query, first):
    assert key_path(KEYS, query)[0] == first


def test_key_path_ignores_a_symbol_that_is_in_no_backticks():
    assert key_path({"bare:0": KEYS["bare:0"]}, "what does & do?") == []


def test_key_path_has_nothing_for_question_marks_words_and_blanks():
    for q in ("what is a column?", "?", "", "what does ? do"):
        assert key_path(KEYS, q) == []


def test_key_path_does_not_match_a_symbol_inside_a_word_or_longer_key():
    assert key_path({"x:0": "Use `g!` and `a&b` here."}, "what does ! do?") == []


def test_keyword_mode_lists_exact_key_sections_before_bm25():
    pieces = [mk(i, t) for i, t in KEYS.items()]
    out = [h.piece_id for h in Searcher(pieces).search("keyword", "what does ! do?", 5)]
    assert out[0] == "cols:0" and out.index("rows:0") < len(out)
    assert len(out) == len(set(out))


def test_hybrid_finds_the_key_section_even_when_meaning_misses_it():
    pieces = [mk(i, t) for i, t in KEYS.items()]
    vs = lambda e, k: [("rows:0", 0.4), ("calc:0", 0.3)]  # noqa: E731
    s = Searcher(pieces, embed_query=lambda q: [1.0], vector_search=vs)
    assert "join:0" in [h.piece_id for h in s.search("hybrid", "what does & do?", 5)]


def test_hybrid_survives_a_chatty_question_where_keyword_finds_nothing():
    vs = lambda e, k: [("cols:0", 0.8)]  # noqa: E731
    s = Searcher(PIECES, embed_query=lambda q: [1.0], vector_search=vs)
    out = s.search("hybrid", "zzz qqq xxx", 3)
    assert [h.piece_id for h in out] == ["cols:0"]


def test_vector_search_gets_at_least_twenty_candidates_for_small_k():
    seen = []

    def vs(e, k):
        seen.append(k)
        return []

    Searcher(PIECES, embed_query=lambda q: [1.0], vector_search=vs).search("meaning", "x", 3)
    assert seen == [20]


# --- real docs (skipped when the gitignored cache is absent) ---

STABLE = Path(__file__).resolve().parents[1] / "spikes" / ".cache" / "stable.tar.gz"


def _real_pieces():
    from app.config import load_config
    cfg = load_config("config/visidata.yaml")
    files = {}
    with tarfile.open(STABLE) as tf:
        for m in tf:
            parts = m.name.split("/", 2)
            if m.isfile() and len(parts) == 3 and parts[1] == "docs" and parts[2].endswith(".md") \
                    and "/" not in parts[2]:
                files[parts[2]] = tf.extractfile(m).read().decode("utf-8", "replace")
    return build_pieces(files, cfg.project)


@pytest.mark.skipif(not STABLE.exists(), reason="docs cache not present (it is gitignored)")
@pytest.mark.parametrize("query,pages", [
    ("what does & do?", {"join"}),
    ("what does ! do?", {"columns"}),
    ("what does ( do?", {"columns"}),
    ("how do I join two sheets?", {"join"}),
    ("how do I hide a column?", {"columns"}),
    ("how do I append two datasets?", {"join"}),
    ("my sheet has key thing with ! what is that n how i undo it", {"columns"}),
])
def test_real_docs_keyword_search_finds_the_right_page_in_top_5(query, pages):
    s = Searcher(_real_pieces())
    got = [h.piece_id.split(":")[0] for h in s.search("keyword", query, 5)]
    assert pages & set(got), got


# --- cold review #2: quoted keys, junk questions in every mode ---

@pytest.mark.parametrize("query", ["what does `&` do?", 'what does "&" do?', "what does '&' do?",
                                   "what does `&`", "(`&`) what is it"])
def test_key_path_reads_the_key_inside_backticks_or_quotes(query):
    assert key_path(KEYS, query)[0] == "join:0"


def test_a_quoted_double_quote_key_is_still_the_key():
    assert key_path({"d:0": "`\"`   duplicates the selected rows"}, "what does `\"` do?") == ["d:0"]


@pytest.mark.parametrize("mode", ["keyword", "meaning", "hybrid"])
@pytest.mark.parametrize("junk", ["?", "??", "  ?  "])
def test_junk_question_returns_no_hits_and_embeds_nothing_in_every_mode(mode, junk):
    calls = []

    def embed(t):
        calls.append(t)
        return [0.0]

    s = Searcher(PIECES, embed_query=embed, vector_search=lambda v, k: [("quit:0", 1.0)])
    assert s.search(mode, junk, 5) == []
    assert calls == []


# --- Plan 7 Task 2: weighted fusion (defaults must reproduce the old ranking exactly) ---

GOLDEN = Path(__file__).parent / "search_golden.json"


@pytest.mark.parametrize("weights", [None, "default"])
def test_default_weights_give_todays_ranking(weights):
    import json

    from app.search import SearchWeights
    from tests.search_golden_data import (
        GOLDEN_PIECES,
        GOLDEN_QUERIES,
        golden_embed,
        golden_vector_search,
    )

    w = SearchWeights() if weights == "default" else None
    s = Searcher(GOLDEN_PIECES, embed_query=golden_embed, vector_search=golden_vector_search,
                 weights=w)
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert len(golden) == 3 * len(GOLDEN_QUERIES) * 2
    for key, want in golden.items():
        mode, k, query = key.split("|", 2)
        got = [[h.piece_id, h.score] for h in s.search(mode, query, int(k))]
        assert got == want, key  # same ids, same floats (exact, not approximate)


def test_rrf_weights_scale_each_list():
    assert rrf([["a"], ["b"]], k=60, weights=[2.0, 1.0]) == [("a", 2.0 / 61), ("b", 1.0 / 61)]
    assert rrf([["a"], ["b"]], k=60, weights=[1.0, 3.0])[0] == ("b", 3.0 / 61)
    # A list with weight 0 adds nothing, not even a zero-score entry.
    assert rrf([["a"], ["b"]], k=60, weights=[0.0, 1.0]) == [("b", 1.0 / 61)]
    # None keeps its rank position but scores nobody.
    assert rrf([[None, "a"]], k=60) == [("a", 1.0 / 62)]
    with pytest.raises(ValueError):
        rrf([["a"], ["b"]], weights=[1.0])


KEYED = [
    mk("join:0", "`&`   joins the selected sheets into a new sheet."),
    mk("plain:0", "what does it do? It does things. What does this do? Do do do."),
    mk("plain:1", "Other text about what things do."),
]


def _keyed_searcher(weights, meaning):
    from app.search import SearchWeights
    return Searcher(KEYED, embed_query=lambda q: [0.0],
                    vector_search=lambda v, k: [(i, 0.5) for i in meaning][:k],
                    weights=SearchWeights(**weights))


def test_zero_bm25_weight_ignores_keyword_text_but_keeps_exact_key_first():
    s = _keyed_searcher({"bm25": 0.0}, meaning=[])
    out = s.search("hybrid", "what does & do?", 5)
    assert [h.piece_id for h in out] == ["join:0"]  # BM25-only matches are gone
    s = _keyed_searcher({"bm25": 0.0}, meaning=[])
    assert s.search("hybrid", "what does it do", 5) == []  # no key, no meaning: nothing


def test_a_lone_symbol_query_still_puts_the_defined_section_first_with_tuned_weights():
    # The meaning side ranks the defined section last (its worst case). A tuned setting from
    # the Task 3 grid that keeps key_weight >= meaning_weight must still put it first.
    for w in ({"key": 2.0, "bm25": 0.5, "meaning": 1.5}, {"key": 3.0, "bm25": 0.0, "meaning": 3.0},
              {"key": 1.0, "bm25": 0.25, "meaning": 1.0}):
        s = _keyed_searcher(w, meaning=["plain:0", "plain:1", "join:0"])
        for q in ("what does & do?", "what does `&` do?"):
            assert s.search("hybrid", q, 3)[0].piece_id == "join:0", (w, q)


def test_keyword_and_meaning_modes_ignore_weights():
    from tests.search_golden_data import GOLDEN_PIECES, golden_embed, golden_vector_search

    from app.search import SearchWeights
    plain = Searcher(GOLDEN_PIECES, embed_query=golden_embed, vector_search=golden_vector_search)
    odd = Searcher(GOLDEN_PIECES, embed_query=golden_embed, vector_search=golden_vector_search,
                   weights=SearchWeights(key=3.0, bm25=0.0, meaning=2.0))
    for mode in ("keyword", "meaning"):
        for q in ("what does & do?", "how to hide a column"):
            assert plain.search(mode, q, 5) == odd.search(mode, q, 5)
