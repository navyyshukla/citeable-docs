"""The second sealed held-out set (Plan 7): answerable questions kept only when two independent
checkers (Gemini and a Claude reader) both passed them. It confirms the search tuning once, so it
must share nothing with the sets the tuning reads. Questions only."""
from evals.schema import load_questions

PATH = "evals/data/heldout2.jsonl"
TUNING = ("dev", "synthetic", "synthetic-checked")
EARLIER = (*TUNING, "refusal", "heldout")


def test_heldout2_set_contract():
    qs = load_questions(PATH)
    assert len(qs) >= 90
    assert all(q.answerable and q.gold_page and q.gold_heading for q in qs)
    assert {q.split for q in qs} == {"heldout"} and {q.source for q in qs} == {"synthetic"}
    ids = [q.id for q in qs]
    assert len(set(ids)) == len(ids) and all(i.startswith("w-") for i in ids)
    assert all(0 < len(q.question) <= 500 for q in qs)


def test_heldout2_repeats_no_earlier_question_or_id():
    new = load_questions(PATH)
    old = [q for f in EARLIER for q in load_questions(f"evals/data/{f}.jsonl")]
    assert not ({q.question.lower().strip() for q in new}
                & {q.question.lower().strip() for q in old})
    assert not {q.id for q in new} & {q.id for q in old}


def test_heldout2_uses_no_piece_the_tuning_sets_use():
    new = load_questions(PATH)
    used = {(q.gold_page, q.gold_heading)
            for f in TUNING for q in load_questions(f"evals/data/{f}.jsonl") if q.answerable}
    assert not {(q.gold_page, q.gold_heading) for q in new} & used


def test_heldout2_file_holds_no_docs_text():
    text = open(PATH, encoding="utf-8").read()
    assert "reference_answer\": \"" not in text  # questions only, no copied answers
