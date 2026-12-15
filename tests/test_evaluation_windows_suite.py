"""The packaged windows-fixtures suite: three real fixture tasks."""

from freefall.evaluation import load_suite
from freefall.instant import match


def test_suite_loads_the_three_tasks():
    kind, scenarios = load_suite("windows-fixtures")
    assert kind == "fixture"
    assert [s.id for s in scenarios] == ["win_press_only", "win_type_only", "win_name_press"]
    for s in scenarios:
        assert s.kind == "fixture"
        assert s.surface == "windows-fixture"
        assert s.platforms == ("windows",)
        assert s.timeout_s == 90
        assert s.checks, "every fixture task has independent checks"


def test_checks_match_the_spec_table():
    _, scenarios = load_suite("windows-fixtures")
    by_id = {s.id: s for s in scenarios}
    assert by_id["win_press_only"].checks == (
        {"type": "fixture_json", "path": ["pressed"], "equals": 1},
        {"type": "fixture_json", "path": ["name"], "equals": ""},
        {"type": "fixture_json", "path": ["last_pressed_name"], "equals": ""},
    )
    assert by_id["win_type_only"].checks == (
        {"type": "fixture_json", "path": ["name"], "equals": "Ada"},
        {"type": "fixture_json", "path": ["pressed"], "equals": 0},
    )
    assert by_id["win_name_press"].checks == (
        {"type": "fixture_json", "path": ["name"], "equals": "Jev"},
        {"type": "fixture_json", "path": ["pressed"], "equals": 1},
        {"type": "fixture_json", "path": ["last_pressed_name"], "equals": "Jev"},
    )


def test_no_goal_is_an_instant_command():
    """A fixture task must go through the model; the suite refuses instant goals."""
    _, scenarios = load_suite("windows-fixtures")
    assert scenarios, "the packaged fixture suite must not be empty"
    for s in scenarios:
        assert match(s.goal, platform="windows") is None, s.goal
