# Issues and fixes

## 5. Concurrent identical uploads could delete the stored file

- Reproduction: two uploads of the same bytes both passed `find_version_by_sha` before either inserted. Both moved a temp file onto `documents/<aa>/<sha>.<ext>`. The second insert hit `content_sha256` UNIQUE, and the exception handler deleted that path.
- Expected: one document, one file, no extraction of the duplicate. A failed version can be queued again from the same bytes without a second copy.
- Actual: the check was not locked to the insert. A failed version was reported as a duplicate and was not retried.
- Severity: high for a double submit. The single-request duplicate path already worked.
- Component: `LibraryService.upload`.
- Fix: claim the hash with `pg_advisory_xact_lock` in the same transaction as the insert. On a unique-constraint error, delete the file only when no version row references it. A `failed` row is set back to `queued`.
- Regression: `tests/test_library.py` (same bytes, renamed file, same name with different bytes, one request with two copies, two threads, edit, delete-and-upload, failed retry).
- Verification: those tests passed. The live library was not used.



## 4. Pre-PostgreSQL cache left on disk

- Inspection: `.cache` was 230 MB. `.cache/models` is 87 MB of `all-MiniLM-L6-v2` and is what `SentenceTransformerEmbedder` loads. `.cache/index` was a 17 MB file index of 75 competition documents, updated 2026-10-25, with no Designing Data-Intensive Applications entry. `.cache/index-previous` was 16 MB. `.cache/extracted` was 107 MB of that corpus. The rest was scratch scripts, a smoke directory, `synthetic.pdf` and three PNGs.
- The web app, `eventwise.ask`, and library search read embeddings from PostgreSQL and extracted files from `var/extracted`. They do not open `.cache/index`. `eventwise/ingestion/` is not in the tree. `IndexStore` is still used by tests and `import-legacy`. The file-index scorer was removed.
- Fix: deleted the obsolete trees and scratch files. Kept `.cache/models`. `.gitignore` already ignores `.cache/`; the comment now says the model cache is required.
- Verification: 193 passed, 26 skipped. Document 77 stayed ready (613 pages, 6,065 embeddings). A cited answer still came back. `var/eventwise.db` mtime and size were unchanged (`1795969147`, 36,974,592 bytes). After the request, `.cache` contained only `models`.

## 1. Pasted code lost its line breaks

- Reproduction: post a multiline SQL question to `/api/conversations/{id}/messages`. Read the stored user message.
- Expected: line breaks kept.
- Actual, before the fix: `" ".join(text.split())` in `eventwise/api/app.py` and `eventwise/chat.py` stored the SQL as one line. Confirmed on "Concurrency baseline" (`newlines` count 0).
- Severity: high for code questions. The collapsed SQL was still recognisable, so it was not the cause of the wrong concurrency claims.
- Component: API and chat service.
- Fix: `normalise_question` trims each line and keeps the breaks.
- Regression: `tests/test_code_claims.py::test_pasted_sql_keeps_its_line_breaks`, `tests/test_api.py::test_multiline_question_keeps_line_breaks`.
- Verification: "Concurrency retest" stored the question with 13 newlines. Targeted tests passed.

## 2. The model called an unchecked decrement sufficient

- Reproduction: ask the ticket-counter question against document 77 on the live app, before the prompt change.
- Expected: `SELECT FOR UPDATE` is pessimistic locking; ordinary selects still read under MVCC; lost updates and write skew are different; the lock does not enforce a missing business check; the counter can become negative; a conditional update is an alternative; the booking write and the counter change belong in one transaction.
- Actual: retrieval 54.1 ms returned the lost-update, `FOR UPDATE`, atomic-increment, and write-skew passages. The answer then said the lock blocks readers and that the statements are sufficient.
- Severity: high. The answer was labelled `sufficient`.
- Component: generation. Retrieval supplied the relevant sections, including the source remark that application logic still has to be considered. The system prompt did not make the model judge the predicates that are actually in the paste.
- Fix: general system-prompt rules for pasted code, mechanism names, row locks versus ordinary reads, distinct anomalies, and business rules the statements do not test. `code_observations` adds those facts beside the question only when the paste contains `FOR UPDATE` or an unguarded `SET col = col - n`. `code_claim_warnings` records a warning if the answer still contradicts the paste, and an unguarded decrement that the answer calls sufficient is stored as `partial`.
- Regression: `tests/test_code_claims.py`, `tests/test_rag_chat.py::test_contradictory_code_claims_are_stored_as_warnings`, `tests/test_concurrency_postgres.py`.
- Verification: the third live answer says the implementation is not sufficient and describes a conditional update. Suite: 194 passed, 25 skipped. Remaining gaps are in `LLM-EVALUATION.md`.

## 3. No automated proof that the missing check goes negative

- Reproduction: two connections, Read Committed, `SELECT ... FOR UPDATE`, then `SET available = available - 1` with no predicate. Start at 1.
- Expected: the waiter blocks, re-reads 0 after the first commit, and stores -1. An ordinary `SELECT` during the lock still returns the committed value.
- Actual before the test: no test covered this. The model treated the lock as if it enforced availability.
- Severity: high as a product claim. The database behaviour itself is PostgreSQL's.
- Component: test only. No application schema change.
- Fix: `tests/test_concurrency_postgres.py` creates `ew_ticket_probe` on `eventwise_test` and drops it. It does not touch the live database.
- Verification: the test passed in the 15.88 s suite run.
