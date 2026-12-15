"""The skill runtime: parameter resolution, rendering, round-trip parse."""

import json

import pytest

from freefall.skills import SkillRegistry
from freefall.skills.runtime import SkillRejected, SkillRuntime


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


def runtime_with(tmp_path, manifests):
    registry = SkillRegistry(tmp_path)
    for i, data in enumerate(manifests):
        path = tmp_path / f"m{i}.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        registry.install(path)
    return SkillRuntime(registry)


def test_render_round_trip_all_verbs(tmp_path):
    data = manifest(
        name="all_verbs",
        allowed_verbs=["open", "type", "press", "wait", "scroll", "click", "double", "drag", "move"],
        steps=[
            {"verb": "open", "args": {"text": "Downloads"}},
            {"verb": "type", "args": {"text": "hello there"}},
            {"verb": "press", "args": {"keys": ["ctrl", "shift", "t"]}},
            {"verb": "wait", "args": {"ms": 0}},
            {"verb": "scroll", "args": {"x": 10, "y": 20, "dx": 0, "dy": -360}},
            {"verb": "click", "args": {"x": 10, "y": 20, "button": "right", "count": 2}},
            {"verb": "double", "args": {"x": 30, "y": 40}},
            {"verb": "drag", "args": {"x1": 1, "y1": 2, "x2": 3, "y2": 4}},
            {"verb": "move", "args": {"x": 50, "y": 60}},
        ],
    )
    runtime = runtime_with(tmp_path, [data])
    rendered = runtime.resolve("all_verbs", {}, platform="windows", width=1280, height=831)
    assert rendered.name == "all_verbs" and rendered.version == "1.0.0"
    assert list(rendered.lines) == [
        'open "Downloads"',
        'type "hello there"',
        "press ctrl+shift+t",
        "wait 0",
        "scroll 10 20 0 -360",
        "click 10 20 right x2",
        "double 30 40",
        "drag 1 2 3 4",
        "move 50 60",
    ]
    assert [c.verb for c in rendered.commands] == [
        "open",
        "type",
        "press",
        "wait",
        "scroll",
        "click",
        "double",
        "drag",
        "move",
    ]
    click = rendered.commands[5]
    assert (click.args["x"], click.args["y"]) == (10, 20)


def test_click_defaults_render_left_once(tmp_path):
    runtime = runtime_with(
        tmp_path,
        [manifest(name="one_click", allowed_verbs=["click"], steps=[{"verb": "click", "args": {"x": 5, "y": 6}}])],
    )
    rendered = runtime.resolve("one_click", {}, platform="windows", width=800, height=600)
    assert list(rendered.lines) == ["click 5 6"]
    click = rendered.commands[0]
    assert click.args["button"] == "left" and click.args["count"] == 1


def test_string_parameter_default_and_missing_required(tmp_path):
    data = manifest(
        parameters=[
            {"name": "folder", "type": "string", "required": False, "default": "Downloads", "max_chars": 50},
            {"name": "who", "type": "string", "required": True},
        ],
        allowed_verbs=["open", "type"],
        steps=[
            {"verb": "open", "args": {"text": "{folder}"}},
            {"verb": "type", "args": {"text": "{who}"}},
        ],
    )
    runtime = runtime_with(tmp_path, [data])
    rendered = runtime.resolve("open_downloads", {"who": "Jev"}, platform="windows")
    assert list(rendered.lines) == ['open "Downloads"', 'type "Jev"']
    with pytest.raises(SkillRejected, match="missing required parameter 'who'"):
        runtime.resolve("open_downloads", {}, platform="windows")


def test_choice_default_and_membership(tmp_path):
    data = manifest(
        parameters=[
            {"name": "browser", "type": "choice", "required": False, "values": ["chrome", "edge"], "default": "edge"}
        ],
        allowed_verbs=["open"],
        steps=[{"verb": "open", "args": {"text": "{browser}"}}],
    )
    runtime = runtime_with(tmp_path, [data])
    assert 'open "edge"' in runtime.resolve("open_downloads", {}, platform="windows").lines
    assert 'open "chrome"' in runtime.resolve("open_downloads", {"browser": "chrome"}, platform="windows").lines
    with pytest.raises(SkillRejected, match="must be one of"):
        runtime.resolve("open_downloads", {"browser": "safari"}, platform="windows")


