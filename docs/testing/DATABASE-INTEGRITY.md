# Database integrity

Live data was not truncated, dumped into git, or used as a fixture. Document 77 was still `ready` with 613 pages after two app restarts. `var/eventwise.db` was not modified. Port 5432 was not used.

`tests/test_concurrency_postgres.py` uses `postgresql://eventwise:eventwise@127.0.0.1:5433/eventwise_test`. It creates `ew_ticket_probe (id, available)`, inserts `(101, 1)`, and drops the table.

Observed under Read Committed:

1. Session A locks the row with `SELECT ... FOR UPDATE` and sees `available = 1`.
2. Session C, with autocommit, runs an ordinary `SELECT` while A holds the lock and still receives `1`.
3. Session B starts `SELECT ... FOR UPDATE` and blocks.
4. A sets `available = available - 1` and commits. The row is `0`.
5. B's waiting `SELECT FOR UPDATE` returns `0`. B then runs the same unchecked decrement and commits.
6. The row is `-1`.

That is the missing availability check. The lock serialised the two writers. It did not reject the second decrement.

The application database remains PostgreSQL. Health reports `127.0.0.1:5433/eventwise`. There is no runtime fallback to `var/eventwise.db`.

Query plans for library search were not captured in this pass. Search still loads embeddings into NumPy for exact fusion; the HNSW index is present for the `vector(384)` column and was not the path measured here.
