# 05 — Existing AI and RAG Implementation

Code: `eventwise/answer.py` (core), `eventwise/ask.py` (CLI), `eventwise/api/app.py` (web), `eval/run_qa_eval.py` (evaluation). All Verified unless labelled.

## 1. Summary

| Aspect | Current implementation | Evidence |
|---|---|---|
| Provider | OpenAI, via the official `openai` Python SDK 3.37.0, Chat Completions API | `answer.py:453-463` |
| Generation model | `gpt-5.4-mini` (`DEFAULT_MODEL`); CLI `--model` can override; the web API cannot | `answer.py:29`, `ask.py:53`, `api/app.py:209-214` |
| Reasoning | `reasoning_effort="none"` (constant) | `answer.py:30, 460` |
| Calls per question | Exactly one | `answer.py:453` |
| Structured output | `response_format={"type": "json_object"}`; expected keys `answer`, `citations`, `sufficient` | `answer.py:459`, `_SYSTEM` 63-65 |
| Output cap | `max_completion_tokens=1000` | `answer.py:461` |
| Provider data retention flag | `store=False` | `answer.py:462` |
| Vision | Up to 2 figure PNGs as base64 `image_url` parts with `detail: "high"` | `answer.py:31, 358-365` |
| Streaming | None | — |
| Conversation context | None — one question, no history | `answer.py:455-458` |
| Embeddings | Local (MiniLM); **not** provider-dependent | `indexing/embeddings.py` |

## 2. Client configuration per entry point

| Entry point | Client construction | Retries | Timeout | Key check |
|---|---|---|---|---|
| Web API | `OpenAI(max_retries=0)` once at start-up (`api/app.py:120`) | 0 | SDK default 600 s (connect 5 s) | `OPENAI_API_KEY` in env, else 503 (`api/app.py:202-206`) |
| CLI | `OpenAI()` per run (`ask.py:75`) | **SDK default 2** — contradicts README "does not retry" | SDK default 600 s | Exits with code 2 if unset (`ask.py:58-60`) |
| QA evaluation | `OpenAI(max_retries=0)` wrapped by `RecordingClient` (`run_qa_eval.py:479`) | 0 | SDK default | Same as CLI |

**API base URL**: not configurable in repository code. However, the installed SDK reads `OPENAI_BASE_URL` from the environment when no `base_url` argument is passed (`openai/_client.py:329`, Verified), so the endpoint can be redirected without code changes. This is both an opportunity (Ollama) and a risk (silent redirection), see `10-LOCAL-AI-COMPATIBILITY.md` and `13-SECURITY-AND-RELIABILITY.md`.

## 3. Prompt construction

`answer_question` (`answer.py:431-474`):

1. Hybrid retrieval, top 10 (`answer.py:435`). No results → immediate abstention without a model call (`answer.py:437-438`).
2. `allowed_citations` (`122-134`): the IDs the model may cite = the 10 result element IDs + context item IDs that map to an indexed unit with a document name.
3. `render_evidence` (`317-338`): one block per result. Tables are re-loaded in full from `document.json` and rendered as pipe-separated grids (blank cells preserved), truncated to 6,000 characters (`format_table_text` 145-160). Context items are rendered as "Related" lines with their own citation, or marked "do not cite this id" if they have no indexed unit.
4. `figure_image_candidates` (`253-278`) chooses figure images if the question uses a visual word, the figure has little text, or the question overlaps the caption/names in the figure; `load_images` (`281-294`) caps at 2.
5. `build_user_text` (`341-355`) assembles question, evidence and image notes.
6. One `chat.completions.create` call with the system prompt and the user content (`453-463`).

### System instructions (verbatim, `answer.py:48-66`)

