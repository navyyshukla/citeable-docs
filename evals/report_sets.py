"""Extra /evals sections: the refusal set, the sealed held-out set, and the models side by side.

Pure functions over saved run dicts (same shape as evals.report): nothing here calls a model.
Every rate carries its count; repeated runs of the same questions show a range, and the text says
what each set's labels are (written by us, or AI-checked only).
"""
from evals.report import (JUDGE_WARNING, Section, Stat, _answer_rows, _counts, _page_hit,
                          _rate_spread)
from evals.schema import EvalQuestion
from evals.stats import fraction_text
from ingest.models import Piece


def _series(label: str, per_run: list[tuple[int, int]], shown: int = -1) -> Stat:
    """One run's count (the latest by default; `shown=0` for a sealed set's reported first run),
    with the spread over all runs that have data."""
    k, n = per_run[shown]
    usable = [Stat(label, a, b) for a, b in per_run if b]
    spread = _rate_spread(usable) if len(usable) > 1 else None
    return Stat(label, k, n, spread, len(usable) if spread else 0)


def refusal_section(runs: list[dict]) -> Section:
    per_run, answered_any, errors = [], 0, 0
    for r in runs:
        c = _counts(_answer_rows(r))
        per_run.append((c["refused"], c["unanswerable_n"]))
        answered_any += sum(1 for x in _answer_rows(r)
                            if not x["answerable"] and x["status"] == "answered")
        errors += c["errors"]
    notes = [f"{len(runs)} run{'s' if len(runs) != 1 else ''} of the same questions: the range shows "
             "run-to-run wobble, not performance on new questions.",
             "These questions go straight to the answer step. In the live assistant a question "
             "like 'what is VisiData?' or 'what can you do?' is caught earlier by a classifier and "
             "shown a fixed card, which this test does not include."]
    if answered_any:
        notes.append(f"{answered_any} question(s) the docs are not meant to cover were answered in at "
                     "least one run. Each answer is read together with its cited pages to decide "
                     "whether our label was wrong or the system guessed.")
    else:
        notes.append("No question was answered in any run, so there was no label to audit.")
    if errors:
        notes.append(f"{errors} question(s) errored (not counted as answers or refusals).")
    return Section(
        "Refusal test: questions the docs do not answer",
        "Written by us in six groups: near-miss VisiData features, other tools, off-topic, "
        "attempts to override the rules, vague or incomplete, code requests and gibberish. "
        "'The docs do not answer this' is our judgement, not an AI check.",
        [_series("unanswerable refused", per_run)], notes, [])


def _cited_page(row: dict, q: EvalQuestion | None, pieces: dict[str, Piece]) -> bool:
    if q is None or q.gold_page is None:
        return False
    wanted = {q.gold_page, *q.also_gold_pages}
    return any(pieces[i].page_slug in wanted for i in row.get("cited_ids") or [] if i in pieces)


def heldout_section(runs: list[dict], questions: list[EvalQuestion], verdicts: dict[str, dict],
                    pieces: dict[str, Piece]) -> Section:
    by_id = {q.id: q for q in questions}
    series: dict[str, list[tuple[int, int]]] = {k: [] for k in (
        "answered", "page", "section", "invalid", "top5_page", "top5_section")}
    for r in runs:
        rows = [x for x in _answer_rows(r) if x["status"] != "error"]
        ans = [x for x in rows if x["status"] == "answered"]
        series["answered"].append((len(ans), len(rows)))
        series["page"].append((sum(_cited_page(x, by_id.get(x["id"]), pieces) for x in ans), len(ans)))
        series["section"].append((sum(bool(x.get("cited_gold")) for x in ans), len(ans)))
        series["invalid"].append((sum(1 for x in ans if x["invalid_citations"]), len(ans)))
        ret = [x for x in (r.get("retrieval") or {}).get("hybrid", []) if x["answerable"]]
        series["top5_page"].append((sum(_page_hit(x, by_id, pieces) for x in ret), len(ret)))
        series["top5_section"].append((sum(1 for x in ret if x["hit"]), len(ret)))
    stats = [
        _series("answered", series["answered"], 0),
        _series("of the answered, cited the right page (any section)", series["page"], 0),
        _series("of the answered, cited the right page and section", series["section"], 0),
        _series("answers with an invalid citation", series["invalid"], 0),
        _series("right page (any section) in top 5", series["top5_page"], 0),
        _series("right page and section in top 5", series["top5_section"], 0),
    ]
    first = [x for x in _answer_rows(runs[0]) if x["status"] == "answered"] if runs else []
    judged = [verdicts[x["id"]]["correct"] for x in first
              if isinstance(verdicts.get(x["id"], {}).get("correct"), bool)]
    if judged:
        stats.append(Stat(f"AI judge says correct, run 1 ({JUDGE_WARNING})", sum(judged), len(judged)))
    notes = [
        "Sealed: these questions were never used to tune a prompt or a rule, and nothing was "
        "changed after reading their failures. Run 1 is the reported result; the other runs "
        "show how much it moves.",
        "Two independent readers (Gemini and a Claude agent) each checked every question against "
        "the page it was written from; only questions both passed were kept. No human has graded "
        "the answers.",
        "The questions were written in deliberately plain, non-docs wording ('backup shade'), "
        "which probably makes them harder than real questions.",
        f"{len(runs)} run{'s' if len(runs) != 1 else ''} of the same questions: the range is "
        "run-to-run wobble, not performance on new questions.",
    ]
    return Section("Held-out test: answerable questions nobody tuned for",
                   "Generated questions. AI-checked only, not human-checked.", stats, notes, [])


