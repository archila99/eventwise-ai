# 15 — Future Capability Gap Analysis

Status: **Implemented**, **Partial**, **Missing**. Complexity: Low / Medium / High (Estimate). MVP = needed for the first usable local learning platform; Optional = later.

| # | Capability | Status | Existing components | Missing pieces | Dependencies | Risks | Complexity | MVP? |
|---|---|---|---|---|---|---|---|---|
| 1 | Upload books, documentation, papers (PDF/DOCX) | Implemented | `ingestion/service.py`, `POST /api/documents`, frontend upload | EPUB/HTML/Markdown (optional); per-file progress | — | Large books slow (whole-library rebuild) | Low | MVP (exists) |
| 2 | Extract text with page numbers | Implemented | PDF/DOCX parsers; `Element.page`, `page_label` | — | — | Heuristic headings | — | MVP (exists) |
| 3 | Extract **code** faithfully | Missing | Monospace font info available in PyMuPDF spans (not used) | Code-block detection, whitespace preservation, `code` element kind, language guess | Normalisation refactor | Many books render code in non-monospace or as images | Medium | **MVP** |
| 4 | Extract tables | Implemented | `find_tables`, DOCX merged cells, row-group units | — | — | Complex tables | — | MVP (exists) |
| 5 | Extract figures | Implemented (crops + captions); no description | `_find_figures`, vision at answer time | Optional ingestion-time description with a local vision model | Local VLM | Processing time | Medium | Optional |
| 6 | Chapters / table of contents | Partial | Section paths from font-size headings; PDF bookmarks read but unused | Use bookmarks as authoritative chapter structure; chapter in citations | PDF parser | Books without bookmarks | Low–Medium | **MVP** |
| 7 | Scanned PDFs (OCR) | Missing (flagged only) | `scanned` issue in `_build_page` | OCR (Tesseract is installed locally, unused) | — | Quality, time | Medium | Optional |
| 8 | Persistent storage, process once | Partial | `document.json`, `vectors.npy`, content-hash reuse | Extractor versioning; incremental index; system-of-record DB for metadata | Storage decision | Migration | Medium | **MVP** |
| 9 | Hybrid retrieval | Implemented | BM25 + MiniLM + RRF | Code-aware tokenizer; metadata filters | Tokenizer refactor | Recall regression | Low–Medium | **MVP (fix tokenizer)** |
| 10 | Reranking | Missing | — | Local cross-encoder or LLM reranker | Benchmark | Latency | Medium | Optional |
| 11 | **Local generation with Ollama** | Missing (feasible via env vars for CLI only) | OpenAI-compatible call shape, injected client | Config for base URL/model/key; field adaptation; context size; timeout | Ollama + model | JSON/citation reliability of small models | **Low** | **MVP — first** |
| 12 | Verifiable page citations | Implemented | Element-ID citations validated against allow-list; generated citation text with physical and printed page | Claim-level support check (optional) | — | Small models omitting citations | Low | MVP (exists) |
| 13 | **Open original at cited page** | Missing | `page`, `source_path`, `doc_id` available | Endpoint serving originals safely; PDF viewer (browser built-in `#page=N` or PDF.js); link in citations; optional highlight via `bbox` | API + frontend | Serving files: path safety; DOCX has no pages (open document only) | Low–Medium | **MVP** |
| 14 | Follow-up questions | Missing | — | Conversation context in prompt, query condensation for retrieval | Conversation storage | Context window growth | Medium | **MVP** |
| 15 | Saved conversations | Missing | — | Tables for conversations/messages/citations; list/resume UI | Storage | — | Medium | **MVP** |
| 16 | Organisation by language, technology, topic, author, edition | Missing | DOCX core properties and PDF metadata partly extracted (`_metadata`) | Document metadata model, editing UI, filters in retrieval | Storage, retriever filters | Manual tagging effort | Medium | Optional (post-MVP) |
| 17 | Saved answers | Missing | — | Persist answer + citations snapshot | Storage | Citations must survive re-indexing (stable element IDs help) | Low | Optional |
| 18 | Bookmarks | Missing | — | Bookmark (document, page, element) | Storage, viewer | — | Low | Optional |
| 19 | Notes | Missing | — | Notes attached to document/page/answer; searchable | Storage | — | Low–Medium | Optional |
| 20 | Streaming answers | Missing | — | Server-sent events; incremental JSON handling | Provider wrapper | JSON mode + streaming interaction | Medium | Optional (UX) |
| 21 | Markdown and code rendering | Missing | Safe `textContent` rendering | Sanitised Markdown, code blocks, copy | Frontend | XSS if unsanitised | Low | **MVP** |
| 22 | Fully offline operation | Partial | Local extraction/retrieval/embeddings; localhost binding | Local LLM; offline guard; HF offline enforced; telemetry check | #11 | Accidental network calls | Low | **MVP** |
| 23 | Library management (delete, re-index, status) | Missing | CLI prune | API + UI | Incremental index | Data loss on delete | Medium | Optional |
| 24 | Evaluation for software-engineering content | Missing | Retrieval/QA eval frameworks | New gold set; local-model metrics | #11 | Effort to author | Medium | **MVP (for decisions)** |

## Summary

- **Already strong**: upload, PDF/DOCX extraction of text/tables/figures with pages, hybrid retrieval, citation validation, tests.
- **Smallest gap with the largest value**: local Ollama generation (#11) — a configuration-level change.
- **Blocking for software-engineering use**: code-preserving extraction (#3) and the code-aware tokenizer (#9).
- **Core learning-platform features** (#13–#15, #21) depend on a storage decision (#8) except the document viewer, which can be built on the existing files.
