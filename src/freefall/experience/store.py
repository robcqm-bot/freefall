"""Local SQLite store of task attempts (docs/learning.md).

Opt-in and best-effort: nothing here runs unless experience_enabled is set,
and a store failure must never change a task's outcome. Rows hold redacted
text, planned command steps, counters, tokens and verification outcomes.
No frames, no audio, no secrets, no network. Schema v2: steps plus an FTS5
search index (with a LIKE fallback in the caller when FTS5 is unavailable).
"""

from __future__ import annotations

import os
import sqlite3
import sys
import time
from pathlib import Path

SCHEMA_VERSION = 2

_ATTEMPTS_SCHEMA = """
CREATE TABLE IF NOT EXISTS attempts (
  id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL,
  task_id INTEGER,
  goal TEXT NOT NULL,
  summary TEXT,
  error TEXT,
  platform TEXT NOT NULL,
  mode TEXT NOT NULL,
  provider TEXT NOT NULL,
  decider TEXT NOT NULL,
  user_started INTEGER NOT NULL CHECK (user_started IN (0, 1)),
  target_app TEXT,
  run_status TEXT NOT NULL,
  verification_kind TEXT NOT NULL CHECK (verification_kind IN ('none','model','postcondition')),
  verification_status TEXT NOT NULL CHECK (verification_status IN
      ('unknown','model_claimed','verified','unverified','not_applicable')),
  verified_p REAL,
  turns INTEGER NOT NULL DEFAULT 0,
  commands INTEGER NOT NULL DEFAULT 0,
  commands_allowed INTEGER NOT NULL DEFAULT 0,
  commands_confirmed INTEGER NOT NULL DEFAULT 0,
  commands_denied INTEGER NOT NULL DEFAULT 0,
  command_errors INTEGER NOT NULL DEFAULT 0,
  input_tokens INTEGER,
  output_tokens INTEGER,
  started_at REAL NOT NULL,
  ended_at REAL NOT NULL,
  duration_ms INTEGER NOT NULL,
  evidence_json TEXT NOT NULL DEFAULT '[]',
  metadata_json TEXT NOT NULL DEFAULT '{}',
  steps_json TEXT NOT NULL DEFAULT '[]'
)
"""

_INDEXES = (
    "CREATE INDEX IF NOT EXISTS attempts_ended_at ON attempts(ended_at)",
    "CREATE INDEX IF NOT EXISTS attempts_session ON attempts(session_id)",
)

_FTS_SCHEMA = (
    "CREATE VIRTUAL TABLE IF NOT EXISTS attempts_fts USING fts5("
    "attempt_id UNINDEXED, goal, summary, tokenize = 'unicode61')"
)

_COLUMNS = (
    "id",
    "session_id",
    "task_id",
    "goal",
    "summary",
    "error",
    "platform",
    "mode",
    "provider",
    "decider",
    "user_started",
    "target_app",
    "run_status",
    "verification_kind",
    "verification_status",
    "verified_p",
    "turns",
    "commands",
    "commands_allowed",
    "commands_confirmed",
    "commands_denied",
    "command_errors",
    "input_tokens",
    "output_tokens",
    "started_at",
    "ended_at",
    "duration_ms",
    "evidence_json",
    "metadata_json",
    "steps_json",
)

_INSERT = f"INSERT INTO attempts ({', '.join(_COLUMNS)}) VALUES ({', '.join('?' for _ in _COLUMNS)})"


def open_for_runtime(cfg):
    """The store for a run or a session, or None when experience is off.

    Returns None without touching the disk when experience_enabled is false.
    Raises when opening fails: the caller decides whether to warn and go on.
    """
    if not getattr(cfg, "experience_enabled", False):
        return None
    return ExperienceStore(Path(cfg.data_dir) / "experience.sqlite", cfg.experience_retention_days)


def open_existing(path: str | Path) -> ExperienceStore | None:
    """Open an existing store for management commands, or None if absent.

    Management commands may open the store even when experience_enabled is
    false; they never create one, and never prune (retention is the
    runtime's job). Opening failures raise for the caller to report.
    """
    path = Path(path)
    if not path.is_file():
        return None
    return ExperienceStore(path, retention_days=0)


def _create_fts(db: sqlite3.Connection) -> None:
    """Test seam: monkeypatched to raise OperationalError for the fallback."""
    db.execute(_FTS_SCHEMA)


