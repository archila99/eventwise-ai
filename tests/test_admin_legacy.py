"""Legacy index import (copy-only, no re-embedding), backup and verification."""

import hashlib

from eventwise.admin import backup, verify
from eventwise.db import Database
from eventwise.db.repositories import DocumentRepository
from eventwise.indexing.index import sync_index
from eventwise.library.legacy import import_legacy
from tests.platform_helpers import FakeEmbedder, make_db, make_settings
from tests.test_code_extraction import make_code_docx, make_code_pdf


def _legacy(tmp_path):
    src = tmp_path / "legacy_data"
    src.mkdir()
    pdf = make_code_pdf(src / "recursion.pdf")
    docx = make_code_docx(src / "notes.docx")
    index_dir, extracted = tmp_path / "legacy_index", tmp_path / "legacy_extracted"
    sync_index([src], FakeEmbedder(), index_dir, extracted)
    return src, pdf, docx, index_dir, extracted


def _tree_digest(root):
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if p.is_file():
            h.update(str(p.relative_to(root)).encode())
            h.update(p.read_bytes())
    return h.hexdigest()


def test_legacy_import_copies_and_reuses_vectors(tmp_path):
    src, pdf, docx, index_dir, extracted = _legacy(tmp_path)
    before = {d: _tree_digest(d) for d in (src, index_dir, extracted)}
    settings = make_settings(tmp_path)
    db = make_db(settings)
    report = import_legacy(settings, db, index_dir, extracted, root=tmp_path, embedder_name=FakeEmbedder.name)
    data = report.to_dict()
    assert data["counts"] == {"imported": 2, "skipped": 0, "failed": 0}
    assert {d: _tree_digest(d) for d in (src, index_dir, extracted)} == before  # legacy data untouched
    repo = DocumentRepository(db)
    docs = repo.list_documents()
    assert len(docs) == 2 and all(d["status"] == "ready" for d in docs)
    assert all(d["extractor_version"] == "legacy" for d in docs)
    assert {t["name"] for d in docs for t in d["tags"]} == {"EventWise competition corpus"}
    assert verify(settings, db) == []
    # idempotent: a second run skips everything
    again = import_legacy(settings, db, index_dir, extracted, root=tmp_path, embedder_name=FakeEmbedder.name)
    assert again.to_dict()["counts"]["skipped"] == 2


def test_legacy_import_skips_changed_or_missing_files(tmp_path):
    src, pdf, docx, index_dir, extracted = _legacy(tmp_path)
    docx.unlink()
    pdf.write_bytes(pdf.read_bytes() + b"\n%changed")
    settings = make_settings(tmp_path)
    db = make_db(settings)
    report = import_legacy(settings, db, index_dir, extracted, root=tmp_path).to_dict()
    reasons = sorted(s["reason"] for s in report["skipped"])
    assert report["counts"]["imported"] == 0
    assert reasons == ["file changed since it was indexed; upload it instead", "original file not found"]


def test_legacy_dry_run_writes_nothing(tmp_path):
    _, _, _, index_dir, extracted = _legacy(tmp_path)
    settings = make_settings(tmp_path)
    db = make_db(settings)
    report = import_legacy(settings, db, index_dir, extracted, root=tmp_path, dry_run=True).to_dict()
    assert report["counts"]["imported"] == 2
    assert DocumentRepository(db).list_documents() == []
    assert not settings.documents_dir.exists() or not any(settings.documents_dir.rglob("*.pdf"))


def _restore(dump):
    """Load a dump into a scratch database and return its URL."""
    import subprocess
    base = ["docker", "compose", "-f", str(__import__("pathlib").Path(__file__).resolve().parents[1] / "docker-compose.yml"),
            "exec", "-T", "db", "psql", "-U", "eventwise", "-d", "postgres", "-v", "ON_ERROR_STOP=1"]
    subprocess.run([*base, "-c", "DROP DATABASE IF EXISTS eventwise_backup"], check=True, capture_output=True)
    subprocess.run([*base, "-c", "CREATE DATABASE eventwise_backup OWNER eventwise"], check=True, capture_output=True)
    load = ["docker", "compose", "-f", base[3], "exec", "-T", "db", "psql", "-U", "eventwise",
            "-d", "eventwise_backup", "-v", "ON_ERROR_STOP=1"]
    subprocess.run(load, input=dump.read_bytes(), check=True, capture_output=True)
    return "postgresql://eventwise:eventwise@127.0.0.1:5433/eventwise_backup"


def test_backup_and_verify_detect_tampering(tmp_path):
    _, _, _, index_dir, extracted = _legacy(tmp_path)
    settings = make_settings(tmp_path)
    db = make_db(settings)
    import_legacy(settings, db, index_dir, extracted, root=tmp_path)
    copy = backup(settings)
    assert copy.is_file() and b"PostgreSQL database dump" in copy.read_bytes()[:200]
    restored = _restore(copy)
    assert Database(restored).integrity_check() == []
    with Database(restored).read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 2
    version = DocumentRepository(db).list_documents()[0]
    stored = DocumentRepository(db).version(version["latest_version_id"])["stored_path"]
    (settings.data_dir / stored).write_bytes(b"tampered")
    problems = verify(settings, db)
    assert any("hash does not match" in p for p in problems)