> You answer questions about documents using only the evidence in the user message and any images attached for a named element id. If that evidence does not contain the answer, set sufficient to false and say what is missing. Do not use outside knowledge or invent numbers, dates, or sources. When the question refers to a specific table, figure, or named source, do not include facts from other tables unless the question explicitly asks for them. For a calculation, select values that match the question's scope exactly, and verify the arithmetic from those retrieved values. Before stating a largest or smallest result, compare every relevant candidate in the evidence. Compare monetary amounts on the same VAT-inclusive or VAT-exclusive basis. When the question names a specific category, prefer evidence that matches that exact category rather than a broader combined category. For a yes/no reconciliation, the opening conclusion must agree with the arithmetic and the explanation. When reconciling amounts across sources, include the component amounts, not only the final total. Return a JSON object with keys answer (string), citations (list of element_id strings copied from the evidence), and sufficient (boolean).

Several rules (VAT, reconciliation, monetary amounts) are specific to the competition data set. "Do not use outside knowledge" is appropriate for grounded answers but conflicts with an explanatory learning assistant, which needs a policy for clearly-labelled background knowledge.

### Representative user message structure (reconstructed from `build_user_text` and `render_evidence`; placeholders, no document content)

```text
Question: <user question>

Evidence:
[<doc10>:p<page>:x<n>] text
Source: <doc_name> — p. <page> (printed <label>) — § <section> — <label>
Content:
<unit content: up to 160 words, whitespace collapsed>
Related:
- [<id>] previous, text. Source: <citation>
  <snippet up to 400 chars>
- [<id>] cites, figure. Source: <citation>
  <snippet>

[<doc10>:p<page>:tab<n>] table
Source: <citation>
Content:
Matched rows 8-13 of 40
<caption>
<cell> | <cell> | <cell>
...(up to 6,000 characters, then "…(table truncated)")

... up to 10 evidence blocks ...

Attached images, in order: <element ids>. No other figure was shown.
```

When images are attached, the user content becomes a list: one text part, then for each image a text part `Image for element <id>:` and an `image_url` part with a `data:image/png;base64,...` URL.

## 4. Context window and token management

- No tokeniser and no token counting. Budget control is indirect: `top_k=10`, unit size ≤160 words, context snippets ≤400 characters, ≤6 context items per result, tables ≤6,000 characters, ≤2 images.
- **Historical** prompt sizes (`eval/results/qa_eval_20261025T115617Z.json`, OpenAI-reported usage): 2,298–7,400 prompt tokens per question (mean ≈3,570), 7,464–22,473 prompt characters, completions 45–203 tokens. Images add to these counts.
- Token usage is tracked **only** by the evaluation script (`RecordingClient`, `run_qa_eval.py:97-101`); the API and CLI discard it.

## 5. Citation generation and validation

| Step | Behaviour | Evidence |
|---|---|---|
| Generation | The model returns element IDs; it never writes citation text | `_SYSTEM`, `answer.py:63-65` |
| Validation | IDs are stripped of brackets, de-duplicated and kept **only if in the allowed set**; others are dropped with a warning | `validate_answer`, `answer.py:379-421` |
| Rendering | Citation text is generated from index metadata (`format_citation`, `retrieve.py:141-159`): document, physical page (+ printed label), last section, label, row range | `answer.py:108-119` |
| Consistency rule | `sufficient=true` with zero valid citations is downgraded to `false` | `answer.py:418-420` |
| Not checked | Whether the cited passage actually supports each claim; whether all claims are cited; whether numbers in the answer appear in the evidence | — |

## 6. Hallucination mitigation and insufficient evidence

- Grounding instruction + JSON contract + citation allow-list (above).
- Empty retrieval → fixed abstention text `ABSTAIN` without a model call (`answer.py:34, 437-438`).
- Invalid JSON → abstention with warning (`answer.py:467-468`).
- When figures would be needed but were withheld or unreadable, the prompt tells the model to set `sufficient=false` (`answer.py:347-354`).
- **Conflicting sources**: no detection; only implicit through instructions (`PROJECT_HANDOVER`/README: "no checker for contradictions across documents").
- Historical result: 2/2 unanswerable questions correctly abstained in both full live runs (`eval/results/`, Historical).

