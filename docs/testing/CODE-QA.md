# Code-aware questions

A question can carry a separate code snippet. The snippet is stored unchanged and, when it is present, one analysis call turns it into search queries before the existing hybrid retrieval and the answer call. Text-only questions do not make that extra call. The measurements below used Ollama. Current generation is the OpenAI path in `docs/testing/OPENAI.md`.

## Decisions

| Topic | Decision |
|---|---|
| Request | `question` stays required. `code` (max 20,000 characters) and `language` (max 40) are optional. A body with only `question` behaves as before |
| Storage | Migration `0002_message_code.sql` adds nullable `messages.code` and `messages.code_language`. Answers leave both null. The snippet is not passed through `normalise_question`, which collapses spaces inside a line |
| When to analyse | Only if this turn has non-blank code. A later text follow-up does not analyse again. It still uses the existing follow-up rewrite, and that rewrite sees up to 500 characters of the earlier snippet. The answer prompt sees up to 2,000 |
| Analysis model | The run below used `qwen3.5:9b-q4_K_M`. Current analysis uses `gpt-6-luna` (reasoning `low`, at most 400 tokens, strict JSON). The snippet in the analysis prompt is truncated at 4,000 characters. The answer prompt receives the full snippet |
| Analysis result | Language, intent, up to 8 concepts, up to 16 identifiers, up to 3 search queries. A language the user picked overrides the model's language guess |
| Fallback | On timeout, `LLMError`, or JSON that has no concepts, identifiers, or queries: no invented concepts. Identifiers are taken from the snippet (dotted names, camelCase, `CONST` tokens, comparison operators, and `FOR UPDATE`). At most one extra query, the question plus those names |
| Retrieval | The question plus the generated queries, at most 4 unique strings, through the existing BM25 + MiniLM + RRF search. Lists are fused again with RRF (`1/(rrf_k+rank)`) on `element_id`. Document filters apply to every query. No second embedding model |
| Answer | The same generation call as before. The snippet is outside `<sources>`. Statement checks see the question and the snippet together, so SQL in the code field still drives the ticket-counter warnings |
| Call count | Stored as `metadata.llm_calls`: the answer, plus one if this turn had code (including a failed analysis), plus one if a follow-up was rewritten |

The frontend adds a closed "Add code (optional)" block: a language list whose default is auto-detect, and a monospace textarea that keeps spaces and line breaks (`white-space: pre`, tab size 4). The question box is unchanged. Stages shown while waiting: "Reading the code…", "Searching your library…", "Writing the answer with the local model…". A text follow-up still shows "Understanding the follow-up…".

## Tests

`HF_HUB_OFFLINE=1 .venv/bin/python -m pytest -p no:cacheprovider -q` on 29 Nov 2026: **209 passed, 26 skipped, 19.94 s**, against `eventwise_test` on port 5433. The new tests use a fake provider. They check the JSON parser, the fallback (including `FOR UPDATE` and `List.copyOf` as identifiers, and no invented concepts), exact indentation through the API into the answer prompt, one model call for a text question, two calls when code is present, a follow-up that sees the earlier snippet without a third analysis, malformed JSON, a provider error, and the ticket-counter warning when the SQL is in the code field rather than the question. Search concepts for those examples are not hardcoded in the application.

## Live comparison

All five runs used document 77 only (`Designing Data-Intensive Applications`, ready, 613 pages). The index was warmed first (`GET /api/search`, 0.04 s). The same local model answered; it was not used as the judge. Checks below are the stored metadata, the citation validator, and reading the answers against the snippet.

`var/eventwise.db` was unchanged (mtime 1795969147, 36,974,592 bytes). The stored PDF was unchanged (24,975,901 bytes). Schema version after restart: 2. The new conversations were left in the database (ids 7–10).

| Run | Conversation | Wall | LLM calls | Retrieval | Status |
|---|---|---|---|---|---|
| Java question with the snippet pasted into the question (previous path; indentation collapsed) | 7 "Code QA baseline text" | 15.25 s | 1 | 34.0 ms | partial |
| Same English question, snippet in the code field, language Java | 8 "Code QA with snippet" | 23.74 s | 2 (analysis 9,164 ms, retrieval 167.5 ms) | 167.5 ms | partial |
| Follow-up in conversation 8, no new snippet | 8 | 16.41 s | 2 (rewrite 1,180 ms, no analysis) | 62.5 ms | insufficient |
| "What is a lost update?" with no code | 9 "Code QA ordinary" | 10.92 s | 1 | 24.0 ms | partial |
| Ticket SQL in the code field, language SQL | 10 "Code QA ticket snippet" | 42.50 s | 2 (analysis 6,340 ms, retrieval 164.0 ms) | 164.0 ms | partial |

