# Frontend end-to-end

Playwright (`tests/test_ui.py`) drives the real frontend against a loopback app, the test database, and a fake model. It does not call OpenAI and it does not touch the uploaded books.

The workflow covers:

- A PDF upload, the ready card (size, pages, chunks), a second upload reported as a duplicate, and cancelling deletion.
- A new conversation, a Python snippet, Enter to send, a cited answer, and a general-knowledge section.
- Saving the answer, opening a citation, and the source panel.
- Dark theme stored in `localStorage` and still set after reload.
- The learning list and its link back to the conversation.
- The settings usage board (spend, token totals, model rows).
- An offline library load, which shows the unreachable-server message.
- Desktop and a 390px-wide layout, with no horizontal overflow.

Screenshots from that run are in `docs/testing/ui/before/` and `docs/testing/ui/after/`.

A separate look at the running app (29 Nov 2026, no new question) confirmed both books, an existing Effective Java conversation with inline citations and a PDF page link, the month’s usage board, theme persistence, and no horizontal overflow at 1440px or 390px.
