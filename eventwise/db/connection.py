"""PostgreSQL connections and transactions.

Each unit of work opens its own short-lived connection, so FastAPI's thread
pool and the ingestion worker can share one database. Statements still use
``?`` placeholders; they are translated here.
"""

from __future__ import annotations

import re
import subprocess
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator
from urllib.parse import urlparse

import psycopg
from pgvector.psycopg import register_vector

from ..settings import PROJECT_ROOT

_INSERT_OR_IGNORE = re.compile(r"INSERT\s+OR\s+IGNORE", re.IGNORECASE)
_INSERT_TABLE = re.compile(r"^\s*INSERT\s+INTO\s+(\w+)", re.IGNORECASE)
# Tables whose INSERT should report the new id (sqlite lastrowid).
_ID_TABLES = frozenset({
    "documents", "document_versions", "sections", "elements", "chunks", "tags",
    "conversations", "messages", "citations", "saved_answers", "bookmarks", "notes",
    "api_usage",
})
_DATA_TABLES = (
    "api_usage", "citations", "saved_answers", "bookmarks", "notes", "message_embeddings", "messages", "conversations",
    "embeddings", "chunks", "elements", "sections", "pages", "document_tags", "tags",
    "app_settings", "documents", "document_versions", "library_state",
)


class NotFound(LookupError):
    pass


class IntegrityViolation(ValueError):
    pass


class Row(tuple):
    """Sequence of values that also looks up columns by name (like sqlite3.Row)."""

    def __new__(cls, columns: list[str], values: tuple):
        self = tuple.__new__(cls, values)
        self._columns = columns  # type: ignore[attr-defined]
        self._index = {name: i for i, name in enumerate(columns)}  # type: ignore[attr-defined]
        return self

    def keys(self):
        return self._columns  # type: ignore[attr-defined]

    def __getitem__(self, key):
        if isinstance(key, str):
            return tuple.__getitem__(self, self._index[key])  # type: ignore[attr-defined]
        return tuple.__getitem__(self, key)


class _Result:
    def __init__(self):
        self.lastrowid: int | None = None
        self.rowcount = 0
        self._rows: list[Row] = []
        self._pos = 0

    def fetchone(self) -> Row | None:
        if self._pos >= len(self._rows):
            return None
        row = self._rows[self._pos]
        self._pos += 1
        return row

    def fetchall(self) -> list[Row]:
        rows = self._rows[self._pos:]
        self._pos = len(self._rows)
        return rows

    def __iter__(self):
        return iter(self.fetchall())


def as_dict(row: Row) -> dict:
    return {key: row[key] for key in row.keys()}


def _translate(sql: str, with_id: bool = True) -> tuple[str, bool]:
    """Return postgres SQL and whether it should yield a new id."""
    returning = False
    if _INSERT_OR_IGNORE.search(sql):
        sql = _INSERT_OR_IGNORE.sub("INSERT", sql) + " ON CONFLICT DO NOTHING"
    else:
        match = _INSERT_TABLE.match(sql)
        if with_id and match and match.group(1) in _ID_TABLES and "RETURNING" not in sql.upper():
            sql += " RETURNING id"
            returning = True
    sql = sql.replace("?", "%s")
    sql = re.sub(r"\bLIKE\b", "ILIKE", sql)
    sql = sql.replace("BEGIN IMMEDIATE", "BEGIN")
    return sql, returning


