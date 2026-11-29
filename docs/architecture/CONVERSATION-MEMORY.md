# Conversation memory

Books stay the evidence. Earlier messages stay the context. The two searches do not share an index.

## What the app already did

Every question, answer, code snippet and citation is a row in PostgreSQL. Deleting a conversation deletes its messages. A restart does not drop them.

Before this change, a follow-up used only the last few exchanges (`history_turns`, then 4). Luna rewrote that follow-up into a search query with `max_tokens` fixed at 80. Reasoning tokens count toward that cap, so Luna could spend the whole budget thinking and return no visible query. The chat then showed "Follow-up rewriting failed (OpenAI returned an empty answer.)" and searched the previous question joined to the new one.

A summary existed: one text column on `conversations`, plus `summary_message_id`. After six exchanges the app summarised everything outside the recent window, in a background thread, and stored the result. The next summary rewrote that whole older span. The call was recorded as `rewriting`. The summary was pasted into the answer prompt only when it covered turns that were no longer sent in full. There was no search over older messages, so a method pasted at the start of a long chat left the prompt once it scrolled out of the window. The summary might mention the method and still omit the code.

## What it does now

Four layers, all inside one conversation:

1. **Original messages.** Nothing is replaced when a summary is written.
2. **Recent exchanges.** The last `history_turns` question-and-answer pairs (default 5, about 10 messages) are sent in full, including code, until the conversation token budget is spent. Plain turns are dropped before a turn that still holds code. The newest turn is kept.
3. **A rolling summary.** When at least `summary_batch_turns` older exchanges (default 4) are not yet in the summary, Luna updates the stored summary from the previous summary plus those new turns. The cursor `summary_message_id` records the last question included. The next update does not resend the turns already covered. Tutor text in that prompt is labelled unverified.
4. **Older messages, searched.** Turns outside the recent window are ranked with the same BM25 tokeniser and MiniLM embeddings used for books, then fused with reciprocal rank fusion. The search is `WHERE conversation_id = ?`. Recent turns are not returned again. Up to `memory_hits` (default 3) are placed in `<earlier_turns>`, code included. A turn is kept only when its score stands out from the rest of that conversation, so a vague "why?" does not drag in unrelated old messages.

Document retrieval is unchanged: BM25 and cosine over book chunks, fused with RRF. Conversation hits are never given source markers.

## Database

Migration `0005_conversation_memory.sql` adds `message_embeddings`:

| Column | Role |
|---|---|
| `message_id` | The user message of a completed turn. Primary key. Deleted with the message. |
| `conversation_id` | Same conversation. Deleted with the conversation. |
| `model`, `dim`, `embedding` | MiniLM, 384 dimensions, the same padding rule as book vectors. |
| `search_text` | Question, code, identifiers, and a short tutor excerpt. Not shown in the UI. |

The summary remains `conversations.summary` and `conversations.summary_message_id`.

## What Luna and Sol receive

Luna rewrites a follow-up only when the question is short or refers back (`it`, `that`, `this method`, `instead`, `original`, `going back`, and the same family). A long question that stands on its own is searched as written. No rewrite call is made.

When Luna does rewrite, the prompt is the current question, the recent exchanges, the summary if one exists, and the older matches. The output cap is `query_max_tokens` (default 400), which has to cover reasoning and the visible query. If `output_text` is blank but a message part contains text, that text is used.

The book search keeps the rewritten query and the original question. Identifiers from an older snippet are added only when the question already names that snippet. A later "that" about PostgreSQL does not pull `getAreas` into the book search.

Sol receives the system rules, the recent exchanges as dialogue, then one user message: the summary, `<earlier_turns>`, the numbered book passages, any code attached to this question, and the original question. The rules tell Sol to resolve "this method", "that variable", "the previous example" and "why did we use this instead?" from the memory, and not to cite the summary or an earlier answer as a book.

## Token budgets

| Setting | Default | Meaning |
|---|---|---|
| `history_turns` | 5 | Recent exchanges kept in full. |
| `EVENTWISE_CONTEXT_TOKEN_BUDGET` | 2800 | Cap for those exchanges, the older matches and the summary. Estimated at 3.2 characters per token. |
| `OPENAI_QUERY_MAX_TOKENS` | 400 | Luna output cap for analysis, rewriting and summaries. Includes reasoning tokens. |
| `EVENTWISE_SUMMARY_BATCH_TURNS` | 4 | Older exchanges required before Luna updates the summary. |
| `EVENTWISE_MEMORY_HITS` | 3 | Older messages retrieved for one question. |
| `EVENTWISE_LLM_NUM_CTX` | 16384 | After the conversation context is chosen, remaining room is book passages. Oldest recent turns are dropped if the evidence would otherwise fall under 1,500 tokens. |

