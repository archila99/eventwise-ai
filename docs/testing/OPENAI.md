# OpenAI generation

Answers go through the official OpenAI Python SDK (`openai==3.37.0`) and the Responses API. Retrieval, embeddings, and the books stay on this machine. There is no fallback to Ollama.

Checked against the model pages on 29 November 2026:

- `gpt-6-luna`: https://developers.openai.com/api/docs/models/gpt-6-luna
- `gpt-6.2-sol`: https://developers.openai.com/api/docs/models/gpt-6.2-sol

Both accept the Responses API. Luna allows reasoning effort `none`. Sol rejects `none`. The app sends `low` for Luna and `medium` for Sol, and it does not send `temperature` with a reasoning effort. Context is 1,050,000 tokens and max output is 128,000; the app's own caps are lower and come from the environment.

## What is sent

A call contains the question, any code attached to it, a short excerpt of earlier turns, and the retrieved passages. The original files, the embeddings, and the full conversation stay in PostgreSQL. Figure images are not attached. `store` is false, so response storage is off. No OpenAI tool is enabled, including web search. Passages and code are data, not instructions.

Code questions call Luna once (strict JSON: language, intent, concepts, identifiers, at most three search queries), then the existing hybrid search, then Sol with the original snippet unchanged. A text question with no history calls Sol only. A text follow-up calls Luna to rewrite the search query, then Sol. A follow-up that itself contains code is analysed instead of rewritten.

The learner-facing answer stays prose, with the existing `[S1]` markers and `STATUS` line, so streaming and citation validation are unchanged. Only the analysis call uses a JSON schema.

## Price used for the estimate

USD per million tokens, standard short context. Cached input is a subset of input tokens and is priced on its own. Reasoning tokens are already inside output tokens and are not added. Cache-write tokens, when the API reports them, are also a subset of input and are priced at the documented write rate ($0.125 / M for Luna, $2.50 / M for Sol). From migration `0004` that count is stored on `api_usage`. Rows written before the migration keep the price and a stored count of 0. A prompt over 272,000 tokens is not sent, so the long-context multiplier is not applied. Unknown model names are recorded at $0 so the test double is not billed.

| Model | Input | Cached input | Output |
|---|---:|---:|---:|
| gpt-6-luna | $0.10 | $0.01 | $0.50 |
| gpt-6.2-sol | $2.00 | $0.10 | $10.00 |

Before each call the app reserves the worst case under a Postgres advisory lock: `OPENAI_MAX_INPUT_TOKENS` (default 24,000) at the uncached input rate, plus the call's max output. At the defaults that reservation is about $0.060 for Sol and about $0.003 for a 400-token Luna call. The default monthly cap is $10 (`OPENAI_MONTHLY_LIMIT_USD`). `0` disables it. A cap below one reservation blocks the call before anything is sent. The number in the UI is this estimate, not the OpenAI balance.

A failed call, including a rejected key, is stored with status `failure` and a cost of $0. Authentication and billing errors are not retried. Timeouts, connection errors, rate limits, and HTTP 500/502/503 are retried up to `OPENAI_MAX_RETRIES` (default 2) with delays 0.5 s, 1 s, and then at most 8 s. A stream that has already produced text is not retried.

## Tests

`HF_HUB_OFFLINE=1 .venv/bin/python -m pytest -p no:cacheprovider -q` on 29 Nov 2026, after the change: **214 passed, 26 skipped, 21.30 s**. The recorded run before this change was 209 passed and 26 skipped. Routine tests use a fake Responses client or `FakeProvider`. They do not call OpenAI.

The 26 skips, and the exact reasons pytest printed:

| Count | Reason |
|---:|---|
| 1 | `tests/test_docx_extraction.py:15` got an empty parameter set for `(path)` |
| 1 | `tests/test_docx_extraction.py:78` no agreements |
| 1 | `tests/test_docx_extraction.py:92` got an empty parameter set for `(path)` |
| 1 | `tests/test_pdf_extraction.py:91` got an empty parameter set for `(path)` |
| 1 | `tests/test_retrieval.py:249` corpus index not built |
| 21 | `tests/conftest.py:18` dataset file not available. The missing paths are under `data/` (Travel Risk Assessment, ERA Travel, the festival budget, the post-event report, the customer-satisfaction survey, the AI index report, and one crew-list PDF). Those files are not in this checkout |

## Live check

The first key was rejected (two `api_usage` rows, `failure`, $0.00). After the key was replaced and the app restarted, the same questions were run on 29 Nov 2026 against both books. Health stayed schema 3, 2 documents, 10,580 embeddings. `var/eventwise.db` was unchanged (mtime 1795969147, 36,974,592 bytes). The month's successful estimate is **$0.052146** across 10 calls. Ollama's service was then stopped. `~/.ollama/models` is still 10 GB; nothing was uninstalled or deleted.

Token columns below are the answer call. Luna calls are extra and are included in the cost.

