# heldout2: the single confirm run, and the reranker decision (2026-11-30, Plan 7 Task 5)

## 1. The confirm run

One run, never repeated, with the tuned search (D31: key 3 / BM25 0.25 / meaning 2, evidence gate
0.020) and answers (gemma chain):
`eval --modes hybrid --answer --data evals/data/heldout2.jsonl --split heldout --max-neurons 2200`
(results `evals/results/h2-tuned.json`, git-ignored). 1,480 neurons, 0 errors, no early stop.
Nothing was tuned or changed after it.

| heldout2 (95 answerable questions) | before (Task 1, old equal weights) | after (tuned) | change |
|---|---|---|---|
| right page in the top 1 | 48 | 45 | -3 |
| right page in the top 3 | 63 | 69 | +6 |
| **right page in the top 5** | **72 (76%)** | **76 (80%)** | **+4** |
| right page and section in the top 5 | 59 | 69 | +10 |
| answered | (no "before": baseline was retrieval only) | 78 | |
| answered citing the right page (any section) | (no "before") | 68 of 78 |
| answered citing the right page and section | (no "before") | 65 of 78 | |
| answers with invalid citations | (no "before") | 0 | |

- **Goal not met on the sealed set.** The goal was at least 88% right page in the top 5. The tuning
  sets reached 88% (42/48); the sealed set reached 80% (76/95). Part of the tuning-set gain did not
  carry over, as the sealing rules said could happen.
- Top 5: 7 questions moved in (w-027, w-067, w-068, w-078, w-079, w-102, w-127), 3 moved out
  (w-005, w-013, w-113). Top 1: 4 gained, 7 lost (meaning now outweighs the word match at the top).
- Answers split by search: right page in the top 5 -> 69 of 76 answered, 65 citing the right page
  and section; right page not in the top 5 -> 9 of 19 answered, 0 citing the right page and section (not graded: these 9
  may be wrong answers or answers from another page that also covers the question).
- There is no heldout2 "before" for answers. Context only, on different questions: the first
  sealed set (`heldout`, old search) answered 74 of 98 and cited the right page in 66 of 74.
- The 19 misses cluster on a few pages: columns 4, dirsheet 3, customize 2, freq 2, group 2,
  internal_formats 2, one each on edit, formats, graph, loading.
- **heldout2 is now spent for tuning**: its failures were read after this run.

## 2. Reranker probe (Step 2, because the goal was not met)

One probe of `@cf/baai/bge-reranker-base` on the tuning sets only (dev 19, synthetic-checked 29,
commands 14 answerable; no sealed set). For each question the tuned top 20 was rebuilt offline
from the cached lists (`legs.json`, same as Task 4; the "before" column matches Task 4 exactly),
each piece's search text cut to 2,000 characters (the model reads at most 512 tokens per passage),
and re-ordered by the reranker. Throwaway script, not product code; rows in
`evals/results/rerank-probe.json` (git-ignored).

| right page in top 1 / 3 / 5 | tuned search | tuned + reranker |
|---|---|---|
| dev (19) | 18 / 18 / 19 | 15 / 18 / **18** |
| synthetic-checked (29) | 12 / 21 / 23 | 11 / 20 / 24 |
| commands (14) | 6 / 11 / 12 | 11 / 12 / 13 |
| all (62) | 36 / 50 / 54 | 37 / 50 / 55 |

