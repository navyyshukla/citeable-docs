"""Fixed pieces, queries and meaning results for the golden test of the search fusion.

`tests/search_golden.json` holds what the searcher returned for these BEFORE weighted fusion
existed (Plan 7, Task 2, captured at commit 08f1394). With default weights the new code must
give exactly the same piece ids and float scores.
"""
from ingest.models import Piece


def _mk(i, text):
    return Piece(id=i, page_slug=i.split(":")[0], page_title="P", url="https://x/", anchor="",
                 heading_path=("P",), text=text, docs_ref="stable", docs_version=None,
                 last_updated=None)


GOLDEN_PIECES = [
    _mk("join:0", "`&`   joins the selected sheets into a new sheet.\nHow to join two sheets."),
    _mk("join:1", "Join sheets with `&`; choose the join type: inner, outer, full, diff."),
    _mk("join:2", "To append rows of two sheets, join them with the append type."),
    _mk("cols:0", "Press `!` to pin the current column as a key column. Press `-` to hide it."),
    _mk("cols:1", "Hide a column with `-`; show all hidden columns with `gv`. Keys & joins."),
    _mk("sort:0", "`[`   sorts ascending by the current column. `]` sorts descending."),
    _mk("quit:0", "Press `Ctrl+Q` to quit at any time. Press `q` to close one sheet."),
    _mk("save:0", "Save the current sheet with `Ctrl+S`; the file type follows the extension."),
]

GOLDEN_QUERIES = [
    "how do I join two sheets?",          # plain words
    "how to hide a column",               # plain words, other page
    "what does & do?",                    # lone symbol
    "&",                                  # symbol alone
    "what does `&` do?",                  # symbol in backticks
    "",                                   # empty
]

# A fixed meaning ranking per query, so the golden output never depends on a model.
_MEANING = {
    "how do I join two sheets?": ["join:2", "join:1", "cols:1", "join:0", "save:0"],
    "how to hide a column": ["cols:1", "cols:0", "sort:0", "join:1"],
    "what does & do?": ["save:0", "join:1", "quit:0", "join:0", "cols:1"],
    "&": ["quit:0", "sort:0", "join:2"],
    "what does `&` do?": ["save:0", "cols:0", "join:1", "join:0"],
}


def golden_embed(query: str) -> list[float]:
    """The 'embedding' is just the query's position in GOLDEN_QUERIES."""
    return [float(GOLDEN_QUERIES.index(query))]


def golden_vector_search(vector: list[float], k: int) -> list[tuple[str, float]]:
    ids = _MEANING.get(GOLDEN_QUERIES[int(vector[0])], [])
    return [(i, round(0.9 - 0.1 * n, 2)) for n, i in enumerate(ids)][:k]
