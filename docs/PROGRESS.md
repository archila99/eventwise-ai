# Progress — local-first learning platform

Branch: `feature/local-learning-platform` (never merge to `main` from an agent session).
Context: `docs/audit/` (read-only audit, 00–19). Backlog order: `docs/audit/18-PROPOSED-DEVELOPMENT-BACKLOG.md`.

## Decisions

| Topic | Decision | Reason |
|---|---|---|
| Database | PostgreSQL 16 + pgvector in Docker Compose, localhost port 5433 | Supersedes the SQLite recommendation. Homebrew Postgres already owns port 5432. Ollama stays native for Metal |
| Vector search | `vector(384)` with an HNSW cosine index; hybrid search still loads vectors and runs the existing BM25 + exact cosine + RRF | Shorter test vectors are zero-padded. Padding does not change cosine. Exact in-memory fusion keeps the retrieval benchmark |
| Embeddings | `sentence-transformers/all-MiniLM-L6-v2` (local, 384-d) | Audit 12; independent of the generation model |
| Generation | Ollama native API, default `qwen3.5:9b-q4_K_M`, 16K context | Audit 11; installed and verified |
| SQLite file | Left in place at `var/eventwise.db` | Copied once with `import-sqlite` (ids preserved). Not deleted |

## Milestones

| # | Milestone | State |
|---|---|---|
| 1 | Settings, offline guard, Ollama provider, code-aware extraction, tokenizer for code terms | Done, tested |
| 2 | PostgreSQL schema + migrations + repositories; content-addressed files; library service (upload, SHA-256 duplicates, background processing, restart recovery, reprocess, delete); persistent hybrid index | Done, tested |
| 3 | RAG pipeline (evidence markers, context budget, untrusted-source prompt, citation validation, sufficiency) and conversation service (follow-ups, regeneration, summaries, error persistence) | Done, tested with a fake provider; real model verified separately |
| 4 | FastAPI rewrite + security middleware (Host/Origin checks, custom header on unsafe methods, size limits, CSP) | Done, tested |
| 5 | Frontend (chat / library / learning / settings, safe Markdown, highlight.js vendored, source viewer) | Done; browser-checked |
| 6 | Admin CLI (migrate, status, backup, verify, import, import-legacy, reprocess) and scripts (setup/start/stop/health/backup) | Done, tested |
| 7 | Legacy import, SQLite copy into Postgres, end-to-end run, benchmarks | SQLite copy verified: 76 documents, 6,551 chunks and embeddings, 5 messages, 5 citations. `var/eventwise.db` kept. QA eval script not re-run. The live library is now document 77 only (the user deleted the imported set and uploaded one book). Do not delete it |
| 8 | E2E audit: baseline, concurrency regression, generation checks | In progress. Duplicate uploads are claimed under a transaction lock (`docs/testing/DOCUMENT-INGESTION.md`). Playwright, retrieval metrics, and the 40-question set are not done |
| 9 | Code-aware questions: optional snippet, one analysis call, existing hybrid search, original code in the answer | Done and measured (`docs/testing/CODE-QA.md`). Text-only questions still make one model call. Suite 209 passed, 26 skipped |

## Verified facts (this machine)

- Ollama 0.35.1 at `127.0.0.1:11434`; `qwen3.5:9b-q4_K_M` pulled (capabilities: completion, thinking, tools, vision); `llama3:latest` also installed.
- Real inference through `eventwise.llm.OllamaProvider`: 23 prompt tokens, 37 output tokens, 3.6 s total including 2.3 s model load (one run, not a benchmark).
- Test suite after code-aware questions: 209 passed, 26 skipped, 19.94 s (`HF_HUB_OFFLINE=1 .venv/bin/python -m pytest -p no:cacheprovider -q`) against `eventwise_test` on port 5433. One skip is the removed file-index lookup. The older "233 passed" figure is stale.
- App database `eventwise` on `127.0.0.1:5433`. Health on 29 Nov 2026 after migration `0002`: 1 document (id 77, ready, 613 pages), 6,065 embeddings, schema 2, Ollama `qwen3.5:9b-q4_K_M`, `num_ctx` 16384. `var/eventwise.db` unchanged (mtime 1795969147, 36,974,592 bytes).
- Live ticket-counter answer before the generation change claimed the unchecked SQL was sufficient (19.0 s, retrieval 54.1 ms). After statement checks it says the SQL is not sufficient (18.47 s). With the same SQL in the code field it again says the lock is not sufficient (42.50 s, 2 model calls, retrieval 164 ms) and still says the lock blocks readers. Gaps remain; see `docs/testing/LLM-EVALUATION.md` and `docs/testing/CODE-QA.md`.
- `EVENTWISE_DIAGNOSTICS=1` stores the prompt on the answer. Leave it unset on the live app.
- `.cache/` after cleanup is only `.cache/models` (MiniLM, 87 MB). The file index was the October 2026 competition corpus (75 documents, updated 2026-10-25) and did not contain document 77. `var/eventwise.db` was not modified.

## Resume instructions

1. `git status` on `feature/local-learning-platform`; read this file.
2. Run tests: `HF_HUB_OFFLINE=1 .venv/bin/python -m pytest -p no:cacheprovider -q`.
3. Continue with milestone 8: Playwright against a test server (do not delete document 77), then the 40-question set and a fresh retrieval run. Read `docs/testing/FINAL-REPORT.md` before repeating the ticket-counter investigation. Code-aware questions are in `docs/testing/CODE-QA.md`; do not delete conversations 7–10.
4. The live app must be restarted after prompt or migration changes (`scripts/stop.sh && scripts/start.sh`). That leaves Ollama and the Docker database running.
