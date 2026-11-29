# 00 — Executive Summary

**Audit date**: 29 November 2026 · **Commit**: `e0cdfe6` (`main`, clean) · **Scope**: read-only technical audit of EventWise AI for evolution into a local-first personal software-engineering learning platform on an Apple M4 Pro MacBook Pro with 24 GB memory.

## Verdict

EventWise is a **sound foundation to extend, not replace**. Its extraction, hybrid retrieval and citation validation are well engineered, measured and tested (193 tests pass). The smallest step to local AI is configuration-level: the OpenAI-compatible call can target the already-installed Ollama. Two issues block software-engineering use and must be fixed early: **code is corrupted during extraction** and the **BM25 tokenizer discards programming terms**.

## Key findings

| Area | Finding | Detail |
|---|---|---|
| Architecture | Modular monolith pipeline (extract → units → BM25 + MiniLM + RRF → one OpenAI call with element-ID citations), FastAPI on localhost, vanilla JS UI, file-based storage | [02](02-EXISTING-SYSTEM-ARCHITECTURE.md) |
| Ingestion | Good PDF/DOCX text, tables, figures, captions, pages; content-hash dedup; **code whitespace collapsed**; PDF bookmarks unused; no OCR | [03](03-DOCUMENT-INGESTION.md) |
| Retrieval | Hybrid Recall@10 reproduced at 100 % / 97 % / 100 % on existing gold sets, p50 10 ms; tokenizer drops `C++`, `C#`, `R`, `for`, `while`, operators | [04](04-RETRIEVAL-PIPELINE.md) |
| RAG | Single grounded JSON call, citation allow-list; competition-specific prompt; no history, streaming or token counting; historical QA 18/20 with `gpt-5.4-mini` | [05](05-EXISTING-RAG-IMPLEMENTATION.md) |
| Storage | `document.json`, `units.json`, `vectors.npy`; processed once; no database; whole-library rebuild per upload; no extractor versioning | [06](06-STORAGE-AND-PERSISTENCE.md) |
| Frontend | Upload/status/ask/citations; safe `textContent`; no conversations, Markdown, code blocks or document viewer | [07](07-FRONTEND-AUDIT.md) |
| Testing | 193 passed in 14.34 s; retrieval eval reproduced; QA eval historical only; no coverage | [08](08-TESTING-AND-EVALUATION.md) |
| Hardware | M4 Pro, 12 CPU / 16 GPU cores, 24 GB, 299 GiB free; ≈11–15 GB available for a model alongside IDE and browser | [09](09-HARDWARE-ASSESSMENT.md) |
| Ollama | 0.35.1 running on localhost; `llama3:latest` installed; CLI can use it via `OPENAI_BASE_URL` today; web API hard-codes the model; default 4K context would truncate prompts | [10](10-LOCAL-AI-COMPATIBILITY.md) |
| Models | Lightweight `qwen3.5:4b`; **initial/balanced `qwen3.5:9b-q4_K_M`** (16K context); higher-quality `gpt-oss:20b` (marginal fit, text only) | [11](11-LOCAL-MODEL-SELECTION.md) |
| Embeddings | Keep MiniLM for the first PoC; later compare `qwen3-embedding:0.6b` and `bge-m3` | [12](12-EMBEDDING-MODEL-ASSESSMENT.md) |
| Security | 0 Critical, 2 High (data sent to OpenAI; code corruption), 7 Medium (prompt injection, upload CSRF, no index lock, …) | [13](13-SECURITY-AND-RELIABILITY.md) |
| Debt | Reuse retrieval/extraction/tests; refactor tokenizer, normalisation, answer prompt/provider; replace competition rules | [14](14-TECHNICAL-DEBT.md) |
| Gaps | Missing: local LLM wiring, code extraction, document viewer, conversations, Markdown, organisation, notes | [15](15-FUTURE-CAPABILITY-GAP-ANALYSIS.md) |
| Benchmark | Plan for quality, citations, JSON validity, TTFT, tokens/s, memory; not executed | [16](16-LOCAL-AI-BENCHMARK-PLAN.md) |
| Target | Existing pipeline + thin provider wrapper + Ollama + relational store for user data | [17](17-PROPOSED-ARCHITECTURE.md) |
| Backlog | Task 1: configurable provider for a local Ollama PoC; then benchmark, offline guard, prompt, tokenizer, code extraction, viewer, conversations | [18](18-PROPOSED-DEVELOPMENT-BACKLOG.md) |
| Verification | Commands, sources, assumptions, limitations | [19](19-AUDIT-VERIFICATION.md) |

Repository facts, dependencies and entry points: [01](01-REPOSITORY-OVERVIEW.md).

## Five biggest limitations

1. Answers require the external OpenAI API (no local provider configuration in the web API).
2. Code blocks lose indentation and line breaks during extraction.
3. The BM25 tokenizer drops programming-language names, keywords and operators.
4. No conversations, follow-ups, saved items or document viewer; the UI shows one answer at a time.
5. File-based storage rebuilds and copies the whole index on each upload and cannot hold user data; improved extraction never reaches already-processed documents.

## First task

**Configurable LLM provider for a local Ollama proof of concept** (`feature/local-llm-provider`): base URL, model, optional API key, timeout and field adaptation, with a 16K-context Modelfile. Complexity Low. See [18](18-PROPOSED-DEVELOPMENT-BACKLOG.md#task-1--local-llm-proof-of-concept-configurable-provider).

## Evidence labels

**Verified** (observed in code, command output or official documentation), **Historical** (stored documents/results), **Estimate**, **Recommendation**, **Unverified** (reason stated). No benchmark, accuracy or speed numbers were invented; no local model was run.