## 7. Errors, retries, timeouts

- Any exception from the provider propagates out of `answer_question`. The API logs it and returns 502 "The model request failed" (`api/app.py:215-217`); the CLI prints `ERROR` and exits 1 (`ask.py:78-80`).
- No explicit timeout anywhere in the repository; SDK default is 600 s read / 5 s connect.
- `ask_lock` is held during the model call, so a slow call blocks other questions and delays index publication.

## 8. Provider coupling

**Moderate.** The client object is injected (good, and tests use a fake), but these OpenAI-specific assumptions are spread across modules:

| Coupling point | Location |
|---|---|
| `from openai import OpenAI` and construction | `ask.py:62,75`, `api/app.py:111,120`, `run_qa_eval.py:478-479` |
| `OPENAI_API_KEY` presence checks (block local providers that need no key) | `ask.py:58`, `api/app.py:202`, `run_qa_eval.py:475` |
| Model constant and reasoning parameter | `answer.py:29-30` |
| Request fields `reasoning_effort`, `max_completion_tokens`, `store`, `image_url.detail` | `answer.py:358-365, 453-463` |
| Response shape `completion.choices[0].message.content` | `answer.py:464` |
| Usage shape `prompt_tokens_details.cached_tokens` and cost fields | `run_qa_eval.py:372-379` |
| User-facing messages that name OpenAI | `api/app.py:204`, README |
| Test fakes mirror the OpenAI client shape | `tests/test_answer.py` |

### Every component that requires an external AI API

| Component | External API? |
|---|---|
| Extraction (text, tables, figures, captions) | No |
| Figure descriptions at ingestion | Not implemented (so no) |
| Embedding generation | No (local MiniLM; one-time model download from Hugging Face on first CLI index build) |
| Retrieval | No |
| Answer generation (`answer_question`) | **Yes — OpenAI** |
| Figure reading (vision) | **Yes — same OpenAI call** |
| QA evaluation live mode | **Yes — OpenAI** (paid) |
| QA evaluation `--dry-run` / `--rescore`, retrieval evaluation, tests | No |

## 9. Question-answering sequence diagram (existing implementation)

```mermaid
sequenceDiagram
    autonumber
    participant B as Browser
    participant A as FastAPI POST /api/ask
    participant AQ as answer_question()
    participant R as HybridRetriever
    participant FS as .cache/extracted
    participant O as OpenAI API (gpt-5.4-mini)

    B->>A: {question, document?}
    A->>A: validate, ingestion not processing, index loaded
    A->>A: resolve_document() (id / path / unique name)
    A->>A: OPENAI_API_KEY set? else 503
    A->>A: acquire ask_lock
    A->>AQ: answer_question(retriever, question, client, documents)
    AQ->>R: search(top_k=10, mode="hybrid")
    R-->>AQ: 10 results + context items
    alt no results
        AQ-->>A: ABSTAIN (no model call)
    end
    AQ->>AQ: allowed_citations()
    AQ->>FS: get_element() for tables (full grid)
    AQ->>AQ: render_evidence(), figure_image_candidates()
    AQ->>FS: read up to 2 figure PNGs (base64)
    AQ->>O: chat.completions.create(system, user[text+images], json_object, reasoning_effort=none, max_completion_tokens=1000, store=false)
    O-->>AQ: JSON {answer, citations, sufficient}
    AQ->>AQ: parse_model_json(), validate_answer() (drop unknown IDs)
    AQ-->>A: GroundedAnswer (answer, sufficient, citations, warnings)
    A->>A: release ask_lock
    A->>A: serialize_answer() (warnings dropped)
    A-->>B: {answer, sufficient, citations[{document,page,page_label,section,label,citation}]}
```
