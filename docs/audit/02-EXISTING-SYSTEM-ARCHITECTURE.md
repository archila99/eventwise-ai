# 02 — Existing System Architecture

Everything in this document describes the code at commit `e0cdfe6` (Verified). Proposed changes are in `17-PROPOSED-ARCHITECTURE.md`.

## 1. Architectural pattern

EventWise is a **modular monolith** organised as a **pipeline** (extraction → indexing → retrieval → answering) with **file-based persistence** and a thin web layer. One Python process serves the API, holds the search index in memory, and runs indexing in a background thread.

There is no database, no message queue, no service boundary and no dependency-injection framework. Dependencies are passed explicitly as constructor or function arguments (for example `answer_question(retriever, query, client, ...)`), which is what makes most of the code testable with fakes.

## 2. Layers

| Layer | Modules | Responsibility |
|---|---|---|
| Presentation | `frontend/*`, CLI `__main__` modules | Browser page; terminal commands |
| API / application | `eventwise/api/app.py`, `eventwise/ingestion/service.py` | HTTP endpoints, request validation, app state, upload workflow, index publishing |
| Domain pipeline | `extraction/`, `indexing/units.py`, `retrieval/`, `answer.py` | Parsing, unit building, ranking, prompt building, citation validation |
| Infrastructure | `indexing/index.py` (`IndexStore`), `indexing/embeddings.py`, OpenAI SDK | Filesystem storage, embedding model, LLM provider |
| Shared | `models.py`, `config.py` | Dataclasses and settings |

The layers are mostly respected; exceptions are listed in §8.

## 3. Component diagram (existing implementation only)

```mermaid
flowchart TB
    subgraph Browser
        FE["frontend/index.html + app.js<br/>(vanilla JS, fetch/XHR)"]
    end

    subgraph Proc["Single Python process (uvicorn, 127.0.0.1:8000)"]
        API["api/app.py<br/>FastAPI endpoints<br/>app.state: retriever, client, ask_lock"]
        ING["ingestion/service.py<br/>IngestionService<br/>(1 background thread)"]
        RET["retrieval/retrieve.py<br/>HybridRetriever<br/>BM25 (rank_bm25) + cosine + RRF"]
        ANS["answer.py<br/>prompt build, OpenAI call,<br/>citation validation"]
        IDX["indexing/index.py<br/>sync_index, IndexStore"]
        UNITS["indexing/units.py<br/>build_units"]
        EMB["indexing/embeddings.py<br/>SentenceTransformerEmbedder<br/>all-MiniLM-L6-v2 (CPU)"]
        EXT["extraction/extract.py<br/>parsers/pdf.py (PyMuPDF)<br/>parsers/docx.py (python-docx/lxml)"]
    end

    subgraph Disk["Local filesystem (relative to CWD)"]
        DATA[("data/<br/>original PDF/DOCX")]
        EXTR[(".cache/extracted/doc_id/<br/>document.json + images/*.png")]
        INDEX[(".cache/index/<br/>manifest.json<br/>docs/doc_id/units.json, vectors.npy")]
        MODELS[(".cache/models/<br/>MiniLM weights")]
        ENV[(".env<br/>OPENAI_API_KEY")]
    end

    OPENAI["OpenAI API<br/>gpt-5.4-mini<br/>(external, paid)"]

    FE -- "GET /api/documents<br/>GET /api/ingestion/status<br/>POST /api/documents<br/>POST /api/ask" --> API
    API --> ING
    API --> ANS
    ANS --> RET
    ANS -- "chat.completions.create<br/>(evidence text + up to 2 images)" --> OPENAI
    ING -- "save uploads" --> DATA
    ING --> IDX
    IDX --> EXT
    IDX --> UNITS
    IDX --> EMB
    EXT -- "read" --> DATA
    EXT -- "write" --> EXTR
    IDX -- "read/write" --> INDEX
    RET -- "get_element() lazy read" --> EXTR
    RET --> EMB
    EMB -- "load (local_files_only)" --> MODELS
    API -- "load_dotenv" --> ENV
    ING -- "on_ready(new retriever)" --> API
```

## 4. API endpoints (Verified, `eventwise/api/app.py`)

| Method & path | Lines | Responsibility | Errors |
|---|---|---|---|
| `GET /api/ingestion/status` | 175-177 | Return `IngestionService.status()`: state, stage, document/unit counts, error, `previous_available` | — |
| `GET /api/documents` | 179-181 | List indexed documents `{id, name, path}` from the manifest | 503 if no index |
| `POST /api/documents` | 183-190 | Multipart upload of one or more files; saves under `data/`, starts background indexing; returns 202 | 400/409/413 from `IngestionError` |
| `POST /api/ask` | 192-218 | `{question, document?}` → retrieval + one LLM call → `{answer, sufficient, citations[]}` | 400 empty question, 404/409 document, 503 updating/no index/no key, 502 model failure |
| `GET /` | 220-224 | Serve `frontend/index.html` | — |
| `/static/*` | 226-227 | Serve `frontend/` files | — |

