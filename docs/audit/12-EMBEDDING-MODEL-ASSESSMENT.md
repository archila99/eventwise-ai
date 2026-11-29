# 12 — Embedding Model Assessment

## 1. Current model (Verified)

| Property | Value | Evidence |
|---|---|---|
| Model | `sentence-transformers/all-MiniLM-L6-v2` | `config.py:11` |
| Dimensions | 384 (hard-coded `dim = 384`) | `embeddings.py:47` |
| Input limit | Truncates input longer than 256 word pieces; trained with 128-token sequences | [Model card](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2) |
| Runtime | `sentence-transformers` 6.2.0 + PyTorch 2.14.1, **CPU only** (`device="cpu"`), batch encode, L2-normalised | `embeddings.py:33-81` |
| Location | `.cache/models/` (87 MB), loaded with `local_files_only=True`; CLI may fall back to downloading | `embeddings.py:63-68` |
| Licence | Apache-2.0 | Model card |
| Measured speed | 2,935 units of a 425-page PDF embedded in 6.8 s on CPU (≈430 units/s) | Verified during audit |
| Index units | ≤160 words + up to 45 words of context prefix; `search_text` can exceed 256 word pieces, so the tail is **silently truncated** for long units | `config.py`, `units.py:63-65` (Estimate of frequency not measured) |

## 2. Suitability for software-engineering material

- **Technical prose**: adequate for short paragraphs; trained on general sentence pairs.
- **Code**: not trained for code retrieval; code also arrives with whitespace collapsed (`03-DOCUMENT-INGESTION.md` §3.4).
- **Long sections**: 256-word-piece truncation limits chunk size; larger chunks would lose content.
- **Multilingual**: English-centric.
- **Retrieval quality on this corpus**: dense-only Recall@10 on the existing gold sets is reported by `eval/retrieval_eval.py` (reproduced; see `04-RETRIEVAL-PIPELINE.md` §8). Hybrid fusion currently compensates for MiniLM weaknesses through BM25.

## 3. Alternatives (official pages; nothing downloaded)

| Model | Size | Context | Dimensions | Notes | Source |
|---|---|---|---|---|---|
| `qwen3-embedding:0.6b` | 639 MB | 32K | User-definable output dimensions (family range 32–4,096; the 0.6B size's maximum not re-checked) | Multilingual, explicitly includes code retrieval; via Ollama `/api/embed` | [library](https://ollama.com/library/qwen3-embedding) |
| `qwen3-embedding:4b` / `:8b` | 2.5 GB / 4.7 GB | 40K | up to 4,096 (family maximum; per-size limits not re-checked) | Higher quality, heavier; competes with the LLM for memory | same |
| `bge-m3` | 1.2 GB | 8K | 1,024 | Multilingual; dense, sparse and multi-vector (Ollama exposes dense) | [library](https://ollama.com/library/bge-m3) |
| `embeddinggemma` | 622 MB | 2K | 768 (not re-checked) | 300M parameters; short context limits chunk size | [library](https://ollama.com/library/embeddinggemma) |
| `nomic-embed-text` | 274 MB | 2K | 768 (not re-checked) | Smallest option; short context | [library](https://ollama.com/library/nomic-embed-text) |

Running embeddings through Ollama would remove PyTorch/`sentence-transformers` from the request path but adds a dependency on the Ollama service being up during indexing and querying. Keeping `sentence-transformers` locally is also possible for most of these models.

## 4. Impact of changing the embedding model (Verified from code)

- `sync_index` compares the embedder name with the manifest and **re-embeds every document** when it changes (`index.py:349-354`); the retriever disables dense search if query and index embedders differ (`retrieve.py:174-177`). Changing models is therefore safe but requires a full re-embed.
- `dim` is hard-coded to 384 in `SentenceTransformerEmbedder`; another model needs the dimension read from the model.
- Vector memory scales with dimensions: 1,024 dims ≈2.7× the current size (≈400 MB at 100,000 units, Estimate).
- Re-embedding cost for 6,538 units at MiniLM speed was seconds; for larger models it would be minutes per library (Estimate; measure in the benchmark).
- Changing the **generation** model does not require re-embedding.

## 5. Recommendation

1. **Keep MiniLM for the first local proof of concept.** It works offline today, is already indexed, and changing it would mix two variables (generation and retrieval) in the first comparison.
2. After the tokenizer and code-extraction fixes and a software-engineering gold set exist, benchmark `qwen3-embedding:0.6b` (code-aware, 32K context, small) and `bge-m3` (strong multilingual baseline) against MiniLM on Recall@k and MRR, embedding time and memory.
3. Adopt a new embedder only if it improves dense and hybrid recall on technical questions by a margin that justifies a full re-embed.
