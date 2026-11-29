# LLM evaluation

One mandatory question was run through the live pipeline three times. The same local model was not used as the judge. Checks were the required claims, the deterministic warning function, and the PostgreSQL integration test. A 40-question set has not been built yet.

Question, scoped to document 77: the transaction that `SELECT`s `available_tickets` `FOR UPDATE` and then runs `UPDATE events SET available_tickets = available_tickets - 1 WHERE id = 101`, asking why, what it prevents, whether it prevents overselling, and what alternatives exist.

## Before any generation change

Conversation "Concurrency baseline". Wall clock 19.0 s. Retrieval 54.1 ms. Status stored as `sufficient`.

Wrong claims in the answer:

- `SELECT FOR UPDATE` stops other transactions from reading the row.
- The statements are sufficient to prevent overselling, provided the surrounding logic checks `available_tickets > 0`. The pasted statements contain no such check.

It did call the mechanism a lock and named lost updates. It did not call `FOR UPDATE` optimistic in this run. It did not equate lost updates with write skew in this run. Those two errors were reported from an earlier manual answer and are covered by the regression fixture in `tests/test_code_claims.py`.

## After system-prompt rules only

Conversation "Concurrency retest". Wall clock 21.76 s. Retrieval 44.8 ms (index already warm). Prompt tokens 2,462. Completion tokens 504. Status stored as `sufficient`.

The answer called the lock pessimistic and no longer said it blocks readers. It still said the implementation is sufficient. The warning function flagged that sufficiency claim. It also flagged "optimistic concurrency control" because the phrase `pessimistic row lock` did not match the first pessimistic pattern. That false warning is fixed; this run predates the fix.

## After statement checks next to the question

Conversation "Concurrency retest 2". Wall clock 18.47 s. Retrieval 1,897 ms because the process had just started and loaded the index (index load 0.88 s). Prompt eval 2,012 ms. Generation eval 14,364 ms. Prompt tokens 2,562. Completion tokens 522. Stored status `partial` because the model omitted the `STATUS` line. Request id `3ffa7d6c70a1`.

The answer now says:

- `SELECT FOR UPDATE` is a pessimistic row lock.
- It prevents lost updates by serialising the read-modify-write.
- It is not sufficient to prevent overselling, because the `UPDATE` never tests the new value and the lock does not add that test.
- A conditional `UPDATE ... WHERE col > 0` and optimistic version checks are alternatives.

Remaining gaps in that answer, not corrected in prose:

- It does not say that an ordinary `SELECT` can still read the locked row. It also no longer claims the opposite.
- The numeric illustration is confused: two transactions both reading 5 and writing 4 and 3 does not follow from the lock, and it does not show the negative result. The PostgreSQL test shows the real outcome: the waiter observes 0 and the unchecked decrement stores -1.
- It does not say that creating the booking and changing the counter belong in one transaction. A retrieved passage on p. 540 shows an insert and an update in one transaction; the answer cites it for the missing counter test instead.
- It invented marker S11. The marker was removed and a warning was stored.

No production branch matches this question text or the word "tickets".

## Same statements in the code field

Conversation "Code QA ticket snippet" (id 10), document 77 only. Wall clock 42.50 s. Analysis 6,339.5 ms plus retrieval 164.0 ms. Two model calls. Stored status `partial`.

The answer says the lock is pessimistic, that it is not sufficient to prevent overselling, and that the counter can become negative without an `available_tickets > 0` check. It still says the lock stops other transactions from reading the row; that warning was stored. Marker S9 was removed. Remaining citations are p. 266, p. 267 (Preventing Lost Updates) and p. 273 (Write Skew and Phantoms). Full comparison: `docs/testing/CODE-QA.md`.
