"""Declarative skill manifests: strict validation (architecture §4.1-§4.2).

A skill is data, never code. Validation is deterministic and total: unknown
keys, wrong shapes, out-of-range numbers and unsafe text are rejected before
anything else sees the manifest. In SF6 a validated skill is still not
executable — the runtime arrives in SF7.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MAX_MANIFEST_BYTES = 64 * 1024
MAX_STEPS = 20
MAX_PARAMETERS = 8
MAX_CHECKS = 10
MAX_DESCRIPTION_CHARS = 240
MAX_TEXT_OPEN_CHARS = 200
MAX_TEXT_TYPE_CHARS = 2000
MAX_CHECK_PATH_CHARS = 4096
MAX_CHECK_TEXT_CHARS = 4096
MAX_COORD = 1_000_000

SCHEMA_VERSION = 1
PLATFORMS = ("macos", "windows", "linux")

NAME_RE = re.compile(r"[a-z][a-z0-9_]{2,31}")
VERSION_RE = re.compile(r"\d+\.\d+\.\d+")
PARAM_NAME_RE = re.compile(r"[a-z][a-z0-9_]{0,23}")
KEY_RE = re.compile(r"[a-z0-9]+")
PLACEHOLDER_RE = re.compile(r"\{([a-z][a-z0-9_]{0,23})\}")

# Windows reserves these device names; a skill share must not collide with them.
WINDOWS_RESERVED_NAMES = frozenset(
    {"con", "prn", "aux", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
)

VERB_ARGS: dict[str, dict[str, str]] = {
    # kind -> spec; kinds validated by _validate_arg_value below.
    "open": {"text": "text_open"},
    "type": {"text": "text_type"},
    "press": {"keys": "keys"},
    "wait": {"ms": "ms"},
    "scroll": {"x": "coord", "y": "coord", "dx": "coord", "dy": "coord"},
    "click": {"x": "coord", "y": "coord", "button": "button", "count": "count"},
    "double": {"x": "coord", "y": "coord"},
    "drag": {"x1": "coord", "y1": "coord", "x2": "coord", "y2": "coord"},
    "move": {"x": "coord", "y": "coord"},
}
OPTIONAL_ARGS = {"button", "count"}
ALL_VERBS = frozenset(VERB_ARGS)
CHECK_TYPES = ("file_exists", "file_absent", "dir_exists", "file_contains")

MANIFEST_KEYS = frozenset(
    {
        "schema",
        "name",
        "version",
        "description",
        "platforms",
        "parameters",
        "allowed_verbs",
        "steps",
        "preconditions",
        "postconditions",
    }
)
PARAMETER_KEYS = frozenset({"name", "type", "required", "default", "max_chars", "values"})
CHECK_KEYS = frozenset({"type", "path", "text"})


def _bad(name: str | None, field_name: str, why: str) -> ValueError:
    return ValueError(f"skill {name!r}: field {field_name!r} {why}")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _has_controls_or_newlines(text: str) -> bool:
    return any(ord(ch) < 32 or ch == "\x7f" for ch in text)


def is_valid_name(name: str) -> bool:
    return bool(NAME_RE.fullmatch(name)) and name not in WINDOWS_RESERVED_NAMES


def is_valid_version(version: str) -> bool:
    return bool(VERSION_RE.fullmatch(version))


def version_key(version: str) -> tuple[int, int, int]:
    """Numeric semver ordering (strict vX.Y.Z, validated beforehand)."""
    major, minor, patch = version.split(".")
    return (int(major), int(minor), int(patch))


def _validate_parameter(data: Any, name: str, index: int, known_params: list[str]) -> dict:
    if not isinstance(data, dict):
        raise _bad(name, f"parameters[{index}]", "must be an object")
    unknown = sorted(set(data) - PARAMETER_KEYS)
    if unknown:
        raise _bad(name, f"parameters[{index}]", f"has unknown keys: {', '.join(unknown)}")
    pname = data.get("name")
    if not (isinstance(pname, str) and PARAM_NAME_RE.fullmatch(pname)):
        raise _bad(name, f"parameters[{index}].name", f"must match ^[a-z][a-z0-9_]{{0,23}}$, got {pname!r}")
    if pname in known_params:
        raise _bad(name, f"parameters[{index}].name", f"duplicates {pname!r}")
    ptype = data.get("type")
    if ptype not in ("string", "choice"):
        raise _bad(name, f"parameters[{index}].type", f"must be 'string' or 'choice', got {ptype!r}")
    required = data.get("required", False)
    if not isinstance(required, bool):
        raise _bad(name, f"parameters[{index}].required", "must be a boolean")
    normalized: dict[str, Any] = {"name": pname, "type": ptype, "required": required}
    if ptype == "string":
        max_chars = data.get("max_chars", 200)
        if not _is_int(max_chars) or not 1 <= max_chars <= 200:
            raise _bad(name, f"parameters[{index}].max_chars", "must be an integer in 1..200")
        normalized["max_chars"] = max_chars
        if "values" in data:
            raise _bad(name, f"parameters[{index}].values", "only 'choice' parameters take values")
    else:
        values = data.get("values")
        if (
            not isinstance(values, list)
            or not 1 <= len(values) <= 32
            or not all(isinstance(v, str) and 1 <= len(v) <= 100 and v.strip() for v in values)
        ):
            raise _bad(name, f"parameters[{index}].values", "must be 1..32 non-empty strings of 1..100 chars")
        normalized["values"] = list(values)
        if "max_chars" in data:
            raise _bad(name, f"parameters[{index}].max_chars", "only 'string' parameters take max_chars")
    if "default" in data:
        default = data["default"]
        if required:
            raise _bad(name, f"parameters[{index}]", "a required parameter cannot have a default")
        if ptype == "string":
            if not isinstance(default, str) or len(default) > normalized.get("max_chars", 200):
                raise _bad(
                    name,
                    f"parameters[{index}].default",
                    f"must be a string of at most {normalized.get('max_chars', 200)} chars",
                )
        else:
            if default not in normalized["values"]:
                raise _bad(name, f"parameters[{index}].default", f"must be one of {normalized['values']}")
        normalized["default"] = default
    return normalized


def _validate_text_arg(
    value: Any, name: str, field_name: str, known_params: list[str], *, limit: int, allow_empty: bool
) -> None:
    if not isinstance(value, str):
        raise _bad(name, field_name, "must be a string")
    if not allow_empty and not value:
        raise _bad(name, field_name, "must not be empty")
    if _has_controls_or_newlines(value):
        raise _bad(name, field_name, "must not contain newlines or control characters")
    placeholder = PLACEHOLDER_RE.fullmatch(value)
    if placeholder:
        if placeholder.group(1) not in known_params:
            raise _bad(name, field_name, f"placeholder {value!r} names an unknown parameter")
        return
    if "{" in value or "}" in value:
        raise _bad(name, field_name, 'literal text must not contain braces; use exactly "{param}" for a parameter')


def _validate_args(verb: str, args: Any, name: str, known_params: list[str]) -> dict:
    if not isinstance(args, dict):
        raise _bad(name, f"steps.verb={verb!r}", "args must be an object")
    spec = VERB_ARGS[verb]
    unknown = sorted(set(args) - set(spec))
    if unknown:
        raise _bad(name, f"steps.verb={verb!r}", f"args has unknown keys: {', '.join(unknown)}")
    missing = [key for key, kind in spec.items() if kind != "button" and kind != "count" and key not in args]
    if missing:
        raise _bad(name, f"steps.verb={verb!r}", f"missing args: {', '.join(missing)}")
    for key, kind in spec.items():
        if key not in args:
            continue
        value = args[key]
        field_name = f"steps.verb={verb!r}.args.{key}"
        if kind in ("text_open", "text_type"):
            limit = MAX_TEXT_OPEN_CHARS if kind == "text_open" else MAX_TEXT_TYPE_CHARS
            _validate_text_arg(value, name, field_name, known_params, limit=limit, allow_empty=False)
            if len(value) > limit:
                raise _bad(name, field_name, f"must be at most {limit} characters")
        elif kind == "keys":
            if (
                not isinstance(value, list)
                or not 1 <= len(value) <= 5
                or not all(isinstance(k, str) and k and KEY_RE.fullmatch(k) for k in value)
            ):
                raise _bad(name, field_name, "must be 1..5 keys matching ^[a-z0-9]+$")
        elif kind == "ms":
            if not _is_int(value) or not 0 <= value <= 10000:
                raise _bad(name, field_name, "must be an integer in 0..10000")
        elif kind == "coord":
            if not _is_int(value) or not -MAX_COORD <= value <= MAX_COORD:
                raise _bad(name, field_name, f"must be an integer in -{MAX_COORD}..{MAX_COORD}")
        elif kind == "button":
            if value not in ("left", "right", "middle"):
                raise _bad(name, field_name, "must be left, right or middle")
        elif kind == "count":
            if not _is_int(value) or not 1 <= value <= 10:
                raise _bad(name, field_name, "must be an integer in 1..10")
    return {key: args[key] for key in spec if key in args}


def _validate_step(step: Any, name: str, index: int, allowed_verbs: list[str], known_params: list[str]) -> dict:
    if not isinstance(step, dict):
        raise _bad(name, f"steps[{index}]", "must be an object")
    if set(step) != {"verb", "args"}:
        raise _bad(name, f"steps[{index}]", "must have exactly the keys 'verb' and 'args'")
    verb = step.get("verb")
    if not isinstance(verb, str) or verb not in ALL_VERBS:
        raise _bad(name, f"steps[{index}].verb", f"{verb!r} is not a permitted step verb")
    if verb not in allowed_verbs:
        raise _bad(name, f"steps[{index}].verb", f"{verb!r} is not in allowed_verbs")
    return {"verb": verb, "args": _validate_args(verb, step.get("args"), name, known_params)}


def _validate_placeholders(value: str, name: str, field_name: str, known_params: list[str]) -> None:
    """Every `{param}` must name a declared parameter; stray braces are refused."""
    for match in PLACEHOLDER_RE.finditer(value):
        if match.group(1) not in known_params:
            raise _bad(name, field_name, f"placeholder {match.group(0)!r} names an unknown parameter")
    leftover = PLACEHOLDER_RE.sub("", value)
    if "{" in leftover or "}" in leftover:
        raise _bad(name, field_name, "contains a malformed placeholder")


def _is_absolute_check_path(path: str) -> bool:
    if path.startswith("~") or path.startswith("/") or path.startswith("\\\\"):
        return True
    return bool(re.match(r"^[A-Za-z]:[\\/]", path))


def _validate_check(check: Any, name: str, section: str, index: int, known_params: list[str]) -> dict:
    field_name = f"{section}[{index}]"
    if not isinstance(check, dict):
        raise _bad(name, field_name, "must be an object")
    unknown = sorted(set(check) - CHECK_KEYS)
    if unknown:
        raise _bad(name, field_name, f"has unknown keys: {', '.join(unknown)}")
    check_type = check.get("type")
    if check_type not in CHECK_TYPES:
        raise _bad(name, f"{field_name}.type", f"must be one of {list(CHECK_TYPES)}, got {check_type!r}")
    path = check.get("path")
    if not isinstance(path, str) or not 1 <= len(path) <= MAX_CHECK_PATH_CHARS:
        raise _bad(name, f"{field_name}.path", f"must be a string of 1..{MAX_CHECK_PATH_CHARS} characters")
    if _has_controls_or_newlines(path):
        raise _bad(name, f"{field_name}.path", "must not contain newlines or control characters")
    _validate_placeholders(path, name, f"{field_name}.path", known_params)
    if not _is_absolute_check_path(path):
        raise _bad(name, f"{field_name}.path", "must be an absolute host path (or start with ~)")
    normalized: dict[str, Any] = {"type": check_type, "path": path}
    if check_type == "file_contains":
        if "text" not in check:
            raise _bad(name, f"{field_name}.text", "is required for file_contains")
        text = check.get("text")
        if not isinstance(text, str) or len(text) > MAX_CHECK_TEXT_CHARS:
            raise _bad(name, f"{field_name}.text", f"must be a string of at most {MAX_CHECK_TEXT_CHARS} characters")
        _validate_placeholders(text, name, f"{field_name}.text", known_params)
        normalized["text"] = text
    elif "text" in check:
        raise _bad(name, f"{field_name}.text", f"is only allowed for file_contains, not {check_type}")
    return normalized


def _validate_checks(value: Any, name: str, section: str, known_params: list[str]) -> tuple[dict, ...]:
    if not isinstance(value, list) or len(value) > MAX_CHECKS:
        raise _bad(name, section, f"must be a list of at most {MAX_CHECKS} checks")
    return tuple(_validate_check(item, name, section, index, known_params) for index, item in enumerate(value))


def validate_skill(data: Any) -> dict:
    """Validate one skill manifest object and return it normalized."""
    if not isinstance(data, dict):
        raise ValueError("skill manifest must be a JSON object")
    name = data.get("name", "<unknown>")
    unknown = sorted(set(data) - MANIFEST_KEYS)
    if unknown:
        raise _bad(name, "keys", f"has unknown keys: {', '.join(unknown)}")
    if data.get("schema") != SCHEMA_VERSION:
        raise _bad(name, "schema", f"must be {SCHEMA_VERSION}")
    name = data.get("name")
    if not isinstance(name, str) or not is_valid_name(name):
        raise _bad(name, "name", "must match ^[a-z][a-z0-9_]{2,31}$ and not be a reserved Windows device name")
    version = data.get("version")
    if not (isinstance(version, str) and VERSION_RE.fullmatch(version)):
        raise _bad(name, "version", "must be strict numeric semver like 1.0.0 (no pre-release)")
    description = data.get("description")
    if not (isinstance(description, str) and 1 <= len(description) <= MAX_DESCRIPTION_CHARS):
        raise _bad(name, "description", f"must be 1..{MAX_DESCRIPTION_CHARS} characters")
    if _has_controls_or_newlines(description):
        raise _bad(name, "description", "must be a single line without control characters")
    platforms = data.get("platforms")
    if (
        not isinstance(platforms, list)
        or not platforms
        or not all(p in PLATFORMS for p in platforms)
        or len(set(platforms)) != len(platforms)
    ):
        raise _bad(name, "platforms", f"must be a non-empty subset of {list(PLATFORMS)} without duplicates")
    parameters_raw = data.get("parameters")
    if not isinstance(parameters_raw, list) or len(parameters_raw) > MAX_PARAMETERS:
        raise _bad(name, "parameters", f"must be a list of at most {MAX_PARAMETERS} parameters")
    known_params: list[str] = []
    parameters = []
    for index, param in enumerate(parameters_raw):
        normalized = _validate_parameter(param, name, index, known_params)
        known_params.append(normalized["name"])
        parameters.append(normalized)
    allowed_verbs = data.get("allowed_verbs")
    if (
        not isinstance(allowed_verbs, list)
        or not allowed_verbs
        or not all(v in ALL_VERBS for v in allowed_verbs)
        or len(set(allowed_verbs)) != len(allowed_verbs)
    ):
        raise _bad(name, "allowed_verbs", f"must be a non-empty subset of {sorted(ALL_VERBS)} without duplicates")
    steps_raw = data.get("steps")
    if not isinstance(steps_raw, list) or not 1 <= len(steps_raw) <= MAX_STEPS:
        raise _bad(name, "steps", f"must be a list of 1..{MAX_STEPS} steps")
    steps = [
        _validate_step(step, name, index, [v for v in allowed_verbs], known_params)
        for index, step in enumerate(steps_raw)
    ]
    preconditions = _validate_checks(data.get("preconditions", []), name, "preconditions", known_params)
    postconditions = _validate_checks(data.get("postconditions", []), name, "postconditions", known_params)
    return {
        "schema": SCHEMA_VERSION,
        "name": name,
        "version": version,
        "description": description,
        "platforms": tuple(platforms),
        "parameters": tuple(parameters),
        "allowed_verbs": tuple(allowed_verbs),
        "steps": tuple(steps),
        "preconditions": preconditions,
        "postconditions": postconditions,
    }


@dataclass(frozen=True)
class Skill:
    """One validated skill manifest."""

    name: str
    version: str
    description: str
    platforms: tuple[str, ...]
    parameters: tuple[dict, ...]
    allowed_verbs: tuple[str, ...]
    steps: tuple[dict, ...]
    preconditions: tuple[dict, ...] = ()
    postconditions: tuple[dict, ...] = ()
    schema: int = SCHEMA_VERSION


def skill_from(data: Any) -> Skill:
    return Skill(**validate_skill(data))


def load_skill(path: str | Path) -> Skill:
    """Read and validate a skill manifest file (JSON, at most 64 KiB)."""
    path = Path(path)
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ValueError(f"cannot read skill file {path}: {exc.strerror or exc}") from exc
    if len(raw) > MAX_MANIFEST_BYTES:
        raise ValueError(f"skill file {path} is larger than {MAX_MANIFEST_BYTES} bytes")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"skill file {path} is not valid UTF-8 JSON: {exc}") from exc
    return skill_from(data)


def canonical_json(skill_or_data: Skill | dict) -> str:
    """The canonical form used to compare two installs of the same version."""
    data = skill_or_data
    if isinstance(data, Skill):
        data = asdict_skill(data)
    return json.dumps(data, indent=2, sort_keys=True)


def asdict_skill(skill: Skill) -> dict:
    return {
        "schema": skill.schema,
        "name": skill.name,
        "version": skill.version,
        "description": skill.description,
        "platforms": list(skill.platforms),
        "parameters": list(skill.parameters),
        "allowed_verbs": list(skill.allowed_verbs),
        "steps": list(skill.steps),
        "preconditions": list(skill.preconditions),
        "postconditions": list(skill.postconditions),
    }
