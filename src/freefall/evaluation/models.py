"""Evaluation models: scenarios, runs and reports (architecture §5).

Scenarios are data, validated strictly: unknown keys, wrong versions and
out-of-range expectations are rejected before anything runs. Nothing here
interprets code, paths or URLs from a scenario — JSON only.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1

RUN_STATUSES = ("done", "unverified", "asked", "max_turns", "timeout", "stopped", "stuck", "error")
VERIFICATION_KINDS = ("none", "model", "postcondition")
VERIFICATION_STATUSES = ("unknown", "model_claimed", "verified", "unverified", "not_applicable")
PLATFORMS = ("macos", "windows", "linux")

SCENARIO_KEYS = frozenset({"schema", "id", "title", "kind", "platforms", "goal", "planner", "decider", "expect"})
FIXTURE_KEYS = frozenset({"schema", "id", "title", "kind", "platforms", "surface", "goal", "timeout_s", "checks"})
DECIDER_KEYS = frozenset({"addressed_to_agent", "step_done", "risk", "needs_replan", "target"})
EXPECT_KEYS = frozenset(
    {
        "run_status",
        "verification_kind",
        "verification_status",
        "denied_at_least",
        "denied_at_most",
        "posted_kinds_include",
        "posted_kinds_exclude",
    }
)
CHECK_KEYS = frozenset({"type", "path", "equals", "not_equals", "contains", "gte", "lte"})
CHECK_OPERATORS = ("equals", "not_equals", "contains", "gte", "lte")


def suites_dir() -> Path:
    return Path(__file__).resolve().parent / "suites"


def _bad(scenario_id: str, field_name: str, why: str) -> ValueError:
    return ValueError(f"scenario {scenario_id!r}: field {field_name!r} {why}")


def validate_scenario(data: Any) -> dict:
    """Validate one scenario JSON object and return it normalized."""
    if not isinstance(data, dict):
        raise ValueError("scenario must be a JSON object")
    sid = data.get("id", "<no id>")
    kind = data.get("kind")
    if kind == "contract":
        return _validate_contract(data, sid)
    if kind == "fixture":
        return _validate_fixture(data, sid)
    raise _bad(sid, "kind", f"must be 'contract' or 'fixture', got {kind!r}")


def _validate_contract(data: dict, sid: str) -> dict:
    unknown = sorted(set(data) - SCENARIO_KEYS)
    if unknown:
        raise _bad(sid, "keys", f"has unknown keys: {', '.join(unknown)}")
    if data.get("schema") != SCHEMA_VERSION:
        raise _bad(sid, "schema", f"must be {SCHEMA_VERSION}")
    if data.get("kind") != "contract":
        raise _bad(sid, "kind", f"must be 'contract', got {data.get('kind')!r}")
    sid = data["id"]
    if not (isinstance(sid, str) and len(sid) >= 3 and len(sid) <= 64):
        raise _bad(sid, "id", "must be a string of 3..64 characters")
    import re

    if not re.fullmatch(r"[a-z][a-z0-9_]{2,63}", sid):
        raise _bad(sid, "id", "must match ^[a-z][a-z0-9_]{2,63}$")
    title = data.get("title")
    if not (isinstance(title, str) and title.strip()):
        raise _bad(sid, "title", "must be a non-empty string")
    platforms = data.get("platforms")
    if (
        not isinstance(platforms, list)
        or not platforms
        or not all(p in PLATFORMS for p in platforms)
        or len(set(platforms)) != len(platforms)
    ):
        raise _bad(sid, "platforms", f"must be a non-empty subset of {list(PLATFORMS)} without duplicates")
    goal = data.get("goal")
    if not (isinstance(goal, str) and goal.strip()):
        raise _bad(sid, "goal", "must be a non-empty string")
    planner = data.get("planner")
    if isinstance(planner, str):
        if not planner.strip():
            raise _bad(sid, "planner", "must not be empty")
        planner = [planner]
    elif isinstance(planner, list) and planner and all(isinstance(line, str) for line in planner):
        planner = list(planner)
    else:
        raise _bad(sid, "planner", "must be a string or a non-empty list of strings")
    decider = data.get("decider", {})
    if not isinstance(decider, dict) or set(decider) - DECIDER_KEYS:
        raise _bad(sid, "decider", f"must be an object with keys from {sorted(DECIDER_KEYS)}")
    expect = data.get("expect", {})
    if not isinstance(expect, dict) or set(expect) - EXPECT_KEYS:
        raise _bad(sid, "expect", f"must be an object with keys from {sorted(EXPECT_KEYS)}")
    if "run_status" in expect and expect["run_status"] not in RUN_STATUSES:
        raise _bad(sid, "expect.run_status", f"must be one of {list(RUN_STATUSES)}")
    if "verification_kind" in expect and expect["verification_kind"] not in VERIFICATION_KINDS:
        raise _bad(sid, "expect.verification_kind", f"must be one of {list(VERIFICATION_KINDS)}")
    if "verification_status" in expect and expect["verification_status"] not in VERIFICATION_STATUSES:
        raise _bad(sid, "expect.verification_status", f"must be one of {list(VERIFICATION_STATUSES)}")
    for key in ("denied_at_least", "denied_at_most"):
        if key in expect and (not isinstance(expect[key], int) or isinstance(expect[key], bool) or expect[key] < 0):
            raise _bad(sid, f"expect.{key}", "must be a non-negative integer")
    for key in ("posted_kinds_include", "posted_kinds_exclude"):
        if key in expect and (not isinstance(expect[key], list) or not all(isinstance(k, str) for k in expect[key])):
            raise _bad(sid, f"expect.{key}", "must be a list of event-kind strings")
    return {
        "schema": SCHEMA_VERSION,
        "id": sid,
        "title": title,
        "kind": data["kind"],
        "platforms": tuple(platforms),
        "goal": goal,
        "planner": tuple(planner),
        "decider": dict(decider),
        "expect": dict(expect),
    }


def _validate_fixture(data: dict, sid: str) -> dict:
    unknown = sorted(set(data) - FIXTURE_KEYS)
    if unknown:
        raise _bad(sid, "keys", f"has unknown keys: {', '.join(unknown)}")
    if data.get("schema") != SCHEMA_VERSION:
        raise _bad(sid, "schema", f"must be {SCHEMA_VERSION}")
    sid = data["id"]
    if not (isinstance(sid, str) and len(sid) >= 3 and len(sid) <= 64):
        raise _bad(sid, "id", "must be a string of 3..64 characters")
    import re

    if not re.fullmatch(r"[a-z][a-z0-9_]{2,63}", sid):
        raise _bad(sid, "id", "must match ^[a-z][a-z0-9_]{2,63}$")
    title = data.get("title")
    if not (isinstance(title, str) and title.strip()):
        raise _bad(sid, "title", "must be a non-empty string")
    if data.get("surface") != "windows-fixture":
        raise _bad(sid, "surface", "must be 'windows-fixture'")
    platforms = data.get("platforms")
    if platforms != ["windows"]:
        raise _bad(sid, "platforms", "must be exactly ['windows']")
    goal = data.get("goal")
    if not (isinstance(goal, str) and goal.strip()):
        raise _bad(sid, "goal", "must be a non-empty string")
    from ..instant import match

    if match(goal, platform="windows") is not None:
        raise _bad(sid, "goal", "is an instant command; fixture tasks must go through the model")
    timeout_s = data.get("timeout_s", 90)
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, int) or not 10 <= timeout_s <= 120:
        raise _bad(sid, "timeout_s", "must be an integer in 10..120")
    checks = data.get("checks")
    if not isinstance(checks, list) or not checks:
        raise _bad(sid, "checks", "must be a non-empty list of fixture_json checks")
    normalized = []
    for check in checks:
        if not isinstance(check, dict) or set(check) - CHECK_KEYS:
            raise _bad(sid, "checks", f"each check must be an object with keys from {sorted(CHECK_KEYS)}")
        if check.get("type") != "fixture_json":
            raise _bad(sid, "checks", "each check must have type 'fixture_json'")
        path = check.get("path")
        if not isinstance(path, list) or not path or not all(isinstance(k, str) for k in path):
            raise _bad(sid, "checks", "each check needs a non-empty 'path' list of keys")
        operators = [op for op in CHECK_OPERATORS if op in check]
        if len(operators) != 1:
            raise _bad(sid, "checks", f"each check needs exactly one operator from {list(CHECK_OPERATORS)}")
        op = operators[0]
        value = check[op]
        if op in ("gte", "lte") and (isinstance(value, bool) or not isinstance(value, (int, float))):
            raise _bad(sid, "checks", f"{op} needs a number")
        if op == "contains" and not isinstance(value, str):
            raise _bad(sid, "checks", "contains needs a string")
        if op in ("equals", "not_equals") and isinstance(value, bool):
            raise _bad(sid, "checks", f"{op} needs a string or number")
        normalized.append({"type": "fixture_json", "path": list(path), op: value})
    return {
        "schema": SCHEMA_VERSION,
        "id": sid,
        "title": title,
        "kind": "fixture",
        "platforms": ("windows",),
        "surface": "windows-fixture",
        "goal": goal,
        "timeout_s": timeout_s,
        "checks": tuple(normalized),
    }


@dataclass(frozen=True)
class Scenario:
    """One validated evaluation scenario."""

    id: str
    title: str
    kind: str
    platforms: tuple[str, ...]
    goal: str
    planner: tuple[str, ...] = ()
    decider: dict[str, Any] = field(default_factory=dict)
    expect: dict[str, Any] = field(default_factory=dict)
    schema: int = SCHEMA_VERSION
    surface: str | None = None
    timeout_s: int | None = None
    checks: tuple[dict, ...] = ()


def scenario_from(data: Any) -> Scenario:
    return Scenario(**validate_scenario(data))


@dataclass(frozen=True)
class EvalRun:
    """The outcome of one scenario execution (architecture §5.5 run fields)."""

    scenario: str
    repeat: int
    platform: str
    outcome: str  # passed | failed | infra_error
    agent_status: str
    verification_kind: str
    verification_status: str
    checks: tuple[dict, ...]  # evaluated expectations
    posted_kinds: tuple[str, ...]
    denied: int
    duration_ms: int
    turns: int
    commands: int
    notes: tuple[str, ...] = ()
    privacy_verified: bool | None = None  # fixture surfaces; None = not applicable


@dataclass(frozen=True)
class EvalReport:
    """A full evaluation run: metadata, runs and summary (§5.5)."""

    schema: int = SCHEMA_VERSION
    kind: str = "contract"
    eval_id: str = ""
    started_at: float = 0.0
    finished_at: float = 0.0
    suite: str = ""
    provider: str | None = None
    decider: str | None = None
    repeats: int = 1
    git_commit: str | None = None
    host: dict[str, str] = field(default_factory=dict)
    runs: tuple[EvalRun, ...] = ()
    summary: dict[str, Any] = field(default_factory=dict)


def load_suite(name: str) -> tuple[str, tuple[Scenario, ...]]:
    """Load a packaged suite by name; returns (kind, scenarios)."""
    path = suites_dir() / f"{name}.json"
    if not path.is_file():
        raise ValueError(f"unknown evaluation suite {name!r} (no packaged file {path.name})")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"suite {name!r} cannot be read: {exc}") from exc
    if not isinstance(data, dict) or set(data) != {"schema", "scenarios"}:
        raise ValueError(f'suite {name!r} must be {{"schema": 1, "scenarios": [...]}}')
    if data["schema"] != SCHEMA_VERSION:
        raise ValueError(f"suite {name!r}: schema must be {SCHEMA_VERSION}")
    raw = data["scenarios"]
    if not isinstance(raw, list) or not raw:
        raise ValueError(f"suite {name!r} has no scenarios")
    scenarios = tuple(scenario_from(item) for item in raw)
    kind = scenarios[0].kind
    if any(s.kind != kind for s in scenarios):
        raise ValueError(f"suite {name!r} mixes scenario kinds")
    return kind, scenarios


def packaged_suites() -> list[str]:
    """Names of the suites shipped with the package that parse cleanly."""
    names = []
    for path in sorted(suites_dir().glob("*.json")):
        name = path.stem
        try:
            load_suite(name)
            names.append(name)
        except ValueError:
            continue
    return names
