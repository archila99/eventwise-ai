# 01 — Repository Overview

Audit date: 29 November 2026. Audited commit: `e0cdfe66657aec721a228e2060cb39f222fff6fd` on `main`.

Evidence labels used throughout the audit:

| Label | Meaning |
|---|---|
| **Verified** | Observed directly in code, by running a command, or on an official documentation page during this audit |
| **Historical** | Stated in existing repository documents or stored result files; not re-measured |
| **Estimate** | Reasoned approximation; not measured |
| **Recommendation** | Proposal for future work |
| **Unverified** | Could not be confirmed; reason stated |

## 1. Git state (Verified)

| Item | Value |
|---|---|
| Current branch | `main`, up to date with `origin/main` |
| Branches | `main`, `remotes/origin/main` only |
| Remote | `https://github.com/archila99/eventwise-ai.git` |
| Working tree | Clean before the audit (`git status`: nothing to commit). No stashes. |
| Tracked files | 52 |
| Latest commit | `e0cdfe6` — "Publish EventWise AI web MVP with documentation" — 2026-10-25 14:06 UTC |

Full history (3 commits, all on 25 October 2026):

| Commit | Summary | Scope |
|---|---|---|
| `dc45c2e` | Initial EventWise AI implementation | Extraction, indexing, retrieval, answer, CLI, tests (5,900 lines) |
| `cf13868` | added test and refactored | Moved flat modules into `extraction/`, `indexing/`, `retrieval/` packages; added `eval/run_qa_eval.py`, QA grading tests |
| `e0cdfe6` | Publish EventWise AI web MVP | Added `eventwise/api/`, `eventwise/ingestion/`, `frontend/`, API and ingestion tests |

The project was built for a competition deadline (28 October 2026, per `docs/PROJECT_HANDOVER.md`). There has been no development since 25 October.

## 2. Directory structure and responsibilities (Verified)

```text
eventwise-ai/
├── eventwise/                    Python package (application code, ~3,900 lines)
│   ├── __init__.py               Package docstring only
│   ├── models.py                 Format-independent dataclasses: Element, TableData, FigureData, ExtractedDocument
│   ├── config.py                 IndexConfig, RetrievalConfig, default cache paths, embedding model name
│   ├── answer.py                 Grounded answering: prompt build, OpenAI call, JSON parse, citation validation
│   ├── ask.py                    CLI: python -m eventwise.ask
│   ├── extraction/
│   │   ├── extract.py            Entry point: dispatch by file type, content-hash doc IDs, save document.json, CLI
│   │   ├── normalise.py          clean_text (whitespace collapse), number parsing for table cells
│   │   ├── captions.py           Caption regexes ("Figure 3", "Tabl 1"), geometry/adjacency caption matching
│   │   └── parsers/pdf.py        PyMuPDF: text blocks, find_tables, figures (raster + vector), headers/footers, headings
│   │   └── parsers/docx.py       python-docx + raw XML: paragraphs, tables with merges, images, charts, text boxes
│   ├── indexing/
│   │   ├── units.py              Elements -> IndexUnit (windows, table row groups, figure context)
│   │   ├── embeddings.py         Embedder protocol, SentenceTransformerEmbedder (MiniLM, CPU)
│   │   └── index.py              IndexStore (manifest.json + per-doc units.json/vectors.npy), sync_index, CLI
│   ├── retrieval/
│   │   ├── tokenize.py           BM25 tokenizer (identifiers, numbers, stopwords, light stemming)
│   │   └── retrieve.py           HybridRetriever: BM25 + cosine + RRF + selection + context expansion, CLI
│   ├── ingestion/service.py      Upload validation/storage, background index rebuild with staging + publish
│   └── api/app.py, __main__.py   FastAPI app (4 endpoints + static frontend), uvicorn launcher
├── frontend/                     index.html, app.js, styles.css (vanilla JS, no build step)
├── tests/                        12 test modules + helpers (2,319 lines; 193 test cases)
├── eval/                         retrieval_eval.py, run_qa_eval.py (+ gitignored gold files and results)
├── analysis/inspect_dataset.py   One-off read-only dataset inspection utility
├── docs/                         Four gitignored internal planning documents (+ this audit)
├── requirements.txt, pytest.ini, README.md, .env.example, .gitignore
└── (ignored) data/, .cache/, .venv/, .env, eval/results/, eval/*_gold.json, analysis/samples/
```

Module sizes (lines): `parsers/pdf.py` 637, `retrieve.py` 558, `parsers/docx.py` 517, `answer.py` 474, `index.py` 391, `ingestion/service.py` 382, `units.py` 343, `api/app.py` 231.

## 3. Languages, frameworks and libraries (Verified)

