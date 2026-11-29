"""Versioned SQL migrations (``eventwise/db/migrations/NNNN_name.sql``).

Each migration runs once, inside a transaction, and is recorded with its
checksum. Editing an applied migration is reported as an error; add a new
migration instead.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from .connection import Database

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
_NAME = re.compile(r"^(\d{4})_([\w-]+)\.sql$")


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    path: Path

    @property
    def sql(self) -> str:
        return self.path.read_text()

    @property
    def checksum(self) -> str:
        return hashlib.sha256(self.sql.encode()).hexdigest()


def discover(directory: Path = MIGRATIONS_DIR) -> list[Migration]:
    found = []
    for path in sorted(directory.glob("*.sql")):
        match = _NAME.match(path.name)
        if match:
            found.append(Migration(int(match.group(1)), match.group(2), path))
    versions = [m.version for m in found]
    if len(versions) != len(set(versions)):
        raise RuntimeError("Duplicate migration version numbers")
    return found


def _ensure_table(db: Database) -> None:
    with db.read() as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " version INTEGER PRIMARY KEY, name TEXT NOT NULL, checksum TEXT NOT NULL,"
            " applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')))"
        )


def migration_status(db: Database, directory: Path = MIGRATIONS_DIR) -> dict:
    _ensure_table(db)
    with db.read() as conn:
        applied = {r["version"]: dict(r) for r in conn.execute("SELECT * FROM schema_migrations")}
    available = discover(directory)
    modified = [m.version for m in available if m.version in applied and applied[m.version]["checksum"] != m.checksum]
    pending = [m.version for m in available if m.version not in applied]
    return {"current": max(applied, default=0), "latest": max((m.version for m in available), default=0),
            "pending": pending, "modified": modified}


def apply_migrations(db: Database, directory: Path = MIGRATIONS_DIR) -> list[int]:
    """Apply pending migrations in order; returns the versions applied."""
    status = migration_status(db, directory)
    if status["modified"]:
        raise RuntimeError(f"Applied migrations were edited: {status['modified']}. Add a new migration instead.")
    done = []
    for migration in discover(directory):
        if migration.version not in status["pending"]:
            continue
        conn = db.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                for statement in _statements(migration.sql):
                    conn.execute(statement)
                conn.execute("INSERT INTO schema_migrations (version, name, checksum) VALUES (?, ?, ?)",
                             (migration.version, migration.name, migration.checksum))
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")
        finally:
            conn.close()
        done.append(migration.version)
    return done


def _statements(sql: str) -> list[str]:
    """Split a migration into statements (no triggers with inner semicolons are used)."""
    lines = [line for line in sql.splitlines() if not line.strip().startswith("--")]
    return [s.strip() for s in "\n".join(lines).split(";") if s.strip()]
