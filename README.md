# EventWise AI

EventWise is a personal software-engineering library. You upload PDF and DOCX books, ask questions in the browser, and get answers that cite the page they came from. A pasted code snippet is analysed with the question. Long conversations keep the original messages, a short recent window, and a rolling summary, and can look up an earlier snippet in the same chat.

Retrieval and embeddings stay on this computer. The question, any code you attach, recent conversation context, and the retrieved passages are sent to OpenAI. The original files, the embeddings, and the full conversation are not.

This release is the local learning platform that grew out of the October 2026 competition prototype. The competition history is below. `docs/audit/` is the record of that prototype, not the current design.

## What it does

- Upload PDF and DOCX books. Each file is extracted once (headings, text, tables, code, figure crops) and stored by SHA-256, so an identical upload is recognised and not processed again.
- Search the library with BM25 and local MiniLM embeddings, fused by reciprocal rank fusion.
- Answer with citations. Statements the books do not support are marked as general knowledge, and markers that were not in the retrieved passages are dropped.
- Accept a code or SQL snippet with a question. One analysis call turns it into search terms. The original snippet is stored and checked against the answer.
- Keep every question, answer, snippet, and citation in PostgreSQL. Recent exchanges are sent in full. Older turns are summarised in batches and can be retrieved inside the same conversation. Deleting a conversation removes its summary and message embeddings and leaves other conversations alone.
- Show saved answers, bookmarks, and notes, and an estimate of OpenAI token use and cost.

Web ingestion, a Practice Lab, and project challenges are not part of this release.

## Architecture

```text
PDF / DOCX upload
        │
        ▼
extraction          headings, text, tables, code, figure crops
        │
        ▼
PostgreSQL 16       documents, chunks, conversations, usage
pgvector            vector(384), HNSW cosine index
MiniLM              sentence-transformers/all-MiniLM-L6-v2, local
        │
        ▼
retrieval           BM25 + cosine, reciprocal rank fusion
conversation        recent turns, rolling summary, older turns in this chat only
        │
        ▼
OpenAI Responses    gpt-6-luna   analysis, follow-up rewriting, summaries
                    gpt-6.2-sol  the answer
        │
        ▼
browser             citations, source panel, saved answers, usage
```

PostgreSQL runs in Docker on `127.0.0.1:5433`. Homebrew Postgres already uses port 5432; this project does not use that port. The web app listens on `127.0.0.1:8000` only. There is no local generation model and no fallback to one.

`python -m eventwise.indexing` and `python -m eventwise.retrieval` can still build a file index in a directory you choose. That path is for tests and `import-legacy`. The running library does not read `.cache/index`.

Details: `docs/ARCHITECTURE.md` and `docs/architecture/CONVERSATION-MEMORY.md`.

## Install and run

Prerequisites: Python 3.14, Docker, and an OpenAI API key.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env
# put OPENAI_API_KEY in .env. Do not commit .env.
scripts/setup.sh          # MiniLM download and database migration; needs the network once
scripts/start.sh          # Docker database and the app
scripts/health.sh         # database, schema, models, embeddings
```

Open http://127.0.0.1:8000/. `scripts/stop.sh` stops the app and leaves the database volume in place. Migrations run on startup. The current schema is 5.

The same question from the terminal, saved as a conversation:

```bash
.venv/bin/python -m eventwise.ask "your question"
.venv/bin/python -m eventwise.ask "a follow-up" --conversation 12 --doc 77
```

`--doc` is a document id. `--json` prints the saved answer.

Configuration lives in `.env`. See `.env.example`. The defaults are `gpt-6-luna` for analysis, rewriting, and summaries (reasoning `low`, 400 output tokens) and `gpt-6.2-sol` for answers (reasoning `medium`). A monthly estimate cap defaults to $10. Costs shown in the app are computed from those token prices. They are not the OpenAI billing balance.

Maintenance:

```bash
.venv/bin/python -m eventwise.admin status
.venv/bin/python -m eventwise.admin backup
.venv/bin/python -m eventwise.admin verify
.venv/bin/python -m eventwise.admin import path/to/book.pdf
```

`import-sqlite` copies `var/eventwise.db` into an empty PostgreSQL library and does not delete the file. `import-legacy` copies a saved file index. Both are recovery tools.

## Tests

Verified 29 November 2026 on this machine:

```bash
HF_HUB_OFFLINE=1 .venv/bin/python -m pytest -p no:cacheprovider -q
```

236 passed, 25 skipped, about 27 seconds. Tests use a fake model and the `eventwise_test` database on port 5433. They do not call OpenAI and they do not touch the uploaded books. The browser test needs Playwright's Chromium (`playwright install chromium`).

The 25 skips are gitignored competition files under `data/` (they assert exact cells and figure boxes from those documents) and empty parameter sets in the extraction tests when those files are absent.

## Where this came from

EventWise started as a competition entry for extracting and searching a private set of event documents (October 2026). Retrieval on that corpus, hybrid BM25 and MiniLM, reached Recall@10 of 100% / 97% / 100% on the priority, development, and held-out question sets (22 October 2026). A 20-question answer run on 25 October 2026 with `gpt-5.4-mini` scored 18 strict passes and a mean citation score of 0.917.

The library then moved to PostgreSQL and pgvector, and answers moved from a local model to the OpenAI Responses API, because local generation was overheating the machine. The live checks after that move used two uploaded books and are recorded in `docs/testing/OPENAI.md` and `docs/architecture/CONVERSATION-MEMORY.md`. Those numbers are from this machine. They are not a score for a fresh clone.

`eval/run_qa_eval.py` still grades the competition questions, and the tests import that grader. Running it calls the paid API and needs `eval/qa_gold.json`, which is not in the repository.

## Limits

- There is no login. Anyone who can open the page can upload files and ask questions. The server binds to loopback.
- Web pages, a Practice Lab, and project challenges are not implemented.
- Extraction does not OCR scanned pages.
- Only the retrieved passages are sent. Figure images stay on this computer.
- Welsh and other non-English text is retrieved mainly through BM25.
- One document is processed at a time.
- A conversation summary is memory, not a source. A single huge snippet can exceed the conversation token budget; book passages are what shrink.
- `List.copyOf` and other APIs that are not in the uploaded books are answered as general knowledge and are not given a citation.
