# First beta results (2026-12-01 to 2026-12-02)

20 real questions from 2 visitors with invite links. Questions are paraphrased here; the visitors'
own wording stays in the production database (deleted after 30 days) and in no file in this repository.

```
20 questions
 ├─ 5 cards (About / Help) ............ 5 right
 ├─ 9 answered ........................ 7 right, 2 with a mistake
 └─ 6 refused ......................... 4 right (docs do not cover it), 2 wrong
```

## The four failures

| question (paraphrased) | what happened | cause |
|---|---|---|
| filter rows with a regex | refused | keyword search ranked the right piece (the rows page's `\|` *regex* key) first, but meaning search did not have it in its top 30, so after the weights (D31) it fell out of the top 30 |
| the 5 basic shortcuts | refused | a question with several parts: the quit piece was found, movement only by keyword (same cause as above), and the model refused the whole question |
| how to move around | answered with `J`/`K`, which move rows | the right piece (move page) was sent as #3, but two "moving rows" pieces ranked #1-2 and the model used those |
| open a folder | answered `vd.` instead of `vd .` | the model dropped a space; the docs have `vd .` |

Rightly refused: a question about another tool, removing duplicate rows (the docs only describe a
duplicate *sheet*), dragging with the mouse (the docs only cover turning the mouse off), and undo (not
in the docs).

## Other findings

- Both visitors used all 10 daily questions; one used them in 9 minutes. The limit message ("try again
  after 00:00 UTC") read like an expired link. Cards counted toward the limit.
- No Yes/No feedback was given.
- One answer took 28 s.
- Docs gaps: the move page is an unfinished note list, and undo is not documented.

## Tested and rejected

Always keep the keyword #1 hit in the top 5 (offline replay on the tuning sets): dev 19 -> 18, AI-checked
generated 23 -> 22, command questions 12 -> 13. A net loss, and it breaks the "no dev loss" rule.

## Next (Plan 8)

Cards do not count toward the limit; a limit message in the visitor's own time; answer the covered part
of a question and say what the docs do not cover; ignore excerpts about a different task that shares
words; commands in answers must match the docs exactly. The search fix for table-heavy pieces comes
after, checked on more beta questions.
