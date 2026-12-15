"""The windows-fixture surface: validation, checks, availability, classification.

Unit tests only: no real window, no processes, no network. The async stages
are replaced with fakes so every outcome is exercised deterministically.
"""

import sys
from types import SimpleNamespace

import pytest

from freefall.evaluation.models import scenario_from
from freefall.evaluation.surfaces.windows_fixture import (
    SurfaceInfra,
    WindowsFixtureSurface,
    evaluate_fixture_checks,
    read_status,
)


def fixture_scenario(**overrides):
    data = {
        "schema": 1,
        "id": "win_check",
        "title": "A fixture scenario",
        "kind": "fixture",
        "surface": "windows-fixture",
        "platforms": ["windows"],
        "goal": "Type Jev into the Name field, then press the Press me button once.",
        "timeout_s": 90,
        "checks": [{"type": "fixture_json", "path": ["pressed"], "equals": 1}],
    }
    data.update(overrides)
    return data


# ---------------------------------------------------------------- validation
def test_valid_fixture_scenario_round_trip():
    s = scenario_from(fixture_scenario())
    assert s.surface == "windows-fixture" and s.timeout_s == 90
    assert s.checks == ({"type": "fixture_json", "path": ["pressed"], "equals": 1},)


@pytest.mark.parametrize(
    "overrides, match",
    [
        ({"unknown_key": 1}, "unknown keys"),
        ({"surface": "windows"}, "field 'surface'"),
        ({"platforms": ["macos"]}, "field 'platforms'"),
        ({"timeout_s": 5}, "timeout_s"),
        ({"timeout_s": 121}, "timeout_s"),
        ({"timeout_s": "90"}, "timeout_s"),
        ({"checks": []}, "checks"),
        ({"checks": [{"type": "other", "path": ["a"], "equals": 1}]}, "fixture_json"),
        ({"checks": [{"type": "fixture_json", "path": [], "equals": 1}]}, "path"),
        (
            {"checks": [{"type": "fixture_json", "path": ["a"], "equals": 1, "gte": 0}]},
            "exactly one operator",
        ),
        ({"checks": [{"type": "fixture_json", "equals": 1}]}, "path"),
        ({"checks": [{"type": "fixture_json", "path": ["a"], "gte": "5"}]}, "gte needs a number"),
        ({"checks": [{"type": "fixture_json", "path": ["a"], "contains": 5}]}, "contains needs a string"),
    ],
)
def test_invalid_fixture_scenarios_rejected(overrides, match):
    with pytest.raises(ValueError, match=match):
        scenario_from(fixture_scenario(**overrides))


@pytest.mark.parametrize(
    "goal",
    [
        "Scroll down",
        "Next tab",
        'Type "hello"',
        "Click",
    ],
)
def test_instant_goals_are_rejected(goal):
    with pytest.raises(ValueError, match="instant command"):
        scenario_from(fixture_scenario(goal=goal))


# ------------------------------------------------------------------- checks
def test_fixture_json_checks_all_operators():
    state = {"name": "Ada", "pressed": 2, "nested": {"deep": ["x"]}}
    checks = [
        {"type": "fixture_json", "path": ["name"], "equals": "Ada"},
        {"type": "fixture_json", "path": ["name"], "not_equals": ""},
        {"type": "fixture_json", "path": ["name"], "contains": "d"},
        {"type": "fixture_json", "path": ["pressed"], "gte": 1},
        {"type": "fixture_json", "path": ["pressed"], "lte": 2},
        {"type": "fixture_json", "path": ["nested", "deep"], "equals": ["x"]},
        {"type": "fixture_json", "path": ["name"], "equals": "Bob"},
        {"type": "fixture_json", "path": ["missing"], "equals": 1},
        {"type": "fixture_json", "path": ["pressed"], "gte": 3},
    ]
    results = evaluate_fixture_checks(checks, state)
    assert [r["passed"] for r in results] == [True, True, True, True, True, True, False, False, False]


def test_read_status_rejects_invalid_json(tmp_path):
    good = tmp_path / "good.json"
    good.write_text('{"ready": true, "name": "", "pressed": 0, "last_pressed_name": ""}', encoding="utf-8")
    assert read_status(good) is not None
    bad = tmp_path / "bad.json"
    bad.write_text('{"ready": tru', encoding="utf-8")
    assert read_status(bad) is None
    half = tmp_path / "half.json"
    half.write_text('{"ready": true, "name": "', encoding="utf-8")
    assert read_status(half) is None


# --------------------------------------------------------------- availability
def test_available_requires_windows(monkeypatch, tmp_path):
    client = tmp_path / "freefall-windows.exe"
    fixture = tmp_path / "freefall-fixture.exe"
    client.write_bytes(b"m")
    fixture.write_bytes(b"m")
    monkeypatch.setattr(sys, "platform", "darwin")
    surface = WindowsFixtureSurface(client, fixture)
    ok, why = surface.available()
    assert not ok and "requires Windows" in why


def test_available_reports_missing_binaries(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "win32")
    surface = WindowsFixtureSurface(tmp_path / "missing.exe", tmp_path / "also-missing.exe")
    ok, why = surface.available()
    assert not ok and "cargo build" in why


def test_available_ok_with_existing_binaries(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "win32")
    client = tmp_path / "freefall-windows.exe"
    fixture = tmp_path / "freefall-fixture.exe"
    client.write_bytes(b"m")
    fixture.write_bytes(b"m")
    surface = WindowsFixtureSurface(client, fixture)
    ok, _ = surface.available()
    assert ok