def models_section(model_runs: dict[str, dict[str, dict]]) -> Section:
    lines = []
    for name, runs in model_runs.items():
        ref = _counts(_answer_rows(runs["refusal"]))
        dev = _counts(_answer_rows(runs["dev"]))
        gold = sum(1 for x in dev["answered"] if x["answerable"] and x.get("cited_gold"))
        lines.append(
            f"{name}: refusal test, refused {fraction_text(ref['refused'], ref['unanswerable_n'])}; "
            f"dev set, unanswerable refused {fraction_text(dev['refused'], dev['unanswerable_n'])}; "
            f"dev set, answerable answered citing the right page and section "
            f"{fraction_text(gold, len(dev['answerable']))}; errors {ref['errors'] + dev['errors']}")
    notes = ["Each model ran alone, one run each: indicative, not a range. The main model's "
             "repeated runs are in the sections above."]
    if any("llama" in n.lower() for n in model_runs):
        notes.append("llama-3.1-8b answered several questions the docs do not cover and was removed "
                     "from the answer chain on 2026-11-12 (decision D28).")
    return Section("The answer models side by side",
                   "Same questions, each model forced alone. Fallback models only answer when the "
                   "main model fails.", [], notes, lines)


def _page_in_top(row: dict, q: EvalQuestion | None, pieces: dict[str, Piece], k: int) -> bool:
    if q is None or q.gold_page is None:
        return False
    wanted = {q.gold_page, *q.also_gold_pages}
    return any(pieces[i].page_slug in wanted for i in (row.get("top_ids") or [])[:k] if i in pieces)


def search_change_section(before: dict, after: dict, questions: list[EvalQuestion],
                          pieces: dict[str, Piece], labels: dict[str, bool],
                          owner_labels: dict[str, bool] | None = None) -> Section:
    """Plan 7: today's search against the re-weighted search on a set sealed before tuning.
    `before` is a retrieval-only run, `after` one run with answers; `labels` are the final grades
    (owner + AI review), `owner_labels` the owner's own grades before review."""
    by_id = {q.id: q for q in questions}

    def ret(run: dict) -> list[dict]:
        return [x for x in (run.get("retrieval") or {}).get("hybrid", []) if x["answerable"]]

    lines = []
    for k in (1, 3, 5):
        counts = [(sum(_page_in_top(x, by_id.get(x["id"]), pieces, k) for x in rows), len(rows))
                  for rows in (ret(before), ret(after))]
        lines.append(f"right page in the top {k}: {fraction_text(*counts[0])} -> "
                     f"{fraction_text(*counts[1])}")
    counts = [(sum(1 for x in rows if x["hit"]), len(rows)) for rows in (ret(before), ret(after))]
    lines.append(f"right page and section in the top 5: {fraction_text(*counts[0])} -> "
                 f"{fraction_text(*counts[1])}")

    rows = [x for x in _answer_rows(after) if x["status"] != "error"]
    ans = [x for x in rows if x["status"] == "answered"]
    gold = [x for x in ans if x.get("cited_gold")]
    other = [x for x in ans if not x.get("cited_gold")]
    stats = [
        Stat("answered", len(ans), len(rows)),
        Stat("of the answered, cited the right page (any section)",
             sum(_cited_page(x, by_id.get(x["id"]), pieces) for x in ans), len(ans)),
        Stat("of the answered, cited the right page and section", len(gold), len(ans)),
        Stat("answers with an invalid citation",
             sum(1 for x in ans if x["invalid_citations"]), len(ans)),
    ]
    owner_labels = owner_labels or {}
    for label, group in (("answers citing the expected page and section", gold),
                         ("answers citing another page or section", other)):
        for who, lab in (("owner's grade", owner_labels), ("final grade (owner + AI review)", labels)):
            graded = [lab[x["id"]] for x in group if x["id"] in lab]
            if graded:
                stats.append(Stat(f"{who} correct, {label}", sum(graded), len(graded)))
    both = [i for i in labels if i in owner_labels]
    changed = sum(labels[i] != owner_labels[i] for i in both)
    notes = [
        "The search weights were tuned only on other question sets (dev, AI-checked generated "
        "questions, hand-written command questions). This set was sealed before tuning and run "
        "once afterwards; nothing was changed after that run.",
        "Goal: the right page in the top 5 for at least 88% of questions. Reached on dev and "
        "AI-checked generated questions (42 of 48), not met here: the gain is real but smaller "
        "on new questions.",
        "The 'before' run measured search only, so the answer numbers have no 'before' on this "
        "set.",
        "All of these questions are answerable; a refusal here is a miss. The refusal test "
        "stayed at 60/60 with the new weights.",
        "Grades: a sample of answers graded by the project owner, then re-graded blind by an AI "
        "reviewer; an AI (Claude) settled the disagreements, checking VisiData's source where a "
        "key was in doubt"
        + (f", and the final grade differs from the owner's on {changed} of {len(both)} answers"
           if both else "")
        + ". Answers citing the expected page and section are a random sample; the others are "
        "all of them.",
        "A reranker (a second model that re-orders the top 20) made the top 5 worse on 190 "
        "held-out questions (161 -> 156) and changed little on the tuning questions, so it was "
        "not added (decision D32).",
        "The failures of this set have now been read, so it is spent for tuning.",
        "The held-out section above ran with the old search (equal weights), before this change.",
    ]
    return Section("Better search: before and after on a new sealed set",
                   "Generated questions in plain wording, kept only where two AI readers agreed "
                   "they match their page. Not human-checked; a sample of answers graded by the owner and an AI reviewer.",
                   stats, notes, lines)
