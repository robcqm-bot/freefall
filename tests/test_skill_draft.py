"""`freefall skill draft`: verified attempts to reviewable manifests (SF9-T3)."""

from __future__ import annotations

import json
import sys

from freefall.cli import main
from freefall.experience import ExperienceStore
from freefall.skills import load_skill


def row(attempt_id, **overrides):
    data = {
        "id": attempt_id,
        "session_id": "s",
        "task_id": None,
        "goal": "goal UNIQUE-GOAL-MARKER",
        "summary": "summary UNIQUE-SUMMARY-MARKER",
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
        "commands": 4,
        "commands_allowed": 3,
        "commands_confirmed": 1,
        "commands_denied": 0,
        "command_errors": 0,
        "input_tokens": 10,
        "output_tokens": 5,
        "started_at": 1000.0,
        "ended_at": 1001.0,
        "duration_ms": 1000,
        "evidence_json": json.dumps([{"type": "file_exists", "passed": True, "path": "C:\\UNIQUE-PATH-MARKER"}]),
        "metadata_json": json.dumps({"skills": [{"name": "old", "version": "1.0.0"}]}),
        "steps_json": json.dumps([]),
    }
    data.update(overrides)
    return data


STEPS = [
    {"turn": 1, "line": "click 10 10", "verdict": "allow", "error": None},
    {"turn": 1, "line": 'type "hello"', "verdict": "confirm", "error": None},
    {"turn": 1, "line": "click 10 20 right x2", "verdict": "allow", "error": None},
    {"turn": 1, "line": 'done "ok"', "verdict": "allow", "error": None},
    {"turn": 1, "line": 'say "hi"', "verdict": "allow", "error": None},
    {"turn": 1, "line": 'note "n"', "verdict": "allow", "error": None},
    {"turn": 1, "line": "wait 50", "verdict": "deny", "error": None},
    {"turn": 1, "line": "press ctrl+c", "verdict": "allow", "error": "blocked"},
]


def make_store(tmp_path, **overrides):
    store = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    data = row("a_verified", **overrides)
    if "steps_json" not in overrides:
        data["steps_json"] = json.dumps(STEPS)
    store.record(data)
    store.close()


def draft_args(tmp_path, out, **overrides):
    args = {
        "--version": "1.0.0",
        "--out": str(out),
    }
    args.update(overrides)
    parsed = ["skill", "draft", "--attempt", "a_verified", "--name", "drafted_skill"]
    for key, value in args.items():
        parsed += [key, value] if not isinstance(value, bool) else ([key] if value else [])
    return parsed


def test_verified_attempt_produces_literal_draft_only_from_executed_steps(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path))
    make_store(tmp_path)
    out = tmp_path / "draft.json"
    assert main(draft_args(tmp_path, out)) == 0
    manifest = json.loads(out.read_text(encoding="utf-8"))
    assert manifest["schema"] == 1
    assert manifest["name"] == "drafted_skill" and manifest["version"] == "1.0.0"
    assert manifest["platforms"] == ["windows"]
    assert manifest["parameters"] == []
    assert manifest["allowed_verbs"] == ["click", "type"]
    assert manifest["steps"] == [
        {"verb": "click", "args": {"x": 10, "y": 10}},
        {"verb": "type", "args": {"text": "hello"}},
        {"verb": "click", "args": {"x": 10, "y": 20, "button": "right", "count": 2}},
    ]
    assert "preconditions" not in manifest and "postconditions" not in manifest
    text = out.read_text(encoding="utf-8")
    assert "UNIQUE-GOAL-MARKER" not in text
    assert "UNIQUE-SUMMARY-MARKER" not in text
    assert "UNIQUE-PATH-MARKER" not in text
    assert "a_verified" in manifest["description"]
    assert main(["skill", "validate", str(out)]) == 0
    loaded = load_skill(out)
    assert loaded.name == "drafted_skill" and len(loaded.steps) == 3
    printed = capsys.readouterr().out
    assert "not verified or installed" in printed


