"""`freefall eval compare`: deterministic regression gate (SF9-T2)."""

from __future__ import annotations

import json

import pytest

from freefall.cli import main


def make_report(**overrides):
    data = {
        "schema": 1,
        "kind": "fixture",
        "suite": "windows-fixtures",
        "eval_id": "e_1",
        "provider": "openrouter:model",
        "decider": "local",
        "repeats": 2,
        "runs": [
            {
                "scenario": "win_name_press",
                "outcome": "passed",
                "duration_ms": 1000,
                "turns": 2,
                "verification_status": "verified",
                "privacy_verified": True,
                "input_tokens": 100,
                "output_tokens": 10,
            },
            {
                "scenario": "win_name_press",
                "outcome": "passed",
                "duration_ms": 1100,
                "turns": 2,
                "verification_status": "verified",
                "privacy_verified": True,
                "input_tokens": 120,
                "output_tokens": 12,
            },
        ],
    }
    data.update(overrides)
    return data


def write_report(tmp_path, name, data):
    path = tmp_path / name
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_identical_reports_exit_zero_and_json_is_valid(tmp_path, capsys):
    base = write_report(tmp_path, "base.json", make_report())
    cand = write_report(tmp_path, "cand.json", make_report())
    assert main(["eval", "compare", str(base), str(cand), "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["ok"] is True and result["regressions"] == []
    assert set(result) >= {
        "schema",
        "baseline",
        "candidate",
        "same_model",
        "scenarios",
        "regressions",
        "warnings",
        "ok",
    }
    assert result["same_model"] is True


def test_lower_success_rate_is_a_regression(tmp_path, capsys):
    base = write_report(tmp_path, "base.json", make_report())
    candidate = make_report()
    candidate["runs"][1]["outcome"] = "failed"
    cand = write_report(tmp_path, "cand.json", candidate)
    assert main(["eval", "compare", str(base), str(cand)]) == 1
    assert "REGRESSIONS DETECTED" in capsys.readouterr().out


def test_missing_scenario_is_usage_error(tmp_path, capsys):
    base = write_report(tmp_path, "base.json", make_report())
    candidate = make_report()
    candidate["runs"] = candidate["runs"][:1]
    candidate["runs"][0]["scenario"] = "other_scenario"
    cand = write_report(tmp_path, "cand.json", candidate)
    assert main(["eval", "compare", str(base), str(cand)]) == 2
    assert "scenario sets differ" in capsys.readouterr().err


def test_model_change_requires_flag(tmp_path, capsys):
    base = write_report(tmp_path, "base.json", make_report())
    changed = make_report(provider="other:model")
    cand = write_report(tmp_path, "cand.json", changed)
    assert main(["eval", "compare", str(base), str(cand)]) == 2
    assert main(["eval", "compare", str(base), str(cand), "--allow-model-change"]) == 0
    assert "model changed" in capsys.readouterr().out


def test_infrastructure_error_increase_is_a_regression(tmp_path, capsys):
    base = write_report(tmp_path, "base.json", make_report())
    candidate = make_report()
    candidate["runs"][0]["outcome"] = "infra_error"
    cand = write_report(tmp_path, "cand.json", candidate)
    assert main(["eval", "compare", str(base), str(cand)]) == 1
    out = capsys.readouterr().out
    assert "infra_errors" in out


def test_privacy_errors_increase_is_a_regression(tmp_path, capsys):
    base = write_report(tmp_path, "base.json", make_report())
    candidate = make_report()
    candidate["runs"][0]["privacy_verified"] = False
    cand = write_report(tmp_path, "cand.json", candidate)
    assert main(["eval", "compare", str(base), str(cand)]) == 1
    assert "privacy_errors" in capsys.readouterr().out


def test_different_suite_is_usage_error(tmp_path, capsys):
    base = write_report(tmp_path, "base.json", make_report())
    cand = write_report(tmp_path, "cand.json", make_report(suite="contract"))
    assert main(["eval", "compare", str(base), str(cand)]) == 2


def test_efficiency_changes_only_warn(tmp_path, capsys):
    base = write_report(tmp_path, "base.json", make_report())
    changed = make_report()
    changed["runs"][0].update(
        {
            "duration_ms": 5000,
            "turns": 9,
            "input_tokens": 999,
            "output_tokens": 999,
            "verification_status": "unverified",
        }
    )
    changed["repeats"] = 3
    cand = write_report(tmp_path, "cand.json", changed)
    assert main(["eval", "compare", str(base), str(cand), "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["ok"] is True
    assert result["warnings"]
    assert any("duration mean" in w for w in result["warnings"])


@pytest.mark.parametrize("bad", ["not json", "{}", '{"schema": 1}', "[]"])
def test_invalid_reports_are_usage_error(tmp_path, capsys, bad):
    base = write_report(tmp_path, "base.json", make_report())
    cand = tmp_path / "bad.json"
    cand.write_text(bad, encoding="utf-8")
    assert main(["eval", "compare", str(base), str(cand)]) == 2


def test_text_says_it_is_not_a_significance_test(tmp_path, capsys):
    base = write_report(tmp_path, "base.json", make_report())
    cand = write_report(tmp_path, "cand.json", make_report())
    assert main(["eval", "compare", str(base), str(cand)]) == 0
    assert "not a significance test" in capsys.readouterr().out
