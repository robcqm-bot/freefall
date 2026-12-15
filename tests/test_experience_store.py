"""The experience store: opt-in opening, schema v2, round-trip, pruning, perms, FTS."""

import sqlite3
import sys
import time

import pytest

from freefall.config import Config
from freefall.experience import ExperienceStore, open_for_runtime


def make_row(**overrides):
    row = {
        "id": "a_" + "0" * 32,
        "session_id": "s_test",
        "task_id": None,
        "goal": "open the downloads folder",
        "summary": "opened",
        "error": None,
        "platform": "windows",
        "mode": "live",
        "provider": "fake:demo",
        "decider": "local",
        "user_started": 1,
        "target_app": None,
        "run_status": "done",
        "verification_kind": "model",
        "verification_status": "model_claimed",
        "verified_p": 0.9,
        "turns": 1,
        "commands": 2,
        "commands_allowed": 2,
        "commands_confirmed": 0,
        "commands_denied": 0,
        "command_errors": 0,
        "input_tokens": 10,
        "output_tokens": 5,
        "started_at": time.time(),
        "ended_at": time.time(),
        "duration_ms": 1234,
        "evidence_json": "[]",
        "metadata_json": "{}",
        "steps_json": '[{"turn": 1, "line": "click 10 10", "verdict": "allow", "error": null}]',
    }
    row.update(overrides)
    return row


def test_open_for_runtime_is_none_when_disabled(tmp_path):
    cfg = Config(data_dir=str(tmp_path), experience_enabled=False)
    assert open_for_runtime(cfg) is None
    assert not (tmp_path / "experience.sqlite").exists()
    assert list(tmp_path.iterdir()) == []


def test_open_creates_schema_v2(tmp_path):
    cfg = Config(data_dir=str(tmp_path), experience_enabled=True, experience_retention_days=0)
    store = open_for_runtime(cfg)
    try:
        assert (tmp_path / "experience.sqlite").is_file()
        version = store._db.execute("PRAGMA user_version").fetchone()[0]
        assert version == 2
        names = {r[1] for r in store._db.execute("PRAGMA table_info(attempts)").fetchall()}
        assert "steps_json" in names
        assert "goal" in names and "verification_status" in names
        assert store.fts is True  # FTS5 ships with CPython's sqlite3 on Windows/Linux
        assert store._db.execute("SELECT COUNT(*) FROM attempts_fts").fetchone()[0] == 0
    finally:
        store.close()


def test_round_trip_all_fields(tmp_path):
    store = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    try:
        row = make_row()
        store.record(row)
        got = store._db.execute("SELECT * FROM attempts WHERE id = ?", (row["id"],)).fetchone()
        assert got is not None
        names = [d[0] for d in store._db.execute("SELECT * FROM attempts LIMIT 0").description]
        for name, value in zip(names, got):
            if name in ("ended_at", "started_at"):
                continue
            assert value == row[name], name
        # The FTS index carries the new attempt for lexical search.
        hits = store._db.execute(
            "SELECT attempt_id FROM attempts_fts WHERE attempts_fts MATCH 'downloads'"
        ).fetchall()
        assert [h[0] for h in hits] == [row["id"]]
    finally:
        store.close()


def test_check_constraints_reject_invalid(tmp_path):
    store = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            store.record(make_row(verification_status="totally-fine"))
        with pytest.raises(sqlite3.IntegrityError):
            store.record(make_row(verification_kind="psychic"))
        with pytest.raises(sqlite3.IntegrityError):
            store.record(make_row(user_started=2))
    finally:
        store.close()


def test_prune_by_age_and_zero_disables(tmp_path):
    now = time.time()
    store = ExperienceStore(tmp_path / "experience.sqlite", retention_days=90)
    try:
        # Every insert prunes first with the wall clock, so a 91-day-old row
        # lands next to a fresh one and is gone by the time the fresh one lands.
        store.record(make_row(id="a_" + "1" * 32, ended_at=now - 91 * 86400))
        store.record(make_row(id="a_" + "2" * 32, ended_at=now - 89 * 86400))
        left = {r[0] for r in store._db.execute("SELECT id FROM attempts").fetchall()}
        assert left == {"a_" + "2" * 32}
        assert store.prune(now=now) == 0  # nothing else is stale
        # prune(now=...) itself is deterministic: age a row, then prune.
        store._db.execute("UPDATE attempts SET ended_at = ? WHERE id = ?", (now - 91 * 86400, "a_" + "2" * 32))
        assert store.prune(now=now) == 1
        assert store._db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 0
        assert store._db.execute("SELECT COUNT(*) FROM attempts_fts").fetchone()[0] == 0  # index pruned too
    finally:
        store.close()
    fresh = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    try:
        fresh.record(make_row(id="a_" + "1" * 32, ended_at=now - 91 * 86400))
        assert fresh.prune(now=now) == 0  # retention 0 disables pruning
        assert fresh._db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 1
    finally:
        fresh.close()


def test_open_runs_prune(tmp_path):
    now = time.time()
    store = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    try:
        store.record(make_row(id="a_" + "3" * 32, ended_at=now - 400 * 86400))
    finally:
        store.close()
    ExperienceStore(tmp_path / "experience.sqlite", retention_days=90)  # prunes at open
    check = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    try:
        assert check._db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 0
    finally:
        check.close()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits; Windows uses ACLs")
def test_posix_permissions(tmp_path):
    store = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    try:
        assert (tmp_path.stat().st_mode & 0o777) == 0o700
        assert (tmp_path / "experience.sqlite").stat().st_mode & 0o777 == 0o600
    finally:
        store.close()


def test_close_is_idempotent_and_reopenable(tmp_path):
    store = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    store.record(make_row())
    store.close()
    store.close()  # idempotent
    with pytest.raises(sqlite3.ProgrammingError):
        store.record(make_row(id="a_" + "4" * 32))
    again = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    try:
        assert again._db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 1
    finally:
        again.close()


def test_corrupt_file_fails_cleanly(tmp_path):
    path = tmp_path / "experience.sqlite"
    path.write_bytes(b"not a database at all" * 10)
    with pytest.raises((sqlite3.DatabaseError, OSError)):
        ExperienceStore(path, retention_days=0)
