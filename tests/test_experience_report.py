"""`freefall experience report`: local aggregates without user text (SF9-T1)."""

from __future__ import annotations

import json
import sys

from freefall.cli import main
from freefall.experience import ExperienceStore
from freefall.experience.report import build_report, report_json, report_markdown


def row(i, **overrides):
    data = {
        "id": f"a_{i:032}",
        "session_id": "s",
        "task_id": None,
        "goal": f"goal UNIQUE-GOAL-{i}",
        "summary": f"summary UNIQUE-SUMMARY-{i}",
        "error": None,
        "platform": "windows",
        "mode": "live",
        "provider": "fake:demo",
        "decider": "local",
        "user_started": 1,
        "target_app": None,
        "run_status": "done",
        "verification_kind": "postcondition",
        "verification_status": "verified",
        "verified_p": 0.9,
        "turns": 2,
        "commands": 3,
        "commands_allowed": 2,
        "commands_confirmed": 1,
        "commands_denied": 0,
        "command_errors": 0,
        "input_tokens": 10,
        "output_tokens": 5,
        "started_at": 1000.0 + i,
        "ended_at": 1001.0 + i,
        "duration_ms": 1000,
        "evidence_json": json.dumps(
            [{"type": "file_exists", "passed": True, "path": "C:\\secret\\UNIQUE-PATH-MARKER"}]
        ),
        "metadata_json": json.dumps({"skills": [{"name": "guarded", "version": "1.0.0"}]}),
        "steps_json": json.dumps([{"turn": 1, "line": "click 1 1", "verdict": "allow", "error": None}]),
    }
    data.update(overrides)
    return data


def make_store(tmp_path):
    store = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    store.record(row(1))
    store.record(
        row(
            2,
            verification_kind="model",
            verification_status="model_claimed",
            input_tokens=None,
            output_tokens=None,
            evidence_json=json.dumps([{"type": "model_done_check", "probability": 0.9}]),
            metadata_json="{}",
        )
    )
    store.record(
        row(
            3,
            verification_kind="postcondition",
            verification_status="unverified",
            error="UNIQUE-ERROR-TEXT-3",
            evidence_json=json.dumps([{"type": "file_exists", "passed": False, "detail": "missing"}]),
            metadata_json="not-json",
            steps_json="not-json",
        )
    )
    return store


def test_build_report_aggregates_and_privacy(tmp_path):
    store = make_store(tmp_path)
    try:
        report = build_report(
            store,
            store_path=tmp_path / "experience.sqlite",
            retention_days=90,
            now=1700000000.0,
        )
        assert report["schema"] == 1
        assert report["generated_at"] == "2023-11-14T22:13:20+00:00"
        assert report["retention_days"] == 90
        assert report["total"] == 3
        assert report["oldest_at"] and report["newest_at"]
        assert report["by_run_status"] == {"done": 3}
        assert report["by_verification_status"] == {
            "model_claimed": 1,
            "unverified": 1,
            "verified": 1,
        }
        assert report["by_platform"] == {"windows": 3}
        assert report["with_steps"] == 2
        assert report["with_evidence"] == 3
        assert report["safety"]["commands_allowed"] == 6
        assert report["safety"]["commands_confirmed"] == 3
        assert report["tokens"]["input_sum"] == 20
        assert report["tokens"]["output_sum"] == 10
        assert report["tokens"]["input_missing"] == 1
        assert report["turns"]["sum"] == 6 and report["turns"]["mean"] == 2.0
        assert report["integrity_warnings"]["done_not_verified"] == 1
        assert report["integrity_warnings"]["failed_checks"] == 1
        assert report["integrity_warnings"]["invalid_metadata"] == 1
        assert report["integrity_warnings"]["invalid_steps"] == 1
        assert report["by_error_presence"] == {"present": 1, "absent": 2}
        text = report_json(report) + report_markdown(report)
        assert "UNIQUE-GOAL" not in text
        assert "UNIQUE-SUMMARY" not in text
        assert "UNIQUE-ERROR-TEXT" not in text
        assert "UNIQUE-PATH-MARKER" not in text
    finally:
        store.close()


def test_tokens_missing_from_some_rows_are_counted_not_zero(tmp_path):
    store = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    try:
        store.record(row(1, input_tokens=10, output_tokens=4))
        store.record(row(2, input_tokens=None, output_tokens=None))
        report = build_report(store, store_path=tmp_path / "experience.sqlite", retention_days=90, now=1.0)
        assert report["tokens"]["input_missing"] == 1
        assert report["tokens"]["output_missing"] == 1
        assert report["tokens"]["input_mean"] == 10.0
        assert report["tokens"]["output_mean"] == 4.0
    finally:
        store.close()


def test_empty_report_without_store(tmp_path):
    report = build_report(None, store_path=tmp_path / "experience.sqlite", retention_days=90, now=1.0)
    assert report["total"] == 0
    assert report["with_steps"] == 0 and report["with_evidence"] == 0
    assert all(value == 0 for value in report["integrity_warnings"].values())
    assert report["tokens"]["input_sum"] == 0
    assert report_json(report).startswith('{\n  "by_decider"')


def test_cli_missing_store_returns_empty_report_and_creates_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path))
    assert main(["experience", "report", "--format", "json"]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["total"] == 0
    assert not (tmp_path / "experience.sqlite").exists()


def test_cli_out_file_is_written_privately_and_nothing_else_is_touched(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path))
    store = make_store(tmp_path)
    store.close()
    other = tmp_path / "other.txt"
    other.write_text("keep me", encoding="utf-8")
    out = tmp_path / "reports" / "attempts.json"
    assert main(["experience", "report", "--format", "json", "--out", str(out)]) == 0
    assert out.is_file()
    assert json.loads(out.read_text(encoding="utf-8"))["total"] == 3
    assert other.read_text(encoding="utf-8") == "keep me"
    if sys.platform != "win32":
        assert out.stat().st_mode & 0o777 == 0o600
    assert "wrote" in capsys.readouterr().out


def test_cli_corrupt_store_is_controlled_error(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path))
    (tmp_path / "experience.sqlite").write_bytes(b"not a sqlite database")
    assert main(["experience", "report"]) == 1
    captured = capsys.readouterr()
    assert "error" in captured.err
    assert "Traceback" not in captured.err


def test_cli_works_when_experience_disabled_and_store_exists(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("FREEFALL_EXPERIENCE_ENABLED", "0")
    store = make_store(tmp_path)
    store.close()
    assert main(["experience", "report"]) == 0
    assert "# Local attempt report" in capsys.readouterr().out
