# 04 — Retrieval and Search Pipeline

Code: `eventwise/retrieval/retrieve.py`, `eventwise/retrieval/tokenize.py`, `eventwise/indexing/embeddings.py`, `eventwise/config.py`. All Verified unless labelled.

## 1. Components

| Component | Implementation | Evidence |
|---|---|---|
| Keyword retrieval | `rank_bm25.BM25Okapi` (default k1/b) over each unit's `search_text` (context prefix + content), built **in memory** at start-up | `KeywordIndex`, `retrieve.py:42-55` |
| Tokenizer | Custom: NFKD accent folding, lower-casing, English stopwords, plural stripping, number canonicalisation (`£176,400` → `176400`), compound identifiers expanded into sub-parts (`CW-AGR-2026-003`) | `tokenize.py:17-91` |
| Semantic retrieval | `sentence-transformers/all-MiniLM-L6-v2`, **384 dimensions**, L2-normalised float32, CPU | `embeddings.py:33-81`, `config.py:11` |
| Similarity | Cosine = dot product of normalised vectors, brute force over all units (`matrix @ query`) | `cosine_scores`, `embeddings.py:84-88` |
| Fusion | Weighted Reciprocal Rank Fusion: `score = Σ w / (k + rank)`, `k=60`, weights 1.0/1.0 | `reciprocal_rank_fusion`, `retrieve.py:66-74` |
| Per-method guarantee | Top 3 non-heading elements of each method kept even if fusion drops them (capped at `top_k // 3`) | `retrieve.py:283-294`, `390-409` |
| Diversity | Soft same-document decay 0.85ⁿ during greedy selection; optional hard cap (off) | `retrieve.py:352-354`, `config.py:44-48` |
| De-duplication | Exact normalised-content match (≥8 words) or cosine ≥0.97 between primary units of the same kind; covered headings suppressed | `rejection`, `retrieve.py:333-350` |
| Penalties | Table-of-contents lines × 0.5; heading weight × 1.0 (off) | `retrieve.py:276-280` |
| Context expansion | For each result, attach up to 6 related elements: cited figures/tables, citing text, cross-page table partners, borrowed context, previous/next element in the same section | `_expand`, `retrieve.py:439-467` |
| Reranking | **None** (no cross-encoder) | — |
| Query preprocessing | Only tokenisation for BM25; the raw query is embedded | `retrieve.py:257, 262` |
| Query expansion / rewriting | **None** | — |
| Metadata filtering | By document (exact ID, exact name, or **case-insensitive substring** of name or path) and by element kind | `resolve_documents` 202-217, `_mask` 219-225 |
| Score threshold / abstention by score | **None** (documented: unanswerable questions scored higher than answerable ones, `PROJECT_HANDOVER.md` §4) | — |

### Retrieval parameters (`RetrievalConfig`, `config.py:34-55`)

| Parameter | Default | Meaning |
|---|---|---|
| `top_k` | 10 | Elements returned (also the API/CLI default sent to the LLM) |
| `candidate_k` | 100 | Candidates per method before fusion |
| `rrf_k` | 60 | RRF constant |
| `bm25_weight`, `dense_weight` | 1.0, 1.0 | Fusion weights |
| `guaranteed_per_method` | 3 | See above |
| `same_document_decay` | 0.85 | Soft diversity |
| `max_per_document` | None | Hard cap (off) |
| `near_duplicate_cosine` | 0.97 | De-duplication threshold |
| `navigation_penalty` | 0.5 | ToC lines |
| `expand_neighbours`, `neighbour_window`, `max_context_items` | True, 1, 6 | Context expansion |

The web API cannot change any of these per request; `POST /api/ask` only accepts `question` and `document`.

## 2. Trace of an actual query

Question: *"What was the maximum daytime temperature on site on Friday…"* (from the stored CLI output `eval/results/cli_examples.txt`).

