# EventWise AI

EventWise is a personal software-engineering library. You upload PDF and DOCX books, ask questions in the browser, and get answers that cite the page they came from. Anything the books do not cover is marked as general knowledge.

Retrieval and embeddings stay on this computer. The question, any code you attach, a short excerpt of the conversation, and the retrieved passages are sent to OpenAI. The original files, the embeddings, and the full conversation are not.

## Architecture

```text
PDF / DOCX upload
        │
        ▼
extraction          headings, text, tables, code, figure crops
        │
        ▼
PostgreSQL          documents, chunks, embeddings (pgvector)
MiniLM              local embeddings, all-MiniLM-L6-v2, 384 dimensions
        │
        ▼
retrieval           BM25 + cosine, fused with reciprocal rank fusion
        │
        ▼
OpenAI              gpt-6-luna analyses code and follow-ups
                    gpt-6.2-sol writes the answer
        │
        ▼
browser             citations, source panel, saved answers, usage
```

PostgreSQL runs in Docker on `127.0.0.1:5433`. Homebrew Postgres already uses port 5432; do not use that port. The web app listens on `127.0.0.1:8000` only.

`python -m eventwise.indexing` and `python -m eventwise.retrieval` still build a file index in a directory you choose. That path is for tests and `import-legacy`. The running library does not read `.cache/index`.

A longer description is in `docs/ARCHITECTURE.md`. The numbered files in `docs/audit/` are the pre-migration audit. They are not the current design.

## Run it

Prerequisites: Python 3.14, Docker, and an OpenAI API key.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env
# put OPENAI_API_KEY in .env
scripts/setup.sh          # MiniLM download and database migration; needs the network once
scripts/start.sh          # Docker database and the app
```

Open http://127.0.0.1:8000/. `scripts/health.sh` prints the database, model, and embedding status. `scripts/stop.sh` stops the app and leaves the database volume in place.

The same question from the terminal, saved as a conversation:

```bash
.venv/bin/python -m eventwise.ask "your question"
.venv/bin/python -m eventwise.ask "a follow-up" --conversation 12 --doc 77
```

`--doc` is a document id. `--json` prints the saved answer.

Maintenance:

```bash
.venv/bin/python -m eventwise.admin status
.venv/bin/python -m eventwise.admin backup
.venv/bin/python -m eventwise.admin verify
.venv/bin/python -m eventwise.admin import path/to/book.pdf
```

`import-sqlite` copies `var/eventwise.db` into an empty PostgreSQL library and does not delete the file. `import-legacy` copies a saved file index. Both are recovery tools.

## Tests

```bash
HF_HUB_OFFLINE=1 .venv/bin/python -m pytest -p no:cacheprovider -q
```

Tests use a fake model and the `eventwise_test` database on port 5433. They do not call OpenAI and they do not touch the uploaded books. One browser test needs Playwright's Chromium (`playwright install chromium`).

Some extraction tests still look for the private competition files under `data/`. Those files are gitignored, so the tests skip when they are absent. They were not replaced with synthetic copies because they assert exact cells, phone numbers, and figure boxes from those documents.

## Historical results

These numbers are from earlier runs. They are not a score for a fresh clone.

- 22 October 2026, retrieval only, competition corpus: hybrid Recall@10 was 100% on 8 priority questions, 97% on 16 development questions, and 100% on 10 held-out questions.
- 25 October 2026, 20 competition questions, `gpt-5.4-mini`: 18 strict passes, 2 reviews, mean citation score 0.917. An earlier run the same day scored 13/20.
- 29 November 2026, OpenAI on the two uploaded books: see `docs/testing/OPENAI.md`. The month's successful estimate after that pass was $0.144198.

`eval/run_qa_eval.py` still grades the competition questions, and the tests import that grader. Running it calls the paid API and needs `eval/qa_gold.json`, which is not in the repository.

## Limits

- There is no login. Anyone who can open the page can upload files and ask questions.
- Extraction does not OCR scanned pages.
- At most the retrieved passages are sent. Figure images stay on this computer.
- Welsh and other non-English text is retrieved mainly through BM25.
- One document is processed at a time.