**Cost (measured):** 62 calls, median 0.63 s, slowest 2.2 s, about 18,200 characters per call. The
response has no usage field, so neurons are an estimate: about 4,600 tokens x 283 neurons per
million tokens (Cloudflare's price) = **about 1.3 neurons per question**, about 8% on top of the
15.6 neurons an answer costs today. The probe used about 80 neurons.

## 3. The decision (owner's call)

| option | what it gets | cost | my view |
|---|---|---|---|
| **A. Stop here: keep the tuned weights, no reranker** | +4 in the top 5, +10 page and section, 0 invalid citations on the sealed set | nothing more | **recommended** |
| B. Add the reranker over the top 20 | +1 of 62 in the top 5 on the tuning sets; **dev drops 19 -> 18 (breaks the "no dev loss" rule)** and dev top 1 18 -> 15 | +0.6 s per question (up to 2.2 s), +8% neurons, one more model that can fail | no: the gain is inside the noise and it breaks a goal rule |
| C. Blend the reranker score into the fusion as a fourth list (untested) | unknown; might keep the commands gain without the dev loss | a new tuning round, and a new sealed set to confirm it (heldout2 is spent) | not now: more search work for a guess |
| D. Work on the docs pieces of the pages that miss (columns, dirsheet, ...) | targets the misses directly | ingest change (a non-goal of this plan) | a later plan, if the beta shows the same pages failing |

**Why A:** the sealed set shows a real but smaller gain (76% -> 80%, and the right section much
more often), with safety unchanged. The reranker, measured on the questions we tuned on (its best
case), adds one question and loses one on dev, so it would not reach 88% either. The honest result
is: re-weighting helped, the goal of 88% was not reached, and the remaining misses need a
different idea than ranking the same 20 pieces again.

**Limits:** 95 sealed questions (about 1-2 questions are noise); the reranker probe is 62
questions and one run; "cited the right page" is not "correct" (no hand grading).

## 4. Bigger reranker test and the decision (owner asked: "test it on more questions, then decide")

Same reranker, same tuned top 20, on the two held-out sets (both already spent for tuning, so
using them here costs nothing): `heldout` 98 + `heldout2` 92 (3 calls failed) = 190 questions.
Meaning search ran in memory from the stored embeddings (exact cosine, as in the database; the
first attempt hung on a database call for 2 hours and was stopped). Check: the top 5 matched the
confirm run's saved top 5 for 92 of 92 heldout2 questions. Rows: `evals/results/rerank-probe2.jsonl`.
"rerank10" re-orders only the top 10 (same reranker scores).

| right page in top 1 / 3 / 5 | tuned search | reranker over top 20 | reranker over top 10 |
|---|---|---|---|
| heldout (98) | 57 / 79 / 88 | 54 / 74 / 85 | 57 / 75 / 87 |
| heldout2 (92) | 43 / 67 / 73 | 43 / 62 / 71 | 46 / 61 / 74 |
| both (190) | 100 / 146 / **161** | 97 / 136 / **156** | 103 / 136 / **161** |

- Reranker over the top 20: 12 questions move into the top 5, 17 move out (net -5); top 3 drops 10.
- With the tuning-set probe: 252 questions, top 5 215 -> 211.
- The right page is somewhere in the top 20 for 185 of 190: the problem is ordering, but this
  small reranker (it reads at most 512 tokens of each piece) orders our docs pieces worse than the
  tuned fusion does.
- Delay: median 0.81 s, 1 in 10 over 2.4 s, worst 28 s. About 250 neurons for this test.

**Decision (made by Claude at the owner's request, 2026-11-30): do NOT add the reranker.** It
lowers the right page in the top 5 on 190 independent questions, adds about a second per
question and another model that can fail. D31's weights stay. Revisit only with a stronger
reranker or a blended fourth list (option C), confirmed on a new sealed set.

## 5. Hand grades of the confirm-run answers (2026-11-30)

28 of the 78 answers, blind and shuffled (`evals/results/grading-sheet-h2.md`): group A = all 13
answers not citing the expected page and section (10 cite another page, 3 the right page but
another section: w-033, w-037, w-046); group B = a random 15 of the 65 citing the expected page
and section (seed 20261130). (Corrected 2026-11-30: an earlier version said "page" for both.) The owner graded all 28 first. Then a fresh Opus reviewer graded them
blind (not shown the owner's grades or the groups) under the owner's clarified rule: **correct = a
user who follows the answer gets what the question asks for; missing extra detail does not make
it wrong; wrong = false, misleading, or it would not work.** Claude settled every disagreement and
checked VisiData's source where a key was in doubt. Final labels: `evals/results/human-labels-h2.jsonl`
(git-ignored; the owner's raw grades are kept unchanged in `human-grades-h2.txt`).

| | owner | reviewer | final |
|---|---|---|---|
| group A (13, not the expected page and section) | 10 correct | 7 correct | **7 correct, 6 wrong** |
| group B (15, the expected page and section) | 12 correct | 15 correct | **15 correct** |

- They agreed on 17 of 28. Five owner "wrong" became correct (w-117, w-074, w-101, w-044, w-078: the
  owner marked them for missing detail, but each works as given). Five owner "correct" became wrong:
  - w-104: says `]` sorts oldest first; in VisiData `]` sorts descending (the known sorting-page error).
  - w-012: says type `g*` *regex*/*subst*; VisiData asks for search and replace in two fields, so
    `old/new` typed as one string does nothing (checked `visidata/features/regex.py`, stable). **New
    docs error:** the Editing page's command table still shows the old one-line form.
  - w-038: answers "summarize a column" with `=`, which adds a per-row column, not a summary.
  - w-046: answers "give selected entries one name" with `g^` (renames columns); the task is `ge`.
  - w-033: says to use `vd.editCellBindings` but not where (`~/.visidatarc`) or how; the user
    cannot act on it (borderline).
- Kept as the owner graded: w-039 wrong (both); w-010 correct (borderline: its first and third ways
  work, its middle line repeats the outdated `g*` one-line form).
- **Estimate for all 78 answers:** group A 7 of 13 correct; group B 15 of 15 suggests nearly all 65
  are correct (a sample of 15 cannot rule out a few wrong). About **72 of 78 answers correct
  (~92%)**, about 72 of 95 questions answered correctly (~76%); 17 were refused.
- Lesson: citing an unexpected page or section is a real warning sign (6 of 13 wrong), and 2 of the 6 come
  from errors in the docs themselves, which the assistant repeats faithfully.
- Limits: one human grader and one AI reviewer; the B estimate rests on 15 answers.
