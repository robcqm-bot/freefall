"""The `skill` verb in the line grammar (SF7-T1)."""

import pytest

from freefall.commands import Command, Rejected, parse_all, parse_line
from freefall.commands import GUIDE_VERBS, MUTATING, SHOW_VERBS


def test_simple_invocation():
    cmd = parse_line("skill open_downloads")
    assert isinstance(cmd, Command)
    assert cmd.verb == "skill"
    assert cmd.args == {"name": "open_downloads", "params": {}}


def test_parameters_free_order_and_escapes():
    cmd = parse_line('skill manage_files folder="Downloads" q="say \\"hi\\"" path="C:\\\\Users\\\\runneradmin"')
    assert isinstance(cmd, Command)
    assert cmd.args["name"] == "manage_files"
    assert cmd.args["params"] == {
        "folder": "Downloads",
        "q": 'say "hi"',
        "path": "C:\\Users\\runneradmin",
    }


def test_parameter_order_is_preserved():
    cmd = parse_line('skill sum b="2" a="1" c="3"')
    assert list(cmd.args["params"]) == ["b", "a", "c"]


@pytest.mark.parametrize(
    "line, match",
    [
        ("skill", "needs NAME"),
        ("skill Open_Downloads", "needs NAME"),
        ("skill open-downloads", "needs NAME"),
        ("skill open_downloads folder=Downloads", 'param="value"'),
        ('skill open_downloads folder="Downloads" folder="Downloads"', "duplicate parameter"),
        ('skill open_downloads folder="Downloads" extra text', 'param="value"'),
        ('skill open_downloads (folder="Downloads")', 'param="value"'),
        ('skill open_downloads folder="unterminated', 'param="value"'),
    ],
)
def test_rejected_skill_lines(line, match):
    rejected = parse_line(line)
    assert isinstance(rejected, Rejected), line
    assert match in rejected.reason


def test_multiline_skill_is_two_lines_not_one():
    parsed = parse_all('skill open_downloads\ndone "ok"\n')
    assert [p.verb for p in parsed if isinstance(p, Command)] == ["skill", "done"]


def test_capitalised_skill_sentence_is_prose():
    assert parse_line("Skill the dog to fetch") is None


def test_skill_is_not_a_guide_or_mutating_verb():
    assert "skill" not in GUIDE_VERBS
    assert "skill" not in MUTATING
    assert "skill" not in SHOW_VERBS


def test_bullets_fences_and_normal_commands_still_parse():
    parsed = parse_all("- click 10 10\n```\nskill open_downloads\n```\n")
    kinds = [(p.verb, p.raw) for p in parsed if isinstance(p, Command)]
    assert kinds[0] == ("click", "click 10 10")
    assert kinds[1][0] == "skill"


def test_skills_and_regular_commands_interleave():
    parsed = parse_all('click 10 10\nskill open_downloads\ntype "after"\ndone "ok"\n')
    verbs = [p.verb for p in parsed if isinstance(p, Command)]
    assert verbs == ["click", "skill", "type", "done"]


def test_unterminated_quote_in_param_value():
    rejected = parse_line('skill open_downloads folder="Downloads')
    assert isinstance(rejected, Rejected)
