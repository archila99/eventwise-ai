# 18 — Proposed Development Backlog

Ordered by dependency and value. Task 1 is the **smallest end-to-end local AI proof of concept**: the existing pipeline answering through Ollama with no storage or frontend redesign. All tasks are recommendations; complexity is an estimate. Every task must keep the existing 193 tests passing.

---

## Task 1 — Local LLM proof of concept (configurable provider)

- **Objective**: Answer questions end-to-end (CLI and web) with a local Ollama model, without sending data to an external provider.
- **Dependencies**: Ollama running (installed); one model pulled (`llama3:latest` for wiring, `qwen3.5:9b-q4_K_M` for quality, with approval to download).
- **Affected components**: `eventwise/answer.py` (model and request fields), `eventwise/ask.py`, `eventwise/api/app.py` (`load_backend`, `/api/ask` key check), new `eventwise/llm.py` (thin wrapper), `.env.example`, README.
- **Scope**:
  - Settings: `EVENTWISE_LLM_BASE_URL`, `EVENTWISE_LLM_MODEL`, `EVENTWISE_LLM_API_KEY` (optional for local), `EVENTWISE_LLM_TIMEOUT`, `EVENTWISE_LLM_VISION`.
  - The wrapper builds the OpenAI client with an explicit `base_url`, timeout and retries; adapts fields (send `max_tokens` instead of `max_completion_tokens` and omit `store`/`detail` for Ollama).
  - API key required only when the base URL is the OpenAI default.
  - Document a 16K-context Modelfile (`PARAMETER num_ctx 16384`); log provider, base URL and model at start-up; expose them in `/api/ingestion/status` or a new `/api/status` field.