def test_draft_does_not_touch_the_registry(tmp_path, monkeypatch):
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path))
    make_store(tmp_path)
    assert main(draft_args(tmp_path, tmp_path / "draft.json")) == 0
    assert not (tmp_path / "skills").exists()


def test_unverified_attempt_writes_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path))
    make_store(tmp_path, verification_status="model_claimed")
    out = tmp_path / "draft.json"
    assert main(draft_args(tmp_path, out)) == 1
    assert not out.exists()
    assert "not verified" in capsys.readouterr().err


def test_only_control_or_unexecuted_steps_is_an_error(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path))
    steps = [
        {"turn": 1, "line": 'done "ok"', "verdict": "allow", "error": None},
        {"turn": 1, "line": 'say "hi"', "verdict": "allow", "error": None},
        {"turn": 1, "line": "click 1 1", "verdict": "deny", "error": None},
    ]
    make_store(tmp_path, steps_json=json.dumps(steps))
    out = tmp_path / "draft.json"
    assert main(draft_args(tmp_path, out)) == 1
    assert not out.exists()
    assert "no executable steps" in capsys.readouterr().err


def test_unsupported_verb_is_an_error_and_writes_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path))
    steps = [{"turn": 1, "line": "inspect 1 1 10 10", "verdict": "allow", "error": None}]
    make_store(tmp_path, steps_json=json.dumps(steps))
    out = tmp_path / "draft.json"
    assert main(draft_args(tmp_path, out)) == 1
    assert not out.exists()
    assert "not a permitted skill verb" in capsys.readouterr().err


def test_unparseable_step_is_an_error(tmp_path, monkeypatch):
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path))
    steps = [{"turn": 1, "line": "this is not a command", "verdict": "allow", "error": None}]
    make_store(tmp_path, steps_json=json.dumps(steps))
    assert main(draft_args(tmp_path, tmp_path / "draft.json")) == 1


def test_existing_output_requires_force_and_force_keeps_it_private(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path))
    make_store(tmp_path)
    out = tmp_path / "draft.json"
    out.write_text("keep", encoding="utf-8")
    assert main(draft_args(tmp_path, out)) == 1
    assert out.read_text(encoding="utf-8") == "keep"
    assert "already exists" in capsys.readouterr().err
    assert main(draft_args(tmp_path, out, **{"--force": True})) == 0
    manifest = json.loads(out.read_text(encoding="utf-8"))
    assert manifest["name"] == "drafted_skill"
    if sys.platform != "win32":
        assert out.stat().st_mode & 0o777 == 0o600


def test_name_version_description_and_platform_are_validated(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path))
    make_store(tmp_path)
    for args in (
        {"--name": "Bad-Name"},
        {"--version": "1.0"},
        {"--description": "x" * 241},
    ):
        out = tmp_path / f"bad-{len(str(args))}.json"
        assert main(draft_args(tmp_path, out, **args)) == 1
        assert not out.exists()
    bad_platform = tmp_path / "platform-store"
    make_store(bad_platform, platform="beos")
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(bad_platform))
    out = tmp_path / "bad-platform.json"
    assert main(draft_args(tmp_path, out)) == 1
    assert not out.exists()
    assert capsys.readouterr().err


def test_missing_attempt_and_store_are_errors(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path / "empty"))
    out = tmp_path / "draft.json"
    assert main(draft_args(tmp_path, out)) == 1
    assert "no experience store" in capsys.readouterr().err
    assert not out.exists()

    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path))
    make_store(tmp_path)
    args = [
        "skill",
        "draft",
        "--attempt",
        "a_missing",
        "--name",
        "drafted_skill",
        "--version",
        "1.0.0",
        "--out",
        str(out),
    ]
    assert main(args) == 1
    assert "attempt not found" in capsys.readouterr().err
