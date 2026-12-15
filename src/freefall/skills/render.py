"""Render skill steps into canonical command lines (architecture §4.2).

Pure string building: no execution, no subprocess, no network, no disk.
Every rendered line must re-parse through `commands.parse_line` (in pixel
space) into a Command of the expected verb; the runtime rejects the whole
skill if any line fails.
"""

from __future__ import annotations

import re

from ..commands import quote

_PLACEHOLDER = re.compile(r"\{([a-z][a-z0-9_]{0,23})\}")


def render_step(verb: str, args: dict, resolved: dict[str, str]) -> str:
    """One canonical line for a step, with `{param}` placeholders substituted."""
    if verb in ("open", "type"):
        text = _text(args["text"], resolved)
        return f"{verb} {quote(text)}"
    if verb == "press":
        return "press " + "+".join(args["keys"])
    if verb == "wait":
        return f"wait {args['ms']}"
    if verb == "scroll":
        return f"scroll {args['x']} {args['y']} {args['dx']} {args['dy']}"
    if verb == "click":
        line = f"click {args['x']} {args['y']}"
        if args.get("button", "left") != "left":
            line += f" {args['button']}"
        count = args.get("count", 1)
        if count != 1:
            line += f" x{count}"
        return line
    if verb == "double":
        return f"double {args['x']} {args['y']}"
    if verb == "drag":
        return f"drag {args['x1']} {args['y1']} {args['x2']} {args['y2']}"
    if verb == "move":
        return f"move {args['x']} {args['y']}"
    raise ValueError(f"cannot render verb {verb!r}")


def _text(value: str, resolved: dict[str, str]) -> str:
    """A text field is either exactly `{param}` (substituted) or a literal."""
    match = _PLACEHOLDER.fullmatch(value)
    if match:
        return resolved[match.group(1)]
    return value
