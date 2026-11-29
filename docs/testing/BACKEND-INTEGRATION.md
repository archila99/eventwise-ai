# Backend integration

Added in this pass:

- Multiline questions round-trip through `POST /api/conversations/{id}/messages?stream=false` and are present, with newlines, in the prompt (`tests/test_api.py`).
- Default answer metadata includes `request_id` and an `evidence` list of marker, locator, section, score, and kind. It does not include `prompt` or passage text unless `EVENTWISE_DIAGNOSTICS=1`.

Already covered by the existing API tests, which passed in the 194-test run: custom-header and Origin rejection, oversize body, validation of an empty question, upload, duplicate, search, streaming ask, follow-up, regenerate, rename, delete, saved answers, bookmarks, notes, and a 503 when the provider is unavailable.

Not added this pass: concurrent request storms, a forced database outage, a forced Ollama outage against the live server, malformed-model-response cases beyond the fake provider, or a prompt-injection fixture beyond `tests/test_rag_chat.py::test_prompt_injection_text_stays_inside_sources`.
