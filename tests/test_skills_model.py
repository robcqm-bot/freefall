"""Skill manifest validation: shapes, verbs, parameters, placeholders, limits."""

import json

import pytest

from freefall.skills import load_skill, skill_from, validate_skill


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


def test_minimal_valid_manifest():
    s = skill_from(manifest())
    assert s.name == "open_downloads" and s.version == "1.0.0"
    assert s.allowed_verbs == ("open", "wait")


@pytest.mark.parametrize(
    "verb, args",
    [
        ("open", {"text": "Downloads"}),
        ("type", {"text": "hello there"}),
        ("press", {"keys": ["ctrl", "shift", "t"]}),
        ("wait", {"ms": 0}),
        ("scroll", {"x": 10, "y": 20, "dx": 0, "dy": -120}),
        ("click", {"x": 10, "y": 20}),
        ("click", {"x": 10, "y": 20, "button": "right", "count": 2}),
        ("double", {"x": 10, "y": 20}),
        ("drag", {"x1": 1, "y1": 2, "x2": 3, "y2": 4}),
        ("move", {"x": 10, "y": 20}),
    ],
)
def test_every_allowed_verb_accepts_its_shape(verb, args):
    data = manifest(name=f"verb_{verb}", allowed_verbs=[verb], steps=[{"verb": verb, "args": args}])
    assert skill_from(data).steps == ({"verb": verb, "args": args},)


@pytest.mark.parametrize(
    "overrides, match",
    [
        ({"schema": 2}, "schema"),
        ({"name": "Bad-Name"}, "name"),
        ({"name": "ab"}, "name"),
        ({"name": "con"}, "name"),
        ({"name": "com7"}, "name"),
        ({"version": "1.0"}, "version"),
        ({"version": "1.0.0-beta"}, "version"),
        ({"description": ""}, "description"),
        ({"description": "x" * 241}, "description"),
        ({"description": "two\nlines"}, "description"),
        ({"platforms": []}, "platforms"),
        ({"platforms": ["android"]}, "platforms"),
        ({"platforms": ["linux", "linux"]}, "platforms"),
        ({"parameters": [{"name": "x", "type": "string", "required": True, "default": "d"}]}, "required"),
        ({"parameters": [{"name": "x", "type": "number"}]}, "type"),
        ({"parameters": [{"name": "X", "type": "string"}]}, "name"),
        ({"parameters": [{"name": "dup", "type": "string"}, {"name": "dup", "type": "string"}]}, "duplicates"),
        ({"parameters": [{"type": "string"}]}, "name"),
        (
            {"parameters": [{"name": f"p{i}", "type": "string"} for i in range(9)]},
            "at most 8",
        ),
        ({"allowed_verbs": []}, "allowed_verbs"),
        ({"allowed_verbs": ["skill"]}, "allowed_verbs"),
        ({"allowed_verbs": ["done", "say"]}, "allowed_verbs"),
        ({"steps": []}, "steps"),
        ({"steps": [{"verb": "open", "args": {"text": "x"}} for _ in range(21)]}, "steps"),
        ({"steps": [{"verb": "open"}]}, "args"),
        ({"steps": [{"verb": "open", "args": {"text": "x"}, "extra": 1}]}, "exactly the keys"),
        ({"checks": []}, "unknown keys: checks"),
        ({"extra": True}, "unknown keys: extra"),
    ],
)
def test_invalid_manifests(overrides, match):
    with pytest.raises(ValueError, match=match):
        validate_skill(manifest(**overrides))


def test_steps_reject_verbs_outside_allowed_or_global():
    with pytest.raises(ValueError, match="not in allowed_verbs"):
        validate_skill(manifest(steps=[{"verb": "move", "args": {"x": 1, "y": 2}}]))
    # Forbidden verbs (skill/done/say/...) are not in the global verb set,
    # so they can never be declared in allowed_verbs either.
    with pytest.raises(ValueError, match="must be a non-empty subset"):
        validate_skill(manifest(allowed_verbs=["done", "say", "skill"], steps=[{"verb": "done", "args": {}}]))
    with pytest.raises(ValueError, match="must be a non-empty subset"):
        validate_skill(
            manifest(allowed_verbs=["inspect"], steps=[{"verb": "inspect", "args": {"x": 1, "y": 2, "w": 3, "h": 4}}])
        )


