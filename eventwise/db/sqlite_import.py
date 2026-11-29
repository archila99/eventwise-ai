"""Copy an existing SQLite library into PostgreSQL without deleting the SQLite file.

Identifiers are preserved, so citations keep their element and document ids.
Embeddings are zero-padded to 384 dimensions; cosine similarity is unchanged.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import numpy as np

from .connection import Database
from .repositories import _pad

_TABLES = {
    "document_versions": (
        "id", "document_id", "version_number", "label", "content_sha256", "doc_key", "original_filename",
        "stored_path", "file_type", "size_bytes", "page_count", "status", "stage", "progress", "error",
        "attempts", "extraction_status", "extractor_version", "units_version", "embedder", "embedding_dim",
        "metadata", "stats", "created_at", "processing_started_at", "processed_at"),
    "pages": ("version_id", "page_number", "label", "width", "height"),
    "sections": ("id", "version_id", "ordinal", "level", "title", "path", "page_start", "source"),
    "elements": (
        "id", "version_id", "element_key", "kind", "ordinal", "page", "page_label", "section_path", "outline",
        "label", "caption", "text", "language", "image_path", "data"),
    "chunks": ("id", "version_id", "element_id", "unit_key", "ordinal", "kind", "content", "search_text", "unit"),
    "tags": ("id", "kind", "name"),
    "document_tags": ("document_id", "tag_id"),
    "conversations": ("id", "title", "summary", "summary_message_id", "created_at", "updated_at"),
    "messages": (
        "id", "conversation_id", "role", "content", "status", "sufficiency", "reply_to_id", "superseded",
        "model", "retrieval_query", "metadata", "created_at"),
    "citations": (
        "id", "message_id", "marker", "ordinal", "element_key", "element_id", "version_id", "document_id",
        "document_title", "version_label", "edition", "page", "page_label", "section", "locator", "passage", "kind"),
    "saved_answers": ("id", "message_id", "title", "question", "answer", "citations", "note", "created_at"),
    "bookmarks": ("id", "document_id", "version_id", "page", "element_key", "title", "note", "created_at"),
    "notes": (
        "id", "title", "body", "document_id", "version_id", "page", "element_key", "message_id", "created_at",
        "updated_at"),
    "app_settings": ("key", "value", "updated_at"),
}
_SEQUENCES = (
    "documents", "document_versions", "sections", "elements", "chunks", "tags", "conversations", "messages",
    "citations", "saved_answers", "bookmarks", "notes",
)


def _rows(src: sqlite3.Connection, table: str, columns: tuple[str, ...]) -> list[tuple]:
    return [tuple(r) for r in src.execute(f"SELECT {', '.join(columns)} FROM {table}")]


def _insert(conn, table: str, columns: tuple[str, ...], rows: list[tuple]) -> None:
    if not rows:
        return
    marks = ", ".join("?" * len(columns))
    conn.executemany(f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({marks})", rows)


def import_sqlite(path: Path, db: Database) -> dict[str, int]:
    """Copy every library row. Refuses to run when PostgreSQL already has documents."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(path)
    with db.read() as conn:
        if conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]:
            raise RuntimeError("PostgreSQL already has documents; the SQLite file was left untouched")
    src = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        counts = {}
        with db.transaction() as conn:
            docs = _rows(src, "documents", (
                "id", "title", "title_source", "authors", "edition", "publisher", "published_year", "description",
                "source", "created_at", "updated_at"))
            _insert(conn, "documents", (
                "id", "title", "title_source", "authors", "edition", "publisher", "published_year", "description",
                "source", "created_at", "updated_at"), docs)
            counts["documents"] = len(docs)
            for table, columns in _TABLES.items():
                rows = _rows(src, table, columns)
                _insert(conn, table, columns, rows)
                counts[table] = len(rows)
            vectors = src.execute("SELECT chunk_id, model, dim, vector FROM embeddings").fetchall()
            for chunk_id, model, dim, blob in vectors:
                values = np.frombuffer(blob, dtype=np.float32)
                if values.size != dim:
                    raise RuntimeError(f"chunk {chunk_id} vector has {values.size} values, dim {dim}")
                conn.execute("INSERT INTO embeddings (chunk_id, model, dim, embedding) VALUES (?, ?, ?, ?)",
                             (chunk_id, model, dim, _pad(values.copy())))
            counts["embeddings"] = len(vectors)
            for doc_id, version_id in src.execute("SELECT id, current_version_id FROM documents"):
                if version_id is not None:
                    conn.execute("UPDATE documents SET current_version_id = ? WHERE id = ?", (version_id, doc_id))
            generation = src.execute("SELECT generation FROM library_state WHERE id = 1").fetchone()
            if generation:
                conn.execute("UPDATE library_state SET generation = ? WHERE id = 1", (generation[0],))
            for table in _SEQUENCES:
                conn.execute(
                    f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
                    f"GREATEST((SELECT COALESCE(MAX(id), 1) FROM {table}), 1))")
        return counts
    finally:
        src.close()
