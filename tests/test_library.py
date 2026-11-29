"""Upload, persistence, duplicates, processing, failure recovery and restart behaviour."""

import io
import json

import pytest

from eventwise.db.repositories import DocumentRepository
from eventwise.library.search import LibraryIndex, SearchFilters
from eventwise.library.service import LibraryService
from eventwise.library.storage import DocumentStore, UploadRejected, check_signature, display_name
from tests.platform_helpers import FakeEmbedder, make_db, make_settings
from tests.test_code_extraction import make_code_docx, make_code_pdf


@pytest.fixture
def env(tmp_path):
    settings = make_settings(tmp_path)
    db = make_db(settings)
    embedder = FakeEmbedder()
    service = LibraryService(settings, db, embedder, isolate_extraction=False)
    return settings, db, embedder, service


def _upload(service, path, name=None):
    return service.upload([(name or path.name, io.BytesIO(path.read_bytes()))])[0]


def _process_all(service):
    service.start()
    service.wait_idle(120)


def test_upload_process_and_persist(env, tmp_path):
    settings, db, embedder, service = env
    pdf = make_code_pdf(tmp_path / "recursion.pdf")
    result = _upload(service, pdf)
    assert result.status == "queued"
    _process_all(service)
    repo = DocumentRepository(db)
    doc = repo.get_document(result.document_id)
    version = repo.version(doc["versions"][0]["id"])
    assert version["status"] == "ready", version["error"]
    assert version["page_count"] == 2
    stored = settings.data_dir / version["stored_path"]
    assert stored.read_bytes() == pdf.read_bytes()
    assert (settings.extracted_dir / version["doc_key"] / "document.json").is_file()
    with db.read() as conn:
        kinds = {r[0] for r in conn.execute("SELECT kind FROM elements WHERE version_id = ?", (version["id"],))}
        n_chunks = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        n_vectors = conn.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0]
        code = conn.execute("SELECT text, language FROM elements WHERE kind = 'code'").fetchone()
        sections = [r[0] for r in conn.execute("SELECT title FROM sections ORDER BY ordinal")]
    assert "code" in kinds and n_chunks == n_vectors > 0
    assert code["language"] == "python" and "\n        return n" in code["text"]
    assert sections == ["Chapter 3. Recursion", "Chapter 4. Iteration"]
    service.stop()


def test_duplicate_upload_is_detected_without_reprocessing(env, tmp_path):
    _, db, embedder, service = env
    pdf = make_code_pdf(tmp_path / "a.pdf")
    first = _upload(service, pdf)
    _process_all(service)
    calls = embedder.calls
    dup = _upload(service, pdf, "renamed copy.pdf")
    assert dup.status == "duplicate" and dup.document_id == first.document_id
    service.wait_idle(30)
    assert embedder.calls == calls
    assert len(DocumentRepository(db).list_documents()) == 1
    service.stop()


def test_rejects_bad_files(env, tmp_path):
    _, _, _, service = env
    results = service.upload([
        ("notes.txt", io.BytesIO(b"hello")),
        ("fake.pdf", io.BytesIO(b"not a pdf at all")),
        ("empty.docx", io.BytesIO(b"")),
    ])
    assert [r.status for r in results] == ["rejected"] * 3
    small = LibraryService(env[0].with_overrides(max_file_mb=1), env[1], env[2], isolate_extraction=False)
    big = small.upload([("big.pdf", io.BytesIO(b"%PDF-" + b"0" * (2 * 1024 * 1024)))])[0]
    assert big.status == "rejected" and "MB" in big.message


def test_filename_and_path_safety(tmp_path):
    assert display_name("../../etc/passwd.pdf") == "passwd.pdf"
    assert display_name("C:\\Users\\x\\book.docx") == "book.docx"
    check_signature(b"%PDF-1.7", "pdf", "a.pdf")
    with pytest.raises(UploadRejected):
        check_signature(b"PK\x03\x04", "pdf", "a.pdf")
    store = DocumentStore(tmp_path / "var" / "documents", tmp_path / "tmp", 1024)
    with pytest.raises(UploadRejected):
        store.resolve(tmp_path / "var", "../../outside.pdf")


