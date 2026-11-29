"""Data access for the library, conversations and learning artefacts.

Methods that must be combined into a larger transaction take a connection;
the others open their own short transaction.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Iterable

import numpy as np

from .connection import Database, NotFound

TAG_KINDS = ("topic", "language", "technology", "category", "tag")


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _row(row, json_fields: Iterable[str] = ()) -> dict[str, Any] | None:
    if row is None:
        return None
    out = {key: row[key] for key in row.keys()}
    for key in json_fields:
        if key in out and isinstance(out[key], str):
            out[key] = json.loads(out[key])
    return out


def _rows(rows, json_fields: Iterable[str] = ()) -> list[dict[str, Any]]:
    fields = tuple(json_fields)
    return [_row(r, fields) for r in rows]  # type: ignore[misc]


def _like(text: str) -> str:
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _pad(vector: np.ndarray) -> np.ndarray:
    """Fit a vector into the 384-d column. Zero padding does not change cosine similarity."""
    values = np.ascontiguousarray(np.asarray(vector, dtype=np.float32).reshape(-1))
    if values.size > 384:
        raise ValueError(f"embedding has {values.size} dimensions; the library stores 384")
    if values.size == 384:
        return values
    padded = np.zeros(384, dtype=np.float32)
    padded[:values.size] = values
    return padded


def _trim(stored, dim: int) -> np.ndarray:
    if hasattr(stored, "to_numpy"):
        stored = stored.to_numpy()
    return np.asarray(stored, dtype=np.float32)[:dim].copy()


# ======================================================================= library
class DocumentRepository:
    VERSION_JSON = ("metadata", "stats")

    def __init__(self, db: Database):
        self.db = db

    # ------------------------------------------------------------ state
    @staticmethod
    def bump_generation(conn) -> None:
        conn.execute("UPDATE library_state SET generation = generation + 1 WHERE id = 1")

    def generation(self) -> int:
        with self.db.read() as conn:
            return int(conn.execute("SELECT generation FROM library_state WHERE id = 1").fetchone()[0])

    # ------------------------------------------------------------ versions
    def find_version_by_sha(self, sha256: str) -> dict[str, Any] | None:
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT v.*, d.title FROM document_versions v JOIN documents d ON d.id = v.document_id "
                "WHERE v.content_sha256 = ?", (sha256,)).fetchone()
        return _row(row, self.VERSION_JSON)

    @staticmethod
    def create_version(conn, *, title: str, original_filename: str, sha256: str,
                       stored_path: str, file_type: str, size_bytes: int, source: str = "upload",
                       document_id: int | None = None, label: str | None = None) -> tuple[int, int]:
        if document_id is None:
            document_id = conn.execute(
                "INSERT INTO documents (title, source) VALUES (?, ?)", (title, source)).lastrowid
            number = 1
        else:
            if conn.execute("SELECT 1 FROM documents WHERE id = ?", (document_id,)).fetchone() is None:
                raise NotFound(f"document {document_id}")
            number = conn.execute("SELECT COALESCE(MAX(version_number), 0) + 1 FROM document_versions "
                                  "WHERE document_id = ?", (document_id,)).fetchone()[0]
        version_id = conn.execute(
            "INSERT INTO document_versions (document_id, version_number, label, content_sha256, doc_key, "
            "original_filename, stored_path, file_type, size_bytes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (document_id, number, label, sha256, sha256[:16], original_filename, stored_path, file_type,
             size_bytes)).lastrowid
        return document_id, version_id

    def version(self, version_id: int) -> dict[str, Any]:
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT v.*, d.title, d.edition, d.current_version_id FROM document_versions v "
                "JOIN documents d ON d.id = v.document_id WHERE v.id = ?", (version_id,)).fetchone()
        if row is None:
            raise NotFound(f"version {version_id}")
        return _row(row, self.VERSION_JSON)  # type: ignore[return-value]

    def version_by_key(self, doc_key: str) -> dict[str, Any] | None:
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT v.*, d.title, d.edition FROM document_versions v JOIN documents d ON d.id = v.document_id "
                "WHERE v.doc_key = ?", (doc_key,)).fetchone()
        return _row(row, self.VERSION_JSON)

    def set_status(self, version_id: int, status: str, stage: str | None = None, progress: float | None = None,
                   error: str | None = None) -> None:
        with self.db.transaction() as conn:
            sets = ["status = ?", "stage = ?", "error = ?"]
            args: list[Any] = [status, stage, error]
            if progress is not None:
                sets.append("progress = ?")
                args.append(max(0.0, min(1.0, progress)))
            if status == "processing" and stage == "extracting":
                sets += ["processing_started_at = ?", "attempts = attempts + 1"]
                args.append(utcnow())
            conn.execute(f"UPDATE document_versions SET {', '.join(sets)} WHERE id = ?", (*args, version_id))

    def unfinished_versions(self) -> list[dict[str, Any]]:
        with self.db.read() as conn:
            rows = conn.execute("SELECT id, status FROM document_versions WHERE status IN ('queued', 'processing') "
                                "ORDER BY id").fetchall()
        return _rows(rows)

    @staticmethod
    def replace_content(conn, version_id: int, doc: dict[str, Any], units: list,
                        vectors: np.ndarray, embedder: str, extractor_version: str, units_version: str) -> dict:
        """Replace all extracted content of a version (pages, sections, elements, chunks, embeddings)."""
        if len(units) != len(vectors):
            raise ValueError("units and vectors differ in length")
        for table in ("chunks", "elements", "sections", "pages"):
            conn.execute(f"DELETE FROM {table} WHERE version_id = ?", (version_id,))
        conn.executemany(
            "INSERT INTO pages (version_id, page_number, label, width, height) VALUES (?, ?, ?, ?, ?)",
            [(version_id, p["page"], p.get("label"), p.get("width"), p.get("height"))
             for p in doc.get("pages") or [] if p.get("page")])
        sections = _sections(doc)
        conn.executemany(
            "INSERT INTO sections (version_id, ordinal, level, title, path, page_start, source) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            [(version_id, i, s["level"], s["title"], json.dumps(s["path"]), s["page"], s["source"])
             for i, s in enumerate(sections)])
        element_ids: dict[str, int] = {}
        for e in sorted(doc.get("elements") or [], key=lambda x: x.get("order", 0)):
            location = e.get("location") or {}
            data = {k: e.get(k) for k in ("table", "figure", "caption_match", "bbox", "heading_level", "raw_text")
                    if e.get(k) is not None and not (k == "raw_text" and e.get(k) == e.get("text"))}
            data["location"] = location
            figure = e.get("figure") or {}
            element_ids[e["element_id"]] = conn.execute(
                "INSERT INTO elements (version_id, element_key, kind, ordinal, page, page_label, section_path, "
                "outline, label, caption, text, language, image_path, data) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (version_id, e["element_id"], e["kind"], e.get("order", 0), e.get("page"), e.get("page_label"),
                 json.dumps(e.get("section_path") or []), json.dumps(location.get("outline") or []),
                 e.get("label"), e.get("caption"), e.get("text") or "", location.get("language"),
                 figure.get("image_path"), json.dumps(data, ensure_ascii=False))).lastrowid
        dim = int(vectors.shape[1]) if len(vectors) else 0
        for i, (unit, vector) in enumerate(zip(units, vectors)):
            chunk_id = conn.execute(
                "INSERT INTO chunks (version_id, element_id, unit_key, ordinal, kind, content, search_text, unit) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (version_id, element_ids[unit.element_id], unit.unit_id, i, unit.kind, unit.content,
                 unit.search_text, json.dumps(unit.to_dict(), ensure_ascii=False))).lastrowid
            conn.execute("INSERT INTO embeddings (chunk_id, model, dim, embedding) VALUES (?, ?, ?, ?)",
                         (chunk_id, embedder, dim, _pad(vector)))
        stats = {"elements": len(element_ids), "chunks": len(units), "sections": len(sections),
                 "pages": len(doc.get("pages") or []),
                 "kinds": {k: sum(1 for e in doc.get("elements") or [] if e["kind"] == k)
                           for k in ("heading", "text", "table", "figure", "code")},
                 "issues": sum(1 for i in doc.get("issues") or [] if i.get("severity") in ("warning", "error"))}
        metadata = {k: v for k, v in (doc.get("metadata") or {}).items() if k != "bookmarks"}
        metadata["has_bookmarks"] = bool((doc.get("metadata") or {}).get("bookmarks"))
        conn.execute(
            "UPDATE document_versions SET status = 'ready', stage = 'ready', progress = 1, error = NULL, "
            "page_count = ?, extraction_status = ?, extractor_version = ?, units_version = ?, embedder = ?, "
            "embedding_dim = ?, metadata = ?, stats = ?, processed_at = ? WHERE id = ?",
            (doc.get("page_count"), doc.get("status"), extractor_version, units_version, embedder, dim or None,
             json.dumps(metadata, ensure_ascii=False, default=str), json.dumps(stats), utcnow(), version_id))
        document_id, number = conn.execute("SELECT document_id, version_number FROM document_versions WHERE id = ?",
                                           (version_id,)).fetchone()
        current = conn.execute(
            "SELECT v.version_number FROM documents d JOIN document_versions v ON v.id = d.current_version_id "
            "WHERE d.id = ?", (document_id,)).fetchone()
        if current is None or current[0] <= number:
            conn.execute("UPDATE documents SET current_version_id = ?, updated_at = ? WHERE id = ?",
                         (version_id, utcnow(), document_id))
        title = (doc.get("metadata") or {}).get("title")
        author = (doc.get("metadata") or {}).get("author")
        if title and len(title.strip()) >= 3 and not title.lower().startswith(("microsoft word", "untitled")):
            conn.execute("UPDATE documents SET title = ?, title_source = 'metadata' "
                         "WHERE id = ? AND title_source = 'filename'", (title.strip()[:300], document_id))
        if author:
            conn.execute("UPDATE documents SET authors = ? WHERE id = ? AND authors IS NULL",
                         (str(author).strip()[:300], document_id))
        DocumentRepository.bump_generation(conn)
        return stats

    # ------------------------------------------------------------ documents
    def get_document(self, document_id: int) -> dict[str, Any]:
        with self.db.read() as conn:
            doc = _row(conn.execute("SELECT * FROM documents WHERE id = ?", (document_id,)).fetchone())
            if doc is None:
                raise NotFound(f"document {document_id}")
            doc["versions"] = _rows(conn.execute(
                "SELECT id, version_number, label, original_filename, file_type, size_bytes, page_count, status, "
                "stage, progress, error, extraction_status, extractor_version, units_version, embedder, stats, "
                "metadata, created_at, processed_at FROM document_versions WHERE document_id = ? "
                "ORDER BY version_number", (document_id,)), self.VERSION_JSON)
            doc["tags"] = _rows(conn.execute(
                "SELECT t.id, t.kind, t.name FROM tags t JOIN document_tags dt ON dt.tag_id = t.id "
                "WHERE dt.document_id = ? ORDER BY t.kind, t.name", (document_id,)))
            doc["languages"] = [r[0] for r in conn.execute(
                "SELECT DISTINCT e.language FROM elements e WHERE e.version_id = ? AND e.language IS NOT NULL "
                "ORDER BY 1", (doc["current_version_id"] or 0,))]
        return doc

    def list_documents(self, q: str | None = None, tag_ids: list[int] | None = None,
                       status: str | None = None) -> list[dict[str, Any]]:
        where, args = [], []
        if q:
            where.append("(d.title LIKE ? ESCAPE '\\' OR d.authors LIKE ? ESCAPE '\\' OR "
                         "d.description LIKE ? ESCAPE '\\' OR EXISTS (SELECT 1 FROM document_versions v2 "
                         "WHERE v2.document_id = d.id AND v2.original_filename LIKE ? ESCAPE '\\'))")
            args += [_like(q)] * 4
        for tag_id in tag_ids or []:
            where.append("EXISTS (SELECT 1 FROM document_tags dt WHERE dt.document_id = d.id AND dt.tag_id = ?)")
            args.append(tag_id)
        if status:
            where.append("EXISTS (SELECT 1 FROM document_versions v3 WHERE v3.document_id = d.id "
                         "AND v3.status = ?)")
            args.append(status)
        sql = (
            "SELECT d.*, lv.id AS latest_version_id, lv.status, lv.stage, lv.progress, lv.error, lv.file_type, "
            "lv.page_count, lv.size_bytes, lv.original_filename, lv.version_number, lv.extractor_version, lv.stats, "
            "(SELECT COUNT(*) FROM document_versions vc WHERE vc.document_id = d.id) AS version_count "
            "FROM documents d JOIN document_versions lv ON lv.id = ("
            "  SELECT id FROM document_versions vv WHERE vv.document_id = d.id ORDER BY version_number DESC LIMIT 1)"
            + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY d.updated_at DESC, d.id DESC")
        with self.db.read() as conn:
            docs = _rows(conn.execute(sql, args), ("stats",))
            tags = conn.execute("SELECT dt.document_id, t.id, t.kind, t.name FROM document_tags dt "
                                "JOIN tags t ON t.id = dt.tag_id ORDER BY t.kind, t.name").fetchall()
        by_doc: dict[int, list[dict]] = {}
        for r in tags:
            by_doc.setdefault(r["document_id"], []).append({"id": r["id"], "kind": r["kind"], "name": r["name"]})
        for d in docs:
            d["tags"] = by_doc.get(d["id"], [])
        return docs

    def update_document(self, document_id: int, fields: dict[str, Any],
                        tags: list[dict[str, str]] | None = None) -> None:
        allowed = {"title", "authors", "edition", "publisher", "published_year", "description"}
        values = {k: v for k, v in fields.items() if k in allowed}
        with self.db.transaction() as conn:
            if conn.execute("SELECT 1 FROM documents WHERE id = ?", (document_id,)).fetchone() is None:
                raise NotFound(f"document {document_id}")
            if values:
                sets = ", ".join(f"{k} = ?" for k in values)
                extra = ", title_source = 'user'" if "title" in values else ""
                conn.execute(f"UPDATE documents SET {sets}{extra}, updated_at = ? WHERE id = ?",
                             (*values.values(), utcnow(), document_id))
            if tags is not None:
                conn.execute("DELETE FROM document_tags WHERE document_id = ?", (document_id,))
                for tag in tags:
                    tag_id = self.ensure_tag(conn, tag["kind"], tag["name"])
                    conn.execute("INSERT OR IGNORE INTO document_tags (document_id, tag_id) VALUES (?, ?)",
                                 (document_id, tag_id))
                conn.execute("DELETE FROM tags WHERE id NOT IN (SELECT tag_id FROM document_tags)")
            if values.get("title"):
                self.bump_generation(conn)

    @staticmethod
    def ensure_tag(conn, kind: str, name: str) -> int:
        name = " ".join((name or "").split())
        if kind not in TAG_KINDS or not name:
            raise ValueError(f"invalid tag {kind}:{name}")
        conn.execute("INSERT OR IGNORE INTO tags (kind, name) VALUES (?, ?)", (kind, name))
        return conn.execute("SELECT id FROM tags WHERE kind = ? AND name = ?", (kind, name)).fetchone()[0]

    def list_tags(self) -> list[dict[str, Any]]:
        with self.db.read() as conn:
            return _rows(conn.execute(
                "SELECT t.id, t.kind, t.name, COUNT(dt.document_id) AS documents FROM tags t "
                "LEFT JOIN document_tags dt ON dt.tag_id = t.id GROUP BY t.id ORDER BY t.kind, t.name"))

    def delete_document(self, document_id: int) -> list[dict[str, Any]]:
        """Delete a document and all its versions. Returns file locations to remove afterwards."""
        with self.db.transaction() as conn:
            versions = _rows(conn.execute("SELECT id, doc_key, stored_path FROM document_versions "
                                          "WHERE document_id = ?", (document_id,)))
            if conn.execute("DELETE FROM documents WHERE id = ?", (document_id,)).rowcount == 0:
                raise NotFound(f"document {document_id}")
            self.bump_generation(conn)
        return versions

    def document_ids_for_tags(self, tag_ids: list[int]) -> set[int]:
        if not tag_ids:
            return set()
        with self.db.read() as conn:
            ids = None
            for tag_id in tag_ids:
                found = {r[0] for r in conn.execute("SELECT document_id FROM document_tags WHERE tag_id = ?",
                                                    (tag_id,))}
                ids = found if ids is None else ids & found
        return ids or set()

    def doc_keys_for(self, document_ids: Iterable[int]) -> set[str]:
        ids = list(document_ids)
        if not ids:
            return set()
        with self.db.read() as conn:
            marks = ",".join("?" * len(ids))
            return {r[0] for r in conn.execute(
                f"SELECT v.doc_key FROM documents d JOIN document_versions v ON v.id = d.current_version_id "
                f"WHERE d.id IN ({marks})", ids)}

    def doc_keys_with_language(self, language: str) -> set[str]:
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT DISTINCT v.doc_key FROM documents d JOIN document_versions v ON v.id = d.current_version_id "
                "LEFT JOIN document_tags dt ON dt.document_id = d.id LEFT JOIN tags t ON t.id = dt.tag_id "
                "WHERE (t.kind = 'language' AND t.name = ?) OR EXISTS (SELECT 1 FROM elements e "
                "WHERE e.version_id = v.id AND e.language = ?)", (language, language.lower())).fetchall()
        return {r[0] for r in rows}

    # ------------------------------------------------------------ search corpus
    def search_corpus(self) -> tuple[list[dict[str, Any]], list[bytes], dict[str, dict[str, Any]]]:
        """Chunks and vectors of the current, ready version of every document."""
        with self.db.read() as conn:
            docs = {r["doc_key"]: {k: r[k] for k in r.keys()} for r in conn.execute(
                "SELECT v.doc_key, v.id AS version_id, v.stored_path, v.file_type, v.label AS version_label, "
                "v.embedder, d.id AS document_id, d.title, d.edition FROM documents d "
                "JOIN document_versions v ON v.id = d.current_version_id WHERE v.status = 'ready'")}
            rows = conn.execute(
                "SELECT c.unit, e.embedding, e.dim, e.model FROM chunks c JOIN embeddings e ON e.chunk_id = c.id "
                "JOIN documents d ON d.current_version_id = c.version_id "
                "JOIN document_versions v ON v.id = c.version_id WHERE v.status = 'ready' "
                "ORDER BY c.version_id, c.ordinal").fetchall()
        units = [r["unit"] if isinstance(r["unit"], dict) else json.loads(r["unit"]) for r in rows]
        vectors = [_trim(r["embedding"], r["dim"]) for r in rows]
        models = {r["model"] for r in rows}
        for info in docs.values():
            info["embedders"] = sorted(models)
        return units, vectors, docs

    # ------------------------------------------------------------ reader
    def elements(self, version_id: int, page: int | None = None, around: str | None = None,
                 limit: int = 80) -> dict[str, Any]:
        with self.db.read() as conn:
            if around:
                row = conn.execute("SELECT ordinal FROM elements WHERE version_id = ? AND element_key = ?",
                                   (version_id, around)).fetchone()
                if row is None:
                    raise NotFound(f"element {around}")
                start = max(0, row[0] - limit // 2)
                rows = conn.execute("SELECT * FROM elements WHERE version_id = ? AND ordinal >= ? "
                                    "ORDER BY ordinal LIMIT ?", (version_id, start, limit)).fetchall()
            elif page is not None:
                rows = conn.execute("SELECT * FROM elements WHERE version_id = ? AND page = ? ORDER BY ordinal",
                                    (version_id, page)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM elements WHERE version_id = ? ORDER BY ordinal LIMIT ?",
                                    (version_id, limit)).fetchall()
            total = conn.execute("SELECT COUNT(*) FROM elements WHERE version_id = ?", (version_id,)).fetchone()[0]
            sections = _rows(conn.execute("SELECT level, title, page_start, source FROM sections "
                                          "WHERE version_id = ? ORDER BY ordinal", (version_id,)))
        return {"elements": _rows(rows, ("section_path", "outline", "data")), "total": total, "sections": sections}

    def element(self, doc_key: str, element_key: str) -> dict[str, Any] | None:
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT e.*, v.id AS version_id, v.document_id FROM elements e "
                "JOIN document_versions v ON v.id = e.version_id WHERE v.doc_key = ? AND e.element_key = ?",
                (doc_key, element_key)).fetchone()
        return _row(row, ("section_path", "outline", "data"))

    def counts(self) -> dict[str, int]:
        with self.db.read() as conn:
            q = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
            return {"documents": q("SELECT COUNT(*) FROM documents"),
                    "versions": q("SELECT COUNT(*) FROM document_versions"),
                    "ready": q("SELECT COUNT(*) FROM document_versions WHERE status = 'ready'"),
                    "processing": q("SELECT COUNT(*) FROM document_versions WHERE status IN ('queued','processing')"),
                    "failed": q("SELECT COUNT(*) FROM document_versions WHERE status = 'failed'"),
                    "elements": q("SELECT COUNT(*) FROM elements"),
                    "chunks": q("SELECT COUNT(*) FROM chunks"),
                    "embeddings": q("SELECT COUNT(*) FROM embeddings"),
                    "conversations": q("SELECT COUNT(*) FROM conversations"),
                    "messages": q("SELECT COUNT(*) FROM messages")}


def _sections(doc: dict[str, Any]) -> list[dict[str, Any]]:
    bookmarks = (doc.get("metadata") or {}).get("bookmarks") or []
    if bookmarks:
        out, stack = [], []
        for b in bookmarks:
            level, title = int(b.get("level") or 1), " ".join(str(b.get("title") or "").split())
            if not title:
                continue
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
            out.append({"level": level, "title": title, "path": [t for _, t in stack],
                        "page": b.get("page") if (b.get("page") or 0) > 0 else None, "source": "outline"})
        return out
    out = []
    for e in sorted(doc.get("elements") or [], key=lambda x: x.get("order", 0)):
        if e["kind"] == "heading":
            out.append({"level": e.get("heading_level") or 1, "title": e["text"][:300],
                        "path": list(e.get("section_path") or []) + [e["text"][:300]], "page": e.get("page"),
                        "source": "heading"})
    return out


# ======================================================================= conversations
class ConversationRepository:
    MESSAGE_JSON = ("metadata",)

    def __init__(self, db: Database):
        self.db = db

    DEFAULT_TITLE = "New conversation"

    def create(self, title: str = "") -> int:
        title = " ".join(title.split())[:120] or self.DEFAULT_TITLE
        with self.db.transaction() as conn:
            return conn.execute("INSERT INTO conversations (title) VALUES (?)", (title,)).lastrowid

    def list(self, limit: int = 100, q: str | None = None) -> list[dict[str, Any]]:
        where, args = "", []
        if q:
            where = ("WHERE c.title LIKE ? ESCAPE '\\' OR EXISTS (SELECT 1 FROM messages m2 "
                     "WHERE m2.conversation_id = c.id AND m2.content LIKE ? ESCAPE '\\')")
            args = [_like(q), _like(q)]
        with self.db.read() as conn:
            return _rows(conn.execute(
                "SELECT c.id, c.title, c.created_at, c.updated_at, "
                "(SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id AND m.role = 'user') AS questions "
                f"FROM conversations c {where} ORDER BY c.updated_at DESC, c.id DESC LIMIT ?", (*args, limit)))

    def get(self, conversation_id: int, include_superseded: bool = False) -> dict[str, Any]:
        with self.db.read() as conn:
            conv = _row(conn.execute("SELECT * FROM conversations WHERE id = ?", (conversation_id,)).fetchone())
            if conv is None:
                raise NotFound(f"conversation {conversation_id}")
            sql = "SELECT * FROM messages WHERE conversation_id = ?"
            if not include_superseded:
                sql += " AND superseded = 0"
            messages = _rows(conn.execute(sql + " ORDER BY id", (conversation_id,)), self.MESSAGE_JSON)
            ids = [m["id"] for m in messages]
            citations: dict[int, list[dict]] = {}
            if ids:
                marks = ",".join("?" * len(ids))
                for c in _rows(conn.execute(f"SELECT * FROM citations WHERE message_id IN ({marks}) "
                                            "ORDER BY message_id, ordinal", ids)):
                    citations.setdefault(c["message_id"], []).append(c)
            saved = {r[0] for r in conn.execute(
                f"SELECT message_id FROM saved_answers WHERE message_id IN ({','.join('?' * len(ids))})", ids)} \
                if ids else set()
        for m in messages:
            m["citations"] = citations.get(m["id"], [])
            m["saved"] = m["id"] in saved
        conv["messages"] = messages
        return conv

    def rename(self, conversation_id: int, title: str) -> None:
        title = " ".join(title.split())[:120]
        if not title:
            raise ValueError("title must not be empty")
        with self.db.transaction() as conn:
            if conn.execute("UPDATE conversations SET title = ?, updated_at = ? WHERE id = ?",
                            (title, utcnow(), conversation_id)).rowcount == 0:
                raise NotFound(f"conversation {conversation_id}")

    def delete(self, conversation_id: int) -> None:
        with self.db.transaction() as conn:
            if conn.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,)).rowcount == 0:
                raise NotFound(f"conversation {conversation_id}")

    def exists(self, conversation_id: int) -> bool:
        with self.db.read() as conn:
            return conn.execute("SELECT 1 FROM conversations WHERE id = ?", (conversation_id,)).fetchone() is not None

    def add_user_message(self, conversation_id: int, content: str, code: str | None = None,
                         language: str | None = None) -> int:
        with self.db.transaction() as conn:
            message_id = conn.execute(
                "INSERT INTO messages (conversation_id, role, content, code, code_language) "
                "VALUES (?, 'user', ?, ?, ?)", (conversation_id, content, code, language)).lastrowid
            first = conn.execute("SELECT COUNT(*) FROM messages WHERE conversation_id = ?",
                                 (conversation_id,)).fetchone()[0] == 1
            if first:
                title = content if len(content) <= 70 else content[:70].rsplit(" ", 1)[0] + "…"
                conn.execute("UPDATE conversations SET title = ? WHERE id = ? AND title = ?",
                             (title, conversation_id, self.DEFAULT_TITLE))
            conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (utcnow(), conversation_id))
        return message_id

    def message(self, message_id: int) -> dict[str, Any]:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()
        if row is None:
            raise NotFound(f"message {message_id}")
        return _row(row, self.MESSAGE_JSON)  # type: ignore[return-value]

    def add_assistant_message(self, conversation_id: int, reply_to_id: int, content: str, *, status: str = "complete",
                              sufficiency: str | None = None, model: str | None = None,
                              retrieval_query: str | None = None, metadata: dict | None = None,
                              citations: list[dict[str, Any]] | None = None) -> int:
        with self.db.transaction() as conn:
            conn.execute("UPDATE messages SET superseded = 1 WHERE reply_to_id = ? AND superseded = 0",
                         (reply_to_id,))
            message_id = conn.execute(
                "INSERT INTO messages (conversation_id, role, content, status, sufficiency, reply_to_id, model, "
                "retrieval_query, metadata) VALUES (?, 'assistant', ?, ?, ?, ?, ?, ?, ?)",
                (conversation_id, content, status, sufficiency, reply_to_id, model, retrieval_query,
                 json.dumps(metadata or {}, ensure_ascii=False, default=str))).lastrowid
            for i, c in enumerate(citations or []):
                element_id = c.get("element_id")
                if element_id is None and c.get("version_id"):
                    row = conn.execute("SELECT id FROM elements WHERE version_id = ? AND element_key = ?",
                                       (c["version_id"], c["element_key"])).fetchone()
                    element_id = row[0] if row else None
                conn.execute(
                    "INSERT INTO citations (message_id, marker, ordinal, element_key, element_id, version_id, "
                    "document_id, document_title, version_label, edition, page, page_label, section, locator, "
                    "passage, kind) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (message_id, c["marker"], i, c["element_key"], element_id, c.get("version_id"),
                     c.get("document_id"), c["document_title"], c.get("version_label"), c.get("edition"),
                     c.get("page"), c.get("page_label"), c.get("section"), c["locator"], c["passage"],
                     c.get("kind")))
            conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (utcnow(), conversation_id))
        return message_id

    def history(self, conversation_id: int, before_message_id: int | None = None) -> list[dict[str, Any]]:
        """Completed question/answer pairs in order (current answers only)."""
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT u.id AS question_id, u.content AS question, a.id AS answer_id, a.content AS answer, "
                "u.code AS code, u.code_language AS language, a.metadata AS metadata "
                "FROM messages u JOIN messages a ON a.reply_to_id = u.id AND a.superseded = 0 "
                "AND a.status = 'complete' WHERE u.conversation_id = ? AND u.role = 'user' "
                + ("AND u.id < ? " if before_message_id else "") + "ORDER BY u.id",
                (conversation_id, before_message_id) if before_message_id else (conversation_id,)).fetchall()
        turns = []
        for row in _rows(rows):
            raw = row.pop("metadata", None)
            analysis = None
            if raw:
                try:
                    data = json.loads(raw) if isinstance(raw, str) else raw
                except json.JSONDecodeError:
                    data = {}
                found = (data or {}).get("code_analysis") or {}
                if found:
                    analysis = {"concepts": list(found.get("concepts") or [])[:8],
                                "identifiers": list(found.get("identifiers") or [])[:16]}
            row["analysis"] = analysis
            turns.append(row)
        return turns

    def set_summary(self, conversation_id: int, summary: str, upto_message_id: int) -> None:
        with self.db.transaction() as conn:
            conn.execute("UPDATE conversations SET summary = ?, summary_message_id = ? WHERE id = ?",
                         (summary, upto_message_id, conversation_id))

    def upsert_message_embedding(self, message_id: int, conversation_id: int, model: str,
                                 vector: np.ndarray, search_text: str) -> None:
        values = np.asarray(vector, dtype=np.float32).reshape(-1)
        dim = int(values.size)
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO message_embeddings (message_id, conversation_id, model, dim, embedding, search_text) "
                "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (message_id) DO UPDATE SET "
                "conversation_id = EXCLUDED.conversation_id, model = EXCLUDED.model, dim = EXCLUDED.dim, "
                "embedding = EXCLUDED.embedding, search_text = EXCLUDED.search_text",
                (message_id, conversation_id, model, dim, _pad(values), search_text))

    def message_vectors(self, conversation_id: int, message_ids: list[int]) -> dict[int, tuple[np.ndarray, str]]:
        """Vectors for these messages in this conversation only."""
        if not message_ids:
            return {}
        marks = ",".join("?" * len(message_ids))
        with self.db.read() as conn:
            rows = conn.execute(
                f"SELECT message_id, model, dim, embedding FROM message_embeddings "
                f"WHERE conversation_id = ? AND message_id IN ({marks})",
                (conversation_id, *message_ids)).fetchall()
        found: dict[int, tuple[np.ndarray, str]] = {}
        for row in rows:
            found[int(row["message_id"])] = (_trim(row["embedding"], int(row["dim"])), str(row["model"]))
        return found


# ======================================================================= learning
class LearningRepository:
    def __init__(self, db: Database):
        self.db = db

    # saved answers
    def save_answer(self, message_id: int, title: str | None = None, note: str | None = None) -> int:
        with self.db.transaction() as conn:
            answer = conn.execute("SELECT * FROM messages WHERE id = ? AND role = 'assistant'",
                                  (message_id,)).fetchone()
            if answer is None:
                raise NotFound(f"answer {message_id}")
            question = conn.execute("SELECT content FROM messages WHERE id = ?", (answer["reply_to_id"],)).fetchone()
            cites = _rows(conn.execute(
                "SELECT marker, element_key, version_id, document_id, document_title, version_label, edition, page, "
                "page_label, section, locator, passage, kind FROM citations WHERE message_id = ? ORDER BY ordinal",
                (message_id,)))
            q = question[0] if question else ""
            existing = conn.execute("SELECT id FROM saved_answers WHERE message_id = ?", (message_id,)).fetchone()
            if existing:
                return existing[0]
            return conn.execute(
                "INSERT INTO saved_answers (message_id, title, question, answer, citations, note) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (message_id, (title or q or "Saved answer")[:200], q, answer["content"],
                 json.dumps(cites, ensure_ascii=False), note)).lastrowid

    def list_saved(self, q: str | None = None) -> list[dict[str, Any]]:
        where, args = "", []
        if q:
            where = ("WHERE s.title LIKE ? ESCAPE '\\' OR s.question LIKE ? ESCAPE '\\' "
                     "OR s.answer LIKE ? ESCAPE '\\'")
            args = [_like(q)] * 3
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT s.*, m.conversation_id FROM saved_answers s LEFT JOIN messages m ON m.id = s.message_id "
                f"{where} ORDER BY s.created_at DESC", args).fetchall()
        return _rows(rows, ("citations",))

    def update_saved(self, saved_id: int, title: str | None, note: str | None) -> None:
        with self.db.transaction() as conn:
            row = conn.execute("SELECT title, note FROM saved_answers WHERE id = ?", (saved_id,)).fetchone()
            if row is None:
                raise NotFound(f"saved answer {saved_id}")
            conn.execute("UPDATE saved_answers SET title = ?, note = ? WHERE id = ?",
                         ((title or row["title"])[:200], note if note is not None else row["note"], saved_id))

    def delete_saved(self, saved_id: int) -> None:
        self._delete("saved_answers", saved_id)

    # bookmarks
    def add_bookmark(self, document_id: int, title: str, version_id: int | None = None, page: int | None = None,
                     element_key: str | None = None, note: str | None = None) -> int:
        with self.db.transaction() as conn:
            if conn.execute("SELECT 1 FROM documents WHERE id = ?", (document_id,)).fetchone() is None:
                raise NotFound(f"document {document_id}")
            return conn.execute(
                "INSERT INTO bookmarks (document_id, version_id, page, element_key, title, note) "
                "VALUES (?, ?, ?, ?, ?, ?)", (document_id, version_id, page, element_key, title[:200], note)).lastrowid

    def list_bookmarks(self, document_id: int | None = None) -> list[dict[str, Any]]:
        with self.db.read() as conn:
            sql = ("SELECT b.*, d.title AS document_title, v.file_type, v.doc_key FROM bookmarks b "
                   "JOIN documents d ON d.id = b.document_id "
                   "LEFT JOIN document_versions v ON v.id = COALESCE(b.version_id, d.current_version_id)")
            if document_id is not None:
                return _rows(conn.execute(sql + " WHERE b.document_id = ? ORDER BY b.created_at DESC", (document_id,)))
            return _rows(conn.execute(sql + " ORDER BY b.created_at DESC"))

    def update_bookmark(self, bookmark_id: int, title: str | None, note: str | None) -> None:
        with self.db.transaction() as conn:
            row = conn.execute("SELECT title, note FROM bookmarks WHERE id = ?", (bookmark_id,)).fetchone()
            if row is None:
                raise NotFound(f"bookmark {bookmark_id}")
            conn.execute("UPDATE bookmarks SET title = ?, note = ? WHERE id = ?",
                         ((title or row["title"])[:200], note if note is not None else row["note"], bookmark_id))

    def delete_bookmark(self, bookmark_id: int) -> None:
        self._delete("bookmarks", bookmark_id)

    # notes
    def add_note(self, title: str, body: str = "", document_id: int | None = None, version_id: int | None = None,
                 page: int | None = None, element_key: str | None = None, message_id: int | None = None) -> int:
        title, body = (title or "").strip(), body or ""
        if not title and not body.strip():
            raise ValueError("A note needs a title or some text.")
        title = title or body.strip().splitlines()[0][:80]
        with self.db.transaction() as conn:
            return conn.execute(
                "INSERT INTO notes (title, body, document_id, version_id, page, element_key, message_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (title[:200], body, document_id, version_id, page, element_key, message_id)).lastrowid

    def list_notes(self, q: str | None = None, document_id: int | None = None) -> list[dict[str, Any]]:
        where, args = [], []
        if q:
            where.append("(n.title LIKE ? ESCAPE '\\' OR n.body LIKE ? ESCAPE '\\')")
            args += [_like(q), _like(q)]
        if document_id is not None:
            where.append("n.document_id = ?")
            args.append(document_id)
        with self.db.read() as conn:
            return _rows(conn.execute(
                "SELECT n.*, d.title AS document_title, v.file_type, m.conversation_id FROM notes n "
                "LEFT JOIN documents d ON d.id = n.document_id "
                "LEFT JOIN document_versions v ON v.id = COALESCE(n.version_id, d.current_version_id) "
                "LEFT JOIN messages m ON m.id = n.message_id"
                + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY n.updated_at DESC", args))

    def update_note(self, note_id: int, title: str | None, body: str | None) -> None:
        with self.db.transaction() as conn:
            row = conn.execute("SELECT title, body FROM notes WHERE id = ?", (note_id,)).fetchone()
            if row is None:
                raise NotFound(f"note {note_id}")
            conn.execute("UPDATE notes SET title = ?, body = ?, updated_at = ? WHERE id = ?",
                         ((title or row["title"])[:200], body if body is not None else row["body"], utcnow(),
                          note_id))

    def delete_note(self, note_id: int) -> None:
        self._delete("notes", note_id)

    def _delete(self, table: str, row_id: int) -> None:
        with self.db.transaction() as conn:
            if conn.execute(f"DELETE FROM {table} WHERE id = ?", (row_id,)).rowcount == 0:
                raise NotFound(f"{table} {row_id}")


# ======================================================================= settings
class SettingsRepository:
    def __init__(self, db: Database):
        self.db = db

    def all(self) -> dict[str, Any]:
        with self.db.read() as conn:
            return {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM app_settings")}

    def update(self, values: dict[str, Any]) -> None:
        with self.db.transaction() as conn:
            for key, value in values.items():
                conn.execute(
                    "INSERT INTO app_settings (key, value, updated_at) VALUES (?, ?, ?) "
                    "ON CONFLICT (key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                    (key, json.dumps(value), utcnow()))