@pytest.mark.parametrize(
    "args, match",
    [
        ({"text": ""}, "must not be empty"),
        ({"text": "x" * 201}, "at most 200 characters"),
        ({"text": "line\nbreak"}, "newlines"),
        ({"text": "brace {literal}"}, "braces"),
        ({"text": "{unknown_param}"}, "unknown parameter"),
        ({"text": 5}, "must be a string"),
        ({"keys": []}, "1..5 keys"),
        ({"keys": ["ctrl", "shift", "alt", "ctrl", "meta", "win"]}, "1..5 keys"),
        ({"keys": ["Ctrl"]}, "a-z0-9"),
        ({"keys": "ctrl"}, "must be 1..5"),
        ({"ms": -1}, "0..10000"),
        ({"ms": 10001}, "0..10000"),
        ({"ms": "500"}, "must be an integer"),
        ({"x": 10}, "missing args: y"),
        ({"x": 1_000_001, "y": 0}, "1000000"),
        ({"x": 10, "y": 20, "button": "lefty"}, "left, right or middle"),
        ({"x": 10, "y": 20, "count": 0}, "count"),
        ({"x": 10, "y": 20, "count": 11}, "count"),
        ({"x": 10, "y": 20, "count": True}, "count"),
        ({"x": 10, "y": 20, "wrong": 1}, "unknown keys"),
    ],
)
def test_invalid_step_args(args, match):
    verb = (
        "press"
        if "keys" in args
        else (
            "wait"
            if "ms" in args
            else (
                "click"
                if ("button" in args or "count" in args or "wrong" in args)
                else ("open" if "text" in args else "move")
            )
        )
    )
    data = manifest(name=f"arg_{verb}", allowed_verbs=[verb], steps=[{"verb": verb, "args": args}])
    with pytest.raises(ValueError, match=match):
        validate_skill(data)


# ---------------------------------------------------------------- parameters
def test_string_parameter_with_default_and_max_chars():
    data = manifest(
        parameters=[{"name": "folder", "type": "string", "required": False, "default": "Downloads", "max_chars": 50}],
        steps=[{"verb": "open", "args": {"text": "{folder}"}}],
    )
    s = skill_from(data)
    assert s.parameters[0]["default"] == "Downloads"


def test_choice_parameter_values():
    data = manifest(
        parameters=[
            {"name": "browser", "type": "choice", "required": False, "values": ["chrome", "edge"], "default": "edge"}
        ],
        steps=[{"verb": "wait", "args": {"ms": 100}}],
    )
    assert skill_from(data).parameters[0]["values"] == ["chrome", "edge"]


@pytest.mark.parametrize(
    "parameters, match",
    [
        (
            [{"name": "folder", "type": "string", "required": True, "default": "x"}],
            "required parameter cannot have a default",
        ),
        ([{"name": "folder", "type": "string", "default": "x" * 201}], "must be a string of at most"),
        ([{"name": "browser", "type": "choice", "values": [], "default": "x"}], "1..32 non-empty"),
        ([{"name": "browser", "type": "choice", "values": ["ok"], "default": "nope"}], "must be one of"),
        (
            [{"name": "browser", "type": "choice", "values": ["ok"], "max_chars": 5}],
            "only 'string' parameters take max_chars",
        ),
        (
            [
                {"name": "b1", "type": "string"},
                {"name": "b2", "type": "string"},
                {"name": "b3", "type": "string"},
                {"name": "b4", "type": "string"},
                {"name": "b5", "type": "string"},
                {"name": "b6", "type": "string"},
                {"name": "b7", "type": "string"},
                {"name": "b8", "type": "string"},
                {"name": "b9", "type": "string"},
            ],
            "at most 8",
        ),
    ],
)
def test_invalid_parameters(parameters, match):
    with pytest.raises(ValueError, match=match):
        validate_skill(manifest(parameters=parameters))


# --------------------------------------------------------------- placeholders
def test_placeholder_parameter_in_text():
    data = manifest(
        parameters=[{"name": "who", "type": "string", "required": True}],
        allowed_verbs=["type"],
        steps=[{"verb": "type", "args": {"text": "{who}"}}],
    )
    assert skill_from(data).steps[0]["args"] == {"text": "{who}"}


