"""`freefall eval`: list the packaged suites and run them offline."""

from __future__ import annotations

import sys
from pathlib import Path


def run(args) -> int:
    if getattr(args, "eval_cmd", None) == "list":
        return _list()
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
    try:
        evaluated, out = run_suite(
            args.suite,
            repeats=args.repeats,
            out_dir=getattr(args, "out", None),
            runs_dir=cfg.runs_dir,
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
