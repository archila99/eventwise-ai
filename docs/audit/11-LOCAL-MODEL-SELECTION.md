# 11 — Local Model Selection

Research date: 29 November 2026. Sizes and capabilities are from official Ollama library pages and model cards; licence information from the Hugging Face model pages or vendor announcements. **No model was downloaded or run.** No accuracy or speed claims are made for this machine; those require the benchmark in `16-LOCAL-AI-BENCHMARK-PLAN.md`.

## 1. Selection criteria

From `09-HARDWARE-ASSESSMENT.md`: ≈11–15 GB available for the model and KV cache while Cursor, a browser and EventWise run. The workload is: long evidence prompts (up to ≈7.4K tokens today), strict JSON output, citation-ID copying, technical explanation, code understanding, occasional figure reading, and follow-up questions later.

## 2. Models considered

| Model (Ollama tag) | Size (Ollama page) | Context | Capabilities | Licence | Notes | Source |
|---|---|---|---|---|---|---|
| `qwen3.5:4b` | 3.3 GB (q4_K_M); 3.3–4.0 GB variants | 256K | Text + vision, tools, thinking | Apache-2.0 | Smallest practical general model with vision | [library](https://ollama.com/library/qwen3.5), [tags](https://ollama.com/library/qwen3.5/tags) |
| `qwen3.5:9b` / `qwen3.5:9b-q4_K_M` | 6.6 GB (q4_K_M); q8_0 10 GB | 256K (native 262,144) | Text + vision, tools, thinking (on by default; can be disabled) | Apache-2.0 | Model card reports IFEval 91.5, LiveCodeBench v6 65.6, BFCL-V4 66.1, LongBench v2 55.2 (vendor-reported, not verified here) | [tags](https://ollama.com/library/qwen3.5/tags), [card](https://huggingface.co/Qwen/Qwen3.5-9B) |
| `qwen3.5:27b` | 17 GB (q4_K_M) | 256K | Text + vision, tools, thinking | Apache-2.0 | Too large for concurrent use on 24 GB | [tags](https://ollama.com/library/qwen3.5/tags) |
| `qwen3.6:27b`, `:35b` | 18–19 GB, 23 GB | — | — | — | Too large | [library](https://ollama.com/library/qwen3.6) |
| `gemma4:e4b` | 6.6–9.5 GB | 128K | Text + image | Apache 2.0 | Edge model; larger download than its active size suggests | [library](https://ollama.com/library/gemma4), [Google blog](https://opensource.googleblog.com/2026/03/gemma-4-expanding-the-gemmaverse-with-apache-20.html) |
| `gemma4:12b` | 7.7–8.0 GB | 256K | Text + image | Apache 2.0 | Credible balanced alternative; recommended sampling temperature 1.0, top_p 0.95, top_k 64 | [library](https://ollama.com/library/gemma4) |
| `gemma4:26b` (MoE, ≈3.8–4B active) | 16–19 GB | 256K | Text + image | Apache 2.0 | Fast for its quality class, but weights must still fit in memory | [card](https://huggingface.co/google/gemma-4-26B-A4B) |
| `gpt-oss:20b` | 14 GB (MXFP4) | 128K | Text only, tools, configurable reasoning (low/medium/high; cannot be fully disabled) | Apache 2.0 | Strong reasoning class; no vision | [library](https://ollama.com/library/gpt-oss) |
| `qwen3:8b` | 5.2 GB | 40K | Text, thinking | Apache 2.0 (not re-checked) | Superseded by Qwen 3.5; shorter context | [library](https://ollama.com/library/qwen3) |
| `llama3:latest` (installed) | 4.7 GB, Q4_0 | 8K | Text only | Llama 3 Community License | Already installed; 8K context is tight; older generation | `ollama show` (Verified) |

Secondary, non-authoritative articles consulted only for orientation (not used as evidence): cohorte.co and nizify.in local-LLM comparison posts.

## 3. Candidates

| Role | Model | Why | Concerns |
|---|---|---|---|
| **Lightweight** | `qwen3.5:4b` | 3.3 GB leaves ample memory for 32K context; keeps vision so the figure path is retained; same family and prompt format as the balanced choice, so results are directly comparable | Weaker reasoning and instruction following on long evidence; JSON/citation reliability must be measured |
| **Balanced (initial)** | `qwen3.5:9b-q4_K_M` | 6.6 GB fits with 16–32K context alongside other applications; vision; long native context; strong vendor-reported instruction-following and coding scores; Apache-2.0; thinking can be disabled through `reasoning_effort="none"` | Thinking enabled by default must be reliably disabled; speed and JSON validity unverified locally |
| **Higher quality** | `gpt-oss:20b` | Strongest reasoning model that can fit in 24 GB at all; Apache 2.0; 128K context | 14 GB weights leave little headroom with an IDE and browser; text only (figures would need `--no-vision`); reasoning cannot be turned off, which adds latency and output tokens |

`gemma4:12b` is the reserve balanced candidate if Qwen 3.5 performs poorly on JSON/citation compliance. Models of 26B+ are excluded for concurrent use (`09-HARDWARE-ASSESSMENT.md` §3).

## 4. Recommended initial model

**`qwen3.5:9b-q4_K_M`** with a 16K context variant. This is a recommendation to be confirmed by the benchmark, not a measured result.

Zero-download smoke test option: the already-installed `llama3:latest` can verify the OpenAI-compatible wiring (base URL, JSON mode, citations) without any download, with `--no-vision` and the 8K context limit in mind.

### Commands (documentation only — **not executed** during the audit)

```bash
# 1. Download the model (~6.6 GB)
ollama pull qwen3.5:9b-q4_K_M

# 2. Inspect capabilities, context length and licence
ollama show qwen3.5:9b-q4_K_M

# 3. Create a 16K-context variant (Ollama defaults to 4,096 tokens)
cat > Modelfile.eventwise <<'EOF'
FROM qwen3.5:9b-q4_K_M
PARAMETER num_ctx 16384
EOF
ollama create eventwise-qwen3.5-9b -f Modelfile.eventwise

# 4. Test the OpenAI-compatible endpoint with JSON mode and thinking disabled
curl http://localhost:11434/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model":"eventwise-qwen3.5-9b","reasoning_effort":"none",
       "response_format":{"type":"json_object"},
       "messages":[{"role":"user","content":"Return {\"ok\": true} as JSON."}]}'

# 5. Check memory use while loaded
ollama ps
```

Optional server-level memory settings (Ollama FAQ): `OLLAMA_FLASH_ATTENTION=1`, `OLLAMA_KV_CACHE_TYPE=q8_0`, `OLLAMA_KEEP_ALIVE=30m`, `OLLAMA_MAX_LOADED_MODELS=1`, `OLLAMA_NUM_PARALLEL=1`. With Homebrew services these must be set in the service environment, not in a shell.

## 5. Hardware requirement estimates (Estimate)

| Model | Weights | KV cache at 16K (fp16 → q8_0) | Total resident | Fit on 24 GB with IDE + browser |
|---|---|---|---|---|
| `qwen3.5:4b` | 3.3 GB | ≈0.5–1.5 GB | ≈4.5–5.5 GB | Comfortable |
| `qwen3.5:9b-q4_K_M` | 6.6 GB | ≈1–2.5 GB | ≈8–10 GB | Good |
| `gpt-oss:20b` | 14 GB | ≈0.5–1.5 GB (sliding-window attention layers) | ≈15–16.5 GB | Marginal |

KV-cache figures are rough estimates derived from typical architecture sizes, not measured; Qwen 3.5 uses hybrid attention which may reduce KV memory further (Unverified). `ollama ps` during the benchmark will provide actual numbers.