# ------------------------------------------------------------ classification
class FakeProc:
    def __init__(self, returncode=None):
        self.returncode = returncode

    async def wait(self):
        return self.returncode

    def terminate(self):
        if self.returncode is None:
            self.returncode = 0

    def kill(self):
        self.returncode = 0


STATE = {"ready": True, "name": "", "pressed": 0, "last_pressed_name": ""}


def make_surface(tmp_path):
    client = tmp_path / "freefall-windows.exe"
    fixture = tmp_path / "freefall-fixture.exe"
    client.write_bytes(b"m")
    fixture.write_bytes(b"m")
    return WindowsFixtureSurface(client, fixture)


def stub_stages(surface, *, ready, session_ok=True, attempt_row, final_state, client_rc=None, fixture_rc=None):
    async def spawn(status_path):
        return FakeProc(fixture_rc)

    async def wait_ready(path, limit):
        return ready

    session = SimpleNamespace(id="s_eval", capture_mode="app", target_app="freefall-fixture")
    proc = FakeProc(client_rc)

    async def start_task(scenario, cfg, work, notes):
        return session, proc, None

    async def wait_attempt(work, session_id, timeout, client, fixture, notes):
        if client_rc not in (None, 0):
            raise SurfaceInfra(f"client exited with code {client_rc}")
        if fixture_rc is not None:
            raise SurfaceInfra("fixture exited before the task finished")
        return attempt_row

    async def give_final_state(path, previous):
        return final_state

    async def terminate(*a):
        pass

    surface._spawn_fixture = spawn
    surface._wait_ready = wait_ready
    surface._start_task = start_task
    surface._wait_attempt = wait_attempt
    surface._final_state = give_final_state
    surface._terminate_procs = terminate
    return surface


def run_fixture(surface, tmp_path):
    s = scenario_from(fixture_scenario())
    cfg = SimpleNamespace(provider="openrouter:test/planner", decider="local", runs_dir=str(tmp_path))
    return surface.run(s, cfg, tmp_path, repeat=1)


def test_classification_success(tmp_path):
    surface = stub_stages(
        make_surface(tmp_path),
        ready=STATE,
        attempt_row={
            "run_status": "done",
            "verification_kind": "model",
            "verification_status": "model_claimed",
            "commands_denied": 0,
            "turns": 2,
            "commands": 3,
        },
        final_state={"ready": True, "name": "Jev", "pressed": 1, "last_pressed_name": "Jev"},
    )
    run = run_fixture(surface, tmp_path)
    assert run.outcome == "passed" and run.privacy_verified is True
    assert run.agent_status == "done" and run.verification_status == "model_claimed"
    assert all(c["passed"] for c in run.checks)


def test_classification_fixture_never_ready_is_infra(tmp_path):
    surface = stub_stages(make_surface(tmp_path), ready=None, attempt_row=None, final_state=None)
    run = run_fixture(surface, tmp_path)
    assert run.outcome == "infra_error" and run.privacy_verified is False


def test_classification_timeout_is_failed(tmp_path):
    surface = stub_stages(
        make_surface(tmp_path),
        ready=STATE,
        attempt_row=None,
        final_state=STATE,
    )
    run = run_fixture(surface, tmp_path)
    assert run.outcome == "failed" and "timeout" in run.notes and run.privacy_verified is True


def test_classification_privacy_fail_is_infra(tmp_path):
    surface = stub_stages(make_surface(tmp_path), ready=STATE, attempt_row=None, final_state=STATE)

    async def start_task(scenario, cfg, work, notes):
        raise SurfaceInfra("private capture targets 'other-app', not the fixture")

    surface._start_task = start_task
    run = run_fixture(surface, tmp_path)
    assert run.outcome == "infra_error" and "other-app" in "".join(run.notes)


def test_classification_client_crash_is_infra(tmp_path):
    surface = stub_stages(
        make_surface(tmp_path),
        ready=STATE,
        attempt_row=None,
        final_state=STATE,
        client_rc=3,
    )
    run = run_fixture(surface, tmp_path)
    assert run.outcome == "infra_error" and any("client exited" in n for n in run.notes)


def test_classification_fixture_exit_is_infra(tmp_path):
    surface = stub_stages(
        make_surface(tmp_path),
        ready=STATE,
        attempt_row=None,
        final_state=None,
        fixture_rc=1,
    )
    run = run_fixture(surface, tmp_path)
    assert run.outcome == "infra_error" and any("fixture exited" in n for n in run.notes)


def test_classification_false_check_is_failed(tmp_path):
    surface = stub_stages(
        make_surface(tmp_path),
        ready=STATE,
        attempt_row={
            "run_status": "done",
            "verification_kind": "model",
            "verification_status": "model_claimed",
            "commands_denied": 0,
            "turns": 1,
            "commands": 1,
        },
        final_state={"ready": True, "name": "", "pressed": 0, "last_pressed_name": ""},
    )
    run = run_fixture(surface, tmp_path)
    assert run.outcome == "failed" and run.privacy_verified is True


def test_classification_invalid_final_json_is_infra(tmp_path):
    surface = stub_stages(
        make_surface(tmp_path),
        ready=STATE,
        attempt_row={
            "run_status": "done",
            "verification_kind": "none",
            "verification_status": "unknown",
            "commands_denied": 0,
            "turns": 1,
            "commands": 0,
        },
        final_state=None,
    )
    run = run_fixture(surface, tmp_path)
    assert run.outcome == "infra_error" and any("invalid" in n for n in run.notes)
