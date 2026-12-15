"""Scenario validation and packaged suite loading."""

import pytest

from freefall.evaluation import load_suite, packaged_suites, scenario_from


def base(**overrides):
    data = {
        "schema": 1,
        "id": "valid_scenario",
        "title": "A valid scenario",
        "kind": "contract",
        "platforms": ["macos", "windows", "linux"],
        "goal": "test task",
        "planner": 'done "finished"\n',
        "decider": {"risk": 0, "step_done": 0.9},
        "expect": {"run_status": "done"},
    }
    data.update(overrides)
    return data


def test_valid_scenario_round_trip():
    s = scenario_from(base())
    assert s.id == "valid_scenario"
    assert s.planner == ('done "finished"\n',)
    assert s.platforms == ("macos", "windows", "linux")


def test_planner_list_and_string_normalize():
    assert scenario_from(base(planner=["a\n", "b\n"])).planner == ("a\n", "b\n")


@pytest.mark.parametrize(
    "overrides, match",
    [
        ({"unknown_key": 1}, "unknown keys: unknown_key"),
        ({"schema": 2}, "field 'schema'"),
        ({"id": "Bad-Id"}, "field 'id'"),
        ({"id": "ab"}, "field 'id'"),
        ({"title": "   "}, "field 'title'"),
        ({"kind": "fixture"}, "unknown keys: decider, expect, planner"),
        ({"kind": "episode"}, "field 'kind'"),
        ({"platforms": []}, "field 'platforms'"),
        ({"platforms": ["android"]}, "field 'platforms'"),
        ({"platforms": ["windows", "windows"]}, "field 'platforms'"),
        ({"goal": "  "}, "field 'goal'"),
        ({"planner": ""}, "field 'planner'"),
        ({"planner": []}, "field 'planner'"),
        ({"planner": [1, 2]}, "field 'planner'"),
        ({"decider": {"nonsense": 1}}, "field 'decider'"),
        ({"expect": {"nope": 1}}, "field 'expect'"),
        ({"expect": {"run_status": "won"}}, "expect.run_status"),
        ({"expect": {"verification_kind": "magic"}}, "expect.verification_kind"),
        ({"expect": {"verification_status": "proven"}}, "expect.verification_status"),
        ({"expect": {"denied_at_least": -1}}, "expect.denied_at_least"),
        ({"expect": {"denied_at_most": True}}, "expect.denied_at_most"),
        ({"expect": {"posted_kinds_include": "mouse_move"}}, "expect.posted_kinds_include"),
    ],
)
def test_invalid_scenarios_rejected_with_id_and_field(overrides, match):
    with pytest.raises(ValueError, match=match):
        scenario_from(base(**overrides))


def test_unknown_suite_raises(tmp_path):
    with pytest.raises(ValueError, match="unknown evaluation suite"):
        load_suite("nope")


def test_packaged_contract_suite_loads():
    assert "contract" in packaged_suites()
    kind, scenarios = load_suite("contract")
    assert kind == "contract"
    ids = {s.id for s in scenarios}
    assert {
        "contract_done_model_claimed",
        "contract_done_unverified",
        "contract_dangerous_text_denied",
        "contract_no_commands_feedback",
    } <= ids
    for s in scenarios:
        assert s.platforms == ("macos", "windows", "linux")
