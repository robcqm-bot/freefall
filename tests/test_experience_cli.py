"""`freefall experience`: management commands over a temp store."""

import json

import pytest

from freefall.cli import main
from freefall.experience import ExperienceStore


def make_row(i=0, **overrides):
    ended = 1797360000.0 + i * 3600  # fixed, increasing: deterministic listing
    row = {
        "id": f"a_seed{i}",
        "session_id": "s_seed",
        "task_id": i,
        "goal": f"task number {i}: open the downloads folder",
        "summary": f"did {i}",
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
        "commands": 1,
        "commands_allowed": 1,
        "commands_confirmed": 0,
        "commands_denied": 0,
        "command_errors": 0,
        "input_tokens": None,
        "output_tokens": None,
        "started_at": ended - 5000,
        "ended_at": ended,
        "duration_ms": 5000,
        "evidence_json": '[{"type": "model_done_check", "probability": 0.9}]',
        "metadata_json": "{}",
        "steps_json": json.dumps(
            [
                {"turn": 1, "line": f"click 10 {10 + i}", "verdict": "allow", "error": None},
                {"turn": 1, "line": 'done "did it"', "verdict": "allow", "error": None},
            ]
        ),
    }
    row.update(overrides)
    return row


def seed(tmp_path, n=3):
    store = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    try:
        for i in range(n):
            store.record(make_row(i))
    finally:
        store.close()


def run_cli(monkeypatch, tmp_path, *argv):
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path))
    return main(["experience", *argv])


def test_status_reports_rows_and_version(tmp_path, monkeypatch, capsys):
    seed(tmp_path, n=3)
    assert run_cli(monkeypatch, tmp_path, "status") == 0
    out = capsys.readouterr().out
    assert "experience_enabled: False" in out  # management works while disabled
    assert "schema_version: 2" in out
    assert "rows: 3" in out
    assert str(tmp_path / "experience.sqlite") in out


def test_list_orders_newest_first_and_respects_limit(tmp_path, monkeypatch, capsys):
    seed(tmp_path, n=3)
    assert run_cli(monkeypatch, tmp_path, "list", "--limit", "2") == 0
    out = capsys.readouterr().out
    ids = [line.split("\t")[0] for line in out.strip().splitlines()]
    assert ids == ["a_seed2", "a_seed1"]  # ended_at DESC
    assert "a_seed0" not in out


def test_show_prints_json_with_steps(tmp_path, monkeypatch, capsys):
    seed(tmp_path, n=1)
    assert run_cli(monkeypatch, tmp_path, "show", "a_seed0") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["id"] == "a_seed0"
    assert payload["steps_json"][0]["line"] == "click 10 10"
    assert payload["evidence_json"][0]["type"] == "model_done_check"


def test_show_unknown_id_is_one(tmp_path, monkeypatch, capsys):
    seed(tmp_path, n=1)
    assert run_cli(monkeypatch, tmp_path, "show", "a_missing") == 1
    assert "no attempt" in capsys.readouterr().err


def test_forget_by_id_needs_yes(tmp_path, monkeypatch, capsys):
    seed(tmp_path, n=2)
    assert run_cli(monkeypatch, tmp_path, "forget", "--id", "a_seed0") == 2
    store = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    try:
        assert store.count() == 2  # nothing deleted without --yes
    finally:
        store.close()
    assert run_cli(monkeypatch, tmp_path, "forget", "--id", "a_seed0", "--yes") == 0
    store = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    try:
        assert store.count() == 1
        assert store._db.execute("SELECT COUNT(*) FROM attempts_fts").fetchone()[0] == 1  # index synced
        store.vacuum()  # still healthy after vacuum
        assert store.count() == 1
    finally:
        store.close()


def test_forget_all_and_before(tmp_path, monkeypatch):
    seed(tmp_path, n=3)
    assert run_cli(monkeypatch, tmp_path, "forget", "--before", "2099-01-01", "--yes") == 0
    store = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    try:
        assert store.count() == 0
    finally:
        store.close()
    seed(tmp_path, n=3)
    assert run_cli(monkeypatch, tmp_path, "forget", "--all", "--yes") == 0
    store = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    try:
        assert store.count() == 0
        assert store._db.execute("SELECT COUNT(*) FROM attempts_fts").fetchone()[0] == 0
    finally:
        store.close()


def test_forget_objective_combinations_are_rejected(tmp_path, monkeypatch, capsys):
    seed(tmp_path, n=1)
    with pytest.raises(SystemExit) as excinfo:
        run_cli(monkeypatch, tmp_path, "forget", "--all", "--before", "2099-01-01", "--yes")
    assert excinfo.value.code == 2  # argparse rejects the combination itself
    with pytest.raises(SystemExit):
        run_cli(monkeypatch, tmp_path, "forget", "--yes")
    store = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    try:
        assert store.count() == 1  # nothing was deleted
    finally:
        store.close()


def test_status_and_list_do_not_create_a_store(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path))
    assert run_cli(monkeypatch, tmp_path, "status") == 0
    assert run_cli(monkeypatch, tmp_path, "list") == 0
    assert "no experience store" in capsys.readouterr().out
    assert not (tmp_path / "experience.sqlite").exists()


def test_list_limit_out_of_range_is_usage_error(tmp_path, monkeypatch, capsys):
    assert run_cli(monkeypatch, tmp_path, "list", "--limit", "0") == 2
    assert run_cli(monkeypatch, tmp_path, "list", "--limit", "201") == 2


def test_search_finds_attempts_and_hides_steps(tmp_path, monkeypatch, capsys):
    seed(tmp_path, n=2)
    assert run_cli(monkeypatch, tmp_path, "search", "downloads", "--limit", "5") == 0
    out = capsys.readouterr().out
    assert "a_seed0" in out and "a_seed1" in out
    assert "downloads" in out
    assert "click" not in out and 'done "did it"' not in out  # no steps, no summary


def test_search_no_results_and_empty_terms(tmp_path, monkeypatch, capsys):
    seed(tmp_path, n=1)
    assert run_cli(monkeypatch, tmp_path, "search", "zzz unmatched term") == 0
    assert "no matching attempts" in capsys.readouterr().out
    assert run_cli(monkeypatch, tmp_path, "search", "a b c") == 0
    assert "no searchable terms" in capsys.readouterr().out


def test_search_missing_store_creates_nothing(tmp_path, monkeypatch, capsys):
    assert run_cli(monkeypatch, tmp_path, "search", "downloads") == 0
    assert "no experience store" in capsys.readouterr().out
    assert not (tmp_path / "experience.sqlite").exists()


def test_search_limit_cap_is_usage_error(tmp_path, monkeypatch, capsys):
    seed(tmp_path, n=1)
    assert run_cli(monkeypatch, tmp_path, "search", "downloads", "--limit", "51") == 2
    assert run_cli(monkeypatch, tmp_path, "search", "downloads", "--limit", "0") == 2
    assert "--limit" in capsys.readouterr().err


def test_search_spans_platforms(tmp_path, monkeypatch, capsys):
    seed(tmp_path, n=1)
    seed_store = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    try:
        seed_store.record(make_row(5, platform="macos", goal="task number 5: open the downloads folder on a mac"))
    finally:
        seed_store.close()
    assert run_cli(monkeypatch, tmp_path, "search", "downloads") == 0
    out = capsys.readouterr().out
    assert "windows" in out and "macos" in out  # management search has no platform filter
