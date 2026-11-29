# Frontend end-to-end

Playwright was not installed and no browser pass was run in this change.

What the current frontend already does, from the code rather than from a new browser run:

- The composer sends `question` with `trim()` only, so newlines survive until the API. The API used to destroy them; that is fixed server-side.
- `setBusy` disables the Ask button while a stream is in progress.
- Answer warnings render from `metadata.warnings` (`.warnings` in `frontend/styles.css`). The new claim warnings use that existing list.
- Scope is the `filters` object on the message POST.

Not verified in a browser this pass: upload progress, duplicate detection, invalid files, delete, conversation rename, citation clicks, PDF page links, saved answers, bookmarks, notes, offline backend, offline Ollama, responsive layout, or console errors. Do not mark those as passed.