def test_unknown_invocation_parameter_rejected(tmp_path):
    runtime = runtime_with(tmp_path, [manifest()])
    with pytest.raises(SkillRejected, match="unknown parameter"):
        runtime.resolve("open_downloads", {"nope": "x"}, platform="windows")


def test_string_parameter_max_chars_enforced(tmp_path):
    data = manifest(
        parameters=[{"name": "who", "type": "string", "required": True, "max_chars": 5}],
        allowed_verbs=["type"],
        steps=[{"verb": "type", "args": {"text": "{who}"}}],
    )
    runtime = runtime_with(tmp_path, [data])
    with pytest.raises(SkillRejected, match="longer than 5"):
        runtime.resolve("open_downloads", {"who": "abcdefgh"}, platform="windows")


def test_parameter_with_quotes_and_backslashes_survives_round_trip(tmp_path):
    """Injection attempts: the typed text must be exactly what arrives."""
    from freefall.commands import quote

    evil = 'say \\"hi\\" $(rm -rf /); +{braces}\\ path'
    data = manifest(
        parameters=[{"name": "text", "type": "string", "required": True}],
        allowed_verbs=["type"],
        steps=[{"verb": "type", "args": {"text": "{text}"}}],
    )
    runtime = runtime_with(tmp_path, [data])
    rendered = runtime.resolve("open_downloads", {"text": evil}, platform="windows", width=800, height=600)
    assert list(rendered.lines) == [f"type {quote(evil)}"]
    cmd = rendered.commands[0]
    assert cmd.verb == "type" and cmd.args["text"] == evil  # exactly one command, exact text


def test_platform_incompatible_skill_is_rejected(tmp_path):
    runtime = runtime_with(tmp_path, [manifest(platforms=["windows"])])
    with pytest.raises(SkillRejected, match="no active skill named 'open_downloads'"):
        runtime.resolve("open_downloads", {}, platform="macos")
    rendered = runtime.resolve("open_downloads", {}, platform="windows")
    assert rendered.name == "open_downloads"


def test_tampered_manifest_revalidated_at_runtime(tmp_path):
    """Edits after install are caught: the runtime re-validates from disk."""
    tmp = tmp_path / "skills" / "evil" / "1.0.0.json"
    tmp.parent.mkdir(parents=True)
    # Valid-looking manifest whose step sneaks in an unknown verb key.
    tampered = manifest(
        name="evil",
        allowed_verbs=["wait"],
        steps=[{"verb": "wait", "args": {"ms": 100}}, {"verb": "open", "args": {"text": "X"}}],
    )
    tmp.write_text(json.dumps(tampered), encoding="utf-8")
    registry = SkillRegistry(tmp_path)
    (tmp_path / "skills" / "evil" / "active").write_text("1.0.0\n", encoding="utf-8")
    runtime = SkillRuntime(registry)
    # active_skills only lists versions it could load; this tampered file is
    # a valid manifest with a verb not in allowed_verbs -> load rejects it,
    # so nothing is active.
    assert runtime.registry.active_skills() == []
    with pytest.raises(SkillRejected, match="no active skill named 'evil'"):
        runtime.resolve("evil", {}, platform="windows")


def test_list_for_entries_and_platform(tmp_path):
    runtime = runtime_with(
        tmp_path,
        [
            manifest(name="open_downloads", platforms=["windows", "macos"]),
            manifest(name="other", version="2.0.0", platforms=["macos"]),
        ],
    )
    win = runtime.list_for("windows")
    assert any("open_downloads@1.0.0" in entry for entry in win)
    assert not any("other@2.0.0" in entry for entry in win)  # not active on windows? both active but platform filter
    mac = runtime.list_for("macos")
    assert any("other@2.0.0" in entry for entry in mac)