- **Acceptance criteria**:
  - With `EVENTWISE_LLM_BASE_URL=http://localhost:11434/v1` and no OpenAI key, `python -m eventwise.ask` and `POST /api/ask` return a valid grounded answer with validated citations.
  - Default behaviour without new settings is unchanged (OpenAI, `gpt-5.4-mini`).
  - Prompts are not truncated (verified with Ollama's reported `prompt_eval_count` on the longest gold question).
- **Tests**:
  - Unit tests for settings parsing and field adaptation, using a fake client to assert the request fields per provider.
  - API test: no 503 without an OpenAI key when a local base URL is configured.
  - A manual smoke-test script (not in CI) against a running Ollama.
- **Regression risks**: changing default request fields for OpenAI; key-check logic; the eval script's client construction.
- **Documentation**: README "Local model (Ollama)" section; `.env.example`; Modelfile example.
- **Branch**: `feature/local-llm-provider`
- **Commit message**: `Add configurable LLM provider for local Ollama answering`
- **Complexity**: Low

## Task 2 — Local benchmark harness and baseline

- **Objective**: Make QA evaluation provider-agnostic and run the first local baseline (`16-LOCAL-AI-BENCHMARK-PLAN.md`) on the existing gold set.
- **Dependencies**: Task 1.
- **Affected components**: `eval/run_qa_eval.py` (`--out`, provider settings, JSON-validity and citation-validity counters, Ollama timings), `eval/retrieval_eval.py` (unchanged).
- **Acceptance criteria**: a run against Ollama writes results to a chosen directory; the report includes JSON validity, citation validity, latency and memory notes.
- **Tests**: unit tests for new counters and output path; existing grading tests unchanged.
- **Regression risks**: changing grading results for historical files (`--rescore` must reproduce stored scores).
- **Documentation**: benchmark README section; first results file.
- **Branch**: `feature/local-benchmark-harness`
- **Commit message**: `Make QA evaluation provider-agnostic and add local metrics`
- **Complexity**: Low–Medium

## Task 3 — Offline guard and network hygiene

- **Objective**: Guarantee that, in local mode, no request leaves the machine.
- **Dependencies**: Task 1.
- **Affected components**: `eventwise/llm.py`, `indexing/embeddings.py` (force `HF_HUB_OFFLINE` in offline mode, no download fallback), start-up checks; investigation of the onnxruntime telemetry message.
- **Acceptance criteria**: with `EVENTWISE_OFFLINE=1`, configuring a non-local base URL fails at start-up with a clear error; the embedder never attempts a download; documented result of the telemetry investigation.
- **Tests**: unit tests for host allow-list (`localhost`, `127.0.0.1`, `::1`); embedder offline flag.
- **Regression risks**: blocking legitimate first-time model download (CLI must explain how to download explicitly).
- **Documentation**: README "Offline mode".
- **Branch**: `feature/offline-guard`
- **Commit message**: `Add offline mode that blocks non-local network calls`
- **Complexity**: Low

## Task 4 — Domain-neutral prompt and visible warnings

- **Objective**: Replace competition-specific rules with a software-engineering learning prompt; delimit evidence as untrusted; return `warnings` and show `sufficient` in the UI.
- **Dependencies**: Tasks 1–2 (to measure the effect).
- **Affected components**: `answer.py` (`_SYSTEM`, `build_user_text`), `api/app.py` (`serialize_answer`), `frontend/app.js`.
- **Acceptance criteria**: benchmark shows no drop in citation validity or abstention accuracy on the existing gold set; the UI shows an "insufficient evidence" state.
- **Tests**: update prompt-content tests; API serialization test for warnings; injection-text test case.
- **Regression risks**: answer quality on tables/calculations previously tuned by competition rules.
- **Documentation**: prompt design notes.
- **Branch**: `feature/learning-prompt`
- **Commit message**: `Use domain-neutral grounded prompt and surface answer warnings`
- **Complexity**: Low

## Task 5 — Code-aware tokenizer

- **Objective**: Keep programming terms in BM25 (`C`, `C++`, `C#`, `R`, `for`, `while`, `if`, `not`, `__init__`, `snake_case`, camelCase parts).
- **Dependencies**: Task 2 (retrieval regression numbers).
- **Affected components**: `retrieval/tokenize.py`, `UNITS_VERSION` / index rebuild note.
- **Acceptance criteria**: probe table in `04-RETRIEVAL-PIPELINE.md` §6 produces the intended tokens; existing retrieval gold Recall@10 does not decrease.
- **Tests**: parametrised tokenizer tests for each probe; retrieval eval run.
- **Regression risks**: stopword changes affecting the existing corpus; BM25 index rebuild required.
- **Documentation**: tokenizer rules.
- **Branch**: `feature/code-aware-tokenizer`
- **Commit message**: `Preserve programming terms in BM25 tokenizer`
- **Complexity**: Low–Medium

## Task 6 — Code-preserving extraction and extractor versioning

- **Objective**: Extract code blocks with whitespace intact as a `code` element kind; add `EXTRACTOR_VERSION` so improved extraction re-processes existing documents.
- **Dependencies**: Task 5; a small set of technical-book test PDFs.
- **Affected components**: `extraction/parsers/pdf.py` (monospace span detection), `parsers/docx.py` (code styles), `normalise.py`, `models.py`, `indexing/units.py`, `retrieval/retrieve.py` (`KINDS`), `answer.py` (render code with fences), `indexing/index.py` (`_load_or_extract` version check).
- **Acceptance criteria**: code listings from test books round-trip with exact indentation; code elements are retrievable and cited; changing `EXTRACTOR_VERSION` triggers re-extraction.
- **Tests**: synthetic PDF/DOCX fixtures with code; unit tests for detection; index re-extraction test.
- **Regression risks**: misclassifying tables/text as code; existing extraction tests.
- **Documentation**: extraction feature matrix update.
- **Branch**: `feature/code-extraction`
- **Commit message**: `Extract code blocks with preserved whitespace`
- **Complexity**: Medium

## Task 7 — Open the original document at the cited page

- **Objective**: Citation links that open the source PDF at the cited physical page in the browser.
- **Dependencies**: none (can run in parallel with Tasks 4–6).
- **Affected components**: `api/app.py` (new `GET /api/documents/{doc_id}/file`, resolved only via the index manifest, never from user paths), `frontend/app.js` (links with `#page=N`).
- **Acceptance criteria**: clicking a citation opens the right document at the right page; unknown IDs return 404; no path from the request is used to build file paths.
- **Tests**: API tests for valid/unknown IDs and traversal attempts.
- **Regression risks**: exposing files outside `data/`.
- **Documentation**: README usage.
- **Branch**: `feature/citation-viewer`
- **Commit message**: `Link citations to the original document page`
- **Complexity**: Low

## Task 8 — Storage decision and conversation persistence

- **Objective**: Decide the system of record (SQLite vs PostgreSQL+pgvector vs files) with a small spike, then persist conversations, turns and citation snapshots.
- **Dependencies**: Tasks 1, 4.
- **Affected components**: new storage module, `api/app.py` (conversation endpoints), `answer.py` (history input), frontend thread view.
- **Acceptance criteria**: decision record written; conversations survive restart; follow-up questions use condensed standalone queries for retrieval and recent turns in the prompt within the context budget.
- **Tests**: storage unit tests with temporary databases; API tests; follow-up retrieval test.
- **Regression risks**: context-window overflow; single-question flow must still work.
- **Documentation**: storage decision record; schema.
- **Branch**: `feature/conversations`
- **Commit message**: `Persist conversations and support follow-up questions`
- **Complexity**: Medium

## Task 9 — Markdown and code rendering in the UI

- **Objective**: Render answers as sanitised Markdown with code blocks and copy buttons.
- **Dependencies**: Task 4 (prompt asks for Markdown), Task 6 (code content).
- **Affected components**: `frontend/*` (vendored, offline sanitiser/renderer or a minimal safe renderer).
- **Acceptance criteria**: no raw HTML from the model is rendered; code blocks keep whitespace.
- **Tests**: frontend sanitisation tests (new, minimal) or server-side rendering tests.
- **Regression risks**: XSS.
- **Documentation**: frontend notes.
- **Branch**: `feature/markdown-answers`
- **Commit message**: `Render answers as sanitised Markdown with code blocks`
- **Complexity**: Low–Medium

## Task 10 — Incremental indexing and subprocess parsing

- **Objective**: Index a new book without rebuilding or copying the whole library; parse untrusted files in a subprocess with limits; inter-process index lock.
- **Dependencies**: Task 8 (if metadata moves to the database).
- **Affected components**: `indexing/index.py`, `ingestion/service.py`, `retrieval/retrieve.py` (append to in-memory index).
- **Acceptance criteria**: upload time independent of library size (measured); CLI and server cannot corrupt the index concurrently.
- **Tests**: ingestion and index-store tests extended; lock test.
- **Regression risks**: staging/publish rollback guarantees.
- **Documentation**: architecture update.
- **Branch**: `feature/incremental-indexing`
- **Commit message**: `Index new documents incrementally with parsing isolation`
- **Complexity**: Medium–High

## Later (optional)

| Task | Summary | Branch |
|---|---|---|
| 11 | Chapter structure from PDF bookmarks; chapter in citations | `feature/pdf-bookmarks` |
| 12 | Library metadata (language, technology, topic, author, edition) and retrieval filters | `feature/library-metadata` |
| 13 | Saved answers, bookmarks, notes | `feature/learning-artefacts` |
| 14 | Software-engineering gold set and embedding comparison (MiniLM vs `qwen3-embedding:0.6b` vs `bge-m3`) | `feature/embedding-benchmark` |
| 15 | Streaming responses | `feature/streaming` |
| 16 | Local reranker evaluation | `feature/reranker` |
| 17 | OCR for scanned pages (Tesseract) | `feature/ocr` |
| 18 | Packaging (`pyproject.toml`), lock file, CI | `chore/packaging-ci` |
