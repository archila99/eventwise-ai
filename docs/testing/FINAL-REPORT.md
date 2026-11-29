# Final report (this pass only)

This is not the close of the whole audit. Browser coverage, the 40-question set, and a fresh retrieval metric run are still open.

## Fixed

- Multiline questions keep their line breaks (`normalise_question`).
- Pasted `SELECT FOR UPDATE` and an unguarded counter decrement are described to the model from the shape of the SQL. A plain question does not pay for that text and does not cause a second model call.
- Answers that still contradict those statements store a warning. Calling an unguarded decrement sufficient is stored as `partial`.
- Answer metadata carries `request_id` and evidence locators. The prompt is stored only when `EVENTWISE_DIAGNOSTICS=1`.
- A PostgreSQL test on `eventwise_test` shows the unchecked decrement reaching -1 under Read Committed while an ordinary `SELECT` still reads through the lock.

## Live model, same question

| | Before | After statement checks |
|---|---|---|
| Sufficient to prevent overselling | Yes (wrong) | No |
| Calls the lock pessimistic | No | Yes |
| Says the lock blocks ordinary reads | Yes (wrong) | No |
| Equates lost updates and write skew | Not in this run | No |
| Wall clock | 19.0 s | 18.47 s |
| Stored status | sufficient | partial (no STATUS line) |

The after answer still muddles a numeric example and does not spell out MVCC reads or that the booking insert is missing. See `LLM-EVALUATION.md`.

## Tests

194 passed, 25 skipped, 0 failed, 15.88 s. The 25 skips are pre-existing missing data files.

## Data

Document 77 was not deleted or reprocessed. The three evaluation conversations remain. `var/eventwise.db` was not touched. Nothing was pushed except this branch's source and docs.

## Still open

Playwright flows, broader API failure tests, ingestion fixtures, retrieval metrics, a 40-question set with deterministic checks, and the booking-coordination sentence in the live answer.
