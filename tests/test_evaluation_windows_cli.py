"""`freefall eval run --suite windows-fixtures`: gates, flags and exit codes.

No processes are launched: the surface is replaced with a recorder.
"""

import json
import sys

import pytest

from freefall.cli import main
from freefall.evaluation import load_suite, runner as runner_mod
from freefall.evaluation.models import EvalRun
from freefall.evaluation.surfaces import windows_fixture as wf

pytestmark = pytest.mark.skipif(
    sys.platform != "win32",
    reason="the windows-fixture suite runs only on Windows",
)


def fake_run_result(scenario_id, outcome="passed"):
    return EvalRun(
        scenario=scenario_id,
        repeat=1,
        platform="windows",
        outcome=outcome,
        agent_status="done",
        verification_kind="model",
        verification_status="model_claimed",
        checks=({"type": "fixture_json", "passed": True, "detail": ""},),
        posted_kinds=(),
        denied=0,
        duration_ms=1000,
        turns=1,
        commands=1,
        notes=(),
        privacy_verified=True,
    )


class RecordingSurface:
    launched = 0
    cfgs = []

    def __init__(self, client=None, fixture=None):
        self.client = client
        self.fixture = fixture
        RecordingSurface.launched += 1

    def available(self):
        return True, ""

    def run(self, scenario, cfg, out_dir, repeat=1):
        RecordingSurface.cfgs.append(cfg)
        return fake_run_result(scenario.id)


@pytest.fixture
def binaries(tmp_path, monkeypatch):
    client = tmp_path / "freefall-windows.exe"
    fixture = tmp_path / "freefall-fixture.exe"
    client.write_bytes(b"m")
    fixture.write_bytes(b"m")
    monkeypatch.setenv("FREEFALL_WINDOWS_CLIENT", str(client))
    monkeypatch.setenv("FREEFALL_WINDOWS_FIXTURE", str(fixture))
    return client, fixture


def test_missing_allow_desktop_is_usage_error(binaries, capsys, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-run-test-1234567890")
    assert main(["eval", "run", "--suite", "windows-fixtures"]) == 2
    assert "allow-desktop" in capsys.readouterr().err


def test_missing_binaries_is_usage_error(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-run-test-1234567890")
    monkeypatch.delenv("FREEFALL_WINDOWS_CLIENT", raising=False)
    monkeypatch.delenv("FREEFALL_WINDOWS_FIXTURE", raising=False)
    assert main(["eval", "run", "--suite", "windows-fixtures", "--allow-desktop"]) == 2
    assert "cargo build" in capsys.readouterr().err


def test_fake_provider_is_refused_and_launches_nothing(binaries, monkeypatch, capsys):
    RecordingSurface.launched = 0
    monkeypatch.setattr(wf, "WindowsFixtureSurface", RecordingSurface)
    assert main(["eval", "run", "--suite", "windows-fixtures", "--allow-desktop", "--provider", "fake:demo"]) == 2
    assert "real configured model" in capsys.readouterr().err
    assert RecordingSurface.launched == 0  # nothing was constructed, nothing launched


def test_provider_and_decider_are_the_effective_config(binaries, monkeypatch, tmp_path):
    RecordingSurface.cfgs = []
    monkeypatch.setattr(wf, "WindowsFixtureSurface", RecordingSurface)
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-run-test-1234567890")
    code = main(
        [
            "eval",
            "run",
            "--suite",
            "windows-fixtures",
            "--allow-desktop",
            "--out",
            str(tmp_path / "report"),
            "--provider",
            "openrouter:test/planner",
            "--decider",
            "local",
        ]
    )
    assert code == 0
    assert len(RecordingSurface.cfgs) == 3
    for cfg in RecordingSurface.cfgs:
        assert cfg.provider == "openrouter:test/planner"
        assert cfg.decider == "local"
    assert RecordingSurface.launched == 1  # one surface, three scenarios


def test_report_hides_keys_and_carries_privacy(binaries, monkeypatch, tmp_path):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-report-secret-456789123")
    RecordingSurface.cfgs = []

    def run_with_secret(self, scenario, cfg, out_dir, repeat=1):
        # A provider error would carry redacted text; the report must keep the key out regardless.
        return fake_run_result(scenario.id)

    monkeypatch.setattr(wf.WindowsFixtureSurface, "run", run_with_secret)
    out_dir = tmp_path / "report"
    assert main(["eval", "run", "--suite", "windows-fixtures", "--allow-desktop", "--json", "--out", str(out_dir)]) == 0
    payload = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    assert payload["provider"] == "openrouter:google/gemini-3.1-flash-lite"  # the effective default
    assert "sk-report-secret-456789123" not in (out_dir / "report.json").read_text(encoding="utf-8")
    assert all(run["privacy_verified"] is True for run in payload["runs"])


def test_runner_gates_for_fixture_suite(tmp_path, monkeypatch):
    from freefall.config import Config

    cfg = Config(provider="openrouter:test/planner", decider="local")
    _, scenarios = load_suite("windows-fixtures")

    # Non-Windows hosts refuse before touching anything.
    monkeypatch.setattr(runner_mod.sys, "platform", "darwin")
    with pytest.raises(runner_mod.UsageError, match="requires Windows"):
        runner_mod.run_suite(
            "windows-fixtures",
            repeats=1,
            out_dir=tmp_path / "a",
            surface=RecordingSurface(tmp_path),
            cfg=cfg,
            allow_desktop=True,
        )

    # On Windows, no --allow-desktop refuses before launching anything.
    monkeypatch.setattr(runner_mod.sys, "platform", "win32")
    with pytest.raises(runner_mod.UsageError, match="allow-desktop"):
        runner_mod.run_suite(
            "windows-fixtures",
            repeats=1,
            out_dir=tmp_path / "b",
            surface=RecordingSurface(tmp_path),
            cfg=cfg,
            allow_desktop=False,
        )
