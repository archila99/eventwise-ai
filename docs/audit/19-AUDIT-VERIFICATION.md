# 19 — Audit Verification

Audit date: 29 November 2026. Commit audited: `e0cdfe66657aec721a228e2060cb39f222fff6fd` (`main`).

## 1. Commands executed (all read-only except the listed output to `/tmp`)

### Repository and code

```bash
git status; git branch -a; git log --oneline --all; git stash list; git ls-files | wc -l
git log --all -- .env                     # confirms .env never committed (empty)
rg / grep over eventwise/, frontend/, eval/, tests/ (symbol and line lookups)
wc -l eventwise/**/*.py frontend/* tests/*.py
.venv/bin/python --version; .venv/bin/pip list; .venv/bin/pip show pymupdf
du -sh data .cache/* .venv eval/results
```

### Tests and evaluation

```bash
PYTHONDONTWRITEBYTECODE=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
  .venv/bin/python -m pytest -p no:cacheprovider -q -rs --durations=10
# Result: 193 passed in 14.34 s

PYTHONDONTWRITEBYTECODE=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
  .venv/bin/python eval/retrieval_eval.py --out /tmp/ew_audit --skip-build-timing
# Output written to /tmp/ew_audit (outside the repository)
```

### Probes (Python, in memory or writing only to /tmp)

- Tokenizer probe: `tokenize()` on programming phrases (`04-RETRIEVAL-PIPELINE.md` §6).
- Code-formatting probe: synthetic PDF/DOCX with indented code created in `/tmp`, extracted with the project parsers (`03-DOCUMENT-INGESTION.md` §3.4).
- Large-document probe: extraction of the 425-page AI Index PDF into a `/tmp` output directory without figure crops, then unit building and MiniLM embedding in memory; timing via `time.perf_counter`, memory via `resource.getrusage` (42.9 s extraction, 1.87 GB peak RSS, 2,935 units, embedding 6.8 s).
- Stored result inspection: `eval/results/*.json` read with Python.

### Hardware and services (read-only)

```bash
sw_vers; uname -m
sysctl -n machdep.cpu.brand_string
sysctl hw.ncpu hw.memsize hw.perflevel0.physicalcpu hw.perflevel1.physicalcpu
sysctl vm.swapusage iogpu.wired_limit_mb
system_profiler SPHardwareDataType SPDisplaysDataType   # identifying fields not recorded
memory_pressure; vm_stat
df -h / /System/Volumes/Data
ps -axo rss,comm (aggregated by application)
which ollama; ollama --version; ollama list; ollama ps; ollama show llama3:latest
du -sh ~/.ollama/models
```

Service state (Homebrew services for Ollama and PostgreSQL 14, listening ports, Docker daemon availability, presence of the pgvector extension files, Tesseract version) was checked with equivalent read-only status commands (`brew services`, port listing, `docker` CLI, file lookups). Nothing was started, stopped or configured.

Some `sysctl` calls needed to run outside the command sandbox; they remained read-only.

### Web sources consulted (29 November 2026)

| Source | Used for |
|---|---|
| https://docs.ollama.com/api/openai-compatibility | Supported request fields, base64 images, `reasoning_effort` |
| https://docs.ollama.com/faq | Default context 4,096, `OLLAMA_CONTEXT_LENGTH`, memory settings, Docker GPU limitation, bind address, origins |
| https://docs.ollama.com/capabilities/structured-outputs | JSON mode and JSON-schema `format` |
| https://ollama.com/library/qwen3.5, https://ollama.com/library/qwen3.5/tags | Sizes, context, capabilities |
| https://huggingface.co/Qwen/Qwen3.5-9B | Licence, thinking default, vendor benchmark scores, native context |
| https://ollama.com/library/gemma4 | Sizes, context, sampling |
| https://opensource.googleblog.com/2026/03/gemma-4-expanding-the-gemmaverse-with-apache-20.html | Gemma 4 licence |
| https://huggingface.co/google/gemma-4-26B-A4B | MoE active parameters |
| https://ollama.com/library/gpt-oss | Size, context, reasoning levels, licence |
| https://ollama.com/library/qwen3.6 | Sizes |
| https://ollama.com/library/qwen3-embedding, https://ollama.com/library/bge-m3, https://ollama.com/library/embeddinggemma, https://ollama.com/library/nomic-embed-text | Embedding model sizes and context |
| https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2 | MiniLM dimensions, truncation, training length |
| cohorte.co, nizify.in articles | Orientation only; not used as evidence |

No paid AI API was called. No model was downloaded or run.

## 2. Test results

| Run | Result |
|---|---|
| Full pytest suite | 193 passed, 0 failed, 0 skipped, 14.34 s |
| Retrieval evaluation | Reproduced; hybrid Recall@10 100 % / 97 % / 100 % (priority / development / held-out); p50 10.0 ms |
| QA evaluation | Not run (paid API; `--dry-run` writes into `eval/results/`) — historical results reported |
| Coverage | Not measured (no tool installed) |
| Local model benchmark | Not run (candidate models not installed; execution not approved) |

## 3. Assumptions

- The stored QA results approximately reflect the current answering code. The latest run (`11:56Z`, 25 October) was produced about 20 minutes before commit `cf13868` (which changed `answer.py` by 69 lines, most likely the uncommitted work that was being evaluated) and before `e0cdfe6` (which did not touch `answer.py`, per `git show --stat`). Exact code identity at run time cannot be proven.
- Memory budgets assume typical IDE and browser use similar to the snapshot taken.
- Model sizes on Ollama pages approximate resident weight memory.

## 4. Limitations and unverifiable items

| Item | Why not verified |
|---|---|
| Whether Ollama honours `max_completion_tokens`, ignores `store` and `image_url.detail` | Requires a live request; not listed in documentation |
| Local generation speed, TTFT, JSON validity, citation quality | Requires running models (not approved) |
| KV-cache memory per model | Requires loading models |
| Whether onnxruntime transmits telemetry | Requires network monitoring; only a local log message was observed |
| UI behaviour in a browser (contrast, focus) | Starting the app server was avoided |
| CSRF exploitability and FastAPI content-type protection on `/api/ask` | Not tested (no server started) |
| Exact PostgreSQL 14 end-of-life date | Based on the published policy; verify on postgresql.org |
| Qwen 3.5 benchmark numbers | Vendor-reported |
| Exact GPU wired-memory limit | `iogpu.wired_limit_mb` is 0 (system default); the effective value is not exposed |

## 5. Changes to the repository

- **Created**: `docs/audit/00-EXECUTIVE-SUMMARY.md` to `docs/audit/19-AUDIT-VERIFICATION.md` (20 files, untracked). `git status --short --untracked-files=all` lists only these 20 files; `git diff --stat` is empty (no tracked file changed).
- **Not modified by the audit**: application source code, tests, frontend, configuration, dependencies, `.env`, `data/`, `.cache/`, Ollama and database state. No commits or pushes.
- **Observation to check**: four **gitignored** files show a modification time of 29 November 2026 14:27:56 (all within the same second): `docs/ARCHITECTURE_PLAN.md`, `eval/qa_gold.json`, `eval/results/qa_eval_summary_20261025T103411Z.md`, `eval/results/qa_manual_review_20261025T103411Z.json`. The audit only read these files and wrote exclusively to `docs/audit/` and `/tmp`; the cause of the timestamp change (for example an editor or sync tool) could not be determined, and because the files are untracked their contents cannot be compared with a git baseline. The owner should confirm they are as expected.
