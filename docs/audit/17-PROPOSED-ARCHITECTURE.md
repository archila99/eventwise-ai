# 17 — Proposed Architecture

This is a **recommendation**. It keeps the existing modular pipeline and adds components incrementally. In the diagram, **existing** components are plain boxes, **extended** components are marked `(extend)`, and **proposed new** components are marked `NEW` and drawn with dashed borders.

## 1. Principles

1. Local-first and offline by default; external providers only by explicit opt-in.
2. Reuse the extraction → units → hybrid retrieval → grounded answer pipeline; change one variable at a time, measured by the benchmark.
3. Keep element IDs (`<doc_id[:10]>:p<page>:<kind><n>`) and content-hash document IDs as the stable keys for citations, bookmarks, notes and saved answers.
4. A thin provider wrapper over the OpenAI-compatible API rather than a framework.
5. Keep the existing file-based content cache; add a relational system of record for user data once the storage decision is made (`06-STORAGE-AND-PERSISTENCE.md` §4).

## 2. Component diagram

```mermaid
flowchart TB
    subgraph UI["Browser UI (frontend/)"]
        U1["Upload + status (existing)"]
        U2["Ask + answer (extend: Markdown, code blocks, streaming)"]
        U3["NEW: Conversation thread + history"]
        U4["NEW: Document viewer (open at cited page)"]
        U5["NEW: Library, tags, bookmarks, notes"]
    end

    subgraph API["FastAPI (eventwise/api) (extend)"]
        A1["/api/documents, /api/ingestion/status (existing)"]
        A2["/api/ask (extend: conversation_id, model info, warnings)"]
        A3["NEW: /api/documents/{id}/file (safe file serving)"]
        A4["NEW: /api/conversations, /api/notes, /api/bookmarks"]
    end

    subgraph CORE["Core pipeline (eventwise/)"]
        I1["IngestionService (existing; later: subprocess parsing, incremental)"]
        E1["PDF/DOCX parsers (extend: code blocks, bookmarks/chapters)"]
        N1["normalise (refactor: code-preserving path)"]
        X1["units (extend: code units, chapter-aware)"]
        T1["tokenize (refactor: code-aware terms)"]
        R1["HybridRetriever BM25 + dense + RRF (existing; extend: metadata filters, code kind)"]
        Q1["answer_question (refactor: domain-neutral prompt, history, provider-neutral)"]
        P1["NEW: LLM provider wrapper (base_url, model, timeout, field adaptation, offline guard)"]
        C1["NEW: settings module (env/.env, absolute paths)"]
    end

    subgraph STORE["Local storage"]
        S1[("data/ originals (existing)")]
        S2[(".cache/extracted document.json + images (existing; add extractor version)")]
        S3[(".cache/index units.json + vectors.npy (existing)")]
        S4[("NEW: relational store for conversations, notes, bookmarks, metadata (SQLite recommended for evaluation)")]
    end

    subgraph LOCALAI["Local AI runtime (native macOS)"]
        O1["Ollama 127.0.0.1:11434 (installed)"]
        O2["Generation model: qwen3.5:9b-q4_K_M, num_ctx 16K (proposed)"]
        M1["Embeddings: MiniLM via sentence-transformers (existing)"]
        M2["NEW (optional): qwen3-embedding / bge-m3 via Ollama"]
    end

    EXT["External provider (OpenAI) - opt-in only"]

    U1 --> A1 --> I1 --> E1 --> N1 --> X1
    X1 --> S3
    E1 --> S2
    I1 --> S1
    U2 --> A2 --> Q1
    U3 --> A4 --> S4
    U5 --> A4
    U4 --> A3 --> S1
    Q1 --> R1
    R1 --> T1
    R1 --> S3
    R1 --> S2
    R1 --> M1
    Q1 --> P1
    P1 --> O1 --> O2
    P1 -. "explicit opt-in" .-> EXT
    C1 -.-> P1
    C1 -.-> API
    M2 -.-> O1

    classDef new stroke-dasharray: 5 5
    class U3,U4,U5,A3,A4,P1,C1,S4,M2 new
```

## 3. Proposed question flow (with follow-ups)

```mermaid
sequenceDiagram
    autonumber
    participant B as Browser
    participant A as FastAPI /api/ask (extend)
    participant DB as NEW relational store
    participant Q as answer_question (refactor)
    participant R as HybridRetriever (existing)
    participant P as NEW provider wrapper
    participant O as Ollama (local)

    B->>A: question, conversation_id?
    A->>DB: load recent turns (if conversation)
    A->>Q: question + history
    Q->>Q: NEW: condense follow-up into standalone search query
    Q->>R: search(standalone query, filters)
    R-->>Q: results + context
    Q->>P: chat(system, history, evidence, images?)
    P->>P: offline guard (local host only), field adaptation, timeout
    P->>O: /v1/chat/completions (json, think off)
    O-->>P: JSON answer
    P-->>Q: content + usage + timing
    Q->>Q: validate citations (existing allow-list)
    Q-->>A: GroundedAnswer
    A->>DB: save turn, answer, citation snapshot
    A-->>B: answer, sufficient, warnings, citations with viewer links
    B->>A: NEW: GET /api/documents/id/file, opened at cited page N
```

## 4. What stays the same

Extraction data model, element IDs, BM25 + MiniLM + RRF retrieval and its tuning, citation allow-list and validation, ingestion staging/publish, tests and evaluation scripts. Every proposed change is additive or a contained refactor of one module, verified by the existing 193 tests plus new ones.
