# 14 — Technical Debt and Reuse Classification

Classification: **Reuse** (as is), **Extend** (add without restructuring), **Refactor** (restructure, keep behaviour), **Replace**, **Remove**. Effort: S (≤1 day), M (2–5 days), L (>1 week) — Estimates.

## 1. Component classification

| Component | Files | Class | Reason | Effort |
|---|---|---|---|---|
| Data model (`Element`, `ExtractedDocument`, `TableData`, `FigureData`) | `eventwise/models.py` | **Extend** | Clean, format-independent, carries page, page label, section path, bbox, relations. Needs a `code` kind/language and document metadata (author, edition, language, technology) | S |
| PDF parser | `extraction/parsers/pdf.py` | **Extend** | Good tables, figures, captions, furniture removal, page labels. Needs code-block detection with whitespace preserved, use of PDF bookmarks (already read, unused, lines 571-573) for chapters | M |
| DOCX parser | `extraction/parsers/docx.py` | **Reuse / Extend** | Thorough; code style detection would be an extension | S |
| Text normalisation | `extraction/normalise.py` | **Refactor** | `clean_text` collapses all whitespace; needs a code-preserving variant | S |
| Captions | `extraction/captions.py` | **Reuse** | Generic patterns ("Figure", "Table", "Listing" would be an extension) | S |
| Content-hash document IDs and deterministic element IDs | `extract.py:22-24` | **Reuse** | Stable keys for citations, storage and deduplication | — |
| Unit building (chunking) | `indexing/units.py` | **Extend** | Table/figure handling good; add code units and chapter-aware windows | M |
| Index store | `indexing/index.py` | **Refactor** | Correct atomic writes and reuse detection, but whole-library rebuild per sync and no extractor versioning | M |
| Embeddings | `indexing/embeddings.py` | **Extend** | Protocol is a good seam; read dimension from the model; optional Ollama embedder | S |
| Tokenizer | `retrieval/tokenize.py` | **Refactor** | Drops `C`, `C++`, `C#`, `R`, `for`, `while`, `if`, `not`, operators; underscores split | S–M |
| Hybrid retriever | `retrieval/retrieve.py` | **Reuse / Extend** | RRF, selection, de-dup and context expansion are solid and measured. Extend with metadata filters and a `code` kind; optional reranker later | M |
| Answer generation | `answer.py` | **Refactor** | Keep evidence rendering, citation allow-list and validation; make provider/model configurable, prompt domain-neutral, add history | M |
| CLI | `ask.py` | **Extend** | Move `.env` loading to a shared config module | S |
| FastAPI app | `api/app.py` | **Extend** | Add conversation, document-viewer and library endpoints; return `sufficient` warnings | M |
| Ingestion service | `ingestion/service.py` | **Reuse / Extend** | Robust validation, staging and rollback; later incremental jobs and subprocess parsing | M |
| Frontend | `frontend/*` | **Extend / Refactor** | Keep upload/status; refactor answer area for Markdown, code, citations links, threads | M |
| Retrieval evaluation | `eval/retrieval_eval.py` | **Reuse** | Already supports `--out`; needs a new gold set | S |
| QA evaluation | `eval/run_qa_eval.py` | **Extend** | Configurable output directory and provider; extra metrics | S |
| Tests | `tests/` | **Reuse / Extend** | 193 passing, fast, fake client seam | — |
| Competition prompt rules (VAT, reconciliation) | `answer.py:48-66` | **Replace** | Domain-specific | S |
| Competition gold data | `eval/*_gold.json` | **Keep for regression, Replace for new domain** | Still useful as regression for tables/figures | — |
| `analysis/inspect_dataset.py` | | **Remove later (optional)** | Competition-only tool | S |
| `.cache/scratch_*`, `.cache/smoke/`, `.cache/synthetic.pdf`, `.cache/verify_*.png` | | **Remove** (ignored files) | Obsolete scratch artefacts; `scratch_retrieval_check.py` imports removed modules | S |
| Unused PyMuPDF extras (`pymupdf4llm`, `pymupdf_layout`, `onnxruntime`) | installed transitively | **Investigate** | Unused; may be useful (`pymupdf4llm` Markdown/code output) or removable; onnxruntime telemetry question | S |

## 2. Specific debt items

| Item | Evidence | Impact |
|---|---|---|
| Hard-coded model and provider | `answer.py:29-30`; API passes no model | Blocks local models in the web UI |
| `OPENAI_API_KEY` checks in three places | `ask.py:58`, `api/app.py:202`, `run_qa_eval.py:475` | Blocks keyless local providers |
| README retry statement wrong | README vs `ask.py:75` | Documentation drift |
| `docs/ARCHITECTURE_PLAN.md` stale | Lists upload as not implemented | Misleads readers (gitignored) |
| No extractor version | `index.py:207-226` reuses any cached `document.json` | Extraction improvements never reach existing documents |
| Duplicate `_cell_text` and truncation logic | `answer.py:137-184`, `units.py:126-131` | Minor |
| API imports `.env` loading from CLI module | `api/app.py:24` | Layering |
| Warnings dropped by API | `serialize_answer`, `api/app.py:96-101` | Users cannot see when citations were removed |
| Unbounded element cache | `retrieve.py:470-479` | Memory growth |
| `dim = 384` hard-coded | `embeddings.py:47` | Blocks other embedders |
| CWD-relative paths | `config.py:8-11` | Fragile |
| No packaging (`pyproject.toml`), no lock, no CI | repository root | Reproducibility |
| No logging configuration or metrics | `api/` | Diagnosis of local-model behaviour |
