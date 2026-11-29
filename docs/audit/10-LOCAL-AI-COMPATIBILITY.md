# 10 — Local AI (Ollama) Compatibility

Sources: [Ollama OpenAI compatibility](https://docs.ollama.com/api/openai-compatibility), [Ollama FAQ](https://docs.ollama.com/faq), [Structured outputs](https://docs.ollama.com/capabilities/structured-outputs) (all read 29 November 2026), and repository code. No model was run and no Ollama configuration was changed.

## 1. Current local state (Verified, read-only)

| Item | Value |
|---|---|
| Ollama | 0.35.1, installed with Homebrew (`/opt/homebrew/bin/ollama`), running as the `homebrew.mxcl.ollama` service |
| Listening address | `127.0.0.1:11434` (localhost only) |
| Installed models (`ollama list`) | `llama3:latest` only — 8.0B parameters, Q4_0, context length 8,192, capability `completion` (no vision, no tools), Llama 3 Community License, 4.7 GB |
| Loaded models (`ollama ps`) | None at audit time |
| Model store | `~/.ollama/models`, 4.3 GB |

## 2. Can the existing OpenAI integration talk to Ollama?

**Yes for the CLI, with environment variables only; no for the web API without a small code change.** Reasons:

- The OpenAI Python SDK reads `OPENAI_BASE_URL` when no `base_url` is passed (`openai/_client.py:329`, Verified), and Ollama serves an OpenAI-compatible API at `http://localhost:11434/v1/`. Ollama ignores the API key but the SDK needs a non-empty value.
- CLI: `--model` is configurable (`ask.py:53`). The `OPENAI_API_KEY` presence check (`ask.py:58`) is satisfied by any placeholder value.
- Web API: the model is always `DEFAULT_MODEL = "gpt-5.4-mini"` (`answer.py:29`; `api/app.py:209-214` passes no model), so it cannot select an Ollama model without code changes (or an Ollama model alias named `gpt-5.4-mini`, which would be confusing and is not recommended).

Hypothetical CLI invocation (**not executed** during the audit):

```bash
OPENAI_BASE_URL=http://localhost:11434/v1 OPENAI_API_KEY=ollama \
  .venv/bin/python -m eventwise.ask --no-vision --model llama3:latest "your question"
```

## 3. Request-field compatibility (`answer.py:453-463`)

| Field sent by EventWise | Ollama `/v1/chat/completions` documentation | Assessment |
|---|---|---|
| `model` | Supported | OK — must be an installed model tag |
| `messages` with `system`/`user` roles | Supported | OK |
| `response_format: {"type": "json_object"}` | Supported (JSON mode); JSON schema also supported | OK. The native API's `format` with a JSON Schema gives stronger guarantees |
| `reasoning_effort: "none"` | Supported; documented values include `none`, which disables thinking for models with on/off thinking | OK for Qwen 3.5 / Gemma 4. **`gpt-oss` cannot fully disable reasoning** (it supports low/medium/high) |
| `max_completion_tokens: 1000` | **Not listed** (`max_tokens` is listed) | **Unverified** whether it is honoured or ignored. If ignored, output length is unbounded by the client. Needs a live check |
| `store: false` | Not listed | Irrelevant locally; expected to be ignored (Unverified) |
| `image_url` with base64 `data:` URL | Base64 images supported; remote image URLs not supported | OK for vision-capable models (EventWise only sends base64) |
| `image_url.detail: "high"` | Not listed | Expected to be ignored (Unverified) |
| Streaming | Supported | Not used by EventWise today |
| Response `choices[0].message.content` | Same shape | OK |
| Usage `prompt_tokens`, `completion_tokens` | Returned | OK; `prompt_tokens_details.cached_tokens` likely absent — eval code tolerates `None` (`run_qa_eval.py:375`) |

## 4. Required changes and risks

| Area | Issue | Required change (Recommendation) |
|---|---|---|
| Context window | Ollama's default context length is **4,096 tokens**; prompts reach ≈7,400 tokens (Historical), so evidence would be silently truncated. The OpenAI-compatible API **cannot** set context size per request | Set `OLLAMA_CONTEXT_LENGTH` for the server, or create a model variant with `PARAMETER num_ctx 16384` in a Modelfile, or use the native `/api/chat` with `options.num_ctx` |
| Model selection | Web API hard-codes the model | Configuration for base URL, model and key requirement (first backlog task) |
| API key checks | Three places require `OPENAI_API_KEY` (`ask.py:58`, `api/app.py:202`, `run_qa_eval.py:475`) | Make the requirement provider-dependent |
| Thinking models | Qwen 3.5 thinks by default (model card); thinking tokens would consume `max_tokens` and time | Keep `reasoning_effort="none"` (maps to think off) and verify with each model |
| JSON reliability | Small models may produce prose around JSON or invalid JSON; current behaviour is to abstain | Measure JSON validity rate in the benchmark; consider schema-constrained `format` |
| Citation behaviour | Small models may cite IDs not in evidence (dropped by validation, so safe) or omit citations (answer downgraded to insufficient) | Measure citation validity rate |
| Vision | `llama3:latest` and `gpt-oss` are text-only; sending images to a text-only model fails or is ignored (Unverified) | Use `--no-vision` or a vision-capable model (Qwen 3.5, Gemma 4) |
| Timeouts | SDK default 600 s; first request also loads the model into memory (cold start) | Explicit timeout and a warm-up request; `OLLAMA_KEEP_ALIVE` to keep the model loaded |
| Concurrency | `ask_lock` already serialises questions (good for one local model); Ollama `OLLAMA_NUM_PARALLEL` multiplies KV memory | Keep serial; set `OLLAMA_NUM_PARALLEL=1` if memory is tight |
| Prompt | Competition-specific rules; single-turn | Domain-neutral prompt with software-engineering guidance; conversation history later |
| Memory | Model + KV cache share 24 GB with everything else | See `09-HARDWARE-ASSESSMENT.md` |
| Security | Base URL redirection via environment is silent | Log the active provider/base URL at start-up and add an offline guard that rejects non-local hosts (backlog) |
| Docker | Docker Desktop on macOS gives containers no Apple GPU access ([FAQ](https://docs.ollama.com/faq)) | Run Ollama natively (already the case) |

## 5. Is a provider abstraction needed?

**A thin one, yes.** Ollama's OpenAI compatibility means the existing `client.chat.completions.create` call can be reused unchanged in shape, so a large abstraction layer is not needed. What is needed is a small module that:

1. Builds the client from configuration (`base_url`, `api_key` optional, `model`, `timeout`, `max_retries`).
2. Adapts request fields per provider (`max_tokens` vs `max_completion_tokens`, omit `store`/`detail` for Ollama, vision on/off per model capability).
3. Exposes provider/model identity to logs, the status endpoint and evaluation records.

Keeping the `client` dependency injection in `answer_question` preserves the existing fake-client tests.

## 6. Offline operation

| Component | Offline today? | Note |
|---|---|---|
| Extraction, indexing, retrieval | Yes | — |
| MiniLM embeddings | Yes once downloaded (`local_files_only=True` first); the CLI indexer **falls back to downloading** if the model is missing (`embeddings.py:63-68`); the API never downloads | Set `HF_HUB_OFFLINE=1` to forbid downloads |
| Answering with OpenAI | No | — |
| Answering with Ollama | Yes once the model is pulled | — |
| Frontend | Yes (no external assets) | — |
| PyMuPDF/onnxruntime | Importing PyMuPDF printed an onnxruntime "Failed to persist telemetry device ID" message in the sandbox. Whether any data is transmitted was **not verified** | Investigate before claiming full offline operation |
