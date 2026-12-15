"""`freefall eval`: list the packaged suites and run them offline."""

from __future__ import annotations

import sys
from pathlib import Path


def run(args) -> int:
    command = getattr(args, "eval_cmd", None)
    if command == "list":
        return _list()
    if command == "compare":
        return _compare(args)
    return _run(args)


def _list() -> int:
    from .models import load_suite, packaged_suites

    for suite in packaged_suites():
        _, scenarios = load_suite(suite)
        for s in scenarios:
            print(f"{suite}\t{s.id}\t{s.kind}\t{','.join(s.platforms)}\t{s.title}")
    return 0


def _run(args) -> int:
    from ..config import load_config
    from .models import load_suite
    from .report import report_json
    from .runner import UsageError, run_suite

    cfg = load_config(getattr(args, "config", None))
    provider = getattr(args, "provider", None)
    decider = getattr(args, "decider", None)
    allow_desktop = getattr(args, "allow_desktop", False)
    surface = None
    try:
        kind, _ = load_suite(args.suite)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if kind == "contract":
        for flag, value in (
            ("--provider", provider),
            ("--decider", decider),
            ("--allow-desktop", allow_desktop),
            ("--client", getattr(args, "client", None)),
            ("--fixture", getattr(args, "fixture", None)),
        ):
            if value:
                print(f"error: {flag} is not valid for the contract suite", file=sys.stderr)
                return 2
    else:
        from dataclasses import replace

        if sys.platform != "win32":
            print("error: the windows-fixture suite requires Windows", file=sys.stderr)
            return 2
        if not allow_desktop:
            print("error: fixture suites act on the real desktop; pass --allow-desktop", file=sys.stderr)
            return 2
        if (provider or cfg.provider).startswith("fake:"):
            print(
                f"error: {provider or cfg.provider} cannot run the fixture suite; "
                "fixture tasks need a real configured model (fakes are for tests and contract)",
                file=sys.stderr,
            )
            return 2
        from .surfaces.windows_fixture import WindowsFixtureSurface, resolve_binaries

        try:
            client, fixture = resolve_binaries(getattr(args, "client", None), getattr(args, "fixture", None))
        except FileNotFoundError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        if decider:
            cfg = replace(cfg, decider=decider)
        if provider:
            cfg = replace(cfg, provider=provider)
        surface = WindowsFixtureSurface(client, fixture)

    try:
        evaluated, out = run_suite(
            args.suite,
            repeats=args.repeats,
            out_dir=getattr(args, "out", None),
            runs_dir=cfg.runs_dir,
            surface=surface,
            cfg=cfg if surface is not None else None,
            allow_desktop=allow_desktop,
        )
    except UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        # load_suite: unknown suite or an unreadable packaged file
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if getattr(args, "json", False):
        print(report_json(evaluated))
    summary = evaluated.summary
    print(
        f"eval {evaluated.eval_id}: {summary['passed']}/{summary['runs']} passed, "
        f"{summary['failed']} failed, {summary['infra_errors']} infra errors"
    )
    print(f"reports: {Path(out) / 'report.json'} and {Path(out) / 'report.md'}")
    return 0 if summary["failed"] == 0 and summary["infra_errors"] == 0 else 1


def _compare(args) -> int:
    import json

    from .report import CompareError, compare_paths, markdown_comparison

    try:
        result = compare_paths(
            args.baseline,
            args.candidate,
            allow_model_change=getattr(args, "allow_model_change", False),
        )
    except CompareError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if getattr(args, "json", False):
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        sys.stdout.write(markdown_comparison(result))
    return 0 if result["ok"] else 1
