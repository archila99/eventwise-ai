# 03 — Document Ingestion Pipeline

All statements describe the code at `e0cdfe6` (Verified) unless labelled otherwise.

## 1. Two ingestion paths

| Path | Trigger | Processing | Index publication |
|---|---|---|---|
| Web upload | `POST /api/documents` → `IngestionService.submit` (`ingestion/service.py:100-109`) | **Asynchronous** from the HTTP client's view: one daemon thread (`service.py:150-153`) | Staging copy → validation → directory rename → in-memory retriever swap |
| CLI | `python -m eventwise.indexing data/` (`indexing/index.py:369-387`) | **Synchronous**, in the foreground | Writes the live index directly; a running web server keeps the old in-memory index until restart (README §"Uploading") |

Both call the same `sync_index` (`index.py:229-366`).

## 2. Upload validation and storage (`ingestion/service.py`)

| Check | Lines | Behaviour |
|---|---|---|
| At least one file | 113-114 | 400 |
| Single job | 115-117, 143-145 | 409 `IngestionBusy` if a job is running; no queue |
| Path safety | `_destination` 281-298 | Rejects empty names, NUL, leading `/` or `~`, absolute paths, `.`/`..` segments, and any resolved path outside `data/` |
| Extension | 291-292 | `.pdf` or `.docx` only |
| Duplicate path in one request | 122-124 | 409 |
| File already stored at same relative path | 125-126 | 409 — files cannot be replaced |
| Size | `_write_limited` 309-337 | Streams 1 MB chunks; 413 above 50 MB per file or 200 MB per request; empty files rejected |
| Magic bytes | `_check_signature` 339-354 | `%PDF` or `PK` (a renamed ZIP passes; README notes this) |
| Rollback | `_rollback` 356-359 | Written files and empty parent folders are removed if any step fails, and also when indexing fails (line 201) |

The original file is stored **as-is** under `data/<relative path from the browser>`, which is also the permanent original-document store. Note that Starlette parses and spools the full multipart body to temporary files before the handler runs, so the size limit is applied after the whole upload has been received (Verified in `starlette/formparsers.py`; see `13-SECURITY-AND-RELIABILITY.md`).

## 3. Extraction

`extract_document` (`extraction/extract.py:36-79`) reads the whole file into memory, sets `doc_id = sha256(bytes)[:16]` (`extract.py:22-24`), dispatches to a parser, and never raises: failures become `Issue` records and a `failed`/`partial` status.

### 3.1 PDF (`extraction/parsers/pdf.py`, PyMuPDF)

| Pass | Function | What it does |
|---|---|---|
| 1 | `parse_pdf` loop 584-607 | For every page: text lines via `page.get_text("dict")` (`_read_blocks` 123-139) and tables via `page.find_tables()` with per-cell re-reading (`_table_item` 142-192). All pages are held in memory. |
| — | `_detect_furniture` 232-260 | Lines repeated in the top/bottom 8 % margin on ≥3 pages (or ≥50 %) are removed as headers/footers. Margin numbers become the **printed page label**. |
| 2 | `_build_page` 341-430 | Figures: embedded images (`get_image_info`) above size thresholds, and clustered vector drawings with ≥8 paths (`_find_figures` 281-338). Lines are assigned to tables/figures by centre point; captions are matched by geometry (`captions.match_by_geometry`). Figure crops are rendered to PNG at 150 DPI (`_save_crop` 433-446). Pages with <20 characters and a raster image are flagged `possible_scanned_page` — **no OCR**. |
| 3 | `_assemble` 463-520 | Headings: text blocks ≤3 lines, ≤150 chars, with font size ≥ body size + 2 pt, or bold and numbered (`_is_heading` 451-460). Level = font-size rank. A heading stack builds `section_path` for every element. |
| — | `_continuation_hints` 527-555 | Flags tables that may continue across pages (never merges them). |

PDF document metadata (`pdf.metadata`) and the bookmark outline (`get_toc()`) are stored in `metadata` (`pdf.py:570-573`), but **bookmarks are not used for section detection**. PDF page labels defined in the file (`/PageLabels`) are not read; the printed label comes only from margin text.

### 3.2 DOCX (`extraction/parsers/docx.py`)

Walks the body XML in order (`_DocxParser.run` 181-196): paragraphs, tables (with `gridSpan`/`vMerge` merges, `_table_data` 270-326), images from relationships (`_image` 359-388), native chart XML (`_chart` 391-406), text boxes, legacy and content-control checkboxes, footnotes/endnotes (`_notes` 431-451). Headings come from `Heading N`/`Title` styles or outline level, with a numbered-bold fallback (`_heading_level` 138-148). Core properties (title, author, created, modified) become metadata (`_metadata` 410-429). **DOCX has no page numbers**; locations are block/paragraph/table/row/column indices.

### 3.3 Feature matrix