class Database:
    def __init__(self, dsn: str):
        self.dsn = dsn

    def connect(self) -> psycopg.Connection:
        conn = psycopg.connect(self.dsn, autocommit=True)
        try:
            register_vector(conn)
        except psycopg.ProgrammingError:
            pass  # extension is created by the first migration; the next connection registers it
        return conn

    def execute(self, conn: psycopg.Connection, sql: str, params=None) -> _Result:
        sql, returning = _translate(sql, with_id=True)
        try:
            cur = conn.execute(sql, params or None)
        except psycopg.IntegrityError as exc:
            raise IntegrityViolation(str(exc)) from exc
        result = _Result()
        result.rowcount = cur.rowcount
        if returning:
            row = cur.fetchone()
            result.lastrowid = int(row[0]) if row and row[0] is not None else None
        elif cur.description:
            columns = [d.name for d in cur.description]
            result._rows = [Row(columns, tuple(r)) for r in cur.fetchall()]
        return result

    def _wrap(self, conn: psycopg.Connection) -> "_Conn":
        return _Conn(self, conn)

    @contextmanager
    def read(self) -> Iterator["_Conn"]:
        conn = self.connect()
        try:
            yield self._wrap(conn)
        finally:
            conn.close()

    @contextmanager
    def transaction(self) -> Iterator["_Conn"]:
        """Commit on success, roll back on any exception."""
        conn = self.connect()
        try:
            conn.execute("BEGIN")
            try:
                yield self._wrap(conn)
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")
        except psycopg.IntegrityError as exc:
            raise IntegrityViolation(str(exc)) from exc
        finally:
            conn.close()

    def recreate_schema(self) -> None:
        """Drop and recreate the public schema. For tests of migration itself."""
        conn = self.connect()
        try:
            conn.execute("DROP SCHEMA IF EXISTS public CASCADE")
            conn.execute("CREATE SCHEMA public")
            conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
            conn.execute("CREATE EXTENSION IF NOT EXISTS citext")
        finally:
            conn.close()

    def truncate(self) -> None:
        """Remove all library data and restart ids. Schema and migrations stay."""
        with self.transaction() as conn:
            conn.execute(f"TRUNCATE {', '.join(_DATA_TABLES)} RESTART IDENTITY CASCADE")
            conn.execute("INSERT INTO library_state (id, generation) VALUES (1, 0)")

    def reachable(self) -> bool:
        try:
            with self.read() as conn:
                conn.execute("SELECT 1")
            return True
        except Exception:
            return False

    def backup(self, target: str | Path) -> Path:
        """Logical dump via pg_dump inside the database container."""
        target = Path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        name = urlparse(self.dsn).path.lstrip("/") or "eventwise"
        cmd = ["docker", "compose", "-f", str(PROJECT_ROOT / "docker-compose.yml"),
               "exec", "-T", "db", "pg_dump", "-U", "eventwise", "--no-owner", "--no-privileges", name]
        try:
            data = subprocess.check_output(cmd, stderr=subprocess.PIPE)
        except subprocess.CalledProcessError as exc:
            raise RuntimeError(exc.stderr.decode()[-500:]) from exc
        target.write_bytes(data)
        return target

    def integrity_check(self) -> list[str]:
        problems: list[str] = []
        try:
            with self.read() as conn:
                conn.execute("SELECT 1")
                orphans = conn.execute(
                    "SELECT c.id FROM chunks c LEFT JOIN embeddings e ON e.chunk_id = c.id "
                    "WHERE e.chunk_id IS NULL").fetchall()
                problems += [f"chunk {r[0]} has no embedding" for r in orphans[:20]]
        except Exception as exc:
            problems.append(str(exc))
        return problems


class _Conn:
    """The small slice of the sqlite connection API the repositories use."""

    def __init__(self, db: Database, conn: psycopg.Connection):
        self._db = db
        self._conn = conn

    def execute(self, sql: str, params=None) -> _Result:
        return self._db.execute(self._conn, sql, params)

    def executemany(self, sql: str, seq) -> None:
        rows = list(seq)
        if not rows:
            return
        sql, _ = _translate(sql, with_id=False)
        try:
            with self._conn.cursor() as cur:
                cur.executemany(sql, rows)
        except psycopg.IntegrityError as exc:
            raise IntegrityViolation(str(exc)) from exc

    def close(self) -> None:
        self._conn.close()