class ExperienceStore:
    """SQLite-backed attempt store. One process, one connection; best-effort."""

    def __init__(self, path: str | Path, retention_days: int = 90):
        self.path = Path(path)
        self.retention_days = retention_days
        self.fts = False
        self._closed = False
        self._db: sqlite3.Connection | None = None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if sys.platform != "win32":
            try:
                os.chmod(self.path.parent, 0o700)
            except OSError:
                pass  # some filesystems do not support modes; the profile is the boundary
        self._db = sqlite3.connect(self.path, timeout=5.0)
        self._db.execute("PRAGMA busy_timeout = 5000")
        self._prepare()
        if sys.platform != "win32":
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass
        self.prune()

    def _prepare(self) -> None:
        db = self._require_open()
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise RuntimeError(
                f"experience schema version {version} is newer than this build supports "
                f"({SCHEMA_VERSION}); upgrade Freefall to open this store"
            )
        has_attempts = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'attempts'"
        ).fetchone() is not None
        if not has_attempts:
            # Fresh store: straight to v2.
            db.execute(_ATTEMPTS_SCHEMA)
            for index in _INDEXES:
                db.execute(index)
            db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            db.commit()
            self.fts = self._try_create_fts()
            return
        if version < SCHEMA_VERSION:
            self._migrate_v1_to_v2(db)
        # Every reopen (management CLI, a second process) must know the index
        # exists, or deletes and prunes would leave FTS rows behind.
        if not self.fts:
            self.fts = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'attempts_fts'"
            ).fetchone() is not None

    def _migrate_v1_to_v2(self, db: sqlite3.Connection) -> None:
        """v1 (no steps_json, no FTS) -> v2, keeping every row."""
        with db:
            cols = {row[1] for row in db.execute("PRAGMA table_info(attempts)")}
            if "steps_json" not in cols:
                db.execute("ALTER TABLE attempts ADD COLUMN steps_json TEXT NOT NULL DEFAULT '[]'")
            for index in _INDEXES:
                db.execute(index)
        # Virtual-table creation stays out of the migration transaction.
        self.fts = self._try_create_fts()
        if self.fts:
            with db:
                db.execute(
                    "INSERT INTO attempts_fts(attempt_id, goal, summary) "
                    "SELECT id, goal, summary FROM attempts"
                )
        db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        db.commit()

    def _try_create_fts(self) -> bool:
        try:
            _create_fts(self._require_open())
            return True
        except sqlite3.OperationalError:
            self._require_open().rollback()
            return False

    def _require_open(self) -> sqlite3.Connection:
        if self._closed or self._db is None:
            raise sqlite3.ProgrammingError("experience store is closed")
        return self._db

    def _sync_fts_delete(self, db: sqlite3.Connection, ids: list[str]) -> None:
        if self.fts:
            for attempt_id in ids:
                db.execute("DELETE FROM attempts_fts WHERE attempt_id = ?", (attempt_id,))

    def record(self, row: dict) -> None:
        """Insert one attempt (all schema fields) in a transaction."""
        db = self._require_open()
        self.prune()
        with db:
            db.execute(_INSERT, tuple(row.get(name) for name in _COLUMNS))
            if self.fts:
                db.execute(
                    "INSERT INTO attempts_fts(attempt_id, goal, summary) VALUES (?, ?, ?)",
                    (row["id"], row.get("goal") or "", row.get("summary") or ""),
                )

    def prune(self, now: float | None = None) -> int:
        """Delete attempts older than retention_days. 0 disables pruning."""
        if self.retention_days <= 0:
            return 0
        db = self._require_open()
        cut = (now if now is not None else time.time()) - self.retention_days * 86400
        with db:
            ids = [r[0] for r in db.execute("SELECT id FROM attempts WHERE ended_at < ?", (cut,)).fetchall()]
            if not ids:
                return 0
            self._sync_fts_delete(db, ids)
            db.executemany("DELETE FROM attempts WHERE id = ?", ((i,) for i in ids))
            return len(ids)

    # ------------------------------------------------- management (CLI) ----
    def schema_version(self) -> int:
        return int(self._require_open().execute("PRAGMA user_version").fetchone()[0])

    def count(self) -> int:
        return int(
            self._require_open().execute("SELECT COUNT(*) FROM attempts").fetchone()[0]
        )

    def oldest_newest(self) -> tuple[float, float] | None:
        row = self._require_open().execute("SELECT MIN(ended_at), MAX(ended_at) FROM attempts").fetchone()
        if row is None or row[0] is None:
            return None
        return float(row[0]), float(row[1])

    def get(self, attempt_id: str) -> dict | None:
        db = self._require_open()
        cur = db.execute("SELECT * FROM attempts WHERE id = ?", (attempt_id,))
        names = [d[0] for d in cur.description]
        row = cur.fetchone()
        return dict(zip(names, row)) if row is not None else None

    def list_rows(self, limit: int = 20) -> list[dict]:
        db = self._require_open()
        cur = db.execute("SELECT * FROM attempts ORDER BY ended_at DESC LIMIT ?", (limit,))
        names = [d[0] for d in cur.description]
        return [dict(zip(names, row)) for row in cur.fetchall()]

    def delete_attempt(self, attempt_id: str) -> bool:
        db = self._require_open()
        with db:
            self._sync_fts_delete(db, [attempt_id])
            cur = db.execute("DELETE FROM attempts WHERE id = ?", (attempt_id,))
            return cur.rowcount > 0

    def delete_all(self) -> int:
        db = self._require_open()
        with db:
            ids = [r[0] for r in db.execute("SELECT id FROM attempts").fetchall()]
            self._sync_fts_delete(db, ids)
            cur = db.execute("DELETE FROM attempts")
            return cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0

    def delete_before(self, timestamp: float) -> int:
        db = self._require_open()
        with db:
            ids = [r[0] for r in db.execute("SELECT id FROM attempts WHERE ended_at < ?", (timestamp,)).fetchall()]
            if not ids:
                return 0
            self._sync_fts_delete(db, ids)
            db.executemany("DELETE FROM attempts WHERE id = ?", ((i,) for i in ids))
            return len(ids)

    def vacuum(self) -> None:
        self._require_open().execute("VACUUM")

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._db is not None:
            try:
                self._db.close()
            finally:
                self._db = None
