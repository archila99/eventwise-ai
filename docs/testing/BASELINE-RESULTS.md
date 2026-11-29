# Baseline results

Measured on this machine against the running app and `eventwise_test`. The older OpenAI files under `eval/results/` are not local-model scores and are not used here.

## Suite before these edits

An earlier run in this task, before the new tests existed: 185 passed, 25 skipped, 0 failed, about 15.4 s (`HF_HUB_OFFLINE=1 .venv/bin/python -m pytest -p no:cacheprovider -q`).

The 25 skips were missing gitignored files under `data/` (`tests/conftest.py`) and empty parameter sets in the PDF and DOCX extraction tests. They were not re-listed on the later run.

## Suite after these edits

`HF_HUB_OFFLINE=1 .venv/bin/python -m pytest -p no:cacheprovider -q` on 29 Nov 2026: **194 passed, 25 skipped, 0 failed, 15.88 s**. The nine additional passes are the new claim, newline, and PostgreSQL concurrency tests.

## Live configuration

`GET /api/health` and `GET /api/settings` after restart:

- Database `127.0.0.1:5433/eventwise`, schema 1, 56.61 MB, 1 document, 6,065 chunks, 6,065 embeddings.
- Document 77, "Designing Data-Intensive Applications", status ready, 613 pages. Not reprocessed.
- Ollama 0.35.1 at `127.0.0.1:11434`, model `qwen3.5:9b-q4_K_M`, reachable.
- Runtime: temperature 0.2, `num_ctx` 16384, `max_tokens` 1200, top_k 8, candidate_k 100, rrf_k 60, BM25 weight 1, dense weight 1.
- Embedder `sentence-transformers/all-MiniLM-L6-v2`, 384 dimensions.
- App process after the index loaded: pid 51783, RSS 565,696 KB. Index load 0.88 s, 6,065 units.

## Live question before the generation change

Same ticket-counter SQL, scoped to document 77, through the API that was still collapsing newlines. Wall clock 19.0 s. Retrieval 54.1 ms. Prompt eval 6,873 ms. Generation eval 11,849 ms. Load 3.9 ms. Prompt tokens 2,229. Completion tokens 433. Stored status `sufficient`. Four citations, all from the uploaded book (lost updates p. 266, ACID p. 248, write skew p. 273).

The stored question had no newlines. The answer said the lock stops other transactions from reading the row, and that the statements are sufficient to prevent overselling. Details are in `LLM-EVALUATION.md`.
