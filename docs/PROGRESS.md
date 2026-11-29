# Progress — local-first learning platform

Branch: `feature/local-learning-platform`, merged to `main` as v1.0.0 at the owner's request.
Context: `docs/audit/` (read-only audit, 00–19). Backlog order: `docs/audit/18-PROPOSED-DEVELOPMENT-BACKLOG.md`.

## Decisions

| Topic | Decision | Reason |
|---|---|---|
| Database | PostgreSQL 16 + pgvector in Docker Compose, localhost port 5433 | Supersedes the SQLite recommendation. Homebrew Postgres already owns port 5432. Do not use port 5432 |
| Vector search | `vector(384)` with an HNSW cosine index; hybrid search still loads vectors and runs the existing BM25 + exact cosine + RRF | Shorter test vectors are zero-padded. Padding does not change cosine. Exact in-memory fusion keeps the retrieval benchmark |
| Embeddings | `sentence-transformers/all-MiniLM-L6-v2` (local, 384-d) | Audit 12; independent of the generation model |
| Generation | OpenAI Responses API. `gpt-6-luna` (reasoning `low`) for analysis and follow-up rewriting; `gpt-6.2-sol` (reasoning `medium`) for answers. No Ollama fallback | Local inference was overheating the Mac. Model ids and the standard short-context prices were checked on 29 Nov 2026. Details in `docs/testing/OPENAI.md` |
| SQLite file | Left in place at `var/eventwise.db` | Copied once with `import-sqlite` (ids preserved). Not deleted |

## Milestones

| # | Milestone | State |
|---|---|---|
| 1 | Settings, offline guard, Ollama provider, code-aware extraction, tokenizer for code terms | Done, tested |
| 2 | PostgreSQL schema + migrations + repositories; content-addressed files; library service (upload, SHA-256 duplicates, background processing, restart recovery, reprocess, delete); persistent hybrid index | Done, tested |
| 3 | RAG pipeline (evidence markers, context budget, untrusted-source prompt, citation validation, sufficiency) and conversation service (follow-ups, regeneration, summaries, error persistence) | Done, tested with a fake provider; real model verified separately |
| 4 | FastAPI rewrite + security middleware (Host/Origin checks, custom header on unsafe methods, size limits, CSP) | Done, tested |
| 5 | Frontend (chat / library / learning / settings, safe Markdown, highlight.js vendored, source viewer) | Done; superseded by milestone 12 |
| 6 | Admin CLI (migrate, status, backup, verify, import, import-legacy, reprocess) and scripts (setup/start/stop/health/backup) | Done, tested |
| 7 | Legacy import, SQLite copy into Postgres, end-to-end run, benchmarks | SQLite copy verified: 76 documents, 6,551 chunks and embeddings, 5 messages, 5 citations. `var/eventwise.db` kept. QA eval script not re-run. The live library is now document 77 only (the user deleted the imported set and uploaded one book). Do not delete it |
| 8 | E2E audit: baseline, concurrency regression, generation checks | In progress. Duplicate uploads are claimed under a transaction lock (`docs/testing/DOCUMENT-INGESTION.md`). Playwright, retrieval metrics, and the 40-question set are not done |
| 9 | Code-aware questions: optional snippet, one analysis call, existing hybrid search, original code in the answer | Done and measured on Ollama (`docs/testing/CODE-QA.md`). Those numbers are the baseline, not the current generator |
| 10 | OpenAI migration: Luna/Sol routing, usage table, spending cap, no local fallback | Done. Fake-client suite 214 passed, 26 skipped. Live rerun after the key was replaced: 7 questions, estimated $0.052, both books left in place. See `docs/testing/OPENAI.md` |
| 11 | Accuracy: negation-aware SQL checks, follow-up context, unsupported citations, usage ledger | Done. Suite 219 passed, 26 skipped. Fourteen live questions, new spend $0.092. The reader warning no longer fires on "does not, by itself". See `docs/testing/OPENAI.md` |
| 12 | Frontend: persistent light/dark theme, conversation sidebar, citations, library cards, usage board | Done. Suite 220 passed, 26 skipped. Playwright covers upload, duplicates, a code question, citations, saved answers, theme, usage, an offline error, and desktop/mobile overflow. The live check reused the existing books and conversation 42 and did not ask a new question. See `docs/testing/FRONTEND-E2E.md` |
| 13 | Repository cleanup after the OpenAI migration | Done. Removed the file-index retrieval scorer and the competition dataset inspector, and two unused settings. Suite 221 passed, 25 skipped. Books, embeddings, conversations, and `var/eventwise.db` were not touched. See `docs/maintenance/REPOSITORY-CLEANUP.md` |
| 14 | Conversation memory: bounded recent context, incremental summaries, retrieval of older messages | Done. Suite 236 passed, 25 skipped. Live check on conversation 45, both books: 10 questions, $0.087566, restart included. See `docs/architecture/CONVERSATION-MEMORY.md` |

