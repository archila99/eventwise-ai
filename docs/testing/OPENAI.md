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

USD per million tokens, standard short context. Cached input is a subset of input tokens and is priced on its own. Reasoning tokens are already inside output tokens and are not added. Cache-write tokens, when the API reports them, are also a subset of input and are priced at the documented write rate ($0.125 / M for Luna, $2.50 / M for Sol). A prompt over 272,000 tokens is not sent, so the long-context multiplier is not applied. Unknown model names are recorded at $0 so the test double is not billed.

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

The app was started with `scripts/start.sh` (database only; Ollama was not started). Health: schema 3, 2 documents, 10,580 chunks, 10,580 embeddings, query `gpt-6-luna`, answer `gpt-6.2-sol`. `var/eventwise.db` was unchanged (mtime 1795969147, 36,974,592 bytes).

Two questions were then posted (`What is a lost update?`, then `Reply with the single word pong.`). Both returned HTTP 401 from `https://api.openai.com/v1/responses`. The stored message is "The OpenAI API key was rejected. No further request was sent." Each row in `api_usage` is `answer` / `gpt-6.2-sol` / `failure` / `$0.000000`. The key was not printed. No further live calls were made, so the $1 benchmark was not spent. Ollama was left running because this did not confirm the migration.

The planned comparison (defensive copy, immutability, row locking, ticket overselling, lost updates, an unsupported question) therefore has no OpenAI answer to score. The Ollama figures below are the earlier measurements, not a new run.

## Ollama baseline this would have been compared with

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

Replace the key and restart the app before asking again. A rejected key stays failed for the life of the process.