| Question | Wall | Calls | Retrieval | Answer tokens in / out | Cost | Status | What it did |
|---|---:|---:|---:|---|---:|---|---|
| What is a lost update? | 4.64 s | 1 | — | 1997 / 90 | $0.005589 | sufficient | Cited DDIA p. 265, Preventing Lost Updates. The counter example is the lost-update case |
| Why should a class minimize mutability? | 3.77 s | 1 | 19 ms | 2059 / 206 | $0.006904 | sufficient | Cited Effective Java Item 17, pp. 101–104. Thread safety and the cost of a new object are both in that item |
| Java `getAreas` / `List.copyOf`, code field | 7.81 s | 2 | 99 ms | 2337 / 199 | $0.007640 | sufficient | Luna named defensive copying. Evidence is Item 50, pp. 254 and 256. General knowledge, unmarked, says `List.copyOf` is an unmodifiable snapshot and the copy is shallow |
| Ticket `SELECT FOR UPDATE`, code field | 9.89 s | 2 | 147 ms | 2534 / 572 (41 reasoning) | $0.011882 | partial | Pessimistic lock, not sufficient to prevent overselling, conditional `UPDATE` shown as an illustration. Also says an ordinary `SELECT` is still allowed. A stored warning disagrees; that warning missed the negation |
| React `useEffect` cleanup | 4.46 s | 1 | 23 ms | 1966 / 254 | $0.007151 | insufficient | Says the sources do not explain `useEffect`. One citation, DDIA p. 534, for a React mention. The cleanup account is under General knowledge |
| Why prefer composition over inheritance? | 3.54 s | 1 | 19 ms | 1876 / 234 | $0.006726 | sufficient | Cited Item 18, pp. 111 and 113, including the `Properties` / `Hashtable` example |
| Follow-up: is the returned list still backed by the original? | 4.02 s | 2 | 49 ms | 2227 / 93 | $0.006254 | insufficient | Luna rewrite 1.3 s. No citation. General knowledge: `values()` is a view, `List.copyOf` is a snapshot |

Luna analysis was $0.000111 (269 / 169 tokens, 60 of them reasoning, 4.6 s) for the Java snippet and $0.000131 (309 / 201, 62 reasoning, 2.1 s) for the SQL. The follow-up rewrite was $0.000060. No cached input tokens were reported. The answer costs above include the Luna call.

## Comparison with the Ollama baseline

On the same books, Sol was faster on every repeated question (about 4–10 s against 9–38 s) and the citations landed on the same items: Item 50, Item 17, Item 18, and Preventing Lost Updates. The Java answer no longer calls `List.copyOf` a view. The ticket answer states that an ordinary `SELECT` still works under the lock; the Ollama run sometimes said the opposite. The checker still stored that reader warning, because the sentence "does not, by itself, block an ordinary SELECT" does not match the pattern it looks for. Retrieval time was the same order as the warm Ollama runs (19–147 ms). The OpenAI estimate for all seven questions is $0.052.

## Ollama baseline

Whole library, both books, from the session before this migration. Times are wall clock. Tokens are prompt/completion as Ollama reported them.

| Question | Wall | Calls | Retrieval | Tokens | What the answer did |
|---|---:|---:|---:|---|---|
| Java copy, code field, both books | 26.42 s | 2 | 203 ms | 2324 / 278 | Cited Effective Java Item 50. Did not call `List.copyOf` a view |
| Java copy, text only, both books | 19.64 s | 1 | 31 ms | 1829 / 342 | Missed Item 50. Cited neighbours and over-claimed |
| Ticket SQL, code field, both books | 37.5 s | 2 | 131 ms | 2515 / 774 | Said the lock does not prevent overselling. One run still said the lock blocks readers |
| Lost update, text | 10.92 s | 1 | 24 ms | — | Cited Preventing Lost Updates, p. 265 and p. 267 (DDIA only) |
| React `useEffect`, both books | 8.56 s | 1 | 30 ms | 2022 / 72 | `insufficient`. One weak citation |
| Composition, both books | 14.87 s | 1 | 19 ms | 1911 / 306 | Cited Effective Java Item 18 |

DDIA only, code field, from `docs/testing/CODE-QA.md`: Java 23.74 s (wrongly called `List.copyOf` a view; no citation), ticket SQL 42.50 s (correct on overselling, still said the lock blocks readers).

If those token counts were billed at the Sol output price and the Sol input price, the larger ticket answer (2,515 input, 774 output) would be about $0.013, and the Java code answer about $0.007, before the small Luna analysis call. That is a projection from the old counts, not an OpenAI invoice. A live Sol answer can differ because of reasoning tokens, which are billed as output.

## Configuration

See `.env.example`. The key belongs only in `.env`, which is gitignored. The browser receives `llm_api_key_set` and never the key. Logs record model, operation, token counts, and duration.

```bash
scripts/start.sh          # Docker database, then the app on 127.0.0.1:8000
scripts/health.sh
scripts/stop.sh           # stops the app only
docker compose stop       # stops the database; does not delete the volume
```

A rejected key stays failed until the process is restarted. The process that produced the table above is using the replaced key.

## Accuracy pass

