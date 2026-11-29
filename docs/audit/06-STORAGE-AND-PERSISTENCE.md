# 06 — Storage and Persistence

All Verified from code and the local `.cache/` directory unless labelled. No database is used anywhere in the application.

## 1. What is stored, where, and how

| Data | Location | Format | Written by | Atomic? |
|---|---|---|---|---|
| Original files (corpus) | `data/` (CLI) — any directory passed to the CLI | PDF/DOCX as provided | User | n/a |
| Uploaded files | `data/` (the service's `data_dir`; relative paths kept, `ingestion/service.py:281-298`) | Original bytes, sanitised path | `IngestionService.save_uploads` (`111-139`) | Written directly in 1 MB chunks with size limits (`_write_limited`, `309-337`); deleted on validation failure or if indexing fails |
| Extracted documents | `.cache/extracted/<doc_id>/document.json` | Pretty-printed JSON (`ExtractedDocument.to_dict`) | `save_document` (`extract.py:82-86`) | **No** (`write_text`) |
| Figure crops | `.cache/extracted/<doc_id>/images/*.png` | PNG, 150 DPI | `_save_crop` (`parsers/pdf.py:433-446`), DOCX `_image` | No |
| Index manifest | `.cache/index/manifest.json` | JSON: format version, embedder name/dim, unit version, per-document stat key, content hash, unit fingerprint, counts | `sync_index` (`index.py:359-363`) | Yes (`_atomic_write_text`, `index.py:46-58`) |
| Index units | `.cache/index/docs/<doc_id>/units.json` | JSON list of `IndexUnit` | `sync_index` | Yes |
| Dense vectors | `.cache/index/docs/<doc_id>/vectors.npy` | NumPy float32, N × 384 | `sync_index` | Yes (`_atomic_save_npy`, `index.py:61-71`) |
| BM25 index | RAM only | `BM25Okapi` object | `KeywordIndex` (`retrieve.py:42-55`) | Not persisted; rebuilt each start |
| Previous index | `.cache/index-previous/` | Copy of the last published index | `_publish` (`ingestion/service.py:234-245`) | Directory renames |
| Embedding model | `.cache/models/` | Hugging Face cache | `SentenceTransformerEmbedder` | HF library |
| Evaluation results | `eval/results/*.json`, `*.md` | JSON/Markdown | Eval scripts | No |
| Questions, answers, citations | **Not stored** (only returned in the HTTP response) | — | — | — |
| Conversations, saved answers, bookmarks, notes | **Do not exist** | — | — | — |
| User settings | **Do not exist** (no user model; config in code) | — | — | — |
| Processing status | RAM only (`IngestionService` state); lost on restart | — | — | — |

Element IDs are deterministic (`<doc_id[:10]>:p<page>:<kind><n>`) and `doc_id` is the first 16 hex characters of the file's SHA-256 (`extract.py:22-24`). This gives stable, content-addressed keys, which is a good basis for any future relational schema.

## 2. Persistence, reprocessing and change detection

| Question | Answer | Evidence |
|---|---|---|
| Is extracted content persisted? | Yes, `document.json` per document | `extract.py:82-86` |
| Are embeddings persisted? | Yes, per document `vectors.npy` | `index.py:334-336` |
| Is the index persisted? | Units and vectors yes; BM25 no | `index.py:92-160` |
| Are document hashes stored? | Yes: `content_sha256` and a stat key (`size`, `mtime_ns`) in the manifest | `index.py:250-282` |
| Re-index on restart? | **No re-extraction or re-embedding.** On start, the API loads the index and rebuilds BM25 only | `api/app.py:104-120` |
| Re-processing on new upload? | Only the new document is extracted and embedded, **but** every document's units are rebuilt to compute fingerprints, the whole index is copied to staging, and the whole index is reloaded | `index.py:307-317`, `ingestion/service.py:163-170` |
| Re-processing when code changes? | Yes, if `UNITS_VERSION` or `IndexConfig` changes (fingerprint), all units are rebuilt; if the embedder name changes, all vectors are recomputed | `units.py:29, 335-343`, `index.py:349-354` |
| Re-extraction when the extractor changes? | **No.** `document.json` is reused if present for that `doc_id` regardless of extractor version; there is no `EXTRACTOR_VERSION`. Improving code extraction would require manually deleting `.cache/extracted/` | `_load_or_extract`, `index.py:207-226` (re-extracts only when `document.json` is missing, unreadable or has a different `doc_id`) |
| Partial failure recovery | Web: staging is discarded, the live index is untouched, uploaded files are deleted; orphaned extraction folders may remain. CLI: per-file atomic writes, manifest written last | `ingestion/service.py:190-206` |
| Duplicate detection | Identical bytes share one `doc_id` and are indexed once; the web refuses an upload whose bytes are already indexed | `index.py:278`, `ingestion/service.py` coverage check |
| Concurrency control | Web: one `ask_lock` and a single worker thread inside one process. **No inter-process lock**: the CLI indexer and the web server can write `.cache/index` simultaneously | `api/app.py:137` |

## 3. Suitability for a personal library of large books (Estimate)

Measured for one 425-page PDF: `document.json` 4.0 MB, images 71 MB, 2,935 units, extraction 42.9 s, peak RSS ~1.9 GB including embedding. For a library of ~200 books:

- Disk: roughly 0.8 GB of JSON plus several GB of figure PNGs (highly variable). Acceptable on the 299 GiB free SSD.
- RAM at start-up: all units (Python objects) and all vectors are loaded; BM25 is rebuilt from all texts. Hundreds of thousands of units as Python dataclasses would take on the order of 1 GB+ and tens of seconds to load — **Estimate**, not measured.
- Every upload would trigger whole-library unit rebuilding and an index directory copy.
- No query over metadata is possible without loading everything.

The file layout is good for an append-mostly cache but **unsuitable as the system of record** for conversations, notes, bookmarks, organisation metadata and processing jobs, which need transactions, relations and incremental updates.

## 4. Storage options compared (no decision made here)

| Criterion | SQLite (+ FTS5, optionally `sqlite-vec`) | PostgreSQL + pgvector | Keep filesystem + add files |
|---|---|---|---|
| Local-first, single user | Excellent: one file, no server | Server process required; already installed natively here (PostgreSQL 14, Verified) but **pgvector not installed** | Excellent |
| Setup / operations | None; in the Python standard library (`sqlite3`) | Install pgvector, manage roles, upgrades, backups; PostgreSQL 14 reaches end of community support around November 2026 (verify on postgresql.org) | None |
| Transactions / relations for conversations, notes, bookmarks, tags | Yes | Yes | No (manual, error-prone) |
| Full-text search | FTS5 with BM25 ranking; custom tokenisation is limited (would need a pre-tokenised column to keep the current code-aware tokenizer) | `tsvector` with language configs; similar tokenisation constraints | Existing in-memory BM25 |
| Vector search | `sqlite-vec` extension (new dependency, brute force or simple indexes) or keep `vectors.npy` beside the DB | pgvector HNSW/IVFFlat indexes; scales far beyond a personal library | Existing NumPy brute force (adequate to ~10⁵–10⁶ units, Estimate) |
| Backup | Copy one file (or `VACUUM INTO`) | `pg_dump` | Copy directories |
| Migration from current layout | Moderate: map `ExtractedDocument`/`IndexUnit` to tables; `doc_id`/element IDs remain keys | Moderate–High: same mapping plus server setup | None |
| Risk | Single-writer model (fine for one user); extension loading must be allowed in the Python build | Operational overhead disproportionate for one user; another service to keep running | Cannot support required features cleanly |
| Fit to stated goals | Strong | Adequate but heavier | Weak beyond the cache role |

Observation (not a decision): a hybrid in which a relational store holds metadata, conversations and user artefacts while the existing per-document `vectors.npy` and `document.json` remain the content cache would reuse the most existing code. The decision is deferred to a backlog task with its own benchmark (`18-PROPOSED-DEVELOPMENT-BACKLOG.md`).

Official references: [SQLite FTS5](https://www.sqlite.org/fts5.html), [sqlite-vec](https://github.com/asg017/sqlite-vec), [pgvector](https://github.com/pgvector/pgvector), [PostgreSQL versioning policy](https://www.postgresql.org/support/versioning/).
