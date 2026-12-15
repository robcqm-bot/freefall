"""Suite orchestration and isolation (architecture §5.5).

`run_suite` executes each scenario `repeats` times on the contract surface
and produces a report. The harness never opens the user's experience store,
never reads `~/.freefall`, and never touches the network: contract runs are
the real Brain with fakes and a dry-run backend, in this process.
"""

from __future__ import annotations

import platform
import secrets
import subprocess
import sys
import time
from pathlib import Path

from . import contract, report as report_mod
from .models import EvalReport, load_suite


class UsageError(ValueError):
    """Caller error (bad suite, bad repeats, unusable output dir): CLI exit 2."""


def _host_platform() -> str:
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


def _git_commit() -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return out.stdout.strip() or None


def run_suite(
    suite_name: str,
    *,
    repeats: int = 1,
    out_dir: str | Path | None = None,
    host_platform: str | None = None,
    runs_dir: str | Path = "runs",
    surface=None,
    cfg=None,
    allow_desktop: bool = False,
):
    """Run a packaged suite and write its report. Returns (report, out_dir).

    Exit-code mapping is the CLI's job: UsageError -> 2, any failed run -> 1.
    `contract` suites run the built-in surface; `fixture` suites need the
    caller to pass a surface, cfg, and allow_desktop=True.
    """
    if isinstance(repeats, bool) or not isinstance(repeats, int) or not 1 <= repeats <= 10:
        raise UsageError("repeats must be an integer in 1..10")
    if host_platform is None:
        host_platform = _host_platform()
    kind, scenarios = load_suite(suite_name)
    if kind == "fixture":
        if sys.platform != "win32":
            raise UsageError("the windows-fixture suite requires Windows")
        if not allow_desktop:
            raise UsageError("fixture suites touch the real desktop; pass --allow-desktop")
        if surface is None or cfg is None:
            raise UsageError("fixture suites need a surface and a config")
    selected = [s for s in scenarios if host_platform in s.platforms]
    if not selected:
        raise UsageError(f"suite {suite_name!r} declares no scenario for host platform {host_platform!r}")

    eval_id = f"e_{int(time.time())}_{secrets.token_hex(3)}"
    if out_dir is None:
        out_dir = Path(runs_dir) / "evals" / eval_id
    out_dir = Path(out_dir)
    if out_dir.exists() and any(out_dir.iterdir()):
        raise UsageError(f"output directory {out_dir} exists and is not empty")

    started = time.time()
    runs = []
    for repeat in range(1, repeats + 1):
        for scenario in selected:
            if kind == "contract":
                runs.append(contract.run_contract(scenario, host_platform=host_platform, repeat=repeat))
            else:
                runs.append(surface.run(scenario, cfg, out_dir, repeat=repeat))
    finished = time.time()

    passed = sum(1 for r in runs if r.outcome == "passed")
    failed = sum(1 for r in runs if r.outcome == "failed")
    infra_errors = sum(1 for r in runs if r.outcome == "infra_error")
    summary = {
        "runs": len(runs),
        "passed": passed,
        "failed": failed,
        "infra_errors": infra_errors,
        "verified_success_rate": (passed / len(runs)) if runs else 0.0,
        "scenarios": sorted({r.scenario for r in runs}),
    }
    evaluated = EvalReport(
        schema=1,
        kind=kind,
        eval_id=eval_id,
        started_at=started,
        finished_at=finished,
        suite=suite_name,
        provider=(cfg.provider if cfg is not None else None),
        decider=(cfg.decider if cfg is not None else None),
        repeats=repeats,
        git_commit=_git_commit(),
        host={"os": platform.system(), "python": platform.python_version()},
        runs=tuple(runs),
        summary=summary,
    )
    out = report_mod.write_report(evaluated, out_dir)
    return evaluated, out