The whole conversation is not sent. Summary calls happen once per batch, not on every question. Embeddings are computed locally and reused.

Summaries are recorded as operation `summary`. Rewrites stay `rewriting`. Analysis stays `analysis`. Answers stay `answer`. Each row keeps the conversation and the question that triggered it, and the question's stored cost includes those calls.

## When something fails

| Failure | What the user still gets |
|---|---|
| Empty Luna reply, output-token exhaustion, a query with a line break, a timeout, or any other rewrite error | The question is still answered. The book search uses the original question, a short slice of the previous question when the new one refers back, and identifiers from the relevant code. A short warning is stored. The log records the error type, not the prompt. |
| Spending limit | The question is not sent. Same as any other capped call. |
| Summary call fails | The previous summary is left as it is. Original messages stay. The answer says the summary could not be updated. |
| Embedding or ranking throws | Keyword matching is still tried. If that fails too, only the recent exchanges are used. |

## Live check, 29 Nov 2026

Conversation 45, both books left in place (2 documents, 10,580 chunks). Ten questions, then a process restart before the last one. Estimated spend **$0.087566**. The month estimate moved from $0.186312 to $0.273878, and the conversation total matches the ten questions. No question was refused.

| Question | Calls | Wall | Answer prompt tokens | Memory | Books cited |
|---|---|---|---|---|---|
| Java encapsulation | 1 | 4.5 s | 2,285 | none | Effective Java, sufficient |
| `getAreas` / `List.copyOf` pasted | 2 | 4.8 s | 2,220 | 1 recent turn | none; general knowledge, the method is not in the book |
| Why is defensive copying useful here? | 2 | 4.8 s | 2,784 | 2 recent | Effective Java, partial |
| Is the returned list mutable? | 2 | 4.3 s | — | 3 recent | none; general knowledge |
| Lost updates in PostgreSQL | 1 | 2.6 s | — | 4 recent, no rewrite | DDIA, sufficient |
| Does that lock block an ordinary SELECT? | 2 | 4.1 s | — | 5 recent | DDIA, sufficient |
| How is that different from write skew? | 2 | 4.6 s | — | 5 recent, 1 older | DDIA, sufficient |
| Which isolation level still allows a phantom? | 2 | 5.5 s | 3,334 | 5 recent, 2 older | DDIA, partial |
| Going back to the original `getAreas` method | 2 | 3.7 s | 3,280 | 5 recent, 2 older | none; general knowledge |
| After restart: does a later map edit change the list already returned? | 2 | 5.0 s | 3,649 | summary loaded, 5 recent, 2 older | none; general knowledge |

Retrieval of book passages stayed between 29 ms and 135 ms. Choosing conversation memory stayed under 18 ms, except the one summary, which took 2.8 s and ran on the question after the restart because four older exchanges had accumulated. Context size stayed between 0 and 1,576 estimated tokens, under the 2,800 budget. The code was not pasted again. Both the pre-restart and post-restart answers said a list already returned by `List.copyOf` does not gain or lose elements when the map changes, and that the copy is shallow.

Under the previous window of four exchanges, the `getAreas` snippet would already have been outside the prompt by the time the conversation had moved through the PostgreSQL questions. The new selector reported those two early turns as historical matches, and the rewritten search query named `getAreas` and `List.copyOf`.

One book-search query on the phantom-row question also appended `List.copyOf` and `getAreas`, because every older code snippet was treated as relevant to any follow-up. The cited book was still *Designing Data-Intensive Applications*. That extra query is no longer added unless the question itself names the snippet. The live answers above were produced before that correction. Automated tests cover the corrected behaviour.

## Known limits

- A single huge snippet can exceed the conversation budget. It is kept, and book passages are what shrink.
- The summary is a lossy memory. The original code is recovered from the message, not from the summary.
- Older-message search fails closed on paraphrases that share no tokens when the embedder is unavailable. Keyword ranking remains.
- `List.copyOf` is not in the uploaded books, so those answers are marked insufficient and the explanation is general knowledge. That is the citation rule, not a lost snippet.
- Conversation 45 is the evaluation chat. It was not deleted.
