from app.config import load_config
from evals.report import JUDGE_WARNING, Report, render_evals_html
from evals.report_sets import heldout_section, models_section, refusal_section
from evals.schema import EvalQuestion
from ingest.models import Piece

CFG = load_config("config/visidata.yaml")


def piece(i, page="sort"):
    return Piece(id=f"{page}:{i}", page_slug=page, page_title=page.title(),
                 url=f"https://www.visidata.org/docs/{page}/", anchor="", heading_path=(page.title(),),
                 text="t", docs_ref="stable", docs_version=None, last_updated=None)


PIECES = {p.id: p for p in (piece(1), piece(2), piece(1, "join"))}


def arow(id, status="answered", answerable=True, cited=("sort:1",), invalid=0, correct_refusal=None):
    return {"id": id, "mode": "hybrid", "answerable": answerable, "status": status,
            "abstained_correctly": correct_refusal, "invalid_citations": invalid, "llm_calls": 1,
            "neurons": 1.0, "seconds": 1.0, "cited_ids": list(cited), "cited_gold": None,
            "error": None, "question": f"q {id}", "text": "t", "top_score": 0.03}


def rrow(id, top):
    return {"id": id, "mode": "hybrid", "answerable": True, "hit": False, "top_ids": top,
            "top_scores": [], "error": None}


def run(answers, retrieval=None):
    return {"meta": {"split": "heldout", "ref": "stable", "n_questions": len(answers),
                     "total_neurons": 10.0},
            "answers": {"hybrid": answers}, "retrieval": {"hybrid": retrieval or []}}


def refused(n=60, answered=0):
    rows = [arow(f"u-{i:03d}", "abstained", False, (), correct_refusal=True) for i in range(n - answered)]
    rows += [arow(f"u-{i:03d}", "answered", False, correct_refusal=False) for i in range(n - answered, n)]
    return run(rows)


def test_refusal_section_counts_runs_and_says_who_wrote_the_questions():
    s = refusal_section([refused(), refused(), refused()])
    st = {x.label: x for x in s.stats}
    r = st["unanswerable refused"]
    assert (r.k, r.n, r.runs) == (60, 60, 3) and r.spread == (1.0, 1.0)
    assert "written by us" in s.labelling.lower()
    assert any("no question was answered" in n.lower() for n in s.notes)


def test_refusal_section_flags_a_run_where_a_question_was_answered():
    s = refusal_section([refused(), refused(answered=2)])
    st = {x.label: x for x in s.stats}
    assert (st["unanswerable refused"].k, st["unanswerable refused"].n) == (58, 60)  # the latest run
    assert any("answered" in n and "read" in n for n in s.notes)  # audit instruction


QS = [EvalQuestion(id=f"h-{i:03d}", question=f"q{i}?", answerable=True, gold_page="sort",
                   gold_heading="H", source="synthetic", split="heldout") for i in range(1, 5)]


def held_run(cited_pages):
    rows, ret = [], []
    for q, c in zip(QS, cited_pages):
        if c is None:
            rows.append(arow(q.id, "abstained", True, ()))
            ret.append(rrow(q.id, []))
        else:
            rows.append(arow(q.id, "answered", True, (c,)))
            ret.append(rrow(q.id, [c]))
    return run(rows, ret)


def test_heldout_section_reports_answered_cited_page_and_retrieval():
    r = held_run(["sort:1", "join:1", None, "sort:2"])
    s = heldout_section([r, r], QS, {}, PIECES)
    st = {x.label: x for x in s.stats}
    assert (st["answered"].k, st["answered"].n) == (3, 4)
    page = st["of the answered, cited the right page (any section)"]
    assert (page.k, page.n) == (2, 3)
    top5 = st["right page (any section) in top 5"]
    assert (top5.k, top5.n) == (2, 4)  # q1 and q4 have a sort piece in the top 5; q2 has join, q3 none
    assert st["answered"].runs == 2
    assert "AI-checked only, not human-checked" in s.labelling


def test_heldout_section_states_the_sealing_rule_and_labels_the_judge():
    r = held_run(["sort:1", "sort:1", "sort:1", "sort:1"])
    verdicts = {q.id: {"correct": True} for q in QS}
    s = heldout_section([r], QS, verdicts, PIECES)
    assert any("not changed after" in n or "sealed" in n.lower() for n in s.notes)
    judge = [x for x in s.stats if "AI judge" in x.label]
    assert judge and JUDGE_WARNING in judge[0].label and (judge[0].k, judge[0].n) == (4, 4)
    assert not [x for x in heldout_section([r], QS, {}, PIECES).stats if "AI judge" in x.label]


def test_models_section_lists_each_model_and_says_single_runs():
    dev = run([arow("a1"), arow("a2", "abstained", True, ()), arow("u1", "abstained", False, (),
                                                                   correct_refusal=True)])
    ref = refused(10, answered=3)
    s = models_section({"gemma": {"dev": dev, "refusal": refused(10)}, "llama": {"dev": dev, "refusal": ref}})
    text = " ".join(s.lines)
    assert "gemma" in text and "llama" in text and "10/10" in text and "7/10" in text
    assert any("one run" in n.lower() for n in s.notes)
    assert any("removed" in n.lower() for n in s.notes)


