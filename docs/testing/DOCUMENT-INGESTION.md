# Document ingestion

Live extraction is written under `var/extracted/<doc_key>/`, and chunks and embeddings are stored in PostgreSQL. Document 77 was not reprocessed by the restarts in the concurrency pass (status stayed `ready`, 613 pages, 6,065 chunks).

## Duplicate detection

The browser sends the files and does not hash them. `POST /api/documents` returns 202 and a `results` list. The library page prints `filename — message`.

The backend streams each file to a temporary file, computes SHA-256, and checks the signature. Inside one transaction it takes `pg_advisory_xact_lock` on that hash, then looks up `document_versions.content_sha256`. That column is `UNIQUE`. The filename is only a display name.

| Case | Result |
|---|---|
| Same bytes, same or different name | `duplicate`. Temp file deleted. No second row, file, extraction, or embedding. |
| Different bytes, same name | New document. Both are processed. |
| Two identical files in one request, or two requests at once | One row and one content-addressed file. The other result is `duplicate`. |
| Same bytes after the document was deleted | New document, processed again. |
| Same bytes while the existing version is `failed` | Same row is queued again. The file is not stored a second time. |
| A changed file | Different hash, so a new document. This is not a similarity check. |

`tests/test_library.py` covers these cases on `eventwise_test`. The concurrent test fails if both uploads enter file storage for the same hash.

`.cache/extracted` was the pre-PostgreSQL extraction cache (107 MB, competition documents). It was removed. The running app does not recreate it. `eventwise/ingestion/service.py` is not in this tree; uploads go through `eventwise/library/service.py`.

Existing extraction tests passed in the full suite. The 25 skips include extraction cases whose fixture files are not in the repository (`data/` is gitignored). Those skips are not evidence that extraction succeeded on those files.

Chunk boundaries for code, tables, and figures were not re-audited against the uploaded book. Do not copy book pages into fixtures.
