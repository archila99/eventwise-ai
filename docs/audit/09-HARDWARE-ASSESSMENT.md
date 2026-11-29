# 09 — Hardware Assessment

All values were collected with read-only commands on 29 November 2026 (exact commands in `19-AUDIT-VERIFICATION.md`). Serial numbers, hardware UUIDs, user names and network identifiers were deliberately not collected or recorded.

## 1. Verified hardware and OS

| Item | Value | Source command |
|---|---|---|
| Model | MacBook Pro, model identifier Mac16,8 | `system_profiler SPHardwareDataType` (identifying fields omitted) |
| Chip | Apple M4 Pro | `sysctl -n machdep.cpu.brand_string` |
| CPU cores | 12 (8 performance + 4 efficiency) | `sysctl hw.ncpu hw.perflevel0.physicalcpu hw.perflevel1.physicalcpu` |
| GPU | Apple M4 Pro integrated, 16 cores, Metal supported | `system_profiler SPDisplaysDataType` |
| Unified memory | 24 GB (25,769,803,776 bytes) | `sysctl hw.memsize` |
| Architecture | arm64 | `uname -m` |
| macOS | 27.2.1 (build 26B131) | `sw_vers` |
| Internal SSD | 460 GiB container, **299 GiB available** (Data volume 138 GiB used) | `df -h / /System/Volumes/Data` |
| Swap in use | 0 bytes | `sysctl vm.swapusage` |
| Memory pressure at time of audit | System-wide free percentage 82 % | `memory_pressure` |
| Memory snapshot (16 KB pages) | active ≈9.4 GB, inactive ≈9.5 GB, wired ≈2.9 GB, free ≈1.8 GB | `vm_stat` |
| Largest current consumers | Chrome ≈3.8 GB (all processes), Cursor ≈2 GB | `ps -axo rss,comm` aggregated |

Software relevant to local AI (Verified): Python 3.14.0 (project `.venv`); Ollama 0.35.1 (Homebrew, running, see `10-LOCAL-AI-COMPATIBILITY.md`); Docker CLI present, daemon not running; PostgreSQL 14 running natively (no pgvector); Tesseract 5.5.3 installed (not used by the project).

## 2. Memory budget for concurrent operation (Estimate)

Apple Silicon shares one memory pool between CPU and GPU. By default macOS lets the GPU wire roughly two-thirds to three-quarters of unified memory (exact limit not queried; `iogpu.wired_limit_mb` reported the default of 0, meaning system-chosen). Measured or estimated per component:

| Component | Memory | Basis |
|---|---|---|
| macOS + background services | 4–6 GB | Estimate (wired ≈2.9 GB observed plus system processes) |
| Cursor IDE | ≈2 GB | Verified snapshot |
| Browser (moderate use) | 1.5–4 GB | Verified snapshot (Chrome ≈3.8 GB at audit time) |
| EventWise API idle (index + MiniLM + PyTorch) | ≈0.8–1.2 GB | Estimate from extraction/embedding measurements (peak 1.87 GB RSS while extracting + embedding a 425-page PDF; Verified) |
| EventWise during ingestion of a large book | up to ≈2 GB | Verified peak RSS 1.87 GB |
| Optional SQLite | < 0.1 GB | Estimate |
| **Subtotal without LLM** | **≈9–13 GB** | Estimate |
| **Left for Ollama model + KV cache** | **≈11–15 GB** | Estimate |

Ollama model memory = weights (≈ download size for GGUF/MXFP4) + KV cache (grows linearly with context) + runtime overhead (≈0.5–1 GB, Estimate). Ollama documents `OLLAMA_FLASH_ATTENTION=1` and `OLLAMA_KV_CACHE_TYPE=q8_0` (roughly halves KV cache memory) to reduce memory ([FAQ](https://docs.ollama.com/faq)).

## 3. What fits (Estimate)

| Model class (Q4) | Weights | Fits comfortably alongside IDE + browser + EventWise? |
|---|---|---|
| 3–4B (e.g., `qwen3.5:4b`, 3.3 GB) | 3–4 GB | Yes, with large context |
| 8–9B (e.g., `qwen3.5:9b-q4_K_M` 6.6 GB, installed `llama3:latest` 4.7 GB) | 5–7 GB | **Yes**, with 16–32K context |
| 12B (e.g., `gemma4:12b`, ≈8 GB) | ≈8 GB | Yes, moderate context |
| ~20B (e.g., `gpt-oss:20b`, 14 GB) | 14 GB | **Marginal**: only with browser use reduced and modest context |
| 26–35B (`gemma4:26b` 16–19 GB, `qwen3.5:27b` 17 GB, `qwen3.5:35b` 22 GB) | 16–22 GB | **No** for concurrent use; would cause memory pressure/swap |

### Context length (Estimate)

The existing pipeline produced prompts of up to 7,400 tokens (Historical, OpenAI tokeniser). Different tokenisers vary, and images, follow-up history and answer tokens add more. A **16K** context is the practical minimum and 32K a comfortable target for an 8–9B model on this machine. Ollama's default context of 4,096 tokens ([FAQ](https://docs.ollama.com/faq)) would **silently truncate** current prompts.

### Performance expectations

No generation speed is claimed: no local benchmark was executed (`16-LOCAL-AI-BENCHMARK-PLAN.md` defines how to measure time to first token and tokens per second). Qualitatively, generation speed on Apple Silicon is bound by memory bandwidth, so smaller quantised models generate faster; the plan measures this rather than assuming it.

## 4. Storage implications (Estimate)

| Item | Size |
|---|---|
| One 8–9B Q4 model | 5–7 GB |
| Two or three candidate models for evaluation | 15–30 GB |
| Embedding model alternatives | 0.3–2.5 GB each |
| Library of ~200 technical books (originals + extraction + figures + index) | 5–20 GB, dominated by figure PNGs |

With 299 GiB free, storage is not a constraint.

## 5. Conclusion

The machine is well suited to a **single 8–9B quantised model with 16–32K context** running concurrently with Cursor, a browser and EventWise. A ~20B model is possible only with reduced concurrent load. Models of 26B and above are not recommended for concurrent daily use on 24 GB.
