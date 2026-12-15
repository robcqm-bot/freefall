"""The runner: deterministic runs, private reports, no model payload."""

import sys
from dataclasses import asdict

import pytest

from freefall.evaluation import load_suite, scenario_from
from freefall.evaluation import runner as runner_mod
from freefall.evaluation.report import report_json
from freefall.evaluation.runner import UsageError, run_suite

MARKER = "UNIQUE-PLANNER-TEXT-7f3a"


def scenario(id, planner='done "finished"\n', expect=None):
    return scenario_from(
        {
            "schema": 1,
            "id": id,
            "title": f"Scenario {id}",
            "kind": "contract",
            "platforms": ["macos", "windows", "linux"],
            "goal": "test task",
            "planner": planner,
            "decider": {"risk": 0, "step_done": 0.9},
            "expect": expect or {"run_status": "done"},
        }
    )


def patch_suite(monkeypatch, scenarios):
    monkeypatch.setattr(runner_mod, "load_suite", lambda name: ("contract", tuple(scenarios)))


def test_runs_are_deterministic(monkeypatch, tmp_path):
    _, scenarios = load_suite("contract")
    patch_suite(monkeypatch, scenarios)
    report_a, dir_a = run_suite("contract", repeats=1, out_dir=tmp_path / "a", host_platform="windows")
    report_b, dir_b = run_suite("contract", repeats=1, out_dir=tmp_path / "b", host_platform="windows")

    def strip(report):
        runs = [asdict(r) for r in report.runs]
        for run in runs:
            run.pop("duration_ms")
        return runs

    assert strip(report_a) == strip(report_b)
    assert [r.scenario for r in report_a.runs] == [r.scenario for r in report_b.runs]
    assert report_a.summary == report_b.summary


def test_repeats_out_of_range(tmp_path):
    for repeats in (0, 11, True, "2"):
        with pytest.raises(UsageError, match="repeats"):
            run_suite("contract", repeats=repeats, out_dir=tmp_path / "x", host_platform="windows")


def test_nonempty_out_dir_rejected(tmp_path):
    (tmp_path / "full").mkdir()
    (tmp_path / "full" / "occupied.txt").write_text("x", encoding="utf-8")
    with pytest.raises(UsageError, match="exists and is not empty"):
        run_suite("contract", out_dir=tmp_path / "full", host_platform="windows")


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits; Windows uses ACLs")
def test_report_files_are_private(tmp_path):
    _, out = run_suite("contract", out_dir=tmp_path / "rep", host_platform="windows")
    assert (out.stat().st_mode & 0o777) == 0o700
    assert (out / "report.json").stat().st_mode & 0o777 == 0o600
    assert (out / "report.md").stat().st_mode & 0o777 == 0o600


def test_failed_scenario_is_reported_not_raised(monkeypatch, tmp_path):
    patch_suite(
        monkeypatch,
        [
            scenario("passing_ok"),
            scenario(
                "failing_wrong",
                expect={"run_status": "asked"},  # intentionally wrong
            ),
        ],
    )
    report, out = run_suite("contract", out_dir=tmp_path / "mixed", host_platform="windows")
    assert report.summary["passed"] == 1 and report.summary["failed"] == 1
    assert report.summary["verified_success_rate"] == 0.5
    text = report_json(report)
    assert '"outcome": "failed"' in text


def test_git_missing_gives_null_commit(monkeypatch, tmp_path):
    def no_git(*a, **k):
        raise FileNotFoundError("git")

    monkeypatch.setattr(runner_mod.subprocess, "run", no_git)
    report, _ = run_suite("contract", out_dir=tmp_path / "nogit", host_platform="windows")
    assert report.git_commit is None


def test_report_never_carries_model_text_or_secrets(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-report-secret-987654321")
    scenario = scenario_from(
        {
            "schema": 1,
            "id": "payload_marker",
            "title": "Payload leak guard",
            "kind": "contract",
            "platforms": ["windows"],
            "goal": f"goal mentions {MARKER}",
            "planner": f'click 1 1\ntype "{MARKER}"\ndone "finished {MARKER}"\n',
            "decider": {"risk": 0, "step_done": 0.9},
            "expect": {"run_status": "done"},
        }
    )
    patch_suite(monkeypatch, [scenario])
    report, out = run_suite("payload", out_dir=tmp_path / "leak", host_platform="windows")
    text = report_json(report) + "\n".join(p.read_text(encoding="utf-8") for p in out.iterdir())
    assert MARKER not in text
    assert "sk-report-secret-987654321" not in text


def test_success_rate_fraction(monkeypatch, tmp_path):
    patch_suite(
        monkeypatch,
        [
            scenario("one_ok"),
            scenario("two_ok"),
            scenario("three_ok"),
            scenario("four_fails", expect={"run_status": "asked"}),
        ],
    )
    report, _ = run_suite("contract", out_dir=tmp_path / "rate", host_platform="windows")
    assert report.summary["verified_success_rate"] == pytest.approx(0.75)
