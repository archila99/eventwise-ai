# Architecture

This is the running design. The files in `docs/audit/` describe the competition prototype before the PostgreSQL and OpenAI migration. They are kept as a record, not as instructions.

## What runs

| Piece | Where | Role |
|---|---|---|
| Browser | `frontend/` | One page: chat, library, learning, settings. No framework. |
| API | `eventwise/api/` | FastAPI on `127.0.0.1`. Host and Origin checks, a custom header on unsafe methods, CSP. |
| Conversations | `eventwise/chat.py`, `eventwise/memory.py` | Questions, follow-ups, regeneration, bounded memory. See `docs/architecture/CONVERSATION-MEMORY.md`. |
| Answering | `eventwise/rag.py`, `eventwise/llm.py` | Evidence packing, citation checks, OpenAI Responses API. |
| Code questions | `eventwise/code_analysis.py` | One `gpt-6-luna` call turns a snippet into search queries. The original code is stored with the question. |
| Retrieval | `eventwise/retrieval/`, `eventwise/library/search.py` | BM25 and cosine over the chunks in PostgreSQL, fused with reciprocal rank fusion. |
| Embeddings | `eventwise/indexing/embeddings.py` | `all-MiniLM-L6-v2`, 384 dimensions, loaded from `.cache/models`. Not downloaded at runtime. |
| Extraction | `eventwise/extraction/` | PDF and DOCX: headings, text, tables, code, figures. |
| Storage | `eventwise/db/` | PostgreSQL 16 and pgvector, schema migrations `0001`–`0005`. |
| Usage | `eventwise/usage.py` | Estimated cost from configured token prices. Not the OpenAI invoice. |

## Models

- `gpt-6-luna`, reasoning `low`: code analysis, concept extraction, follow-up rewriting, and conversation summaries.
- `gpt-6.2-sol`, reasoning `medium`: the answer.
- There is no local generation model and no fallback.

## What is not the library

`eventwise/indexing/index.py` can still write a file index for tests and `python -m eventwise.admin import-legacy`. The web app searches PostgreSQL. `.cache/index` is not read on startup.

`var/eventwise.db` is the old SQLite copy. The app does not open it. `import-sqlite` can copy it into an empty PostgreSQL database and leaves the file in place.