- **Python 3.14.0** (`.venv/bin/python --version`). No `pyproject.toml`; the package is run from the repository root via `python -m`.
- **JavaScript (ES2020+), HTML, CSS** for the frontend. No framework, bundler or `package.json`.

`requirements.txt` pins exact versions (installed versions match, checked with `pip list`):

| Area | Package | Version | Notes |
|---|---|---|---|
| Extraction | `pymupdf` | 2.0 | **AGPL-3.0 or commercial licence** (`pip show pymupdf`). Pulls in `onnxruntime` 1.31.0, `pymupdf_layout` 2.0, `pymupdf4llm` 2.0 — none are used by EventWise code |
| | `python-docx` | 1.2.0 | |
| | `lxml` | 6.1.3 | |
| Embeddings / search | `numpy` | 2.5.4 | |
| | `sentence-transformers` | 6.2.0 | Pulls in `scikit-learn`, `scipy`, `huggingface_hub` 2.2.0 |
| | `torch` | 2.14.1 | CPU use only in code (`device="cpu"`) |
| | `transformers` | 5.20.2 | |
| | `rank-bm25` | 0.2.2 | |
| Answering | `openai` | 3.37.0 | Default timeout 600 s, default `max_retries=2` (`openai/_constants.py`) |
| | `python-dotenv` | 1.2.4 | |
| Web | `fastapi` | 0.162.0 | Starlette 1.10.0, Pydantic 2.14.1 |
| | `uvicorn` | 0.54.0 | |
| | `httpx` | 0.28.1 | Used by FastAPI `TestClient` |
| | `python-multipart` | 0.0.20 | |
| Tests | `pytest` | 9.1.1 | No coverage plugin installed |

Dependency management is a single pinned `requirements.txt` with no hashes, no lock file for transitive dependencies, and no separation of runtime and test dependencies. `.venv` is 1.3 GB.

## 4. Entry points (Verified)

| Command | Module | Purpose |
|---|---|---|
| `python -m eventwise.api` | `eventwise/api/__main__.py:11-12` | Uvicorn on `127.0.0.1:8000`, app object `eventwise.api.app:app` |
| `python -m eventwise.ask "q"` | `eventwise/ask.py:46-85` | One grounded answer from the CLI |
| `python -m eventwise.indexing data/` | `eventwise/indexing/index.py:369-387` | Build/update index (may download MiniLM) |
| `python -m eventwise.retrieval "q"` | `eventwise/retrieval/retrieve.py:518-554` | Retrieval only, no LLM |
| `python -m eventwise.extraction data/` | `eventwise/extraction/extract.py:113-138` | Extraction only |
| `python eval/retrieval_eval.py` | `eval/retrieval_eval.py:146-254` | Retrieval benchmark (no LLM) |
| `python eval/run_qa_eval.py` | `eval/run_qa_eval.py:436-502` | End-to-end QA benchmark (**paid API** unless `--dry-run`/`--rescore`) |
| `python analysis/inspect_dataset.py` | `analysis/inspect_dataset.py` | Dataset inspection |

## 5. Configuration (Verified)

| Mechanism | Location | Content |
|---|---|---|
| Python dataclasses | `eventwise/config.py:14-66` | `IndexConfig` (chunking), `RetrievalConfig` (fusion/selection) — code defaults only, not read from files or env |
| Module constants | `eventwise/config.py:8-11` | `.cache/extracted`, `.cache/index`, `.cache/models`, `sentence-transformers/all-MiniLM-L6-v2` |
| Module constants | `eventwise/answer.py:29-34` | `DEFAULT_MODEL="gpt-5.4-mini"`, `REASONING_EFFORT="none"`, `MAX_IMAGES=2`, `TABLE_CHAR_LIMIT=6000` |
| Module constants | `eventwise/ingestion/service.py:39-41` | 50 MB per file, 200 MB per upload |
| Hard-coded | `eventwise/api/__main__.py:12` | Host `127.0.0.1`, port `8000` |
| `.env` | project root, loaded by `ask._load_local_env` (`eventwise/ask.py:39-43`) from the **current working directory** | |
| `pytest.ini` | root | `testpaths = tests`, `pythonpath = . tests`, ignores `DeprecationWarning` |

All cache paths are **relative to the working directory**, so commands must be run from the repository root.

### Environment variables (names only; values not exposed)

| Variable | Read by | Required |
|---|---|---|
| `OPENAI_API_KEY` | `ask.py:58`, `api/app.py:202`, `eval/run_qa_eval.py:475`; OpenAI SDK | Only for answering. Present in local `.env` (value not inspected). `.env` has never been committed (`git log --all -- .env` is empty). |
| `OPENAI_BASE_URL` (implicit) | OpenAI SDK `_client.py:329` | Not referenced by repo code, but honoured by the SDK — relevant to Ollama (see `10-LOCAL-AI-COMPATIBILITY.md`) |
| `TOKENIZERS_PARALLELISM`, `HF_HUB_DISABLE_PROGRESS_BARS`, `TRANSFORMERS_VERBOSITY`, `HF_HUB_DISABLE_TELEMETRY` | Set with `setdefault` in `indexing/embeddings.py:55-58` | No |

