# Test strategy

Destructive tests use `eventwise_test` on `127.0.0.1:5433` (`tests/platform_helpers.py`). They truncate that database or create a throwaway table and drop it. They do not connect to the live `eventwise` database and they do not use port 5432.

The live library is one uploaded book, document 77, left in place. Evaluation questions were sent to new conversations (`Concurrency baseline`, `Concurrency retest`, `Concurrency retest 2`). Those conversations are user data and were not deleted.

Generation tests that need a model use `FakeProvider` unless the result is explicitly a live Ollama run. Live runs in this pass used `qwen3.5:9b-q4_K_M` through the running app at `http://127.0.0.1:8000`. No external model API was called.

A claim check looks at the shape of pasted SQL (`SELECT FOR UPDATE`, an unguarded `SET col = col - n`). It does not match a particular question string. Plain questions do not add that block and do not make a second model call.

`EVENTWISE_DIAGNOSTICS=1` stores the prompt on the answer metadata. The default metadata stores a request id, evidence locators and scores, and timings, not passage text and not the prompt.

## How to run

```bash
HF_HUB_OFFLINE=1 .venv/bin/python -m pytest -p no:cacheprovider -q
```

The Docker socket must be reachable. `tests/test_admin_legacy.py` runs `pg_dump` through `docker compose`. A sandbox that cannot see the Docker socket fails that one test for that reason.

## Not done in this pass

Playwright browser coverage, a 40-question answer set, and a fresh Recall@K / MRR / nDCG run were not executed. Do not treat the existing suite as that coverage.
