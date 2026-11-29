"""Migrations, constraints and repositories on the PostgreSQL test database."""

import numpy as np
import pytest

from eventwise.db import Database, IntegrityViolation, NotFound, apply_migrations, migration_status
from eventwise.db.repositories import ConversationRepository, DocumentRepository, LearningRepository
from tests.platform_helpers import make_db, make_settings


@pytest.fixture
def db(tmp_path):
    return make_db(make_settings(tmp_path))


def _version(db, sha="a" * 64, title="Clean Code", path=None):
    repo = DocumentRepository(db)
    with db.transaction() as conn:
        return repo.create_version(conn, title=title, original_filename=f"{title}.pdf", sha256=sha,
                                   stored_path=path or f"documents/{sha[:2]}/{sha}.pdf", file_type="pdf",
                                   size_bytes=10)


def test_migrations_apply_once_and_are_recorded(tmp_path):
    db = Database(make_settings(tmp_path).database)
    db.recreate_schema()
    first = apply_migrations(db)
    assert first and first[0] == 1
    assert apply_migrations(db) == []
    status = migration_status(db)
    assert status["current"] == status["latest"] and not status["pending"] and not status["modified"]
    with db.read() as conn:
        tables = {r[0] for r in conn.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")}
        assert conn.execute("SELECT extname FROM pg_extension WHERE extname = 'vector'").fetchone()[0] == "vector"
    for table in ("documents", "document_versions", "pages", "sections", "elements", "chunks", "embeddings",
                  "tags", "document_tags", "conversations", "messages", "citations", "saved_answers",
                  "bookmarks", "notes", "app_settings", "library_state"):
        assert table in tables


def test_modified_migration_is_detected(tmp_path):
    db = Database(make_settings(tmp_path).database)
    apply_migrations(db)
    with db.read() as conn:
        original = conn.execute("SELECT checksum FROM schema_migrations WHERE version = 1").fetchone()[0]
    try:
        with db.transaction() as conn:
            conn.execute("UPDATE schema_migrations SET checksum = 'changed' WHERE version = 1")
        assert migration_status(db)["modified"]
        with pytest.raises(RuntimeError):
            apply_migrations(db)
    finally:
        with db.transaction() as conn:
            conn.execute("UPDATE schema_migrations SET checksum = ? WHERE version = 1", (original,))


def test_duplicate_sha_is_rejected_by_constraint(db):
    _version(db)
    with pytest.raises(IntegrityViolation):
        _version(db, title="Other")


def test_constraints_reject_bad_values(db):
    _, vid = _version(db)
    with pytest.raises(IntegrityViolation):
        with db.transaction() as conn:
            conn.execute("UPDATE document_versions SET status = 'bogus' WHERE id = ?", (vid,))
    with pytest.raises(IntegrityViolation):
        with db.transaction() as conn:
            conn.execute("INSERT INTO messages (conversation_id, role, content) VALUES (999, 'user', 'x')")


def test_transaction_rolls_back_on_error(db):
    with pytest.raises(RuntimeError):
        with db.transaction() as conn:
            conn.execute("INSERT INTO conversations (title) VALUES ('kept?')")
            raise RuntimeError("boom")
    assert ConversationRepository(db).list() == []


def _doc(doc_key):
    return {"doc_id": doc_key, "doc_name": "x.pdf", "metadata": {"title": "Design Patterns", "author": "GoF",
                                                    "bookmarks": [{"level": 1, "title": "Chapter 1", "page": 1}]},
            "pages": [{"page": 1, "label": "1", "width": 100, "height": 100}],
            "elements": [{"element_id": f"{doc_key}:p1:t1", "kind": "text", "order": 0, "text": "Observer pattern.",
                          "page": 1, "location": {"page": 1, "outline": ["Chapter 1"]},
                          "section_path": ["Chapter 1"]}]}


def _units(doc_key):
    from eventwise.indexing.units import IndexUnit

    return [IndexUnit(unit_id=f"{doc_key}:u1", element_id=f"{doc_key}:p1:t1", doc_id=doc_key, doc_name="x.pdf",
                      kind="text", order=0, content="Observer pattern.", context="Chapter 1", page=1)]


def test_replace_content_persists_everything_and_bumps_generation(db):
    repo = DocumentRepository(db)
    doc_id, vid = _version(db)
    key = repo.version(vid)["doc_key"]
    before = repo.generation()
    vectors = np.ones((1, 8), dtype=np.float32)
    with db.transaction() as conn:
        stats = repo.replace_content(conn, vid, _doc(key), _units(key), vectors, "fake", "x1", "u1")
    assert stats["chunks"] == 1 and stats["elements"] == 1
    assert repo.generation() == before + 1
    doc = repo.get_document(doc_id)
    assert doc["title"] == "Design Patterns" and doc["authors"] == "GoF"
    assert doc["versions"][0]["status"] == "ready"
    units, blobs, docs = repo.search_corpus()
    assert len(units) == 1 and blobs[0].shape == (8,) and key in docs
    with db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM sections").fetchone()[0] == 1
    # wrong vector size is refused
    with pytest.raises(Exception):
        with db.transaction() as conn:
            repo.replace_content(conn, vid, _doc(key), _units(key), np.ones((2, 8), dtype=np.float32), "fake",
                                 "x1", "u1")
    assert len(repo.search_corpus()[0]) == 1  # rollback kept the previous content


def test_user_title_is_not_overwritten_by_metadata(db):
    repo = DocumentRepository(db)
    doc_id, vid = _version(db)
    repo.update_document(doc_id, {"title": "My Title"})
    key = repo.version(vid)["doc_key"]
    with db.transaction() as conn:
        repo.replace_content(conn, vid, _doc(key), _units(key), np.ones((1, 8), dtype=np.float32), "f", "x", "u")
    assert repo.get_document(doc_id)["title"] == "My Title"


def test_tags_filters_and_delete_cascade(db):
    repo = DocumentRepository(db)
    doc_id, vid = _version(db)
    repo.update_document(doc_id, {"authors": "Robert Martin", "edition": "2nd"},
                         tags=[{"kind": "language", "name": "Java"}, {"kind": "topic", "name": "Refactoring"}])
    tags = repo.list_tags()
    assert {t["name"] for t in tags} == {"Java", "Refactoring"}
    java = next(t for t in tags if t["name"] == "Java")
    assert [d["id"] for d in repo.list_documents(tag_ids=[java["id"]])] == [doc_id]
    assert [d["id"] for d in repo.list_documents(q="martin")] == [doc_id]
    assert repo.list_documents(q="nothing-like-this") == []
    versions = repo.delete_document(doc_id)
    assert versions and versions[0]["id"] == vid
    with pytest.raises(NotFound):
        repo.get_document(doc_id)
    with db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM document_tags").fetchone()[0] == 0


def test_conversation_regenerate_supersedes_and_keeps_history(db):
    convs = ConversationRepository(db)
    cid = convs.create("Patterns")
    q = convs.add_user_message(cid, "What is Observer?")
    first = convs.add_assistant_message(cid, q, "Old [S1]", sufficiency="sufficient", citations=[
        {"marker": "S1", "element_key": "k:p1:t1", "document_title": "GoF", "locator": "p. 1", "passage": "x"}])
    second = convs.add_assistant_message(cid, q, "New", sufficiency="partial")
    visible = convs.get(cid)["messages"]
    assert [m["id"] for m in visible] == [q, second]
    everything = convs.get(cid, include_superseded=True)["messages"]
    old = next(m for m in everything if m["id"] == first)
    assert old["superseded"] == 1 and old["citations"][0]["locator"] == "p. 1"
    assert convs.history(cid) == [{"question_id": q, "question": "What is Observer?", "answer_id": second,
                                   "answer": "New", "code": None, "language": None, "analysis": None}]
    convs.rename(cid, "  Observer   pattern ")
    assert convs.get(cid)["title"] == "Observer pattern"
    convs.delete(cid)
    with pytest.raises(NotFound):
        convs.get(cid)


def test_citations_survive_document_deletion(db):
    repo = DocumentRepository(db)
    doc_id, vid = _version(db)
    convs = ConversationRepository(db)
    cid = convs.create("c")
    q = convs.add_user_message(cid, "q")
    a = convs.add_assistant_message(cid, q, "a [S1]", citations=[
        {"marker": "S1", "element_key": "k", "version_id": vid, "document_id": doc_id, "document_title": "Clean Code",
         "page": 3, "locator": "p. 3", "passage": "evidence"}])
    repo.delete_document(doc_id)
    cite = convs.get(cid)["messages"][1]["citations"][0]
    assert cite["document_title"] == "Clean Code" and cite["passage"] == "evidence"
    assert cite["version_id"] is None and cite["document_id"] is None
    assert a


def test_learning_items(db):
    convs = ConversationRepository(db)
    cid = convs.create("c")
    q = convs.add_user_message(cid, "Explain SOLID")
    a = convs.add_assistant_message(cid, q, "SOLID is ... [S1]", citations=[
        {"marker": "S1", "element_key": "k", "document_title": "Clean Architecture", "locator": "p. 9",
         "passage": "p"}])
    learn = LearningRepository(db)
    sid = learn.save_answer(a)
    assert learn.save_answer(a) == sid  # idempotent
    saved = learn.list_saved()
    assert saved[0]["question"] == "Explain SOLID" and saved[0]["citations"][0]["locator"] == "p. 9"
    convs.delete(cid)
    assert learn.list_saved()[0]["answer"].startswith("SOLID")  # saved copy outlives the conversation

    doc_id, vid = _version(db)
    bid = learn.add_bookmark(doc_id, "Observer", version_id=vid, page=1, element_key="k:p1:t1")
    assert learn.list_bookmarks()[0]["id"] == bid
    nid = learn.add_note("Patterns", "Remember the Observer pattern", document_id=doc_id, version_id=vid, page=1)
    assert learn.list_notes(q="observer")[0]["id"] == nid
    learn.update_note(nid, None, "Updated")
    assert learn.list_notes()[0]["body"] == "Updated"
    learn.delete_note(nid)
    learn.delete_bookmark(bid)
    assert learn.list_notes() == [] and learn.list_bookmarks() == []
    with pytest.raises(ValueError):
        learn.add_note("", "   ")