@pytest.mark.parametrize(
    "text",
    [
        "{who_misspelled}",
        "hello {who} world",
        "{who}{other}",
    ],
)
def test_placeholder_rules_in_steps(text):
    data = manifest(
        parameters=[{"name": "who", "type": "string", "required": True}],
        allowed_verbs=["type"],
        steps=[{"verb": "type", "args": {"text": text}}],
    )
    with pytest.raises(ValueError):
        validate_skill(data)


# ------------------------------------------------------------------- loading
def test_load_skill_from_file(tmp_path):
    path = tmp_path / "open_downloads.json"
    path.write_text(json.dumps(manifest()), encoding="utf-8")
    skill = load_skill(path)
    assert skill.name == "open_downloads"


def test_oversized_file_rejected(tmp_path):
    path = tmp_path / "big.json"
    data = manifest(description="x" * 100)
    raw = json.dumps(data)
    path.write_text(raw + " " * (64 * 1024), encoding="utf-8")
    with pytest.raises(ValueError, match="larger than"):
        load_skill(path)


def test_invalid_json_rejected(tmp_path):
    path = tmp_path / "broken.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError, match="not valid UTF-8 JSON"):
        load_skill(path)


# ------------------------------------------------------------------- checks
@pytest.mark.parametrize(
    "check_type, extra",
    [
        ("file_exists", {}),
        ("file_absent", {}),
        ("dir_exists", {}),
        ("file_contains", {"text": "needle"}),
    ],
)
def test_every_check_type_is_accepted(check_type, extra):
    check = {"type": check_type, "path": "/tmp/example.txt", **extra}
    skill = skill_from(manifest(preconditions=[check], postconditions=[check]))
    assert skill.preconditions == (check,)
    assert skill.postconditions == (check,)


@pytest.mark.parametrize("path", ["/tmp/example", "C:\\Users\\runneradmin\\x.txt", "\\\\server\\share\\x", "~/x"])
def test_check_path_forms_accepted(path):
    skill = skill_from(manifest(postconditions=[{"type": "file_exists", "path": path}]))
    assert skill.postconditions[0]["path"] == path


def test_checks_default_to_empty_when_absent():
    skill = skill_from(manifest())
    assert skill.preconditions == () and skill.postconditions == ()


@pytest.mark.parametrize(
    "checks, match",
    [
        ([{"type": "file_exists", "path": "relative/file"}], "absolute"),
        ([{"type": "file_exists", "path": ""}], "1..4096"),
        ([{"type": "file_exists", "path": "C:relative"}], "absolute"),
        ([{"type": "file_exists", "path": "/tmp/bad\npath"}], "control"),
        ([{"type": "file_contains", "path": "/tmp/x"}], "text"),
        ([{"type": "file_exists", "path": "/tmp/x", "text": "nope"}], "only allowed"),
        ([{"type": "unknown", "path": "/tmp/x"}], "type"),
        ([{"type": "file_exists", "path": "/tmp/x", "extra": 1}], "unknown keys"),
        ([{"type": "file_exists", "path": "/tmp/{missing}"}], "unknown parameter"),
        ([{"type": "file_exists", "path": "/tmp/{bad-name}"}], "malformed"),
        ([{"type": "file_exists", "path": "/tmp/" + "x" * 4096}], "4096"),
        ([{"type": "file_contains", "path": "/tmp/x", "text": "x" * 4097}], "4096"),
        ([{"type": "file_exists", "path": "/tmp/x"}] * 11, "at most 10"),
        ("not-a-list", "list"),
    ],
)
def test_invalid_checks(checks, match):
    with pytest.raises(ValueError, match=match):
        validate_skill(manifest(postconditions=checks))


def test_check_placeholder_partial_interpolation_and_params():
    data = manifest(
        parameters=[{"name": "who", "type": "string", "required": True}],
        postconditions=[
            {"type": "file_contains", "path": "/tmp/{who}.txt", "text": "hello {who}"},
        ],
    )
    skill = skill_from(data)
    assert skill.postconditions[0]["path"] == "/tmp/{who}.txt"
    assert skill.postconditions[0]["text"] == "hello {who}"


def test_check_placeholder_in_text_needs_known_param():
    with pytest.raises(ValueError, match="unknown parameter"):
        validate_skill(manifest(postconditions=[{"type": "file_contains", "path": "/tmp/x", "text": "{nope}"}]))
