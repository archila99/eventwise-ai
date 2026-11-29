# 16 — Local AI Benchmark Plan

Status: **plan only**. No benchmark was executed: the candidate models are not installed (only `llama3:latest` is), and running local models was not approved for the audit. No accuracy or speed numbers are given.

## 1. Objectives

1. Confirm that the existing RAG pipeline produces valid, grounded, cited answers with a local Ollama model.
2. Choose between the lightweight, balanced and higher-quality candidates (`11-LOCAL-MODEL-SELECTION.md`) on quality, latency and memory.
3. Establish a repeatable baseline for later changes (tokenizer, code extraction, embedder, reranker).

## 2. Models and configurations

| ID | Model | Context | Vision | Notes |
|---|---|---|---|---|
| B0 | `gpt-5.4-mini` (historical OpenAI results only) | n/a | yes | Reference only; **no new paid calls** |
| S0 | `llama3:latest` (installed) | 8K | no (`--no-vision`) | Wiring smoke test |
| L1 | `qwen3.5:4b` | 16K | yes | Lightweight |
| M1 | `qwen3.5:9b-q4_K_M` | 16K | yes | Balanced / initial |
| M1-32 | same | 32K | yes | Context sensitivity |
| H1 | `gpt-oss:20b` | 16K | no | Higher quality; reasoning `low` |

All runs: `reasoning_effort="none"` where supported, temperature fixed per model family recommendation, `top_k=10` retrieval, MiniLM embeddings, same index snapshot, `OLLAMA_NUM_PARALLEL=1`, `OLLAMA_MAX_LOADED_MODELS=1`, machine on mains power, other heavy applications noted.

## 3. Question sets

| Set | Size | Purpose |
|---|---|---|
| Existing `eval/qa_gold.json` | 20 | Regression and comparability with historical OpenAI runs (tables, charts, calculations, unanswerable) |
| New software-engineering set (to be authored) | 40–60 | Target domain, built from 3–5 owned technical books |

Software-engineering categories: concept explanation; API/function lookup; code example retrieval (exact code quoting); code reasoning ("what does this listing print"); table lookup (e.g., complexity tables); figure-based (diagrams); cross-chapter synthesis; version/edition-specific; follow-up (two-turn); unanswerable/out-of-scope; prompt-injection text inside a document.

Each item: question, expected element IDs (or page ranges), required facts/patterns, expected `sufficient`, category.

## 4. Metrics

| Metric | Definition | Source |
|---|---|---|
| Retrieval Recall@5/10, MRR | Gold element/page in results | `eval/retrieval_eval.py` |
| Answer correctness | Required facts present, forbidden absent (rule-based) + manual review sample | `run_qa_eval.py` grading |
| Citation validity | Share of returned citation IDs that are in the allow-list (before validation drops them) | New counter in validation |
| Citation correctness | Overlap of cited IDs with gold IDs | Existing citation score |
| Faithfulness | Share of answer claims supported by cited evidence (manual or model-graded with a fixed rubric) | New |
| Abstention accuracy | Correct `sufficient=false` on unanswerable; false abstentions on answerable | Existing flag |
| JSON validity | Responses parsed by `parse_model_json` | Existing |
| Code fidelity | Quoted code matches source exactly (after code-extraction fix) | New |
| Time to first token (TTFT) | Streaming request, first content chunk | New harness |
| Total latency | Request start to final token | Existing (`RecordingClient`) |
| Output tokens/s | Ollama `eval_count / eval_duration` (native API) | New |
| Prompt processing tokens/s | `prompt_eval_count / prompt_eval_duration` | New |
| Cold-start load time | First request after unload (`load_duration`) | New |
| Peak memory | `ollama ps` size + process RSS; `memory_pressure`, swap used | New |

## 5. Procedure

1. Freeze the index (copy `.cache/index` read-only for the run) and record the commit hash, Ollama version, model digests (`ollama show`), and macOS memory state.
2. Warm-up: one unscored request per model.
3. Run each question set once per configuration (three repetitions for latency on a 10-question subset; report median and p95).
4. Write results to a directory outside `eval/results/` until the output directory is configurable.
5. Manually review all failures and a 20 % sample of passes.
6. Record the environment and any deviations in the report.

## 6. Decision rule (Recommendation)

Pick the smallest model that, on the software-engineering set: (a) produces valid JSON for ≥95 % of answers, (b) has citation validity ≥95 %, (c) correctly abstains on all unanswerable items, and (d) shows no swap use during runs alongside the IDE and browser. Among models meeting these, prefer higher answer correctness, then lower latency. These thresholds are proposals, not measured expectations.

## 7. Prerequisites

- Backlog task 1 (configurable provider/model, context size) for the web API; the CLI can run S0 earlier using environment variables.
- Configurable output directory and provider-agnostic usage capture in `run_qa_eval.py`.
- Approval to download models (≈6.6 GB for M1, ≈3.3 GB for L1, ≈14 GB for H1).
