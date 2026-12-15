"""Local SQLite store of task attempts (docs/learning.md).

Opt-in and best-effort: nothing here runs unless experience_enabled is set,
and a store failure must never change a task's outcome. Rows hold redacted
text, counters, tokens and verification outcomes. No frames, no audio, no
secrets, no network.
"""

from __future__ import annotations

import os
import sqlite3
import sys
import time
from pathlib import Path

SCHEMA_VERSION = 1

# Architecture doc §3.7, SF1 shape (no steps_json yet: it arrives with the
# v2 migration in SF4).
_SCHEMA = """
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
  metadata_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS attempts_ended_at ON attempts(ended_at);
CREATE INDEX IF NOT EXISTS attempts_session ON attempts(session_id);
"""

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


class ExperienceStore:
    """SQLite-backed attempt store. One process, one connection; best-effort."""

    def __init__(self, path: str | Path, retention_days: int = 90):
        self.path = Path(path)
        self.retention_days = retention_days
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
        self._db.executescript(_SCHEMA)
        self._db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        self._db.commit()
        if sys.platform != "win32":
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass
        self.prune()

    def _require_open(self) -> sqlite3.Connection:
        if self._closed or self._db is None:
            raise sqlite3.ProgrammingError("experience store is closed")
        return self._db

    def record(self, row: dict) -> None:
        """Insert one attempt (all schema fields) in a transaction."""
        db = self._require_open()
        self.prune()
        with db:
            db.execute(_INSERT, tuple(row.get(name) for name in _COLUMNS))

    def prune(self, now: float | None = None) -> int:
        """Delete attempts older than retention_days. 0 disables pruning."""
        if self.retention_days <= 0:
            return 0
        db = self._require_open()
        cut = (now if now is not None else time.time()) - self.retention_days * 86400
        with db:
            cur = db.execute("DELETE FROM attempts WHERE ended_at < ?", (cut,))
            return cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._db is not None:
            try:
                self._db.close()
            finally:
                self._db = None