There is **no distinction between development and production configuration**; there is one configuration, set in code.

## 6. Documentation (Verified)

| Document | Tracked | State |
|---|---|---|
| `README.md` (239 lines) | Yes | Accurate overall. One discrepancy found: it says the ask command "makes one request and does not retry", but `ask.py:75` constructs `OpenAI()` with the SDK default of 2 retries |
| `docs/ARCHITECTURE_PLAN.md` | No (gitignored) | Mixed: "Implemented pipeline" section plus 22 October proposal. **Stale**: lists "Document upload" under *Not implemented*, but upload exists since `e0cdfe6` |
| `docs/PROJECT_HANDOVER.md` | No | Stage 2A handover; notes that FastAPI/frontend were not implemented at the time (now implemented) |
| `docs/EVALUATION_PLAN.md`, `docs/DATASET_ANALYSIS.md` | No | Competition-specific planning |
| `eval/results/*.md` | No | Historical benchmark reports |

No previous audit documents existed (`docs/audit/` did not exist), so nothing needed reconciling beyond the stale statements above.

## 7. Deployment and local setup (Verified)

- **No deployment configuration**: no Dockerfile, docker-compose, Makefile, `pyproject.toml`, CI workflow or pre-commit config.
- Local setup is manual (README §"Local installation"): create `.venv`, `pip install -r requirements.txt`, copy `.env.example`, run `python -m eventwise.indexing data/` once (downloads MiniLM into `.cache/models/`), then `python -m eventwise.api`.
- The web server deliberately refuses to download the embedding model (`allow_download=False`, `api/app.py:118`).

## 8. Local data present (Verified, read-only)

| Path | Size | Content |
|---|---|---|
| `data/` | 53 MB | 75 PDF/DOCX competition documents (event, travel policy, AI Index report, annual report) |
| `.cache/extracted/` | 107 MB | 75 `document.json` files + figure PNGs (AI Index images alone: 71 MB) |
| `.cache/index/` | 17 MB | Live index: 75 documents, 6,538 units, 384-d MiniLM vectors, updated 2026-10-25 14:09 UTC |
| `.cache/index-previous/` | 16 MB | Backup left by the last successful web-upload publish |
| `.cache/models/` | 87 MB | Hugging Face cache of `all-MiniLM-L6-v2` |
| `eval/results/` | ~800 KB | 13 QA runs, 1 retrieval report |

## 9. Obsolete, experimental, duplicated or unused components (Verified unless stated)

| Item | Evidence | Assessment |
|---|---|---|
| `.cache/scratch_retrieval_check.py` | Imports `eventwise.retrieve` and `eventwise.embeddings`, module paths removed in `cf13868` | Obsolete scratch script (ignored by git) |
| `.cache/scratch_dump.py`, `.cache/smoke/`, `.cache/synthetic.pdf`, `.cache/verify_*.png` | Described as scratch in `PROJECT_HANDOVER.md` §5 | Experimental artefacts |
| `.cache/index-previous/` | Created by `IngestionService._publish` (`ingestion/service.py:234-245`) | Expected backup, but never cleaned up |
| `pymupdf4llm`, `pymupdf_layout`, `onnxruntime` | Installed as PyMuPDF 2.0 dependencies; `rg` finds no usage in `eventwise/` | Unused transitive dependencies. `pymupdf4llm` may be *useful* later (Markdown with code blocks) — Unverified |
| `RetrievalConfig.heading_weight`, `max_per_document` | Default to off (`config.py:48,50`); comment says evaluation showed no benefit | Kept as tuning switches |
| `analysis/inspect_dataset.py` | Competition dataset inspection only | Not needed by the future platform; harmless |
| Duplicated helpers | `_cell_text` exists in both `answer.py:137-142` and `units.py:126-131` with different whitespace handling; `TABLE_CHAR_LIMIT` truncation logic duplicated in `format_table_text` and `_cap_text` (`answer.py:145-184`); `.env` loading is imported by the API from the CLI module (`api/app.py:24`) | Minor duplication |
| Competition-specific prompt rules | `_SYSTEM` mentions VAT, reconciliation of amounts (`answer.py:48-66`) | Domain-specific to the competition; not appropriate for software-engineering questions |
| Competition-specific grading | `eval/run_qa_eval.py` grades numbers/regex against `qa_gold.json` | Framework reusable, gold data not |
