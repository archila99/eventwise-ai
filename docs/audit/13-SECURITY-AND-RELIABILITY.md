# 13 — Security and Reliability

Scope: a single-user application bound to `127.0.0.1`. Findings are classified by impact **in that context**. No penetration testing was performed; findings come from code reading and the probes listed. No secrets were read (only the presence of `OPENAI_API_KEY` in `.env` was noted).

## Summary

| Severity | Count |
|---|---|
| Critical | 0 |
| High | 2 |
| Medium | 7 |
| Low | 9 |

## High

| # | Finding | Evidence | Impact | Recommendation |
|---|---|---|---|---|
| H1 | **Document content and figure images are sent to an external provider** on every question | `answer.py:453-463`; up to 10 evidence blocks, full tables, 2 base64 images | Conflicts directly with the offline/private goal; copyrighted books would leave the machine | Local provider by default; offline guard that refuses non-local base URLs unless explicitly enabled |
| H2 | **Code is corrupted at extraction** (indentation and line breaks collapsed) | `normalise.py:29-34`, `parsers/pdf.py:133`; probe in `03-DOCUMENT-INGESTION.md` §3.4 | Integrity: answers and citations can quote code that is syntactically wrong (for example, Python with lost indentation), misleading a learner | Code-preserving extraction path before any software-engineering use; re-extraction mechanism (`EXTRACTOR_VERSION`) |

## Medium

| # | Finding | Evidence | Recommendation |
|---|---|---|---|
| M1 | **Prompt injection through documents**: evidence text is inserted verbatim with no delimiters or instruction that document content is data | `build_user_text`, `answer.py:341-355` | Delimit evidence, state that it is untrusted, keep citation allow-list (already limits damage); add injection cases to the gold set |
| M2 | **Cross-site request forgery on upload**: `POST /api/documents` accepts `multipart/form-data`, which a malicious web page can submit cross-origin without a preflight; there is no token, Origin check or Host check. Files would be added to `data/` and indexed. `POST /api/ask` requires JSON and is likely protected by FastAPI's content-type check (not tested). DNS rebinding could bypass same-origin protections because no Host validation exists | `api/app.py:183-190`; no middleware (`rg` found none) | Validate `Origin`/`Host` (Starlette `TrustedHostMiddleware`) and require a custom header or token on state-changing requests |
| M3 | **No inter-process lock on the index**: the CLI indexer and the web server's worker can write `.cache/index` simultaneously | `index.py:229-366`, `ingestion/service.py:234-245` | File lock around index writes; document "stop the server before CLI indexing" until then |
| M4 | **Whole-library work on every upload** (full staging copy, all units rebuilt, full reload) | `ingestion/service.py:163-170`, `index.py:307-317` | Incremental indexing; important before storing hundreds of books |
| M5 | **Untrusted PDF/DOCX parsing in-process** (PyMuPDF native code, lxml) with no timeout or memory limit | `extract.py`, worker thread `ingestion/service.py:150-153` | Parse in a subprocess with time and memory limits |
| M6 | **Large uploads are fully received before size enforcement**: Starlette spools multipart files to a temporary file before the handler's 50/200 MB checks run | `api/app.py:184-185`, `ingestion/service.py:309-337` | Content-Length check / streaming limit (low urgency for a local single user) |
| M7 | **Silent provider redirection**: the OpenAI SDK honours `OPENAI_BASE_URL` from the environment or `.env`; nothing logs which endpoint is used | `openai/_client.py:329`; `ask._load_local_env` | Log provider/base URL at start-up; offline guard |

## Low

| # | Finding | Evidence | Note |
|---|---|---|---|
| L1 | Path traversal on upload | `_destination`, `ingestion/service.py:281-298` | **Well handled** (rejects absolute, `~`, `..`, NUL and unsupported names; resolves the path and requires it to stay under `data/`) and tested |
| L2 | Frontend XSS | `frontend/app.js` uses only `textContent` | **Safe today**; Markdown rendering must add sanitisation |
| L3 | File-type validation | Magic bytes (`%PDF-`, ZIP) checked after writing (`_check_signature`, `339-354`) | Adequate |
| L4 | `save_document` is not atomic | `extract.py:82-86` | A crash can leave a truncated `document.json`; it is re-extracted when unreadable (`index.py:217-218`) |
| L5 | CWD-relative paths for data, caches and `.env` | `config.py:8-11`, `ask.py:39-43` | Running from another directory silently uses other data |
| L6 | onnxruntime telemetry message on PyMuPDF import | Observed "Failed to persist telemetry device ID" in the sandbox | Whether data is transmitted is **Unverified**; check before claiming full offline operation |
| L7 | PyMuPDF licence is AGPL-3.0 | `pip show pymupdf` | Fine for personal local use; matters if distributed or offered as a network service |
| L8 | No dependency lock or hashes; no vulnerability scanning | `requirements.txt` | Supply-chain hygiene |
| L9 | No question length limit; no rate limiting | `AskRequest`, `api/app.py:36-40` | Low risk locally; large questions increase prompt size |

Additional observations:
- **Secrets**: `.env` is gitignored and was never committed (`git log --all -- .env` empty). The key is read only from the environment; it is not logged by repository code.
- **Ollama** listens on `127.0.0.1:11434` only (Verified); keep `OLLAMA_HOST` unchanged and do not widen `OLLAMA_ORIGINS`.
- **PostgreSQL 14** runs locally (not used by EventWise); community support for version 14 ends around November 2026 according to the PostgreSQL versioning policy (verify the exact date at https://www.postgresql.org/support/versioning/).

## Reliability

| Area | Current behaviour | Risk |
|---|---|---|
| Error handling (API) | Provider errors → 502 with a generic message; details logged | Good; warnings are discarded so users cannot see dropped citations |
| Logging | Two `log.exception` calls; no request, latency, token or provider logging; no logging configuration | Hard to diagnose local model problems |
| Timeouts | None set; SDK default 600 s | A hung local model blocks the single `ask_lock` for 10 minutes |
| Retries | API 0, CLI 2 (SDK default), README says none | Documentation mismatch |
| Resource cleanup | `.cache/index-previous` kept indefinitely; orphaned extraction folders after failed uploads | Disk growth (small) |
| Concurrent requests | One question at a time (`ask_lock`); uploads refused while processing | Appropriate for one local model |
| Restart behaviour | Index reloaded from disk; ingestion status lost; no job resumption | Acceptable for MVP |
| Memory | Lazy cache of every opened `document.json` in `HybridRetriever.get_element` never evicts (`retrieve.py:470-479`) | Grows with library usage |
| Recovery from corrupted index | Missing/invalid per-document files are reported as problems and those documents are skipped (`IndexStore.load`) | Good |
