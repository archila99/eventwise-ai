"""One-way import of the earlier file-based index (``.cache/index`` + ``.cache/extracted``).

Nothing under ``data/`` or ``.cache/`` is modified: originals and extraction
output are copied into ``var/``, and the stored chunks and MiniLM vectors are
reused as they are, so no document is processed or embedded again. Imported
versions keep ``extractor_version = 'legacy'`` and can be reprocessed later
to gain code blocks and outline metadata.
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..db.connection import Database
from ..db.repositories import DocumentRepository
from ..indexing.index import IndexStore
from ..settings import PROJECT_ROOT, Settings
from .storage import DocumentStore, file_type_for

log = logging.getLogger(__name__)

LEGACY_CATEGORY = "EventWise competition corpus"


@dataclass
class LegacyReport:
    imported: list[dict[str, Any]] = field(default_factory=list)
    skipped: list[dict[str, Any]] = field(default_factory=list)
    failed: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"imported": self.imported, "skipped": self.skipped, "failed": self.failed,
                "counts": {"imported": len(self.imported), "skipped": len(self.skipped),
                           "failed": len(self.failed)}}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def import_legacy(settings: Settings, db: Database, index_dir: Path, extracted_dir: Path,
                  root: Path = PROJECT_ROOT, dry_run: bool = False, category: str | None = LEGACY_CATEGORY,
                  embedder_name: str | None = None) -> LegacyReport:
    report = LegacyReport()
    store = IndexStore(index_dir)
    manifest = store.read_manifest()
    dim = int(manifest.get("dim") or 0)
    embedder = manifest.get("embedder") or ""
    if embedder_name and embedder != embedder_name:
        raise ValueError(f"Legacy vectors were made with {embedder!r}, the app uses {embedder_name!r}.")
    units_version = manifest.get("units_version") or "legacy"
    repo = DocumentRepository(db)
    docs = DocumentStore(settings.documents_dir, settings.data_dir / "tmp", settings.max_file_mb * 1024 * 1024)

    for doc_id, info in sorted(manifest.get("documents", {}).items(), key=lambda kv: kv[1].get("source_path", "")):
        name = info.get("doc_name") or doc_id
        entry = {"doc_key": doc_id, "name": name, "source_path": info.get("source_path")}
        created: list[Path] = []
        try:
            if info.get("status") == "failed" or not info.get("n_units"):
                report.skipped.append({**entry, "reason": "not indexed in the legacy index"})
                continue
            source = (root / info["source_path"]).resolve()
            if not source.is_file():
                report.skipped.append({**entry, "reason": "original file not found"})
                continue
            sha = _sha256(source)
            if sha[:16] != doc_id:
                report.skipped.append({**entry, "reason": "file changed since it was indexed; upload it instead"})
                continue
            if repo.find_version_by_sha(sha):
                report.skipped.append({**entry, "reason": "already in the library"})
                continue
            legacy_extracted = extracted_dir / doc_id
            document_json = legacy_extracted / "document.json"
            if not document_json.is_file():
                report.skipped.append({**entry, "reason": "legacy extraction output missing"})
                continue
            units, vectors = store.load_doc(doc_id, int(info["n_units"]), dim)
            if dry_run:
                report.imported.append({**entry, "chunks": len(units), "dry_run": True})
                continue

            file_type = file_type_for(source.name)
            rel = docs.relative_path(sha, file_type)
            target = settings.data_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.exists():
                shutil.copy2(source, target)
                target.chmod(0o600)
                created.append(target)
            if _sha256(target) != sha:
                raise RuntimeError("copied file does not match the original hash")
            dest_extracted = settings.extracted_dir / doc_id
            if dest_extracted.exists():
                shutil.rmtree(dest_extracted)
            shutil.copytree(legacy_extracted, dest_extracted)
            created.append(dest_extracted)
            doc = json.loads(document_json.read_text())
            doc["doc_name"] = name
            title = Path(name).stem.replace("_", " ").strip() or name
            with db.transaction() as conn:
                document_id, version_id = repo.create_version(
                    conn, title=title, original_filename=name, sha256=sha, stored_path=rel, file_type=file_type,
                    size_bytes=source.stat().st_size, source="legacy_import")
                repo.replace_content(conn, version_id, doc, units, vectors, embedder, "legacy", units_version)
                if category:
                    tag_id = repo.ensure_tag(conn, "category", category)
                    conn.execute("INSERT OR IGNORE INTO document_tags (document_id, tag_id) VALUES (?, ?)",
                                 (document_id, tag_id))
                n_chunks = conn.execute("SELECT COUNT(*) FROM chunks WHERE version_id = ?", (version_id,)).fetchone()[0]
                n_vectors = conn.execute(
                    "SELECT COUNT(*) FROM embeddings e JOIN chunks c ON c.id = e.chunk_id WHERE c.version_id = ? "
                    "AND e.dim = ? AND vector_dims(e.embedding) = 384", (version_id, dim)).fetchone()[0]
                if n_chunks != len(units) or n_vectors != len(units):
                    raise RuntimeError(f"verification failed: {n_chunks} chunks / {n_vectors} vectors, "
                                       f"expected {len(units)}")
            report.imported.append({**entry, "document_id": document_id, "version_id": version_id,
                                    "chunks": n_chunks, "sha256": sha})
            log.info("legacy document imported", extra={"event": "legacy_import", "doc_key": doc_id,
                                                        "chunks": n_chunks})
        except Exception as exc:
            for path in created:  # the transaction rolled back; remove the copies made for it
                shutil.rmtree(path, ignore_errors=True) if path.is_dir() else path.unlink(missing_ok=True)
            report.failed.append({**entry, "error": f"{type(exc).__name__}: {exc}"})
            log.exception("legacy import failed", extra={"doc_key": doc_id})
    return report
