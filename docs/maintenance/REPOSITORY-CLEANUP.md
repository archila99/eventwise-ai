# Repository cleanup

Audit and cleanup after the move from the competition prototype to the OpenAI learning library. Branch `feature/local-learning-platform`.

No uploaded book, embedding, conversation, saved answer, note, bookmark, usage row, MiniLM weight, `var/eventwise.db`, credential, or git history was deleted. No database was dropped or truncated.

## Classification

| Area | Class | What happened |
|---|---|---|
| `eventwise/api`, `chat`, `rag`, `llm`, `usage`, `code_analysis`, `library` (except the note below), `extraction`, `db` migrations and repositories | Active | Kept. This is the running app. |
| `eventwise/retrieval`, `eventwise/indexing` | Active, with a legacy CLI | The hybrid ranker and the unit builder are what PostgreSQL search uses. `python -m eventwise.indexing` and `python -m eventwise.retrieval` also write a file index. Tests and `import-legacy` still use that. Not removed. |
| `eventwise/ask.py`, `eventwise/admin.py` | Active | CLI against the same database as the web app. `import-sqlite` and `import-legacy` are recovery commands. |
| `frontend/` | Active | Current UI. Vendored highlight.js is used for code blocks. |
| `eval/run_qa_eval.py` | Historical, still imported | The competition grader. `tests/test_qa_grade.py` and `tests/test_qa_chart_grade.py` load it. Gold files are gitignored. Not removed. |
| `eval/retrieval_eval.py` | Obsolete | Removed. It scored a private gold file against `.cache/index`, which the app does not search. The October retrieval numbers stay in the README. |
| `analysis/inspect_dataset.py` | Obsolete | Removed. It only inspected the gitignored competition `data/` tree. Nothing imported it. |
| `docs/audit/00`–`19` | Historical | Kept. They contradict the current design (they recommend Ollama). `docs/audit/README.md` says so. Current design is `docs/ARCHITECTURE.md`. |
| `docs/testing/` | Historical measurements | Kept. Benchmark history. |
| `tests` that read `data/` | Active when the private files exist | Kept. They skip without those files. Replacing them would mean copying exact cells, phone numbers, and figure boxes from documents that are not in the repository. |
| `var/`, `.cache/models`, `.env` | Protected local data | Not in git. Not modified by this cleanup. |
| Gitignored `eval/*_gold.json`, `eval/results/`, `analysis/inventory*` | Local generated or private files | Left on disk. They are not the books, and they are not in git. |

## Removed

| Path | Reason |
|---|---|
| `eval/retrieval_eval.py` | File-index competition scorer. No test imported it. The index it read has already been deleted. |
| `analysis/inspect_dataset.py` | One-off inspector for the competition corpus. No runtime or test reference. |
| `Settings.llm_base_url`, `Settings.llm_keep_alive` | Stored and never read. They were leftovers from a local-model client. The OpenAI SDK uses the official API. Old environment variables with those names are now ignored. |

The identifier-lookup test no longer skips when `.cache/index` is absent. It builds a small synthetic index and searches that.

## Not removed, and why

- Database migrations `0001`–`0004`. Required to upgrade an existing database.
- `import-sqlite` and `import-legacy`. They are the recovery path for `var/eventwise.db` and a saved file index. The live library was not re-imported.
- `eval/run_qa_eval.py`. Two test modules import its grader. Deleting it would delete those tests.
- The file-index classes in `indexing/index.py`. The live ranker and the test suite load them. The CLI is the way `import-legacy` gets a source index.
- Competition extraction tests. Their assertions are specific to private documents. A synthetic stand-in would not test the same behaviour.
- Dependencies in `requirements.txt`. Each direct pin is imported: PyMuPDF, python-docx, lxml (DOCX XML), NumPy, sentence-transformers, torch, transformers, rank-bm25, openai, python-dotenv, psycopg, pgvector, FastAPI, uvicorn, httpx, python-multipart, pytest, Playwright.

## Refactoring

No second implementation of retrieval or answering was merged. The README and `docs/ARCHITECTURE.md` now describe PostgreSQL, MiniLM, BM25, reciprocal rank fusion, `gpt-6-luna`, and `gpt-6.2-sol`. The old README told a new clone to build `.cache/index` and said there was no database.

## Size

Tracked files before this cleanup: 141 files, 1,942,816 bytes. `.git` was 4.2 MB. `.venv`, `var/`, and `.cache/` are not in that total and were not deleted.

After these commits the tracked tree is 142 files and about 1,921,996 bytes. The two deleted modules were 427 lines. The new architecture and cleanup notes add a few kilobytes, so the net saving in git is about 21 KB. The large local directories (the virtualenv, the database volume, MiniLM, and `var/`) were already outside git and were left in place.

## Tests

Before, with Playwright's Chromium available: 220 passed, 26 skipped.

After the removal commit: 221 passed, 25 skipped, 24.66 s. The extra pass is the synthetic identifier lookup. The other 25 skips are unchanged: missing `data/` files, two empty parameter lists in the DOCX tests, one empty PDF caption list, one DOCX test with no agreement files, and the real-model test only when MiniLM is absent (it ran here).

No paid OpenAI call was made. The app's existing usage rows were not changed.

## Remaining debt

- The file-index CLI still exists beside the PostgreSQL library. Removing it means reworking the tests that build a temporary index and dropping `import-legacy`.
- `eval/run_qa_eval.py` is a large competition runner kept so two grader tests can import it.
- Extraction tests for the festival and travel documents skip on a fresh clone.
- `docs/audit/` still describes Ollama and a file index. It is labelled historical rather than rewritten, so the original findings stay intact.
- `EVENTWISE_LLM_PROVIDER` is still accepted as an alias for `LLM_PROVIDER`. An unknown value is rejected.

## Commits

- `06da3b7` — remove the unused scorer, the dataset inspector, and the unused settings; synthetic identifier test.
- The commit that adds this file — README, architecture page, and the audit pointer.
