"""Migration v1 -> v2: steps column, FTS backfill, fallback, failure modes."""

import os
import sqlite3
import sys

import pytest

from freefall.experience import ExperienceStore

V1_COLUMNS = [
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
]

# The SF1 shape, built by hand so the migration has something real to walk.
V1_SCHEMA = """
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

V1_ROW = (
    "a_" + "9" * 32,
    "s_old",
    None,
    "open the downloads folder",
    "opened",
    None,
    "windows",
    "live",
    "fake:demo",
    "local",
    1,
    None,
    "done",
    "model",
    "model_claimed",
    0.9,
    1,
    2,
    2,
    0,
    0,
    0,
    None,
    None,
    100.0,
    105.0,
    5000,
    "[]",
    "{}",
)


def make_v1(path, rows=1):
    db = sqlite3.connect(path)
    db.executescript(V1_SCHEMA)
    db.execute("PRAGMA user_version = 1")
    placeholders = ", ".join("?" * len(V1_COLUMNS))
    for i in range(rows):
        row = list(V1_ROW)
        row[0] = f"a_old{i}"
        row[3] = f"goal number {i}: open the downloads folder"
        db.execute(f"INSERT INTO attempts ({', '.join(V1_COLUMNS)}) VALUES ({placeholders})", row)
    db.commit()
    db.close()


def test_v1_migrates_to_v2_keeping_rows(tmp_path):
    path = tmp_path / "experience.sqlite"
    make_v1(path, rows=2)
    store = ExperienceStore(path, retention_days=0)
    try:
        assert store.schema_version() == 2
        cols = {r[1] for r in store._db.execute("PRAGMA table_info(attempts)")}
        assert "steps_json" in cols
        assert store.count() == 2  # every v1 row preserved
        assert store.fts is True
        # The FTS index was backfilled: lexical search finds a v1 goal.
        hits = store._db.execute("SELECT attempt_id FROM attempts_fts WHERE attempts_fts MATCH 'downloads'").fetchall()
        assert len(hits) == 2
    finally:
        store.close()


def test_fts_missing_falls_back_and_migration_continues(monkeypatch, tmp_path):
    path = tmp_path / "experience.sqlite"
    make_v1(path, rows=2)

    def no_fts_module(db):
        raise sqlite3.OperationalError("no such module: fts5")

    monkeypatch.setattr("freefall.experience.store._create_fts", no_fts_module)
    store = ExperienceStore(path, retention_days=0)
    try:
        assert store.fts is False
        assert store.schema_version() == 2
        assert store.count() == 2
        assert "steps_json" in {r[1] for r in store._db.execute("PRAGMA table_info(attempts)")}
    finally:
        store.close()


def test_fresh_store_is_created_directly_at_v2(tmp_path):
    store = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    try:
        assert store.schema_version() == 2
        assert store.count() == 0
        assert store.fts is True
    finally:
        store.close()


def test_unknown_newer_version_fails_explicitly(tmp_path):
    path = tmp_path / "future.sqlite"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE attempts (id TEXT PRIMARY KEY)")
    db.execute("PRAGMA user_version = 3")
    db.commit()
    db.close()
    with pytest.raises(RuntimeError, match="newer than this build supports"):
        ExperienceStore(path, retention_days=0)


def test_readonly_v1_fails_cleanly_and_stays_unchanged(tmp_path):
    path = tmp_path / "experience.sqlite"
    make_v1(path)
    before = path.read_bytes()
    os.chmod(path, 0o444)
    try:
        with pytest.raises((sqlite3.OperationalError, RuntimeError, OSError)):
            ExperienceStore(path, retention_days=0)
        assert path.read_bytes() == before  # nothing half-migrated, nothing corrupted
    finally:
        os.chmod(path, 0o644)


def test_migration_keeps_posix_permissions(tmp_path):
    if sys.platform == "win32":
        pytest.skip("POSIX permission bits; Windows uses ACLs")
    path = tmp_path / "experience.sqlite"
    make_v1(path)
    store = ExperienceStore(path, retention_days=0)
    try:
        assert (path.stat().st_mode & 0o777) == 0o600
        assert (tmp_path.stat().st_mode & 0o777) == 0o700
    finally:
        store.close()
