"""Maintenance commands.

    python -m eventwise.admin migrate            # back up (if needed) and apply pending migrations
    python -m eventwise.admin status             # schema version and record counts
    python -m eventwise.admin backup [--out F]   # pg_dump of the database
    python -m eventwise.admin verify             # integrity, files, hashes, vectors
    python -m eventwise.admin import PATH...     # add PDF/DOCX files or folders and process them now
    python -m eventwise.admin import-legacy      # copy the old .cache index into the library (no re-embedding)
    python -m eventwise.admin import-sqlite PATH # copy an existing SQLite library (ids preserved, file kept)
    python -m eventwise.admin reprocess --outdated
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from .db import Database, apply_migrations, migration_status
from .db.connection import as_dict
from .db.repositories import DocumentRepository
from .settings import PROJECT_ROOT, Settings


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _open(settings: Settings, migrate: bool = True) -> Database:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    db = Database(settings.database)
    if migrate:
        apply_migrations(db)
    return db


def backup(settings: Settings, out: Path | None = None, label: str = "manual") -> Path:
    db = Database(settings.database)
    target = out or settings.backups_dir / f"eventwise-{label}-{_stamp()}.sql"
    target.parent.mkdir(parents=True, exist_ok=True)
    db.backup(target)
    if b"PostgreSQL database dump" not in target.read_bytes()[:200]:
        raise RuntimeError(f"backup at {target} is not a PostgreSQL dump")
    return target


def cmd_migrate(settings: Settings, args) -> int:
    existed = Database(settings.database).reachable()
    db = _open(settings, migrate=False)
    status = migration_status(db)
    if not status["pending"]:
        print(f"Schema is up to date (version {status['current']}).")
        return 0
    if existed and status["current"] > 0:
        print(f"Backup written to {backup(settings, label='pre-migration')}")
    applied = apply_migrations(db)
    print(f"Applied migrations: {applied}")
    return 0


def cmd_status(settings: Settings, args) -> int:
    if not Database(settings.database).reachable():
        print(f"Cannot reach {settings.database}")
        return 1
    db = _open(settings, migrate=False)
    out = {"database": str(settings.database), "migrations": migration_status(db),
           "counts": DocumentRepository(db).counts()}
    print(json.dumps(out, indent=1, default=str))
    return 0


def cmd_backup(settings: Settings, args) -> int:
    if not Database(settings.database).reachable():
        print(f"Cannot reach {settings.database}", file=sys.stderr)
        return 1
    print(f"Backup written to {backup(settings, Path(args.out) if args.out else None)}")
    print(f"Original documents are stored in {settings.documents_dir} (copy that folder to back them up).")
    return 0


def verify(settings: Settings, db: Database) -> list[str]:
    problems: list[str] = []
    problems += [f"database: {p}" for p in db.integrity_check()[:20]]
    with db.read() as conn:
        versions = [as_dict(r) for r in conn.execute("SELECT * FROM document_versions")]
        for v in versions:
            label = f"version {v['id']} ({v['original_filename']})"
            path = settings.data_dir / v["stored_path"]
            if not path.is_file():
                problems.append(f"{label}: original file missing at {v['stored_path']}")
            else:
                h = hashlib.sha256()
                with path.open("rb") as fh:
                    for block in iter(lambda: fh.read(1 << 20), b""):
                        h.update(block)
                if h.hexdigest() != v["content_sha256"]:
                    problems.append(f"{label}: file hash does not match the database")
            if v["status"] != "ready":
                continue
            if not (settings.extracted_dir / v["doc_key"] / "document.json").is_file():
                problems.append(f"{label}: extracted content missing")
            chunks = conn.execute("SELECT COUNT(*) FROM chunks WHERE version_id = ?", (v["id"],)).fetchone()[0]
            good = conn.execute(
                "SELECT COUNT(*) FROM embeddings e JOIN chunks c ON c.id = e.chunk_id WHERE c.version_id = ? "
                "AND vector_dims(e.embedding) = 384 AND e.dim <= 384", (v["id"],)).fetchone()[0]
            if chunks == 0 or good != chunks:
                problems.append(f"{label}: {chunks} chunks but {good} valid embeddings")
    return problems


def cmd_verify(settings: Settings, args) -> int:
    db = _open(settings, migrate=False)
    problems = verify(settings, db)
    counts = DocumentRepository(db).counts()
    print(json.dumps(counts))
    if problems:
        print("Problems found:")
        for p in problems:
            print(f"- {p}")
        return 1
    print("OK: database, files, hashes and embeddings are consistent.")
    return 0


def _library(settings: Settings, db: Database):
    from .indexing.embeddings import SentenceTransformerEmbedder
    from .library.service import LibraryService

    embedder = SentenceTransformerEmbedder(settings.embedding_model, str(settings.model_cache_dir),
                                           allow_download=False)
    return LibraryService(settings, db, embedder)


def cmd_import(settings: Settings, args) -> int:
    db = _open(settings)
    library = _library(settings, db)
    files: list[Path] = []
    for raw in args.paths:
        p = Path(raw)
        files += sorted(x for x in p.rglob("*") if x.suffix.lower() in (".pdf", ".docx")) if p.is_dir() else [p]
    results = [library.import_file(f, source="cli") for f in files]
    for r in results:
        print(f"{r.status:9} {r.filename}: {r.message}")
    library.start()
    library.wait_idle(timeout=24 * 3600)
    library.stop()
    repo = DocumentRepository(db)
    failed = 0
    for r in results:
        if r.version_id and r.status == "queued":
            v = repo.version(r.version_id)
            print(f"{v['status']:9} {v['original_filename']}" + (f" — {v['error']}" if v["error"] else ""))
            failed += v["status"] == "failed"
    return 1 if failed else 0


def cmd_import_legacy(settings: Settings, args) -> int:
    from .library.legacy import import_legacy

    db = _open(settings)
    if not args.dry_run and Database(settings.database).reachable():
        print(f"Backup written to {backup(settings, label='pre-legacy-import')}")
    report = import_legacy(settings, db, Path(args.index), Path(args.extracted), dry_run=args.dry_run,
                           embedder_name=f"st:{settings.embedding_model}")
    data = report.to_dict()
    for item in data["imported"]:
        print(f"imported  {item['name']} ({item['chunks']} chunks)")
    for item in data["skipped"]:
        print(f"skipped   {item['name']}: {item['reason']}")
    for item in data["failed"]:
        print(f"FAILED    {item['name']}: {item['error']}")
    print(json.dumps(data["counts"]))
    if not args.dry_run:
        problems = verify(settings, db)
        print("Verification: OK" if not problems else "Verification problems:\n- " + "\n- ".join(problems))
        if problems:
            return 1
    return 1 if data["failed"] else 0


def cmd_import_sqlite(settings: Settings, args) -> int:
    from .db.sqlite_import import import_sqlite

    db = _open(settings)
    counts = import_sqlite(Path(args.path), db)
    print(json.dumps(counts))
    problems = verify(settings, db)
    print("Verification: OK" if not problems else "Verification problems:\n- " + "\n- ".join(problems))
    return 1 if problems else 0


def cmd_reprocess(settings: Settings, args) -> int:
    from .library.service import EXTRACTOR_VERSION

    db = _open(settings)
    with db.read() as conn:
        sql = "SELECT id, original_filename FROM document_versions WHERE status IN ('ready', 'failed')"
        if args.outdated:
            sql += f" AND COALESCE(extractor_version, '') != '{EXTRACTOR_VERSION}'"
        rows = [as_dict(r) for r in conn.execute(sql)]
    if args.version:
        rows = [r for r in rows if r["id"] in args.version]
    if not rows:
        print("Nothing to reprocess.")
        return 0
    library = _library(settings, db)
    for r in rows:
        library.reprocess(r["id"])
        print(f"queued {r['original_filename']}")
    library.start()
    library.wait_idle(timeout=24 * 3600)
    library.stop()
    repo = DocumentRepository(db)
    failed = [r for r in rows if repo.version(r["id"])["status"] == "failed"]
    for r in failed:
        print(f"FAILED {r['original_filename']}: {repo.version(r['id'])['error']}")
    print(f"Reprocessed {len(rows) - len(failed)} of {len(rows)}.")
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m eventwise.admin", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("migrate")
    sub.add_parser("status")
    p = sub.add_parser("backup")
    p.add_argument("--out")
    sub.add_parser("verify")
    p = sub.add_parser("import")
    p.add_argument("paths", nargs="+")
    p = sub.add_parser("import-legacy")
    p.add_argument("--index", default=str(PROJECT_ROOT / ".cache" / "index"))
    p.add_argument("--extracted", default=str(PROJECT_ROOT / ".cache" / "extracted"))
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("import-sqlite")
    p.add_argument("path")
    p = sub.add_parser("reprocess")
    p.add_argument("--outdated", action="store_true", help="Only versions made by an older extractor")
    p.add_argument("--version", type=int, action="append", help="Specific version IDs")
    args = parser.parse_args(argv)
    settings = Settings.from_env()
    settings.validate()
    from .logging_setup import configure_logging

    configure_logging(settings.logs_dir, "WARNING")
    handlers = {"migrate": cmd_migrate, "status": cmd_status, "backup": cmd_backup, "verify": cmd_verify,
                "import": cmd_import, "import-legacy": cmd_import_legacy, "import-sqlite": cmd_import_sqlite,
                "reprocess": cmd_reprocess}
    return handlers[args.command](settings, args)


if __name__ == "__main__":
    sys.exit(main())
