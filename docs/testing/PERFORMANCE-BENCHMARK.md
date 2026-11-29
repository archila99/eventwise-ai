# Performance

All figures are single runs, not medians of a sweep. Cold and warm are not interchangeable.

| Run | Wall clock | Retrieval | Prompt eval | Generation eval | Prompt tokens | Completion tokens |
|---|---:|---:|---:|---:|---:|---:|
| Before, newlines collapsed | 19.0 s | 54.1 ms | 6,873 ms | 11,849 ms | 2,229 | 433 |
| Prompt rules only, index warm | 21.76 s | 44.8 ms | 7,589 ms | 13,905 ms | 2,462 | 504 |
| Statement checks, process just started | 18.47 s | 1,897 ms | 2,012 ms | 14,364 ms | 2,562 | 522 |

The 1,897 ms retrieval includes loading 6,065 units (index load 0.88 s reported by health). It is not a regression against the 45–54 ms warm retrievals.

After the index was loaded, `GET /api/search?q=lost%20updates&document_ids=77&limit=8` took 33 ms, then 27 ms, measured with `curl` `time_total`. That includes the embedding of the query.

App RSS after the index loaded: 565,696 KB (pid 51783).

The full suite took 15.88 s (194 passed, 25 skipped). That suite does not call Ollama.

Statement checks add a few hundred characters to prompts that contain `FOR UPDATE` or an unguarded decrement. A plain question does not get that block (`tests/test_rag_chat.py` asserts the fib prompt has no "Checks on the pasted statements"). No second model call was added.
