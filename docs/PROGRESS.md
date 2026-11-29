# Progress — local-first learning platform

Branch: `feature/local-learning-platform` (never merge to `main` from an agent session).
Context: `docs/audit/` (read-only audit, 00–19). Backlog order: `docs/audit/18-PROPOSED-DEVELOPMENT-BACKLOG.md`.

## Decisions

| Topic | Decision | Reason |
|---|---|---|
| Database | SQLite (WAL, foreign keys, versioned SQL migrations) | Single user, local; installed PostgreSQL 14 has no pgvector and Docker is not running, so Postgres would add services without benefit at this corpus size |
| Vector search | float32 BLOBs in SQLite, cosine in NumPy, BM25 in memory, RRF (existing `HybridRetriever`) | Reuses the tested retriever; reload only when the library generation counter changes |
| Embeddings | `sentence-transformers/all-MiniLM-L6-v2` (local, 384-d) | Audit 12; independent of the generation model |
| Generation | Ollama native API, default `qwen3.5:9b-q4_K_M` | Audit 11; installed and verified |
| Docker Compose | Not used | Ollama must run natively on macOS for Metal; app + SQLite need no containers |

## Milestones

| # | Milestone | State |
|---|---|---|
| 1 | Settings, offline guard, Ollama provider, code-aware extraction, tokenizer for code terms | Done, tested |
| 2 | SQLite schema + migrations + repositories; content-addressed storage; library service (upload, SHA-256 duplicates, background processing in a subprocess, restart recovery, reprocess, delete); persistent hybrid index | Done, tested |
| 3 | RAG pipeline (evidence markers, context budget, untrusted-source prompt, citation validation, sufficiency) and conversation service (follow-ups, regeneration, summaries, error persistence) | Done, tested with a fake provider; real model verified separately |
| 4 | FastAPI rewrite + security middleware | Next |
| 5 | Frontend (chat / library / learning / settings) | Pending |
| 6 | Admin CLI (migrate, backup, legacy import), scripts | Pending |
| 7 | Legacy import, real end-to-end run, benchmarks, docs | Pending |

## Verified facts (this machine)

- Ollama 0.35.1 at `127.0.0.1:11434`; `qwen3.5:9b-q4_K_M` pulled (capabilities: completion, thinking, tools, vision); `llama3:latest` also installed.
- Real inference through `eventwise.llm.OllamaProvider`: 23 prompt tokens, 37 output tokens, 3.6 s total including 2.3 s model load (one run, not a benchmark).
- Test suite: 241 passed (`.venv/bin/python -m pytest -q`).

## Resume instructions

1. `git status` on `feature/local-learning-platform`; read this file.
2. Run tests: `HF_HUB_OFFLINE=1 .venv/bin/python -m pytest -p no:cacheprovider -q`.
3. Continue with the first milestone not marked Done.