Prompt / completion tokens: baseline 2,478 / 253; code field 2,327 / 215; follow-up 3,085 / 212; ordinary 2,155 / 158; ticket 2,613 / 956.

### What the analysis returned

The Java call (source `model`) named defensive copying, mutable collections, encapsulation, internal state exposure, and `List.copyOf`, and the identifiers `getAreas`, `areas.values()`, and `List.copyOf`. Those phrases are not hardcoded. The SQL call named row-level locking, `FOR UPDATE`, and overselling, with identifiers taken from the statements. Both snippets were stored byte-for-byte, including the four-space indent and the SQL line breaks. The baseline run stored no `code` column; the question normaliser had removed the indent before retrieval.

### Retrieval relevance

The book does not document `List.copyOf`. On the previous path the top passage was p. 143 Thrift and Protocol Buffers, and "State, Streams, and Immutability" (p. 485) was 7th. On the code path the fused list was references pages, Thrift, and snapshot isolation; the immutability section dropped out of the top 8. The extra queries did not find a better passage for a topic the book does not contain, and they cost three additional hybrid searches (167 ms against 34 ms).

The ordinary lost-update question retrieved "Preventing Lost Updates" (p. 265 and p. 267). The ticket code path retrieved the same chapter (p. 266 and p. 267) plus "Write Skew and Phantoms" (p. 273). That is the right region of the book. The earlier text-only ticket run, recorded in `LLM-EVALUATION.md`, had already retrieved those pages; the code path did not lose them.

### Technical correctness and citations

Java, previous path. The answer says the sources do not explain the method, then gives a general-knowledge account of defensive copying and encapsulation. It attaches [S1]–[S8] to the sentence that lists what those pages discuss. The pages are real. They are not about returning a Java collection. Indentation never reached the model.

Java, code path. The answer talks about the submitted `getAreas` method and `List.copyOf`, and says the sources do not discuss that idiom. It cites nothing. The validator recorded "The answer claims to be supported but cites no sources" and stored `partial`, because the model had emitted `STATUS: sufficient`. One general-knowledge sentence is wrong: it says `List.copyOf` returns a list backed by the original. `List.copyOf` returns an unmodifiable copy; a view backed by the original is a different call. That mistake was not corrected in the prompt after this run.

Follow-up. The answer uses the earlier method: a caller of `areas.values()` could change the collection and break encapsulation. It correctly says the retrieved pages do not discuss that. The rewrite kept the follow-up text as the search query, so retrieval stayed off-topic (Thrift, indexes, change data capture, write skew). The call count was the rewrite plus the answer, not a second analysis.

Ordinary. The answer describes a lost update as a read-modify-write whose first write is overwritten, with [S3] p. 265 and [S5] p. 267, both "Preventing Lost Updates". No analysis call.

Ticket SQL in the code field. The answer calls `SELECT FOR UPDATE` pessimistic, says it prevents lost updates, and says it is not sufficient to prevent overselling because the `UPDATE` never tests `available_tickets > 0` and the counter can become negative. It shows a conditional `UPDATE` as an alternative. That is the required distinction, and it is not hardcoded. It still says the lock stops other transactions from reading the row. The existing warning was stored: "The answer says the row lock stops other transactions from reading the row. An ordinary SELECT is still allowed." Marker S9 was removed. Citations that remain are p. 266, p. 267, and p. 273. It does not say that a booking insert and the counter update have to share a transaction. Compared with the 18.47 s text-only run in `LLM-EVALUATION.md` (1 generation call, retrieval 1,897 ms on a cold index), this run took 42.50 s and 2 model calls, with a warm retrieval of 164 ms, and it reached the same conclusion about overselling while still making the reader claim.

## Limitations

- Topics the uploaded book does not contain are not fixed by more queries. The Java fusion was no more relevant than the single-question search, and slower.
- The model can still mis-state a library call (`List.copyOf` as a view) and can still say a row lock blocks ordinary reads. The second of those is flagged. Neither is patched by a special case.
- A follow-up rewrite may echo the question and drop identifiers that lived only in the earlier snippet.
- Analysis adds about 6–9 s and a second model call whenever a snippet is attached.
- Playwright was not run. In the browser, conversation 8 showed the saved snippet with its indent and the Java label, the code box kept a typed indent (`white-space: pre`, tab size 4), citation S1 opened p. 143, and a 390px-wide layout kept the code box full width under the question field.