| Capability | Status | Evidence |
|---|---|---|
| Supported formats | PDF, DOCX only. No Markdown, HTML, EPUB, plain text, source files or notebooks | `extract.py:19`, `service.py:24` |
| Text extraction | Yes | Both parsers |
| Table extraction | Yes, ruled tables in PDF (`find_tables`); all DOCX tables. Unruled PDF tables can be missed (README limitations) | `pdf.py:594`, `docx.py:257-268` |
| Figure/image extraction | Yes; PNG crops (PDF), original blobs (DOCX) | `pdf.py:433-446`, `docx.py:359-388` |
| Image descriptions at ingestion | **No**. Figures are indexed by caption, in-figure text labels and borrowed context only | `units.py:301-325` |
| Multimodal processing | Only at **question time**: up to 2 figure PNGs are sent to the LLM | `answer.py:253-294` |
| OCR | No (Tesseract 5.5.3 is installed on the Mac but unused) | `pdf.py:426-429` |
| Programming code detection | **None**. Code is treated as ordinary text, or may be absorbed into a figure or table | No code-specific logic exists |
| Code indentation | **Lost** — see §3.4 | `pdf.py:133`, `normalise.py:29-34` |
| Page numbers | 1-based physical PDF page (`Element.page`) plus printed label (`Element.page_label`) | `models.py:86-87` |
| Chapter/section detection | Font-size/bold heuristic (PDF), styles (DOCX) | `pdf.py:451-520`, `docx.py:138-148` |
| Metadata | PDF info dict + bookmarks + body font size; DOCX core properties. No author/edition/language/topic model | `pdf.py:570-611`, `docx.py:410-429` |

### 3.4 Code formatting probe (Verified, run during the audit)

A synthetic PDF containing a four-line Python function in Courier was extracted with `extract_document` (temporary file outside the repository):

```text
input:      def f(x):\n    if x:\n        return 1\n    return 0
text:       'def f(x): if x: return 1 return 0'
raw_text:   'def f(x):\nif x:\nreturn 1\nreturn 0'
```

`_read_blocks` strips each line (`pdf.py:133`), so leading indentation is gone even from `raw_text`; `clean_text` then collapses all whitespace into single spaces (`normalise.py:29-34`). Index units, BM25 and the LLM prompt all use the collapsed `text`. For Python (where indentation is syntax) and for any code listing, the current pipeline cannot reproduce code faithfully. DOCX `raw_text` keeps tabs and line breaks from `w:t`/`w:tab`, but units still use the collapsed text.

Additional risk (Estimate): code listings printed in shaded boxes may be detected as vector figures — the "text panel" exclusion only triggers when ≥3 lines inside the box exceed 80 characters (`pdf.py:328-332`), and most code lines are shorter. Their text would then become figure `text_labels` rather than body text.

## 4. Chunking (`indexing/units.py`)

`build_units` (`units.py:328-332`) converts each element into one or more `IndexUnit`s. Every unit carries `element_id`, `doc_id`, page, printed label, section path, label/caption, bbox, location, cross-references and a context prefix (`Document: <title>` + `Section: a > b`, `units.py:139-144`) that is prepended for search (`search_text`, `units.py:63-65`).

| Element kind | Strategy | Settings (`config.py:14-31`) |
|---|---|---|
| Heading/text | One unit per element; **sliding word windows** only if longer than 160 words, overlap 30 words (`_windows` 113-123) | `max_unit_words=160`, `chunk_overlap_words=30` |
| Table | One whole-table unit (caption/context + header + rows) plus row-group units (≤6 rows, ≤140 words, header repeated) for tables with >8 rows or >160 words (`_table` 255-299) | `table_rows_threshold=8`, `table_group_rows=6`, `table_group_max_words=140` |
| Figure | Caption/label + in-figure text (≤120 words) + native chart data + up to 3 context snippets (≤45 words) from citing or neighbouring text (`_figure` 301-325) | `figure_label_words=120`, `context_words=45` |

The 160-word cap exists because MiniLM truncates input at 256 word pieces (`config.py:16-17`). Chunks follow element boundaries, so a "chunk" is usually a PDF text block (often a paragraph), not a fixed token window.

## 5. Embedding, deduplication and index update (`indexing/index.py:229-366`)

1. **Scan** (`250-282`): collect files; for each, reuse the stored `doc_id` if `(size, mtime_ns)` is unchanged, otherwise hash the file. Two files with identical bytes are indexed once ("has the same content as … indexed once", line 278) — this is the only **duplicate detection**. Near-duplicates (another edition, a re-saved PDF) are not detected.
2. **Drop** deleted/edited documents (`284-298`). With `--prune`, also drop documents not under the given paths.
3. **Units** (`300-331`): for *every* wanted document, load (or extract) `document.json` and rebuild its units to compute a fingerprint (`units_fingerprint`, `units.py:335-343`). Unchanged fingerprint + same embedder + valid files → reuse stored vectors.
4. **Embed** (`334-345`): all new units in one `encode` call (batch 64), then save `vectors.npy` and `units.json` per document with atomic temp-file + `os.replace` writes (`index.py:46-71`).
5. **Manifest** (`359-363`): written atomically last; contains the embedder name, dimension, `units_version`, `IndexConfig`, and per-document `source_path`, `stat`, `fingerprint`, `n_units`, `indexed_at`.