1. `answer_question` calls `retriever.search(query, top_k=10, documents=None, mode="hybrid")` (`answer.py:435`).
2. `_mask` selects all 6,538 units (no filters).
3. BM25: `tokenize(query)` drops stopwords (`what`, `was`, `the`, `on`, `and`, `how`, `did`, `over`) and stems plurals; `BM25Okapi.get_scores` scores **every** unit; `top_indices` keeps the best 100 with score > 0 (`retrieve.py:255-259`).
4. Dense: MiniLM encodes the raw question; dot product against the full 6,538 × 384 matrix; top 100 (`retrieve.py:260-267`).
5. RRF fuses both lists. Navigation penalties applied.
6. Guaranteed list: top 3 non-heading elements from each method.
7. `_select` collapses units to elements (a table hit through several row groups becomes one result with `matched_parts`), then picks greedily by score × 0.85ⁿ per document, rejecting near-duplicates, until 10 results; guaranteed elements displace the lowest non-guaranteed results if missing.
8. `_expand` attaches context items (e.g., the paragraph that cites "Figure 3").
9. Result 1 in the stored output: `FIGURE score=0.0328 bm25 #1 (31.35) dense #1 (0.557)` — `18_Post_Event_Report_2026.pdf — p. 3 — § 4. Safety and welfare — Figure 3`, `id=d0eb5b5d4e:p3:fig2`.

**How relevance is decided**: purely by lexical overlap (BM25) and by MiniLM sentence similarity, combined by rank position. There is no learned reranker, no LLM-based relevance check, and no use of document metadata beyond the explicit filter.

## 3. Sequence diagram

```mermaid
sequenceDiagram
    autonumber
    participant C as Caller (answer_question / CLI)
    participant R as HybridRetriever.search
    participant T as tokenize()
    participant K as KeywordIndex (BM25Okapi, RAM)
    participant E as MiniLM embedder (CPU)
    participant V as vectors (NumPy, RAM)
    participant D as .cache/extracted (disk)

    C->>R: search(query, top_k=10, documents, kinds, mode="hybrid")
    R->>R: resolve_documents() + _mask(doc_ids, kinds)
    R->>T: tokenize(query)
    T-->>R: terms
    R->>K: get_scores(terms) over ALL units
    K-->>R: BM25 scores -> top 100 (masked, score > 0)
    R->>E: encode([query])
    E-->>R: 384-d normalised vector
    R->>V: matrix @ qvec over ALL units
    V-->>R: cosine scores -> top 100 (masked)
    R->>R: RRF fusion, ToC penalty
    R->>R: guaranteed top-3 per method
    R->>R: _select: collapse to elements, decay, de-dup
    R->>R: _expand: cites / cited_by / continuation / neighbours
    R-->>C: RetrievalResponse(results[10], warnings, timings_ms)
    opt table result (answer.py)
        C->>R: get_element(element_id)
        R->>D: load document.json (cached per doc)
        D-->>C: full table grid
    end
```

## 4. Persistence, loading and updates

- **Dense vectors** are persisted per document (`vectors.npy`) and concatenated into one in-RAM matrix at load (`index.py:143-160`).
- **BM25 is not persisted**: it is rebuilt from `units.json` at every process start and every publish (0.33 s for 6,538 units, Verified).
- **Adding a document** via the web: full staging rebuild and a new `HybridRetriever`; via the CLI: the running server does not see the change until restart.
- **Removing a document**: only by deleting the file and re-running the CLI.
- **Embedder mismatch**: if the query embedder name differs from the manifest, dense retrieval is disabled with a warning and BM25 is used alone (`retrieve.py:174-177`).

## 5. Behaviour as the knowledge base grows (Estimate)

Both BM25 (`get_scores` iterates every document for each query term) and dense search (full matrix product) are **linear in the number of units**. Measured: 6,538 units → hybrid p50 10.0 ms, p95 13.7 ms (warm, includes query embedding). Linear extrapolation suggests ~150–200 ms per query at ~100,000 units (≈15 large books), which remains acceptable; memory for 100,000 × 384 float32 vectors is ~150 MB. The heavier costs are the start-up/publish rebuild (BM25 over all tokenised texts in Python) and the whole-library work done on every upload (`03-DOCUMENT-INGESTION.md` §7). A larger embedding model (e.g., 1,024 dims) would roughly triple vector memory.

