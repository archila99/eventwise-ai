# 08 — Testing and Evaluation

## 1. Test suite inventory (Verified)

`pytest.ini`: `testpaths = tests`, `pythonpath = . tests`. 12 modules, 145 test functions, **193 collected cases** (parametrised). Helpers: `tests/conftest.py` (skips data-dependent tests if `data/` is missing), `tests/retrieval_helpers.py`.

| Module | Tests (functions) | Kind | What it covers | External dependencies |
|---|---|---|---|---|
| `test_answer.py` | 33 | Unit | Evidence rendering, table formatting/truncation, figure selection, image loading, JSON parsing, citation validation, abstention, request fields | Fake OpenAI client; no network |
| `test_api.py` | 12 | Integration (FastAPI `TestClient`) | Status, documents, upload, ask, document resolution, error codes | `answer_question` monkeypatched; temp dirs |
| `test_ingestion.py` | 7 | Integration | Upload validation, signatures, size limits, path safety, staging/publish/rollback | Fake embedder; temp dirs |
| `test_index_store.py` | 12 | Unit/integration | Atomic writes, manifest, reuse vs re-embed, stale-vector removal | Fake embedder; temp dirs |
| `test_pdf_extraction.py` | 14 | Integration on real files | Pages, tables, figures, captions, headers/footers on competition PDFs | `data/` (read-only; no output dir) |
| `test_docx_extraction.py` | 9 | Integration on real files | Paragraphs, merged tables, images, charts | `data/` |
| `test_normalise_and_captions.py` | 9 | Unit | `clean_text`, number parsing, caption regexes | None |
| `test_tokenize_and_units.py` | 12 | Unit | Tokenizer, unit windows, table row groups | None |
| `test_retrieval.py` | 21 | Unit + integration | RRF, selection, de-dup, expansion; one test with the **real MiniLM model** (`.cache/models`); one on the real index | Local model + `.cache/index` (read-only) |
| `test_robustness.py` | 6 | Robustness | Corrupt/empty/unsupported files | Temp files |
| `test_qa_grade.py`, `test_qa_chart_grade.py` | 3 + 7 | Unit | QA grading rules | `eval/qa_gold.json` |

Not present: frontend tests, end-to-end browser tests, load tests, security tests, property/fuzz tests, coverage measurement (no `pytest-cov`/`coverage` installed), CI.

## 2. Test run during the audit (Verified)

Pre-check: tests only write to pytest `tmp_path`; extraction tests pass no output directory; the API tests monkeypatch the model call; no test calls a real AI provider or the network. Bytecode and pytest cache writing were disabled to avoid creating files in the repository; Hugging Face offline mode was forced.

```bash
PYTHONDONTWRITEBYTECODE=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
  .venv/bin/python -m pytest -p no:cacheprovider -q -rs --durations=10
```

Result: **193 passed, 0 failed, 0 skipped, 0 errors in 14.34 s.** Slowest test: the real-model retrieval test, 6.36 s (model load). No warnings were reported as failures (`DeprecationWarning` is filtered by `pytest.ini`).

Coverage percentage: **not measured** (no coverage tool installed; installing one was out of scope).

## 3. Evaluation tooling

### Retrieval evaluation (`eval/retrieval_eval.py`) — reproduced (Verified)

29 gold questions (`eval/retrieval_gold.json`; priority, development, held-out sets) with expected element IDs. Measures Recall@5/10 for BM25-only, dense-only and hybrid, sensitivity variants (RRF k, weights, decay), latency, optional build timing. Run during the audit with output outside the repository:

```bash
PYTHONDONTWRITEBYTECODE=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
  .venv/bin/python eval/retrieval_eval.py --out /tmp/ew_audit --skip-build-timing
```

Results summarised in `04-RETRIEVAL-PIPELINE.md` §8 (hybrid Recall@10: 100 % / 97 % / 100 %; p50 10.0 ms).

### QA evaluation (`eval/run_qa_eval.py`) — historical only

20 gold questions (`eval/qa_gold.json`) in categories `factual_text`, `table`, `chart`, `calculation`, `cross_document`, `unanswerable`. Grading: required numbers/regex patterns, forbidden patterns, expected `sufficient` flag, citation score against gold element IDs; cross-document questions are marked `review`. Records prompt size, token usage, latency and raw model JSON.

| Run (stored in `eval/results/`) | Model | Pass | Review | Citation score | Status |
|---|---|---|---|---|---|
| `qa_eval_20261025T103411Z` | gpt-5.4-mini | 13/20 (65 %) | — | 0.889 | Historical |
| `qa_eval_20261025T115617Z` (latest) | gpt-5.4-mini, effort none, top 10 | 18/20 (90 %) | 2 (cross-document) | 0.917 | Historical |

Latest-run token usage: 71,383 prompt and 1,592 completion tokens in total; latency mean 1.02 s, max 1.24 s; 9 images sent.

The QA evaluation was **not re-run**: the live mode makes paid OpenAI calls, and even `--dry-run` writes into the hard-coded `eval/results/` (`OUT`, `run_qa_eval.py:46, 499`), which would add files to the repository.

### Available metrics vs needed metrics

| Metric | Available? |
|---|---|
| Retrieval Recall@k | Yes |
| Citation correctness vs gold IDs | Yes (QA eval) |
| Answer correctness (rule-based) | Yes (numbers/regex) |
| Faithfulness (claims supported by cited text) | No |
| Insufficient-evidence accuracy | Partly (2 unanswerable questions) |
| Latency, tokens | Yes (QA eval, OpenAI usage fields) |
| Time to first token, tokens/s, memory | No |
| Code-preservation accuracy | No |
| Software-engineering question set | No (gold sets are festival/travel/business documents) |

## 4. Gaps before a local model can be compared

1. A **software-engineering gold set** (books with code, tables, figures; conceptual, code, cross-chapter, version-specific and unanswerable questions).
2. Configurable output directory for `run_qa_eval.py` and a provider-agnostic client (it currently requires `OPENAI_API_KEY` and reads OpenAI-specific usage fields).
3. Measurement of local resources (time to first token, tokens/s, RAM) — see `16-LOCAL-AI-BENCHMARK-PLAN.md`.
4. A model-graded or human-review faithfulness check.
5. Coverage reporting (optional dev dependency) and a CI job (optional).