There are **no** endpoints for: deleting or reprocessing a document, fetching an original document or page, fetching a figure image, retrieval-only search, conversation history, health checks, or configuration.

## 5. End-to-end flows

**Start-up** (`create_app` → `lifespan`, `api/app.py:132-155`): load `.env`; `IndexStore(".cache/index").load()` reads every document's `units.json` and `vectors.npy` into memory; load MiniLM from `.cache/models` (no download) and run a warm-up encode; build BM25 over every unit in memory (`HybridRetriever.__init__`, `retrieve.py:167-193`); construct `OpenAI(max_retries=0)`. If the index is missing, the app still starts and reports `not_ready`.

**Upload**: see `03-DOCUMENT-INGESTION.md`.

**Question**: see `05-EXISTING-RAG-IMPLEMENTATION.md` §1 and the sequence diagram there.

## 6. State management (Verified)

| State | Where | Lifetime |
|---|---|---|
| Active retriever (index + BM25 + vectors in RAM) | `app.state.retriever` | Process; replaced atomically by `publish()` under `ask_lock` (`api/app.py:140-143`) |
| OpenAI client | `app.state.client` | Process |
| Ask serialisation | `app.state.ask_lock` (`threading.Lock`) | Every `/api/ask` holds it for the whole LLM call (`api/app.py:208-214`), so questions are processed one at a time |
| Ingestion state machine | `IngestionService._state/_stage/...` guarded by `_lock` (`service.py:53-62`) | Process memory only; lost on restart |
| Per-retriever element cache | `HybridRetriever._documents_cache` (`retrieve.py:193, 476-478`) | Grows as documents' `document.json` files are lazily loaded; never evicted |
| Frontend state | Module variables in `app.js` (`pending`, `asking`, `askAllowed`, `pollTimer`) | Page lifetime; no persistence |

## 7. Cross-cutting concerns (Verified)

- **Configuration**: code constants and frozen dataclasses (see `01-REPOSITORY-OVERVIEW.md` §5). `RetrievalConfig.from_dict` exists (`config.py:57-63`) but nothing loads a config file.
- **Logging**: only two `logging.getLogger` uses — `log.exception("Answer request failed")` (`api/app.py:216`) and `log.exception("Ingestion failed")` (`service.py:196`). No logging configuration, no request logging beyond uvicorn's default access log, no structured logs. CLIs use `print`.
- **Error handling**: extraction never raises; it records `Issue` objects with severity on the document (`extract.py:36-79`, `models.py:19-26`). Index loading skips unusable documents and reports `problems` (`index.py:143-160`). The answer pipeline converts invalid model output into an abstention with warnings (`answer.py:467-468`). The API maps exceptions to HTTP status codes but **hides warnings from the browser**: `serialize_answer` (`api/app.py:96-101`) drops `warnings`, `model` and `images`.
- **Timing/metrics**: retrieval returns `timings_ms`; indexing returns `SyncReport.timings`. Not exposed through the API.

## 8. Design quality assessment

**Separation of concerns — good in the pipeline, weaker at the edges.**

- Extraction, unit building, ranking and answering are separate modules with explicit data contracts (`ExtractedDocument` → `document.json` dict → `IndexUnit` → `RetrievedEvidence` → `GroundedAnswer`).
- `Embedder` is a `Protocol` (`embeddings.py:18-22`), so the embedding model is already swappable.
- The LLM client is passed in as an argument, but `answer_question` hard-codes OpenAI-specific request fields (`answer.py:453-463`). There is no `LLMClient` abstraction.
- The API module imports a private helper from the CLI (`from ..ask import _load_local_env`, `api/app.py:24`).
- `HybridRetriever` mixes ranking, document filtering, context expansion, citation formatting and lazy loading of original elements from disk (`get_element`, `retrieve.py:470-479`).

**Coupling.**

- `answer.py` reaches into retriever internals (`retriever.primary`, `retriever.units`, `retriever.get_element`), and `api/app.py:serialize_citation` does the same (`api/app.py:75-93`). The retriever has no public "get unit metadata" method.
- Cache paths are module-level relative-path constants shared across modules.
- Indexing is coupled to the extraction cache layout (`extracted_dir/<doc_id>/document.json`).

**Cohesion.** High within extraction and indexing. `answer.py` combines prompt construction, image selection heuristics, table rendering, provider call and validation in one 474-line module.

**Extensibility.**

| Change | Effort with current design |
|---|---|
| New embedding model | Low — implement `Embedder`; the index already invalidates vectors when `embedder.name` changes (`index.py:252, 349-354`) |
| New LLM provider | Medium — client is injected, but request fields, model constants and key checks are OpenAI-specific in three places |
| New file format | Medium — add a parser producing `ExtractedDocument` and register the suffix in `extract.py:19` and `service.py:24` |
| New storage backend | High — `IndexStore`, `LoadedIndex`, `sync_index`, ingestion staging and `get_element` all assume directories of JSON/NumPy files |
| Conversations, notes, bookmarks | High — no persistence layer or user-data model exists |
