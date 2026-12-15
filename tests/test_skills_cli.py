"""`freefall skill`: management commands over a temp registry."""

import json

import pytest

from freefall.cli import main
from freefall.skills import SkillRegistry


def manifest(**overrides):
    data = {
        "schema": 1,
        "name": "open_downloads",
        "version": "1.0.0",
        "description": "Open the Downloads folder and wait for it to load.",
        "platforms": ["macos", "windows", "linux"],
        "parameters": [],
        "allowed_verbs": ["open", "wait"],
        "steps": [
            {"verb": "open", "args": {"text": "Downloads"}},
            {"verb": "wait", "args": {"ms": 1000}},
        ],
    }
    data.update(overrides)
    return data


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path))
    return tmp_path


def write_manifest(tmp_path, data, filename="skill.json"):
    path = tmp_path / filename
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def registry(tmp_path):
    return SkillRegistry(tmp_path)


def test_list_empty_prints_and_creates_nothing(env, capsys):
    assert main(["skill", "list"]) == 0
    assert "no skills installed" in capsys.readouterr().out
    assert not (env / "skills").exists()


def test_validate_ok_and_invalid(env, tmp_path, capsys):
    good = write_manifest(tmp_path, manifest())
    assert main(["skill", "validate", str(good)]) == 0
    assert "OK" in capsys.readouterr().out
    bad = write_manifest(tmp_path, manifest(steps=[]), filename="bad.json")
    assert main(["skill", "validate", str(bad)]) == 1
    assert "invalid" in capsys.readouterr().err
    # validate changes nothing: no skills directory was created
    assert not (env / "skills").exists()


def test_install_then_list_and_show(env, tmp_path, capsys):
    good = write_manifest(tmp_path, manifest())
    assert main(["skill", "install", str(good)]) == 0
    registry = SkillRegistry(env)
    assert registry._read_active("open_downloads") == "1.0.0"
    assert main(["skill", "list"]) == 0
    assert "open_downloads" in capsys.readouterr().out
    assert main(["skill", "show", "open_downloads"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["name"] == "open_downloads" and payload["version"] == "1.0.0"


def test_install_conflict_is_error_one(env, tmp_path, capsys):
    good = write_manifest(tmp_path, manifest())
    assert main(["skill", "install", str(good)]) == 0
    conflicting = write_manifest(tmp_path, manifest(description="Different content"), filename="conflict.json")
    assert main(["skill", "install", str(conflicting)]) == 1
    assert "different content" in capsys.readouterr().err


def test_install_invalid_is_error_one(env, tmp_path, capsys):
    bad = write_manifest(tmp_path, manifest(steps=[]), filename="bad.json")
    assert main(["skill", "install", str(bad)]) == 1
    assert "must be a list of 1..20 steps" in capsys.readouterr().err


def test_use_and_remove_flows(env, tmp_path, monkeypatch, capsys):
    v100 = write_manifest(tmp_path, manifest(), filename="v100.json")
    v110 = write_manifest(tmp_path, manifest(version="1.1.0"), filename="v110.json")
    assert main(["skill", "install", str(v100)]) == 0
    assert main(["skill", "install", str(v110)]) == 0
    assert main(["skill", "use", "open_downloads", "1.0.0"]) == 0
    registry = SkillRegistry(env)
    assert registry._read_active("open_downloads") == "1.0.0"
    # remove without --yes: refused, nothing deleted
    assert main(["skill", "remove", "open_downloads", "--version", "1.1.0"]) == 2
    assert registry._version_path("open_downloads", "1.1.0").is_file()
    # remove the active version: reported
    assert main(["skill", "remove", "open_downloads", "--version", "1.0.0", "--yes"]) == 0
    assert "no active version" in capsys.readouterr().out
    # remove the whole skill
    assert main(["skill", "remove", "open_downloads", "--yes"]) == 0
    assert main(["skill", "list"]) == 0
    assert "no skills installed" in capsys.readouterr().out


def test_export_stdout_and_file(env, tmp_path, capsys):
    v100 = write_manifest(tmp_path, manifest(), filename="v100.json")
    v110 = write_manifest(tmp_path, manifest(version="1.1.0"), filename="v110.json")
    assert main(["skill", "install", str(v100)]) == 0
    assert main(["skill", "install", str(v110)]) == 0
    # default: active version to stdout (the JSON block starts at the first
    # line that opens with '{'; earlier lines belong to the installs)
    assert main(["skill", "export", "open_downloads"]) == 0
    out_lines = capsys.readouterr().out.strip().splitlines()
    start = next(i for i, line in enumerate(out_lines) if line.startswith("{"))
    exported = json.loads("\n".join(out_lines[start:]))
    assert exported["version"] == "1.1.0"
    # explicit older version to a file
    out_path = tmp_path / "exported.json"
    assert main(["skill", "export", "open_downloads", "--version", "1.0.0", "--out", str(out_path)]) == 0
    saved = json.loads(out_path.read_text(encoding="utf-8"))
    assert saved["version"] == "1.0.0"


def test_parser_does_not_collide_with_run(env, capsys):
    from freefall.cli import build_parser

    parser = build_parser()
    args = parser.parse_args(["run", "--text", "hello", "--live", "--yes-live", "--no-tap"])
    assert args.cmd == "run" and args.text == "hello"
    args = parser.parse_args(["skill", "show", "open_downloads"])
    assert args.cmd == "skill" and args.skill_cmd == "show" and args.name == "open_downloads"