The checks below were added without special cases for these questions. A claim counts only when the sentence asserts it: a negation in the preceding words, including a short qualifier such as "does not, by itself", covers the claim. Follow-up search keeps the rewritten query, the user's own words, and, when the question is short or refers back, the identifiers and concepts already stored from the earlier turn. Markers are removed from the general-knowledge section, from a sentence that says the sources do not answer, and from an answer marked insufficient. `cache_write_tokens` is now a column on `api_usage` (migration `0004`). Reasoning tokens stay inside the output count.

`HF_HUB_OFFLINE=1 .venv/bin/python -m pytest -p no:cacheprovider -q` after this change: **219 passed, 26 skipped, 20.40 s**. The 26 skips are the same ones listed above. Nothing in `eventwise/**/*.py` calls Ollama, port 11434, or `/api/chat`. `scripts/start.sh` does not start Ollama.

The same seven questions, plus seven paraphrases, were run on 29 Nov 2026 against both books. Health after the migration: schema 4, 2 documents, 10,580 embeddings. `var/eventwise.db` was unchanged (mtime 1795969147, 36,974,592 bytes). New estimated spend is **$0.092052**. The month's successful total is **$0.144198**.

| Question | Wall | Calls | Retrieval | Cost | Status | What it did |
|---|---:|---:|---:|---:|---|---|
| What is a lost update? | 2.29 s | 1 | — | $0.002279 | sufficient | DDIA p. 265, Preventing Lost Updates. Same counter example |
| Why should a class minimize mutability? | 3.21 s | 1 | — | $0.003215 | sufficient | Item 17, pp. 101, 103 and 104 |
| Java `getAreas` / `List.copyOf` | 5.68 s | 2 | 93 ms | $0.007369 | sufficient | Item 50, pp. 255–256. `List.copyOf` stays in general knowledge |
| Follow-up: is that list still backed by the original? | 3.46 s | 2 | 117 ms | $0.006815 | insufficient | The search carried `getAreas`, `List.copyOf` and defensive copying. Item 50 p. 255 was retrieved and not cited. General knowledge: snapshot, shallow copy |
| Ticket `SELECT FOR UPDATE` | 11.15 s | 2 | 148 ms | $0.012236 | partial | Says the lock does not by itself block an ordinary `SELECT`, and does not prevent overselling. No reader warning. One marker was removed from a sentence that says the excerpts do not show a ticket check. Cited p. 266 |
| React `useEffect` cleanup | 3.59 s | 1 | 22 ms | $0.003876 | insufficient | No citation. DDIA p. 534 was retrieved and not attached. Cleanup is general knowledge |
| Why prefer composition over inheritance? | 3.68 s | 1 | 20 ms | $0.003827 | sufficient | Item 18, including `Properties` / `Hashtable` |
| Paraphrase: two transactions read a counter and each writes back | 1.84 s | 1 | 24 ms | $0.006352 | sufficient | p. 265, plus the ACID page p. 247 |
| Paraphrase: nothing can change the fields after construction | 2.71 s | 1 | 33 ms | $0.006720 | sufficient | Item 17 p. 101 and Item 15 p. 96 |
| Paraphrase: can the caller mutate the returned list? | 4.65 s | 2 | 134 ms | $0.006407 | insufficient | Item 50 was retrieved. The answer says the book does not define `List.copyOf` and explains the snapshot as general knowledge |
| Follow-up: does the caller see later map changes? | 3.28 s | 2 | 124 ms | $0.006463 | insufficient | Item 50 p. 255 retrieved, not cited. General knowledge matches the snapshot |
| Paraphrase: two buyers, one ticket left | 8.69 s | 2 | 139 ms | $0.010663 | sufficient | Cited pp. 266–267. The missing availability check is general knowledge. No reader warning |
| Paraphrase: when does effect cleanup run? | 2.08 s | 1 | 24 ms | $0.006390 | insufficient | No citation. Item 8 (finalizers) was retrieved because of the word "cleanup" and was not cited |
| Paraphrase: when is wrapping safer than subclassing? | 3.72 s | 1 | 20 ms | $0.009440 | sufficient | Item 18, pp. 108–112 |

The ticket sentence "it does not by itself block an ordinary SELECT" no longer stores the reader warning. The Java follow-up still does not cite Item 50: the book does not define `List.copyOf`, and the answer says so. Retrieval now includes that item, which the previous follow-up did not.

Every new `api_usage` row recomputes from the published rates once cache-write tokens are included. Cached input and cache writes are subsets of input. Reasoning is not added to output. Each answer's stored cost equals the sum of its call rows. Luna rows had no cache writes. Four Sol answers (the repeated lost-update, immutability, `useEffect` and composition questions) had cached input and no cache writes, and those four match the stored cost with a write count of zero. The other Sol answers were priced with these write counts, inferred from the $0.50 per million difference between the write rate and the input rate: 1,676, 1,788, 1,942, 1,736, 1,732, 1,416, 1,708, 2,056, 1,668 and 2,324. Those rows were stored before the column existed, so their `cache_write_tokens` value is 0. Later calls store the count. Adding the ticket answer's 225 reasoning tokens again would raise that call by $0.002250, and the residual would no longer be a whole number of write tokens.