## Verified facts (this machine)

- Ollama's service was stopped after the live OpenAI answers succeeded. The install and `~/.ollama/models` (10 GB) were left in place.
- Generation no longer calls Ollama. `scripts/start.sh` does not start it. A stored model name that does not start with `gpt-` is ignored.
- The old local provider was removed. An earlier one-off Ollama call (23 prompt tokens, 37 output tokens, 3.6 s) is not a benchmark and is not repeatable through this code.
- Test suite after conversation memory: 236 passed, 25 skipped, 27.33 s (`HF_HUB_OFFLINE=1 .venv/bin/python -m pytest -p no:cacheprovider -q`) against `eventwise_test` on port 5433. The 25 skips are gitignored files under `data/` (Travel Risk Assessment, ERA Travel, festival budget, post-event report, customer-satisfaction survey, AI index report, one crew-list PDF) and empty parameter sets in `test_docx_extraction.py` lines 15 and 92, `test_pdf_extraction.py` line 91, and `test_docx_extraction.py:78`.
- App database `eventwise` on `127.0.0.1:5433`. Health after conversation memory: 2 documents, 10,580 chunks, 10,580 embeddings, schema 5, `gpt-6-luna` / `gpt-6.2-sol`. Books were not reprocessed. Conversation 45 is the memory evaluation (10 questions, estimated $0.087566, including one restart). The month's successful estimate afterwards is $0.273878. `var/eventwise.db` was not modified.
- A pasted `SELECT FOR UPDATE` answer that says the lock "does not, by itself, block an ordinary SELECT" no longer stores the reader warning. Follow-up search carries earlier identifiers and concepts. An answer marked insufficient, a general-knowledge section, or a sentence that says the sources do not answer does not keep a citation. `api_usage.cache_write_tokens` records cache writes from migration 0004 onward.
- Live ticket-counter answer before the generation change claimed the unchecked SQL was sufficient (19.0 s, retrieval 54.1 ms). After statement checks it says the SQL is not sufficient (18.47 s). With the same SQL in the code field it again says the lock is not sufficient (42.50 s, 2 model calls, retrieval 164 ms) and still says the lock blocks readers. Gaps remain; see `docs/testing/LLM-EVALUATION.md` and `docs/testing/CODE-QA.md`.
- `EVENTWISE_DIAGNOSTICS=1` stores the prompt on the answer. Leave it unset on the live app.
- `.cache/` after cleanup is only `.cache/models` (MiniLM, 87 MB). The file index was the October 2026 competition corpus (75 documents, updated 2026-10-25) and did not contain document 77. `var/eventwise.db` was not modified.

## Resume instructions

1. `git status` on `feature/local-learning-platform`; read this file.
2. Run tests: `HF_HUB_OFFLINE=1 .venv/bin/python -m pytest -p no:cacheprovider -q`.
3. Playwright for the chat, library, learning, and settings screens is done (`tests/test_ui.py`). The current architecture is `docs/ARCHITECTURE.md`. Conversation memory is `docs/architecture/CONVERSATION-MEMORY.md`. `docs/audit/` is the pre-migration audit. Continue milestone 8 with retrieval metrics and the 40-question set. Read `docs/testing/FINAL-REPORT.md` before repeating the ticket-counter investigation. Code-aware questions are in `docs/testing/CODE-QA.md`; do not delete conversations 7–10 or 45, or documents 77 and 78.
4. Restart after prompt or migration changes with `scripts/stop.sh && scripts/start.sh`. That starts the Docker database and the app. It does not start Ollama. Put a valid `OPENAI_API_KEY` in `.env` before expecting answers. A rejected key is not retried until the process restarts.