Processing **status** is held only in memory by `IngestionService` (`not_ready → processing[queued, preparing, indexing, validating, publishing] → ready | failed`) and polled by the browser every second.

**Failure handling** (`service.py:194-206`): any exception → restore the previous index if it was already swapped, delete staging, delete the uploaded files, set `failed` with the message. The extraction cache under `.cache/extracted/` is **not** rolled back (README acknowledges this).

**Deletion and reprocessing**: there is no API for either. Deletion = remove the file from `data/` and re-run the CLI (deleted sources are dropped automatically, line 290). Reprocessing = `--rebuild` (re-embed all) or delete `.cache/extracted/<doc_id>/` (re-extract). Changing `UNITS_VERSION` or `IndexConfig` triggers re-embedding automatically.

## 6. Sequence diagram (web upload, existing implementation)

```mermaid
sequenceDiagram
    autonumber
    participant B as Browser (app.js)
    participant A as FastAPI /api/documents
    participant S as IngestionService
    participant W as Worker thread
    participant X as extraction (PyMuPDF / python-docx)
    participant U as units.build_units
    participant E as MiniLM embedder (CPU)
    participant FS as Filesystem

    B->>A: POST multipart files (relative paths)
    A->>S: submit(files)
    S->>S: validate path, suffix, duplicates, busy
    S->>FS: stream to data/<path> (size limits), check magic bytes
    S->>W: start thread (state=processing)
    A-->>B: 202 {saved, status}
    loop every 1 s
        B->>A: GET /api/ingestion/status
    end
    W->>FS: copytree .cache/index -> .cache/index-staging
    W->>FS: sync_index(data/, staging)
    loop every PDF/DOCX under data/
        alt stat unchanged
            W->>FS: reuse doc_id from manifest
        else changed or new
            W->>FS: read bytes, sha256 -> doc_id
        end
        alt document.json cached
            W->>FS: load .cache/extracted/doc_id/document.json
        else
            W->>X: extract_document(path)
            X->>FS: write figure PNGs + document.json
        end
        W->>U: build_units(doc) + fingerprint
    end
    W->>E: encode(all new unit texts)
    W->>FS: write units.json + vectors.npy per doc, manifest.json (atomic)
    W->>FS: IndexStore(staging).load() + coverage checks
    W->>FS: rename index -> index-previous, staging -> index
    W->>W: HybridRetriever(new index) — rebuild BM25 in RAM
    W->>A: on_ready(retriever) under ask_lock
    W->>S: state=ready
    B->>A: GET /api/documents (refresh list)
```

## 7. Suitability for large technical books

### Measurements on this Mac (Verified, read-only, no output directory)

| Measurement | Result |
|---|---|
| Extract `ai_index_report_2026.pdf` (425 pages, 503 figures, 31 tables) without rendering crops | **42.9 s**, 121 s CPU user time (multi-threaded) |
| Peak resident memory after extraction | **1.25 GB** |
| Units built | 2,935 |
| Embed 2,935 units with MiniLM on CPU (warm model) | **6.8 s** |
| Peak resident memory including torch + MiniLM | **1.87 GB** |
| Stored `document.json` for that file | 4.0 MB; figure PNGs 71 MB |
| Retrieval start-up for the 75-document index (load + BM25 + model) | 2.58 s (BM25 build 0.33 s) |

### Extrapolation to a 1,000-page book (Estimate, linear scaling assumed)

~100 s extraction without crops (more with crops), ~3 GB peak RSS, ~7,000 units, ~16 s embedding, ~10 MB JSON, possibly 100+ MB of figure PNGs. This is workable for a one-off ingestion, but the following bottlenecks grow with the **whole library** rather than with the new document:

| Bottleneck | Cause | Impact |
|---|---|---|
| Memory | All page layouts held in RAM during PDF pass 1 (`pdf.py:583-607`); whole file read into memory (`extract.py:47`) | Peak RSS grows with page count |
| CPU on every upload | `sync_index` loads every `document.json` and rebuilds every document's units to compute fingerprints (`index.py:307-317`) | Upload cost grows with library size, even when only one book is added |
| Disk I/O on every upload | `shutil.copytree` of the entire index into staging (`service.py:163-166`), plus an `index-previous` copy kept | O(index size) copy per upload |
| Re-indexing in RAM | BM25 rebuilt over all units and all vectors `vstack`ed on every publish and every start (`retrieve.py:180`, `index.py:157`) | Start-up and publish latency grow linearly |
| Single job, no queue, no resume | `IngestionBusy`; state is in memory; a crash mid-job loses progress | A long book blocks all other uploads; restart loses status |
| Upload limits | 50 MB per file (`service.py:40`) | Some illustrated technical books exceed 50 MB |
| Complex layouts | Font-size heading heuristic, no bookmark use, no OCR, no code detection, two-column reading order relies on PyMuPDF block order | Wrong section paths, merged/misordered code, missing scanned content |
| Embedding device | `device="cpu"` hard-coded (`embeddings.py:41`) | Apple GPU (MPS) unused for embeddings |
