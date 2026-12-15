"""Runtime preconditions/postconditions (SF8-T3 runtime surface)."""

from __future__ import annotations

import json

import pytest

from freefall.skills import SkillRegistry
from freefall.skills.runtime import SkillRejected, SkillRuntime


def manifest(**overrides):
    data = {
        "schema": 1,
        "name": "guarded",
        "version": "1.0.0",
        "description": "A guarded skill.",
        "platforms": ["macos", "windows", "linux"],
        "parameters": [],
        "allowed_verbs": ["type", "wait"],
        "steps": [
            {"verb": "type", "args": {"text": "hello"}},
            {"verb": "wait", "args": {"ms": 10}},
        ],
    }
    data.update(overrides)
    return data


def runtime_with(tmp_path, data):
    registry = SkillRegistry(tmp_path)
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    registry.install(path)
    return SkillRuntime(registry)


def test_failed_precondition_rejects_before_rendering_with_types_only(tmp_path):
    missing = tmp_path / "never-there.txt"
    data = manifest(preconditions=[{"type": "file_exists", "path": str(missing)}])
    runtime = runtime_with(tmp_path, data)
    with pytest.raises(SkillRejected, match="precondition check failed: file_exists") as info:
        runtime.resolve("guarded", {}, platform="windows")
    assert str(missing) not in str(info.value)
    assert 'type "hello"' not in str(info.value)


def test_passing_precondition_expands_and_postcondition_is_resolved(tmp_path):
    present = tmp_path / "present.txt"
    present.write_text("needle", encoding="utf-8")
    data = manifest(
        parameters=[{"name": "who", "type": "string", "required": True}],
        allowed_verbs=["type"],
        steps=[{"verb": "type", "args": {"text": "{who}"}}],
        preconditions=[{"type": "file_exists", "path": str(present)}],
        postconditions=[{"type": "file_contains", "path": str(present), "text": "{who}"}],
    )
    runtime = runtime_with(tmp_path, data)
    rendered = runtime.resolve("guarded", {"who": "needle"}, platform="windows")
    assert list(rendered.lines) == ['type "needle"']
    assert rendered.postconditions == ({"type": "file_contains", "path": str(present), "text": "needle"},)


def test_precondition_failure_message_has_no_parameter_values(tmp_path):
    missing = tmp_path / "absent.txt"
    data = manifest(
        parameters=[{"name": "who", "type": "string", "required": True}],
        preconditions=[{"type": "file_exists", "path": f"{missing}.{{who}}"}],
    )
    runtime = runtime_with(tmp_path, data)
    with pytest.raises(SkillRejected) as info:
        runtime.resolve("guarded", {"who": "SECRET-123"}, platform="windows")
    assert "SECRET-123" not in str(info.value)
    assert "file_exists" in str(info.value)


def test_postconditions_are_not_evaluated_at_resolve(tmp_path):
    missing = tmp_path / "missing.txt"
    data = manifest(postconditions=[{"type": "file_exists", "path": str(missing)}])
    runtime = runtime_with(tmp_path, data)
    rendered = runtime.resolve("guarded", {}, platform="windows")
    assert rendered.postconditions[0]["type"] == "file_exists"
