"""HTTP API: security guards, validation, library, chat streaming, learning items and restart."""

import json
import time

import pytest
from fastapi.testclient import TestClient

from eventwise.api.app import create_app
from tests.platform_helpers import FakeEmbedder, FakeProvider, make_db, make_settings
from tests.test_code_extraction import make_code_docx, make_code_pdf

H = {"X-EventWise-Request": "1"}
BASE = "http://127.0.0.1:8000"


def _client(settings, provider, embedder=None):
    app = create_app(settings, embedder=embedder or FakeEmbedder(), provider_factory=lambda s, m: provider,
                     isolate_extraction=False)
    return TestClient(app, base_url=BASE)


@pytest.fixture
def env(tmp_path):
    settings = make_settings(tmp_path)
    make_db(settings)
    return settings, FakeProvider()


def _wait_ready(client, document_id, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        doc = client.get(f"/api/documents/{document_id}").json()
        status = doc["versions"][0]["status"]
        if status in ("ready", "failed"):
            return doc
        time.sleep(0.05)
    raise AssertionError("processing timed out")


def _upload(client, path, name=None, mime="application/pdf"):
    return client.post("/api/documents", headers=H, files=[("files", (name or path.name, path.read_bytes(), mime))])


def _events(response):
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


def test_security_guards(env):
    settings, provider = env
    with _client(settings, provider) as c:
        assert c.post("/api/conversations", json={}).status_code == 403  # no custom header
        assert c.post("/api/conversations", json={}, headers={**H, "Origin": "https://evil.example"}).status_code == 403
        assert c.post("/api/conversations", json={}, headers={**H, "Origin": BASE}).status_code == 201
        assert c.get("/api/health", headers={"Host": "evil.example"}).status_code == 421
        big = c.post("/api/conversations", content=b"{}", headers={**H, "Content-Type": "application/json",
                                                                    "Content-Length": str(5 * 1024 * 1024)})
        assert big.status_code == 413
        r = c.get("/")
        assert r.status_code == 200 and "default-src 'self'" in r.headers["content-security-policy"]
        assert r.headers["x-content-type-options"] == "nosniff"
        assert c.get("/api/versions/1/images/..%2F..%2Fsecret.png").status_code in (400, 404)
        assert c.get("/docs").status_code == 404


def test_validation_errors(env):
    settings, provider = env
    with _client(settings, provider) as c:
        cid = c.post("/api/conversations", json={}, headers=H).json()["id"]
        assert c.post(f"/api/conversations/{cid}/messages", json={"question": ""}, headers=H).status_code == 422
        assert c.post(f"/api/conversations/{cid}/messages", json={"question": "x" * 5000}, headers=H).status_code == 422
        assert c.post(f"/api/conversations/{cid}/messages", json={"question": "q", "extra": 1},
                      headers=H).status_code == 422
        assert c.post("/api/conversations/9999/messages", json={"question": "q"}, headers=H).status_code == 404
        assert c.patch("/api/documents/1", json={"published_year": 1}, headers=H).status_code == 422
        assert c.put("/api/settings", json={"top_k": 0}, headers=H).status_code == 400
        assert c.get("/api/documents/123").status_code == 404
        bad = c.post("/api/documents", headers=H, files=[("files", ("a.exe", b"MZ", "application/octet-stream"))])
        assert bad.status_code == 202 and bad.json()["results"][0]["status"] == "rejected"


def test_full_flow_upload_ask_follow_up_restart(env, tmp_path):
    settings, provider = env
    pdf = make_code_pdf(tmp_path / "recursion.pdf")
    embedder = FakeEmbedder()
    with _client(settings, provider, embedder) as c:
        up = _upload(c, pdf)
        assert up.status_code == 202
        result = up.json()["results"][0]
        assert result["status"] == "queued"
        doc = _wait_ready(c, result["document_id"])
        assert doc["versions"][0]["status"] == "ready"
        version_id = doc["versions"][0]["id"]

        # duplicate
        dup = _upload(c, pdf, "copy.pdf").json()["results"][0]
        assert dup["status"] == "duplicate" and dup["document_id"] == result["document_id"]

        # library search, metadata and tags
        hits = c.get("/api/search", params={"q": "fib recursion", "kind": "code"}).json()["results"]
        assert hits and hits[0]["kind"] == "code" and "def fib" in hits[0]["content"]
        patched = c.patch(f"/api/documents/{result['document_id']}", headers=H, json={
            "title": "Recursion Notes", "edition": "2nd", "tags": [{"kind": "language", "name": "Python"}]}).json()
        assert patched["title"] == "Recursion Notes" and patched["tags"][0]["name"] == "Python"
        assert c.get("/api/documents", params={"q": "recursion"}).json()["documents"]

        # original file and reader
        f = c.get(f"/api/versions/{version_id}/file")
        assert f.status_code == 200 and f.content == pdf.read_bytes()
        assert f.headers["content-type"] == "application/pdf" and "inline" in f.headers["content-disposition"]
        page = c.get(f"/api/versions/{version_id}/elements", params={"page": 1}).json()
        assert any(e["kind"] == "code" for e in page["elements"])

        # ask (streamed)
        cid = c.post("/api/conversations", json={}, headers=H).json()["id"]
        r = c.post(f"/api/conversations/{cid}/messages", json={"question": "How does fib work?"}, headers=H)
        assert r.headers["content-type"].startswith("text/event-stream")
        events = _events(r)
        assert events[-1]["type"] == "done"
        answer = events[-1]["message"]
        cite = answer["citations"][0]
        assert cite["document_title"] == "Recursion Notes" and cite["edition"] == "2nd"
        assert cite["version_id"] == version_id and cite["page"] >= 1

        # follow-up (non-streamed)
        provider.replies = ["fib exponential time", "It is exponential [S1].\nSTATUS: sufficient"]
        follow = c.post(f"/api/conversations/{cid}/messages?stream=false",
                        json={"question": "Why is it slow?"}, headers=H).json()
        assert follow["type"] == "done" and follow["message"]["retrieval_query"] == (
            "fib exponential time | Why is it slow?")

        # learning items
        sid = c.post("/api/saved", json={"message_id": answer["id"]}, headers=H).json()["id"]
        assert c.get("/api/saved").json()["saved"][0]["id"] == sid
        bid = c.post("/api/bookmarks", headers=H, json={"document_id": result["document_id"], "title": "fib",
                                                        "version_id": version_id, "page": 1}).json()["id"]
        nid = c.post("/api/notes", headers=H, json={"title": "Recursion", "body": "Base case first",
                                                    "message_id": answer["id"]}).json()["id"]
        assert c.get("/api/notes", params={"q": "base case"}).json()["notes"][0]["id"] == nid
        assert c.get("/api/bookmarks").json()["bookmarks"][0]["id"] == bid
        embed_calls = embedder.calls

    # restart: same storage, new app instance
    provider2 = FakeProvider(["Still answers [S1].\nSTATUS: sufficient"])
    embedder2 = FakeEmbedder()
    with _client(settings, provider2, embedder2) as c:
        docs = c.get("/api/documents").json()["documents"]
        assert len(docs) == 1 and docs[0]["status"] == "ready"
        conv = c.get(f"/api/conversations/{cid}").json()
        assert len(conv["messages"]) == 4 and conv["messages"][1]["citations"]
        again = c.post(f"/api/conversations/{cid}/messages?stream=false", json={"question": "Summarise fib"},
                       headers=H).json()
        assert again["type"] == "done" and again["message"]["citations"]
        health = c.get("/api/health").json()
        assert health["database"]["embeddings"] > 0 and health["database"]["schema_version"] >= 1
    # no document was re-embedded after restart: only query embeddings (one call per question/warm-up)
    assert embed_calls >= 1
    assert embedder2.calls <= 3


def test_regenerate_and_conversation_management(env, tmp_path):
    settings, provider = env
    with _client(settings, provider) as c:
        doc = _upload(c, make_code_docx(tmp_path / "r.docx"),
                      mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document").json()
        _wait_ready(c, doc["results"][0]["document_id"])
        cid = c.post("/api/conversations", json={"title": ""}, headers=H).json()["id"]
        provider.replies = ["One [S1].\nSTATUS: partial", "Two [S1].\nSTATUS: sufficient"]
        first = _events(c.post(f"/api/conversations/{cid}/messages", json={"question": "Explain fib in Python"},
                               headers=H))[-1]["message"]
        cite = first["citations"][0]
        assert cite["page"] is None and ("paragraph" in cite["locator"] or cite["locator"].startswith("§"))
        second = _events(c.post(f"/api/messages/{first['id']}/regenerate", headers=H))[-1]["message"]
        assert second["content"].startswith("Two")
        conv = c.get(f"/api/conversations/{cid}").json()
        assert conv["title"] == "Explain fib in Python"
        assert [m["id"] for m in conv["messages"] if m["role"] == "assistant"] == [second["id"]]
        assert c.patch(f"/api/conversations/{cid}", json={"title": "Fib"}, headers=H).json()["title"] == "Fib"
        assert c.get("/api/conversations").json()["conversations"][0]["title"] == "Fib"
        assert c.delete(f"/api/conversations/{cid}", headers=H).status_code == 204
        assert c.get(f"/api/conversations/{cid}").status_code == 404
        # DOCX originals download instead of rendering inline
        version_id = c.get(f"/api/documents/{doc['results'][0]['document_id']}").json()["versions"][0]["id"]
        assert "attachment" in c.get(f"/api/versions/{version_id}/file").headers["content-disposition"]
        assert c.delete(f"/api/documents/{doc['results'][0]['document_id']}", headers=H).status_code == 204
        assert c.get("/api/documents").json()["documents"] == []


def test_multiline_question_keeps_line_breaks(env):
    settings, provider = env
    question = "BEGIN;\n\nSELECT available\nFROM events\nWHERE id = 101\nFOR UPDATE;\n\nExplain this."
    with _client(settings, provider) as c:
        cid = c.post("/api/conversations", json={}, headers=H).json()["id"]
        done = c.post(f"/api/conversations/{cid}/messages?stream=false",
                      json={"question": question}, headers=H).json()
        assert done["type"] == "done"
        stored = c.get(f"/api/conversations/{cid}").json()["messages"][0]["content"]
        assert "SELECT available\nFROM events\nWHERE id = 101\nFOR UPDATE;" in stored
        assert "SELECT available\nFROM events" in provider.calls[-1][-1].content
        evidence = done["message"]["metadata"]["evidence"]
        assert "request_id" in done["message"]["metadata"]
        assert "prompt" not in done["message"]["metadata"]
        assert all("passage" not in item for item in evidence)


def test_code_field_is_stored_unchanged(env):
    settings, provider = env
    code = "def f():\n    return areas.values()\n"
    provider.replies = [
        '{"language":"python","intent":"what f returns","concepts":["return"],"identifiers":["f"],"queries":["return"]}',
        "It returns the values [S1].\nSTATUS: partial",
    ]
    with _client(settings, provider) as c:
        cid = c.post("/api/conversations", json={}, headers=H).json()["id"]
        done = c.post(f"/api/conversations/{cid}/messages?stream=false",
                      json={"question": "What does this return?", "code": code, "language": "Python"},
                      headers=H).json()
        assert done["type"] == "done"
        stored = c.get(f"/api/conversations/{cid}").json()["messages"][0]
        assert stored["code"] == code and stored["code_language"] == "Python"
        assert code in provider.calls[-1][-1].content
        too_big = c.post(f"/api/conversations/{cid}/messages",
                         json={"question": "q", "code": "x" * 20001}, headers=H)
        assert too_big.status_code == 422


def test_model_unavailable_is_reported(env):
    from eventwise.llm import LLMUnavailable

    settings, _ = env
    provider = FakeProvider(error=LLMUnavailable("refused"))
    with _client(settings, provider) as c:
        cid = c.post("/api/conversations", json={}, headers=H).json()["id"]
        r = c.post(f"/api/conversations/{cid}/messages?stream=false", json={"question": "hi"}, headers=H)
        assert r.status_code == 503 and "could not be reached" in r.json()["message"]
