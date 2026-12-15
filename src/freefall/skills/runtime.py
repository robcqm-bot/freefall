"""The skill runtime: resolve, validate and render — never execute (§4.5).

The runtime re-validates every manifest it loads (it does not trust the
installer), resolves parameters against the §4.1 rules, renders the lines
and parses them back into Commands in pixel space. Execution happens in the
Brain like any other command; nothing here runs, writes or connects.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..commands import parse_line
from .model import MAX_PARAMETERS, Skill, load_skill
from .registry import SkillRegistry
from .render import render_step

MAX_LIST_SKILLS = 20
MAX_LIST_CHARS = 1500
MAX_EXPANDED_PER_TURN = 50


class SkillRejected(ValueError):
    """A skill invocation cannot run; the message is planner feedback."""


@dataclass(frozen=True)
class RenderedSkill:
    name: str
    version: str
    lines: tuple[str, ...]
    commands: tuple[object, ...]


class SkillRuntime:
    """Active-skill lookup, parameter resolution and rendering. Pure."""

    def __init__(self, registry: SkillRegistry):
        self.registry = registry

    def list_for(self, platform: str | None = None) -> list[dict]:
        """Listing entries for the planner hint (§4.5): name@version,
        description, parameters with types and requiredness. Fenced by the
        caller; at most 20 entries, 1500 chars."""
        entries = []
        used = 0
        for skill in self.registry.active_skills(platform):
            params = "; ".join(
                f"{p['name']}:{p['type']}({'required' if p['required'] else 'optional'})"
                for p in skill.parameters
            )
            entry = f"- {skill.name}@{skill.version}: {skill.description}"
            if params:
                entry += f"; params: {params}"
            if len(entries) >= MAX_LIST_SKILLS or used + len(entry) > MAX_LIST_CHARS:
                break
            entries.append(entry)
            used += len(entry) + 1
        return entries

    def resolve(
        self,
        name: str,
        params: dict[str, str],
        platform: str | None = None,
        *,
        width: int | None = None,
        height: int | None = None,
    ) -> RenderedSkill:
        """Resolve an invocation to rendered, re-parsed commands.

        Raises SkillRejected with planner-facing feedback when the skill is
        unknown, incompatible, or any parameter or rendered line is invalid.
        """
        skill = self._active_by_name(name, platform)
        resolved = self._resolve_params(skill, params)
        lines = []
        commands = []
        for step in skill.steps:
            line = render_step(step["verb"], step["args"], resolved)
            parsed = parse_line(line, width=width, height=height)
            from ..commands import Command

            if not isinstance(parsed, Command) or parsed.verb != step["verb"]:
                raise SkillRejected(
                    f"skill {name}: rendered line {line!r} is not a valid "
                    f"{step['verb']} command for this frame"
                )
            lines.append(line)
            commands.append(parsed)
        return RenderedSkill(name=name, version=skill.version, lines=tuple(lines), commands=tuple(commands))

    # --------------------------------------------------------------- helpers
    def _active_by_name(self, name: str, platform: str | None) -> Skill:
        for skill in self.registry.active_skills(platform):
            if skill.name == name:
                return skill
        raise SkillRejected(
            f"no active skill named {name!r}"
            + (f" for {platform}" if platform else "")
        )

    def _resolve_params(self, skill: Skill, provided: dict[str, str]) -> dict[str, str]:
        defs = {p["name"]: p for p in skill.parameters}
        unknown = sorted(set(provided) - set(defs))
        if unknown:
            raise SkillRejected(f"unknown parameter {unknown[0]!r} for skill {skill.name}")
        resolved: dict[str, str] = {}
        for p in skill.parameters:
            pname, ptype = p["name"], p["type"]
            if pname in provided:
                value = provided[pname]
            elif "default" in p:
                value = p["default"]
            elif p["required"]:
                raise SkillRejected(f"skill {skill.name}: missing required parameter {pname!r}")
            elif ptype == "choice":
                value = p["values"][0]
            else:
                value = ""
            if any(ord(ch) < 32 or ch == "\x7f" for ch in value):
                raise SkillRejected(f"parameter {pname!r} contains control characters or newlines")
            if ptype == "choice" and value not in p["values"]:
                raise SkillRejected(f"parameter {pname!r} must be one of {p['values']}")
            if ptype == "string" and len(value) > p.get("max_chars", 200):
                raise SkillRejected(
                    f"parameter {pname!r} is longer than {p.get('max_chars', 200)} characters"
                )
            resolved[pname] = value
        # A skill with a broken parameter count would not have validated, but
        # stay defensive: MAX_PARAMETERS is the ceiling.
        if len(defs) > MAX_PARAMETERS:
            raise SkillRejected(f"skill {skill.name} declares too many parameters")
        return resolved

    def revalidate(self, path) -> Skill:
        """Load and re-validate a manifest from disk (never trusts install)."""
        return load_skill(path)