## 6. Handling of programming terminology (Verified probe)

`tokenize()` was run on programming phrases during the audit:

| Input | Tokens produced | Problem |
|---|---|---|
| `C++ templates` | `['template']` | Language name lost (single letter dropped, `+` not a token character) |
| `C# async/await` | `['async/await', 'async', 'await']` | `C#` lost |
| `R language` | `['language']` | `R` lost |
| `.NET Core` | `['net', 'core']` | Acceptable |
| `std::vector<int>` | `['std', 'vector', 'int']` | Scope operator lost; acceptable for BM25 |
| `__init__ method` | `['init', 'method']` | Dunder lost; underscores are separators (`[^\W_]`) |
| `snake_case_name` | `['snake', 'case', 'name']` | Identifier not kept whole |
| `getUserById()` | `['getuserbyid']` | camelCase not split; partial matches on `user` fail |
| `SELECT * FROM users WHERE id = 1;` | `['select', 'user', 'id', '1']` | `FROM` and `WHERE` are stopwords and dropped; `users` stemmed |
| `the for loop` / `while (true) {}` | `['loop']` / `['true']` | `for`, `while`, `if`, `not`, `is`, `do` are **stopwords** |
| `a == b`, `x += 1` | `[]`, `['1']` | Operators are never indexed |
| `O(n log n)` | `['log']` | Complexity notation lost |
| `Node.js`, `HTTP/2`, `#include <stdio.h>` | kept with sub-parts | Works well |

Dense retrieval does not rescue these cases reliably: MiniLM was trained on natural-language sentence pairs with 128-token sequences and truncates at 256 word pieces (model card, Verified), and it is not a code-trained model.

## 7. Retrieval limitations for software-engineering questions

1. **Code is corrupted before indexing** (whitespace collapsed; `03-DOCUMENT-INGESTION.md` §3.4), so code examples are poor retrieval targets and cannot be quoted accurately.
2. **No element kind for code**: `KINDS = ("heading", "text", "table", "figure")` (`retrieve.py:38`). Users cannot ask for "examples only".
3. **Tokenizer drops language names and keywords** (table above).
4. **No reranker or query rewriting**: conceptual questions ("when should I prefer composition over inheritance?") depend on MiniLM similarity alone on the dense side.
5. **Small chunks** (≤160 words) split long explanations and code listings across units; context expansion adds only one neighbour on each side.
6. **Metadata filtering is document-only**, with substring matching (a filter `"java"` also matches `javascript.pdf`). No filtering by language, technology, topic, author or edition — that metadata does not exist.
7. **Section paths are heuristic** (font size), so `§` citations and section-based expansion can be wrong for books whose headings are styled unusually. PDF bookmarks, which most technical books have, are ignored.
8. **No score-based abstention**; insufficiency is left to the LLM.

## 8. Retrieval benchmark reproduction (Verified)

`eval/retrieval_eval.py --out /tmp/ew_audit --skip-build-timing` was run during the audit (output written outside the repository). Headline hybrid results compared with the stored 22 October report:

| Set | Recall@10 (22 Oct, historical) | Recall@10 (29 Nov, reproduced) | Recall@5 (historical → reproduced) |
|---|---|---|---|
| Priority (8) | 100 % | 100 % | 91 % → 91 % |
| Development (16) | 97 % | 97 % | 78 % → 84 % |
| Held-out (10) | 100 % | 100 % | 90 % → 90 % |

The index has grown since the historical run (73 → 75 documents, 5,405 → 6,538 units), which explains the small differences (including RRF k=20 sensitivity rows). Warm hybrid latency: p50 10.0 ms, p95 13.7 ms, max 16.6 ms over 145 queries. These gold questions concern festival/travel documents, not software engineering, so they validate the mechanism, not suitability for technical books.
