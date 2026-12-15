"""Draft a declarative skill from a verified attempt (SF9-T3).

The draft is literal, reproducible data: no parameters, no evidence copied,
no pre/postconditions, no installation. The author must review it, add
checks where appropriate and install it explicitly.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from ..commands import Command, parse_line
from .model import ALL_VERBS, PLATFORMS, validate_skill

CONTROL_VERBS = frozenset({"done", "say", "note", "task"})


class DraftError(ValueError):
    """A draft cannot be produced or written; the CLI reports it and exits 1."""


def _args_for(cmd: Command) -> dict:
    verb, args = cmd.verb, cmd.args
    if verb in ("open", "type"):
        return {"text": args["text"]}
    if verb == "press":
        return {"keys": list(args["keys"])}
    if verb == "wait":
        return {"ms": args["ms"]}
    if verb == "scroll":
        return {"x": args["x"], "y": args["y"], "dx": args["dx"], "dy": args["dy"]}
    if verb == "click":
        out = {"x": args["x"], "y": args["y"]}
        if args.get("button", "left") != "left":
            out["button"] = args["button"]
        if args.get("count", 1) != 1:
            out["count"] = args["count"]
        return out
    if verb in ("double", "move"):
        return {"x": args["x"], "y": args["y"]}
    if verb == "drag":
        return {"x1": args["x1"], "y1": args["y1"], "x2": args["x2"], "y2": args["y2"]}
    raise DraftError(f"verb {verb!r} cannot be reconstructed as a skill step")


def build_draft(attempt: dict, *, name: str, version: str, description: str | None = None) -> dict:
    """Turn one verified attempt row into a manifest object (not written)."""
    if attempt is None:
        raise DraftError("attempt not found")
    if attempt.get("verification_status") != "verified":
        raise DraftError(
            f"attempt {attempt.get('id', '?')} is not verified "
            f"(verification_status={attempt.get('verification_status')!r})"
        )
    raw_steps = attempt.get("steps_json")
    try:
        steps = json.loads(raw_steps or "[]")
    except (TypeError, json.JSONDecodeError):
        raise DraftError("attempt steps are not valid JSON") from None
    if not isinstance(steps, list) or not steps:
        raise DraftError("attempt has no steps")

    executable: list[Command] = []
    for index, step in enumerate(steps):
        if not isinstance(step, dict) or not isinstance(step.get("line"), str):
            raise DraftError(f"attempt step {index + 1} is malformed")
        parsed = parse_line(step["line"])
        if not isinstance(parsed, Command):
            raise DraftError(f"attempt step {index + 1} is not a valid command")
        if parsed.verb in CONTROL_VERBS:
            continue  # control lines are not part of a skill
        if step.get("verdict") not in ("allow", "confirm") or step.get("error"):
            continue  # not executed successfully: leave it out
        if parsed.verb not in ALL_VERBS:
            raise DraftError(f"attempt step {index + 1} uses {parsed.verb!r}, which is not a permitted skill verb")
        executable.append(parsed)
    if not executable:
        raise DraftError("attempt has no executable steps for a skill")

    platform = attempt.get("platform")
    if platform not in PLATFORMS:
        raise DraftError(f"attempt platform {platform!r} is not one of {list(PLATFORMS)}")
    allowed_verbs: list[str] = []
    manifest_steps: list[dict] = []
    for cmd in executable:
        if cmd.verb not in allowed_verbs:
            allowed_verbs.append(cmd.verb)
        manifest_steps.append({"verb": cmd.verb, "args": _args_for(cmd)})
    if description is None:
        description = f"Skill drafted from verified attempt {attempt.get('id', 'unknown')}."
    manifest = {
        "schema": 1,
        "name": name,
        "version": version,
        "description": description,
        "platforms": [platform],
        "parameters": [],
        "allowed_verbs": allowed_verbs,
        "steps": manifest_steps,
    }
    try:
        validate_skill(manifest)
    except ValueError as exc:
        raise DraftError(str(exc)) from None
    return manifest


def write_draft(manifest: dict, out: str | Path, *, force: bool = False) -> Path:
    """Validate and atomically write a draft with 0600 on POSIX."""
    validate_skill(manifest)  # never write something the installer would refuse
    path = Path(out)
    if path.exists() and not force:
        raise DraftError(f"output {path} already exists; pass --force to replace it")
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        if sys.platform != "win32":
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
        os.replace(tmp, path)
    finally:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass
    return path