def test_docx_processing_keeps_code_and_sections(env, tmp_path):
    _, db, _, service = env
    result = _upload(service, make_code_docx(tmp_path / "recursion.docx"))
    _process_all(service)
    with db.read() as conn:
        row = conn.execute("SELECT text, data FROM elements WHERE kind = 'code'").fetchone()
        status = conn.execute("SELECT status FROM document_versions WHERE id = ?", (result.version_id,)).fetchone()
    assert status[0] == "ready"
    assert "    return fib(n - 1) + fib(n - 2)" in row["text"]
    data = row["data"] if isinstance(row["data"], dict) else json.loads(row["data"])
    assert data["location"]["paragraph"] is not None
    service.stop()


def test_corrupt_file_fails_and_can_be_reprocessed(env, tmp_path):
    settings, db, _, service = env
    bad = tmp_path / "broken.pdf"
    bad.write_bytes(b"%PDF-1.4\n" + b"garbage" * 100)
    result = _upload(service, bad)
    _process_all(service)
    repo = DocumentRepository(db)
    version = repo.version(result.version_id)
    assert version["status"] == "failed" and version["error"]
    assert str(settings.data_dir) not in version["error"]
    assert version["attempts"] == 1
    assert not (settings.extracted_dir / version["doc_key"]).exists()
    service.reprocess(result.version_id)
    service.wait_idle(60)
    assert repo.version(result.version_id)["attempts"] == 2
    service.stop()


def test_restart_resumes_interrupted_work_but_not_finished_work(env, tmp_path):
    settings, db, _, service = env
    done = _upload(service, make_code_pdf(tmp_path / "done.pdf"))
    _process_all(service)
    service.stop()
    pending = _upload(service, make_code_docx(tmp_path / "pending.docx"))
    repo = DocumentRepository(db)
    repo.set_status(pending.version_id, "processing", "embedding", 0.6)  # simulate a crash mid-way

    embedder = FakeEmbedder()
    restarted = LibraryService(settings, db, embedder, isolate_extraction=False)
    _process_all(restarted)
    assert repo.version(pending.version_id)["status"] == "ready"
    assert repo.version(done.version_id)["status"] == "ready"
    assert embedder.calls == 1  # only the interrupted document was embedded again
    restarted.stop()


def test_delete_removes_files_and_index_entries(env, tmp_path):
    settings, db, embedder, service = env
    result = _upload(service, make_code_pdf(tmp_path / "x.pdf"))
    _process_all(service)
    version = DocumentRepository(db).version(result.version_id)
    index = LibraryIndex(DocumentRepository(db), settings, embedder)
    assert index.search("fibonacci recursive").results
    service.delete_document(result.document_id)
    assert not (settings.data_dir / version["stored_path"]).exists()
    assert not (settings.extracted_dir / version["doc_key"]).exists()
    assert index.search("fibonacci recursive").results == []
    service.stop()


def test_index_search_filters_and_reload_on_change(env, tmp_path):
    settings, db, embedder, service = env
    pdf = _upload(service, make_code_pdf(tmp_path / "recursion.pdf"))
    _process_all(service)
    repo = DocumentRepository(db)
    index = LibraryIndex(repo, settings, embedder)
    first = index.retriever()
    assert index.retriever() is first  # no reload without changes
    hits = index.search("fib recursion", SearchFilters(kinds=["code"])).results
    assert hits and all(h.kind == "code" for h in hits)
    assert "def fib(n):" in hits[0].content
    docx = _upload(service, make_code_docx(tmp_path / "other.docx"))
    service.wait_idle(60)
    assert index.retriever() is not first  # library generation changed
    only_pdf = index.search("fibonacci", SearchFilters(document_ids=[pdf.document_id])).results
    assert only_pdf and {h.doc_id for h in only_pdf} == {repo.version(pdf.version_id)["doc_key"]}
    repo.update_document(docx.document_id, {}, tags=[{"kind": "language", "name": "Python"}])
    tag = repo.list_tags()[0]
    tagged = index.search("fibonacci", SearchFilters(tag_ids=[tag["id"]])).results
    assert tagged and {h.doc_id for h in tagged} == {repo.version(docx.version_id)["doc_key"]}
    service.stop()


def test_isolated_extraction_subprocess(env, tmp_path):
    settings, db, embedder, _ = env
    service = LibraryService(settings, db, embedder, isolate_extraction=True)
    result = _upload(service, make_code_pdf(tmp_path / "iso.pdf"))
    _process_all(service)
    assert DocumentRepository(db).version(result.version_id)["status"] == "ready"
    service.stop()
