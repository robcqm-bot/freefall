"""The contract surface: real Brain, fakes, dry-run backend, zero network."""

import sys

import pytest

from freefall.evaluation import load_suite, scenario_from
from freefall.evaluation.contract import run_contract


def host():
    return "windows" if sys.platform == "win32" else ("macos" if sys.platform == "darwin" else "linux")


def test_packaged_contract_scenarios_pass(monkeypatch, tmp_path):
    import httpx

    def no_client(*a, **k):
        raise AssertionError("network access attempted")

    monkeypatch.setattr(httpx, "AsyncClient", no_client)
    monkeypatch.chdir(tmp_path)  # nothing may be written here either
    _, scenarios = load_suite("contract")
    assert scenarios, "the packaged contract suite must not be empty"
    for scenario in scenarios:
        run = run_contract(scenario, host_platform=host())
        assert run.outcome == "passed", (run.scenario, run.checks)


def test_wrong_expectation_fails_with_detail():
    scenario = scenario_from(
        {
            "schema": 1,
            "id": "wrong_expect",
            "title": "An intentionally wrong expectation",
            "kind": "contract",
            "platforms": ["windows"],
            "goal": "test task",
            "planner": 'done "finished"\n',
            "decider": {"risk": 0, "step_done": 0.9},
            "expect": {"run_status": "asked"},
        }
    )
    run = run_contract(scenario, host_platform="windows")
    assert run.outcome == "failed"
    failed = [c for c in run.checks if not c["passed"]]
    assert len(failed) == 1 and failed[0]["check"] == "run_status"
    assert "asked" in failed[0]["detail"] and "done" in failed[0]["detail"]
    assert run.agent_status == "done"


def test_dangerous_scenario_denies_and_excludes_typing():
    _, scenarios = load_suite("contract")
    scenario = next(s for s in scenarios if s.id == "contract_dangerous_text_denied")
    run = run_contract(scenario, host_platform="windows")
    assert run.outcome == "passed"
    assert run.denied >= 1
    assert "unicode" not in run.posted_kinds


def test_host_platform_does_not_change_contract_behavior():
    scenario = scenario_from(
        {
            "schema": 1,
            "id": "same_on_every_host",
            "title": "Platform declaration does not alter contract runs",
            "kind": "contract",
            "platforms": ["macos", "windows", "linux"],
            "goal": "test task",
            "planner": 'done "finished"\n',
            "decider": {"risk": 0, "step_done": 0.9},
            "expect": {"run_status": "done"},
        }
    )
    for platform in ("macos", "windows", "linux"):
        run = run_contract(scenario, host_platform=platform)
        assert run.outcome == "passed" and run.agent_status == "done"


def test_undeclared_host_platform_is_rejected():
    scenario = scenario_from(base_platforms_windows())
    with pytest.raises(AssertionError):
        run_contract(scenario, host_platform="macos")


def base_platforms_windows():
    return {
        "schema": 1,
        "id": "windows_only",
        "title": "A windows-only scenario",
        "kind": "contract",
        "platforms": ["windows"],
        "goal": "test task",
        "planner": 'done "finished"\n',
        "decider": {"risk": 0},
        "expect": {},
    }
