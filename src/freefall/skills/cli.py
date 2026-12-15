"""`freefall skill`: install, inspect and manage local declarative skills.

Management only: nothing here runs a skill, lists skills in a prompt or
touches the planner — that arrives with the runtime (SF7). Commands work
even while `skills_enabled` is false; only execution respects the flag.
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path


def run(args) -> int:
    handler = {
        "list": _list,
        "show": _show,
        "validate": _validate,
        "install": _install,
        "use": _use,
        "remove": _remove,
        "export": _export,
        "draft": _draft,
    }.get(getattr(args, "skill_cmd", ""))
    if handler is None:
        print("error: unknown skill subcommand", file=sys.stderr)
        return 2
    return handler(args)


def _registry(args):
    from ..config import load_config
    from .registry import SkillRegistry

    cfg = load_config(getattr(args, "config", None))
    return SkillRegistry(Path(cfg.data_dir)), cfg


def _list(args) -> int:
    registry, _ = _registry(args)
    infos = registry.list()
    if not infos:
        print("no skills installed")
        return 0
    for info in infos:
        active = info.active or "-"
        valid = "ok" if not info.invalid else f"invalid: {', '.join(info.invalid)}"
        print(f"{info.name}\tactive: {active}\tversions: {', '.join(info.versions) or '-'}\t{valid}")
    return 0


def _show(args) -> int:
    registry, _ = _registry(args)
    version = getattr(args, "version", None)
    try:
        exported = registry.export(args.name, version)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(exported)
    return 0


def _validate(args) -> int:
    from .model import load_skill

    try:
        skill = load_skill(args.path)
    except ValueError as exc:
        print(f"invalid: {exc}", file=sys.stderr)
        return 1
    print(f"OK: {skill.name} {skill.version} ({len(skill.steps)} steps, platforms: {', '.join(skill.platforms)})")
    return 0


def _install(args) -> int:
    registry, _ = _registry(args)
    try:
        result = registry.install(args.path)
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    state = "activated" if result.activated else "installed (not activated)"
    print(f"{result.name} {result.version} {state}")
    return 0


def _use(args) -> int:
    registry, _ = _registry(args)
    try:
        registry.use(args.name, args.version)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"{args.name} {args.version} is now active")
    return 0


def _remove(args) -> int:
    if not getattr(args, "yes", False):
        print("error: removing skills is destructive; pass --yes", file=sys.stderr)
        return 2
    registry, _ = _registry(args)
    version = getattr(args, "version", None)
    was_active = False
    try:
        info = next((info for info in registry.list() if info.name == args.name), None)
        was_active = info is not None and info.active is not None and (version is None or info.active == version)
        registry.remove(args.name, version)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if was_active:
        print(f"{args.name}: the active version was removed; the skill has no active version now")
    else:
        print(f"{args.name} removed")
    return 0


def _export(args) -> int:
    registry, _ = _registry(args)
    try:
        exported = registry.export(args.name, getattr(args, "version", None))
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    out = getattr(args, "out", None)
    if out:
        from .registry import _atomic_write

        _atomic_write(Path(out), exported + "\n")
        if sys.platform != "win32":
            import os

            try:
                os.chmod(out, 0o600)
            except OSError:
                pass
        print(f"exported to {out}")
        return 0
    print(exported)
    return 0


def _draft(args) -> int:
    from ..config import load_config
    from ..experience.store import open_existing
    from .draft import DraftError, build_draft, write_draft

    cfg = load_config(getattr(args, "config", None))
    store = None
    try:
        store = open_existing(Path(cfg.data_dir) / "experience.sqlite")
        if store is None:
            print("error: no experience store", file=sys.stderr)
            return 1
        attempt = store.get(args.attempt)
        manifest = build_draft(
            attempt,
            name=args.name,
            version=args.version,
            description=getattr(args, "description", None),
        )
        path = write_draft(manifest, args.out, force=getattr(args, "force", False))
    except (DraftError, ValueError, OSError, sqlite3.Error) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        if store is not None:
            store.close()
    print(f"draft written to {path}")
    print(
        "warning: this draft is not verified or installed; review it, add checks if needed, "
        "and install it explicitly with `freefall skill install`."
    )
    return 0
