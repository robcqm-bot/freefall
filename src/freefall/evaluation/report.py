"""Evaluation report serialization: stable JSON and a Markdown table.

Reports carry ids, outcomes and counters only: never model text, provider
payloads, frames, environment or keys.
"""

from __future__ import annotations

import json
import sys
from dataclasses import asdict
from pathlib import Path


def report_json(report) -> str:
    """Deterministic JSON: sorted keys, lists where JSON expects them."""
    data = asdict(report)
    return json.dumps(data, indent=2, sort_keys=True)


def markdown(report) -> str:
    lines = [
        f"# Evaluation report `{report.eval_id}`",
        "",
        f"- suite: `{report.suite}` (kind `{report.kind}`)",
        f"- repeats: {report.repeats}",
        f"- provider/decider: {report.provider or 'n/a'} / {report.decider or 'n/a'}",
        f"- git: {report.git_commit or 'n/a'}",
        f"- host: {report.host.get('os', '?')} python {report.host.get('python', '?')}",
        "",
        "## Summary",
        "",
        "| runs | passed | failed | infra_errors | verified_success_rate |",
        "|---:|---:|---:|---:|---:|",
        f"| {report.summary['runs']} | {report.summary['passed']} | {report.summary['failed']} "
        f"| {report.summary['infra_errors']} | {report.summary['verified_success_rate']:.3f} |",
        "",
        "## Runs",
        "",
        "| scenario | repeat | outcome | status | verification | denied | turns | commands | duration_ms |",
        "|---|---:|---|---|---|---:|---:|---:|---:|",
    ]
    for run in report.runs:
        lines.append(
            f"| {run.scenario} | {run.repeat} | {run.outcome} | {run.agent_status} "
            f"| {run.verification_kind}/{run.verification_status} | {run.denied} "
            f"| {run.turns} | {run.commands} | {run.duration_ms} |"
        )
    lines.append("")
    return "\n".join(lines)


def write_report(report, out_dir: Path) -> Path:
    """Write report.json and report.md into out_dir (created private)."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if sys.platform != "win32":
        import os

        try:
            os.chmod(out_dir, 0o700)
        except OSError:
            pass
    json_path = out_dir / "report.json"
    md_path = out_dir / "report.md"
    json_path.write_text(report_json(report) + "\n", encoding="utf-8", newline="\n")
    md_path.write_text(markdown(report) + "\n", encoding="utf-8", newline="\n")
    if sys.platform != "win32":
        import os

        for path in (json_path, md_path):
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
    return out_dir
