"""Document library: uploads, background processing, reprocessing and deletion.

Processing order for one version: extract (isolated process) -> build units ->
embed locally -> write pages/sections/elements/chunks/embeddings in one
transaction -> mark ready. A version is processed once; restarting the
application resumes only versions that were queued or interrupted.
"""

from __future__ import annotations

import json
import logging
import queue
import shutil
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO, Callable

from ..config import IndexConfig
from ..db.connection import Database
from ..db.repositories import DocumentRepository
from ..indexing.units import UNITS_VERSION, build_units
from ..settings import Settings
from .extract_worker import ExtractionFailed, extract_isolated
from .storage import DocumentStore, UploadRejected

log = logging.getLogger(__name__)

EXTRACTOR_VERSION = "extract-v3"  # bump when extraction output changes; older versions show "reprocess available"


@dataclass
class UploadResult:
    filename: str
    status: str  # queued | duplicate | rejected
    message: str
    document_id: int | None = None
    version_id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


class LibraryService:
    def __init__(self, settings: Settings, db: Database, embedder, isolate_extraction: bool = True):
        self.settings = settings
        self.db = db
        self.repo = DocumentRepository(db)
        self.embedder = embedder
        self.isolate = isolate_extraction
        self.store = DocumentStore(settings.documents_dir, settings.data_dir / "tmp",
                                   settings.max_file_mb * 1024 * 1024)
        self.index_config = IndexConfig()
        self._queue: "queue.Queue[int | None]" = queue.Queue()
        self._thread: threading.Thread | None = None
        self._current: int | None = None
        self._pending: set[int] = set()
        self._pending_lock = threading.Lock()
        self.on_change: Callable[[], None] | None = None

    # ------------------------------------------------------------ lifecycle
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        for version in self.repo.unfinished_versions():
            if version["status"] == "processing":
                log.warning("resuming interrupted processing", extra={"event": "resume", "version_id": version["id"]})
                self.repo.set_status(version["id"], "queued", "queued", 0.0)
            self._enqueue(version["id"])
        self._thread = threading.Thread(target=self._run, name="eventwise-library", daemon=True)
        self._thread.start()

    def _enqueue(self, version_id: int) -> None:
        with self._pending_lock:
            if version_id in self._pending:
                return
            self._pending.add(version_id)
        self._queue.put(version_id)

    def stop(self, timeout: float = 5.0) -> None:
        if self._thread and self._thread.is_alive():
            self._queue.put(None)
            self._thread.join(timeout)

    def wait_idle(self, timeout: float = 600.0) -> None:
        """Block until queued work is done (used by tests and the CLI)."""
        import time

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._queue.unfinished_tasks == 0:
                return
            time.sleep(0.05)
        raise TimeoutError("library processing did not finish in time")

    def status(self) -> dict[str, Any]:
        return {"worker_alive": bool(self._thread and self._thread.is_alive()), "queue": self._queue.qsize(),
                "current_version_id": self._current}

    # ------------------------------------------------------------ uploads
    def upload(self, files: list[tuple[str, BinaryIO]], document_id: int | None = None,
               version_label: str | None = None) -> list[UploadResult]:
        if not files:
            raise UploadRejected("Choose at least one PDF or DOCX file.")
        if document_id is not None and len(files) != 1:
            raise UploadRejected("Upload exactly one file when adding a new version.")
        results = []
        for raw_name, handle in files:
            try:
                received = self.store.receive(raw_name, handle)
            except UploadRejected as exc:
                results.append(UploadResult(raw_name or "(unnamed)", "rejected", str(exc)))
                continue
            try:
                results.append(self._accept(received, document_id, version_label))
            except Exception:
                self.store.discard(received)
                raise
        return results

    def _accept(self, received, document_id: int | None, version_label: str | None) -> UploadResult:
        """Claim one hash under a transaction lock, then queue processing outside it.

        The lock closes the gap where two identical uploads both see no row, both
        store the file, and the loser deletes the winner's copy on the unique-constraint error.
        """
        outcome = ""
        doc_id = version_id = None
        with self.db.transaction() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(?, 0))", (received.sha256,))
            row = conn.execute(
                "SELECT v.id, v.document_id, v.version_number, v.status, v.stored_path, d.title "
                "FROM document_versions v JOIN documents d ON d.id = v.document_id "
                "WHERE v.content_sha256 = ?", (received.sha256,)).fetchone()
            if row is not None and row["status"] != "failed":
                outcome = "duplicate"
                doc_id, version_id = row["document_id"], row["id"]
                title, number = row["title"], row["version_number"]
            elif row is not None:
                outcome = "retry"
                doc_id, version_id = row["document_id"], row["id"]
                target = self.settings.data_dir / row["stored_path"]
                if not target.is_file():
                    self.store.commit(received, self.settings.data_dir)
                conn.execute(
                    "UPDATE document_versions SET status = 'queued', stage = 'queued', progress = 0, error = NULL "
                    "WHERE id = ?", (version_id,))
            else:
                outcome = "queued"
                rel = self.store.commit(received, self.settings.data_dir)
                try:
                    doc_id, version_id = self.repo.create_version(
                        conn, title=Path(received.display_name).stem.replace("_", " ").strip() or received.display_name,
                        original_filename=received.display_name, sha256=received.sha256, stored_path=rel,
                        file_type=received.file_type, size_bytes=received.size, document_id=document_id,
                        label=version_label)
                except Exception:
                    self._remove_unreferenced(rel)
                    raise
        self.store.discard(received)
        if outcome == "duplicate":
            return UploadResult(
                received.display_name, "duplicate",
                f"Already in the library as '{title}' (version {number}); it was not processed again.",
                doc_id, version_id)
        self._enqueue(version_id)
        if outcome == "retry":
            message = ("Previous processing failed. The same file was queued again and was not stored a second time.")
        else:
            message = "Queued for processing."
            log.info("upload_queued", extra={"event": "upload_queued", "version_id": version_id,
                                             "document_id": doc_id, "bytes": received.size})
        return UploadResult(received.display_name, "queued", message, doc_id, version_id)

    def _remove_unreferenced(self, rel: str) -> None:
        """Delete a stored original only when no version row points at it."""
        with self.db.read() as conn:
            owned = conn.execute("SELECT 1 FROM document_versions WHERE stored_path = ?", (rel,)).fetchone()
        if owned is None:
            (self.settings.data_dir / rel).unlink(missing_ok=True)

    def import_file(self, path: Path, source: str = "cli") -> UploadResult:
        with path.open("rb") as fh:
            result = self.upload([(path.name, fh)])[0]
        if source != "upload" and result.status == "queued":
            with self.db.transaction() as conn:
                conn.execute("UPDATE documents SET source = ? WHERE id = ?", (source, result.document_id))
        return result

    def reprocess(self, version_id: int) -> None:
        version = self.repo.version(version_id)
        if version["status"] in ("queued", "processing"):
            raise UploadRejected("This document is already being processed.", 409)
        self.repo.set_status(version_id, "queued", "queued", 0.0)
        self._enqueue(version_id)

    def delete_document(self, document_id: int) -> None:
        versions = self.repo.delete_document(document_id)
        for v in versions:
            try:
                self.store.resolve(self.settings.data_dir, v["stored_path"]).unlink(missing_ok=True)
            except UploadRejected:
                log.error("refusing to delete file outside the document store", extra={"path": v["stored_path"]})
            shutil.rmtree(self.settings.extracted_dir / v["doc_key"], ignore_errors=True)
        self._changed()

    # ------------------------------------------------------------ worker
    def _run(self) -> None:
        while True:
            version_id = self._queue.get()
            try:
                if version_id is None:
                    return
                with self._pending_lock:
                    self._pending.discard(version_id)
                self._current = version_id
                self.process(version_id)
            except Exception:  # process() records failures; this guards the worker loop itself
                log.exception("worker error", extra={"version_id": version_id})
            finally:
                self._current = None
                self._queue.task_done()

    def process(self, version_id: int) -> None:
        try:
            version = self.repo.version(version_id)
        except LookupError:
            return  # deleted while queued
        if version["status"] == "ready":
            return
        log.info("processing_started", extra={"event": "processing_started", "version_id": version_id})
        try:
            self.repo.set_status(version_id, "processing", "extracting", 0.05)
            source = self.store.resolve(self.settings.data_dir, version["stored_path"])
            if not source.is_file():
                raise ExtractionFailed("The original file is missing from the document store.")
            doc_json = extract_isolated(source, self.settings.extracted_dir, version["doc_key"],
                                        self.settings.extraction_timeout_s, self.isolate)
            doc = json.loads(doc_json.read_text())
            if doc.get("status") == "failed":
                reasons = "; ".join(i["message"] for i in doc.get("issues") or [] if i.get("severity") == "error")
                raise ExtractionFailed(reasons or "The document could not be read.")
            doc["doc_name"] = version["original_filename"]
            self.repo.set_status(version_id, "processing", "chunking", 0.5)
            units = build_units(doc, self.index_config)
            self.repo.set_status(version_id, "processing", "embedding", 0.6)
            vectors = self.embedder.encode([u.search_text for u in units])
            self.repo.set_status(version_id, "processing", "saving", 0.9)
            with self.db.transaction() as conn:
                if conn.execute("SELECT 1 FROM document_versions WHERE id = ?", (version_id,)).fetchone() is None:
                    return
                stats = self.repo.replace_content(conn, version_id, doc, units, vectors, self.embedder.name,
                                                  EXTRACTOR_VERSION, UNITS_VERSION)
            log.info("processing_finished", extra={"event": "processing_finished", "version_id": version_id, **stats})
            self._changed()
        except Exception as exc:
            message = str(exc) if isinstance(exc, (ExtractionFailed, UploadRejected)) else \
                f"Processing failed: {type(exc).__name__}: {exc}"
            message = message.replace(str(self.settings.data_dir / version["stored_path"]),
                                      version["original_filename"]).replace(str(self.settings.data_dir), "")
            log.exception("processing_failed", extra={"event": "processing_failed", "version_id": version_id})
            try:
                self.repo.set_status(version_id, "failed", "failed", 0.0, message[:1000])
            except LookupError:
                pass

    def _changed(self) -> None:
        if self.on_change:
            try:
                self.on_change()
            except Exception:
                log.exception("on_change callback failed")
