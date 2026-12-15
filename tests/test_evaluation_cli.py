"""`freefall eval list` and `eval run` over the packaged contract suite."""

import json

import pytest

from freefall.cli import build_parser, main
from freefall.evaluation import runner as runner_mod
from freefall.evaluation.models import scenario_from


def test_parser_keeps_run_and_eval_separate():
    parser = build_parser()
    args = parser.parse_args(["run", "--text", "hello", "--live", "--yes-live", "--no-tap"])
    assert args.cmd == "run" and args.text == "hello" and args.live
    args = parser.parse_args(["eval", "run", "--suite", "contract", "--repeats", "2"])
    assert args.cmd == "eval" and args.eval_cmd == "run" and args.suite == "contract" and args.repeats == 2


def test_eval_list_shows_contract_ids(capsys):
    assert main(["eval", "list"]) == 0
    out = capsys.readouterr().out
    for scenario_id in (
        "contract_done_model_claimed",
        "contract_done_unverified",
        "contract_dangerous_text_denied",
        "contract_no_commands_feedback",
    ):
        assert scenario_id in out
    assert "contract\tcontract_done_model_claimed" in out


def test_eval_run_contract_writes_report_and_prints_json(tmp_path, capsys):
    out_dir = tmp_path / "eval-out"
    code = main(["eval", "run", "--suite", "contract", "--json", "--out", str(out_dir)])
    assert code == 0
    captured = capsys.readouterr().out
    payload = json.loads(captured[captured.index("{") : captured.rindex("}") + 1])
    assert payload["suite"] == "contract" and payload["schema"] == 1
    assert len(payload["runs"]) == 4 and all(r["outcome"] == "passed" for r in payload["runs"])
    assert (out_dir / "report.json").is_file() and (out_dir / "report.md").is_file()


def test_unknown_suite_is_usage_error(capsys):
    assert main(["eval", "run", "--suite", "nope"]) == 2
    assert "nope" in capsys.readouterr().err


@pytest.mark.parametrize("repeats", ["0", "11"])
def test_repeats_out_of_range_is_usage_error(repeats, tmp_path, capsys):
    assert main(["eval", "run", "--suite", "contract", "--repeats", repeats, "--out", str(tmp_path)]) == 2
    assert "repeats" in capsys.readouterr().err


def test_eval_without_subcommand_is_usage_error(capsys):
    with pytest.raises(SystemExit) as excinfo:
        main(["eval"])
    assert excinfo.value.code == 2


def test_failing_scenario_returns_one(monkeypatch, tmp_path, capsys):
    failing = scenario_from(
        {
            "schema": 1,
            "id": "intentionally_failing",
            "title": "A scenario that fails",
            "kind": "contract",
            "platforms": ["macos", "windows", "linux"],
            "goal": "test task",
            "planner": 'done "finished"\n',
            "decider": {"risk": 0, "step_done": 0.9},
            "expect": {"run_status": "asked"},
        }
    )
    monkeypatch.setattr(runner_mod, "load_suite", lambda name: ("contract", (failing,)))
    code = main(["eval", "run", "--suite", "contract", "--out", str(tmp_path / "f")])
    assert code == 1
    assert "0/1 passed" in capsys.readouterr().out


def test_packaged_suite_unmodified_by_failing_test(tmp_path, monkeypatch, capsys):
    from freefall.evaluation import load_suite

    before = load_suite("contract")
    test_failing_scenario_returns_one(monkeypatch, tmp_path, capsys)
    after = load_suite("contract")
    assert [s.id for s in after[1]] == [s.id for s in before[1]]
    assert after[1][0].expect == {"run_status": "done", "verification_kind": "model",
                                  "verification_status": "model_claimed",
                                  "posted_kinds_include": ["mouse_move", "mouse_down", "mouse_up"],
                                  "posted_kinds_exclude": ["unicode"]}
