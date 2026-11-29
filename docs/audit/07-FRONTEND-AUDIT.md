# 07 — Frontend Audit

Files: `frontend/index.html` (58 lines), `frontend/app.js` (293 lines), `frontend/styles.css` (151 lines). Served by FastAPI: `/` returns `index.html` and `/static` mounts the folder (`eventwise/api/app.py:220-227`). All Verified unless labelled. The UI was assessed from source; it was not opened in a browser because that would require starting the application server.

## 1. Technology and structure

- Vanilla JavaScript, HTML and CSS. No framework, build step, `package.json`, TypeScript, bundler, linter or frontend tests.
- One page, one script, global functions; state is four module-level variables (`pending`, `asking`, `askAllowed`, `pollTimer`, `app.js:21-24`).
- Same-origin `fetch`/`XMLHttpRequest` calls only. No external CDN, fonts or analytics (works offline).

## 2. Features

| Feature | Status | Evidence |
|---|---|---|
| Upload files (PDF/DOCX) and whole folders | Implemented, with upload progress | `rememberFiles` 164-187, `uploadFiles` 189-228 (XHR progress events) |
| Processing status | Implemented, polls `/api/ingestion/status` every 1 s while processing | `applyStatus` 130-144 |
| Document list | Dropdown "Document" filter (`All documents` or one document) | `renderDocuments` 90-100 |
| Ask a question | Textarea + Ask button; disabled while processing | `ask` 238-278 |
| Display answer | Plain text in `<p id="answer">`, `white-space: pre-wrap` | `app.js:268`, `styles.css:130` |
| Display citations | List: document name, `p. N (printed X)`, section, label, full citation string | `renderCitations` 55-88 |
| Error states | Server `detail` message shown in a `role="alert"` box | `showError`, `errorMessage` 26-42 |
| Insufficient-evidence flag | **Not shown**: `payload.sufficient` is returned by the API but ignored by the UI | `app.js:268-270` |
| Warnings (dropped citations, unreadable images) | **Not available**: `serialize_answer` drops them | `api/app.py:96-101` |

## 3. Missing for the target platform

| Capability | Status |
|---|---|
| Conversation history / follow-ups | Missing; each question replaces the previous answer |
| Streaming responses | Missing (server does not stream) |
| Markdown rendering | Missing (plain text only) |
| Code blocks / syntax highlighting / copy button | Missing |
| Open original document at cited page | **Missing**. Citations are not links; no endpoint serves files from `data/`; there is no PDF viewer. The data needed for a link is available (`page` is the physical 1-based page; PDF viewers support `#page=N`) |
| Highlight cited passage | Missing (element bounding boxes are stored in `Element.bbox` but not exposed) |
| Document library (metadata, delete, re-index, per-document status) | Missing; list shows only names/paths |
| Organisation (language, technology, topic, author, edition) | Missing |
| Saved answers, bookmarks, notes | Missing |
| Search across past conversations | Missing |
| Settings (model, provider, top_k) | Missing |
| Dark mode | Missing |
| Keyboard shortcuts | None beyond native form submission |

## 4. Accessibility and responsiveness (from source)

- Good basics: `lang="en"`, labelled form controls (`<label for>`), `role="status"` for progress, `role="alert"` for errors, `aria-labelledby` on the upload section, native buttons.
- `meta viewport` set; single column with a `42rem` maximum width — readable on small screens, but would waste space for side-by-side answer and document viewing.
- No visible focus-style overrides found (browser defaults apply). Colour contrast not measured (Unverified, would need a browser).

## 5. Security

- All dynamic content is written with `textContent` or `createElement`; `rg` finds no `innerHTML`, `insertAdjacentHTML`, `eval` or `document.write`. Model output and document names therefore cannot inject HTML. This must be preserved when Markdown rendering is added (sanitisation needed).
- No CSRF token; see `13-SECURITY-AND-RELIABILITY.md`.

## 6. Reuse assessment

| Area | Decision | Reason |
|---|---|---|
| Upload/progress/status flow | **Reuse / Extend** | Works, simple, tested through the API |
| Citation list rendering | **Extend** | Turn each citation into a link to a document viewer page |
| Answer area | **Refactor** | Needs safe Markdown + code blocks, streaming, conversation thread |
| Overall single-file structure | **Extend while small**; consider a light component approach only if the UI grows beyond a few views. No framework is required for the first proof of concept |