def test_sections_render_between_trust_and_known_wrong_and_are_escaped():
    s = heldout_section([held_run(["sort:1"] * 4)], QS, {}, PIECES)
    from evals.report import Section
    evil = Section("<script>x</script> title", "label <b>", [], ["note & more"], [])
    rep = Report(headline=[], honesty=["h"], known_wrong=[], history=[], rows=[], sections=[s, evil])
    page = render_evals_html(rep, CFG)
    assert page.index("How much to trust") < page.index(s.title) < page.index("Known wrong answers")
    assert "<script>x" not in page and "&lt;script&gt;x" in page and "note &amp; more" in page


def test_heldout_reports_run_one_with_the_range_over_all_runs():
    run1 = held_run(["sort:1", "sort:1", "sort:1", None])      # 3 answered (the reported run)
    run2 = held_run(["sort:1", "sort:1", None, None])          # 2 answered
    run3 = held_run(["sort:1", "sort:1", "sort:1", "sort:1"])  # 4 answered
    s = heldout_section([run1, run2, run3], QS, {}, PIECES)
    answered = {x.label: x for x in s.stats}["answered"]
    assert (answered.k, answered.n) == (3, 4)            # run 1, not the latest run
    assert answered.spread == (0.5, 1.0) and answered.runs == 3


def test_refusal_notes_say_the_classifier_is_not_in_this_test():
    s = refusal_section([refused()])
    assert any("classifier" in n for n in s.notes)


# --- Plan 7: search before/after on a new sealed set ---------------------------------------------
from evals.report_sets import search_change_section  # noqa: E402

SQ = [EvalQuestion(id=f"w-{i:03d}", question=f"q{i}?", answerable=True, gold_page="sort",
                   gold_heading="Sort", source="synthetic", split="heldout") for i in range(1, 5)]


def ret(id, top, hit=False):
    return {**rrow(id, top), "hit": hit}


def test_search_change_section_shows_before_and_after_retrieval_and_after_answers():
    before = run([], [ret("w-001", ["join:1", "sort:1"]), ret("w-002", ["join:1"] * 5),
                      ret("w-003", ["sort:1"], True), ret("w-004", ["join:1"] * 5)])
    after_ans = [arow("w-001", cited=("sort:1",)), arow("w-002", cited=("join:1",)),
                 arow("w-003", "abstained", cited=()), arow("w-004", cited=("sort:2",))]
    after_ans[0]["cited_gold"] = True   # right page and section
    after_ans[3]["cited_gold"] = False  # right page, other section
    after = run(after_ans, [ret("w-001", ["sort:1"], True), ret("w-002", ["join:1", "join:1", "sort:2"]),
                            ret("w-003", ["sort:1"], True), ret("w-004", ["join:1"] * 5)])
    labels = {"w-001": True, "w-002": False, "w-004": True}
    s = search_change_section(before, after, SQ, PIECES, labels)
    text = "\n".join(s.lines)
    assert "right page in the top 1: 1/4" in text and "-> 2/4" in text   # before w-003; after w-001, w-003
    assert "right page in the top 5: 2/4" in text and "-> 3/4" in text
    assert "right page and section in the top 5: 1/4" in text and "-> 2/4" in text
    st = {x.label: (x.k, x.n) for x in s.stats}
    assert st["answered"] == (3, 4)
    assert st["of the answered, cited the right page (any section)"] == (2, 3)
    assert st["of the answered, cited the right page and section"] == (1, 3)
    assert st["answers with an invalid citation"] == (0, 3)
    assert st["final grade (owner + AI review) correct, answers citing the expected page and section"] == (1, 1)
    assert st["final grade (owner + AI review) correct, answers citing another page or section"] == (1, 2)
    notes = " ".join(s.notes).lower()
    assert "once" in notes and "not met" in notes and "reranker" in notes and "spent" in notes
    assert "no 'before'" in notes
    assert "old search" in notes
    # honest wording: the goal was met on two named sets; the reranker lost on the held-out sets
    assert "dev and ai-checked generated questions" in notes
    assert "190 held-out questions" in notes and "252" not in notes
    assert "hand-graded" not in " ".join(x.label for x in s.stats)


def test_search_change_section_shows_owner_grades_next_to_final_and_who_settled():
    r = run([arow("w-001", cited=("sort:1",)), arow("w-002", cited=("join:1",))],
            [ret("w-001", ["sort:1"], True), ret("w-002", ["join:1"])])
    r["answers"]["hybrid"][0]["cited_gold"] = True
    r["answers"]["hybrid"][1]["cited_gold"] = False
    final = {"w-001": True, "w-002": False}
    owner = {"w-001": False, "w-002": False}
    s = search_change_section(r, r, SQ[:2], PIECES, final, owner)
    st = {x.label: (x.k, x.n) for x in s.stats}
    assert st["owner's grade correct, answers citing the expected page and section"] == (0, 1)
    assert st["final grade (owner + AI review) correct, answers citing the expected page and section"] == (1, 1)
    notes = " ".join(s.notes)
    assert "an AI (Claude) settled" in notes and "1 of 2" in notes  # final differs from owner on 1 of 2


def test_search_change_section_without_labels_has_no_hand_grade_stats():
    r = run([arow("w-001")], [ret("w-001", ["sort:1"], True)])
    s = search_change_section(r, r, SQ[:1], PIECES, {})
    assert not [x for x in s.stats if "grade" in x.label]
