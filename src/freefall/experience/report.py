"""Aggregate report over the local attempt store (SF9-T1).

Only counts, sums and means leave this module. Goals, summaries, error
messages, command steps, evidence paths and file contents never do. Every
SQLite query is local and read-only; a missing store produces an empty
report, not a new database.
"""

from __future__ import annotations

import json
import os
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = 1
_LIST_FIELDS = ("by_run_status", "by_verification_status", "by_platform", "by_provider", "by_decider", "by_mode")


def _iso(timestamp: float | None) -> str | None:
    if timestamp is None:
        return None
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat(timespec="seconds")


def _json_list(value) -> list | None:
    try:
        parsed = json.loads(value or "[]")
    except (TypeError, json.JSONDecodeError):
        return None
    return parsed if isinstance(parsed, list) else None


def _json_object(value) -> dict | None:
    try:
        parsed = json.loads(value or "{}")
    except (TypeError, json.JSONDecodeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _mean(total: float, count: int) -> float:
    return round(total / count, 3) if count else 0.0


def _safety_and_metrics(rows: list[dict]) -> dict:
    total = len(rows)

    def total_of(field: str, *, numeric_non_null: bool = False) -> float:
        if numeric_non_null:
            values = [row.get(field) for row in rows if isinstance(row.get(field), (int, float))]
        else:
            values = [row.get(field) or 0 for row in rows]
        return sum(values)

    turns_sum = int(total_of("turns"))
    commands_sum = int(total_of("commands"))
    duration_sum = int(total_of("duration_ms"))
    input_sum = int(total_of("input_tokens", numeric_non_null=True))
    output_sum = int(total_of("output_tokens", numeric_non_null=True))
    input_count = sum(1 for row in rows if isinstance(row.get("input_tokens"), (int, float)))
    output_count = sum(1 for row in rows if isinstance(row.get("output_tokens"), (int, float)))
    return {
        "turns": {"sum": turns_sum, "mean": _mean(turns_sum, total)},
        "commands": {"sum": commands_sum, "mean": _mean(commands_sum, total)},
        "duration_ms": {"sum": duration_sum, "mean": _mean(duration_sum, total)},
        "verified": sum(1 for row in rows if row.get("verification_status") == "verified"),
        "tokens": {
            "input_sum": input_sum,
            "output_sum": output_sum,
            "input_mean": _mean(input_sum, input_count),
            "output_mean": _mean(output_sum, output_count),
            "input_missing": total - input_count,
            "output_missing": total - output_count,
        },
        "safety": {
            "commands_allowed": int(total_of("commands_allowed")),
            "commands_confirmed": int(total_of("commands_confirmed")),
            "commands_denied": int(total_of("commands_denied")),
            "command_errors": int(total_of("command_errors")),
        },
    }


def build_report(
    store,
    *,
    store_path: str | Path,
    retention_days: int = 90,
    now: float | None = None,
) -> dict:
    """Build the stable report object from an open store (or None)."""
    rows: list[dict] = []
    oldest = newest = None
    if store is not None:
        db = store._require_open()
        cur = db.execute("SELECT * FROM attempts ORDER BY ended_at ASC, id ASC")
        names = [d[0] for d in cur.description]
        rows = [dict(zip(names, row)) for row in cur.fetchall()]
        if rows:
            oldest, newest = float(rows[0]["ended_at"]), float(rows[-1]["ended_at"])

    counters = {name: Counter() for name in _LIST_FIELDS}
    with_steps = with_evidence = 0
    invalid_metadata = invalid_evidence = invalid_steps = 0
    failed_checks = done_unverified = 0
    error_present = 0
    for row in rows:
        for name, field in (
            ("by_run_status", "run_status"),
            ("by_verification_status", "verification_status"),
            ("by_platform", "platform"),
            ("by_provider", "provider"),
            ("by_decider", "decider"),
            ("by_mode", "mode"),
        ):
            counters[name][str(row.get(field) or "unknown")] += 1
        steps = _json_list(row.get("steps_json"))
        evidence = _json_list(row.get("evidence_json"))
        metadata = _json_object(row.get("metadata_json"))
        if steps is None:
            invalid_steps += 1
        elif steps:
            with_steps += 1
        if evidence is None:
            invalid_evidence += 1
        else:
            if evidence:
                with_evidence += 1
            if any(isinstance(item, dict) and item.get("passed") is False for item in evidence):
                failed_checks += 1
        if metadata is None:
            invalid_metadata += 1
        if row.get("run_status") == "done" and row.get("verification_status") not in ("verified", "model_claimed"):
            done_unverified += 1
        if row.get("error"):
            error_present += 1

    metrics = _safety_and_metrics(rows)
    return {
        "schema": SCHEMA_VERSION,
        "generated_at": _iso(time.time() if now is None else now),
        "store_path": str(store_path),
        "retention_days": int(retention_days),
        "total": len(rows),
        "oldest_at": _iso(oldest),
        "newest_at": _iso(newest),
        "verified": metrics["verified"],
        "with_steps": with_steps,
        "with_evidence": with_evidence,
        "by_error_presence": {"present": error_present, "absent": len(rows) - error_present},
        **{name: dict(sorted(counter.items())) for name, counter in counters.items()},
        "integrity_warnings": {
            "done_not_verified": done_unverified,
            "failed_checks": failed_checks,
            "invalid_metadata": invalid_metadata,
            "invalid_evidence": invalid_evidence,
            "invalid_steps": invalid_steps,
        },
        "safety": metrics["safety"],
        "tokens": metrics["tokens"],
        "turns": metrics["turns"],
        "commands": metrics["commands"],
        "duration_ms": metrics["duration_ms"],
    }


def report_json(report: dict) -> str:
    return json.dumps(report, indent=2, sort_keys=True)


def _table(title: str, values: dict) -> list[str]:
    lines = [f"## {title}", ""]
    if not values:
        lines += ["(none)", ""]
        return lines
    lines += ["| value | count |", "|---|---:|"]
    lines += [f"| {key} | {count} |" for key, count in sorted(values.items())]
    lines.append("")
    return lines


def report_markdown(report: dict) -> str:
    lines = [
        "# Local attempt report",
        "",
        f"- generated_at: {report['generated_at']}",
        f"- store_path: `{report['store_path']}`",
        f"- retention_days: {report['retention_days']}",
        f"- total: {report['total']}",
        f"- oldest_at: {report['oldest_at'] or '-'}",
        f"- newest_at: {report['newest_at'] or '-'}",
        f"- verified: {report['verified']}",
        f"- with_steps: {report['with_steps']}",
        f"- with_evidence: {report['with_evidence']}",
        "",
        "## Aggregates",
        "",
        f"- turns: sum {report['turns']['sum']}, mean {report['turns']['mean']:.3f}",
        f"- commands: sum {report['commands']['sum']}, mean {report['commands']['mean']:.3f}",
        f"- duration_ms: sum {report['duration_ms']['sum']}, mean {report['duration_ms']['mean']:.3f}",
        f"- tokens input: sum {report['tokens']['input_sum']}, mean {report['tokens']['input_mean']:.3f}",
        f"- tokens output: sum {report['tokens']['output_sum']}, mean {report['tokens']['output_mean']:.3f}",
        f"- errors present/absent: {report['by_error_presence']['present']}/{report['by_error_presence']['absent']}",
        "",
        "## Safety counters",
        "",
        f"- commands_allowed: {report['safety']['commands_allowed']}",
        f"- commands_confirmed: {report['safety']['commands_confirmed']}",
        f"- commands_denied: {report['safety']['commands_denied']}",
        f"- command_errors: {report['safety']['command_errors']}",
        "",
        "## Integrity warnings",
        "",
    ]
    for key, value in sorted(report["integrity_warnings"].items()):
        lines.append(f"- {key}: {value}")
    lines.append("")
    lines += _table("By run status", report["by_run_status"])
    lines += _table("By verification status", report["by_verification_status"])
    lines += _table("By platform", report["by_platform"])
    lines += _table("By provider", report["by_provider"])
    lines += _table("By decider", report["by_decider"])
    lines += _table("By mode", report["by_mode"])
    return "\n".join(lines).rstrip() + "\n"


def write_report_text(text: str, out: str | Path) -> Path:
    """Write one report file atomically with 0600 on POSIX."""
    path = Path(out)
    path.parent.mkdir(parents=True, exist_ok=True)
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
