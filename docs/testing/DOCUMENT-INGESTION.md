# Document ingestion

Live extraction is written under `var/extracted/<doc_key>/`, and chunks and embeddings are stored in PostgreSQL. Document 77 was not reprocessed by the restarts in the concurrency pass (status stayed `ready`, 613 pages, 6,065 chunks).

`.cache/extracted` was the pre-PostgreSQL extraction cache (107 MB, competition documents). It was removed. The running app does not recreate it. `eventwise/ingestion/service.py` is not in this tree; uploads go through `eventwise/library/service.py`.

Existing extraction tests passed in the full suite. The 25 skips include extraction cases whose fixture files are not in the repository (`data/` is gitignored). Those skips are not evidence that extraction succeeded on those files.

Chunk boundaries for code, tables, and figures were not re-audited against the uploaded book. Do not copy book pages into fixtures.
