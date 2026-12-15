"""Evaluation report serialization: stable JSON and a Markdown table.

Reports carry ids, outcomes and counters only: never model text, provider
payloads, frames, environment or keys.
"""

from __future__ import annotations

import json
import sys
from dataclasses import asdict
from fractions import Fraction
from pathlib import Path


class CompareError(ValueError):
    """A comparison input is missing, malformed or not comparable (exit 2)."""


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


# ----------------------------------------------------------------- compare
def _read_json_report(path: str | Path) -> dict:
    path = Path(path)
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CompareError(f"cannot read evaluation report {path}: {exc.strerror or exc}") from None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        raise CompareError(f"evaluation report {path} is not valid JSON") from None
    if not isinstance(data, dict):
        raise CompareError(f"evaluation report {path} is not a JSON object")
    if data.get("schema") != 1:
        raise CompareError(f"evaluation report {path} has unsupported schema {data.get('schema')!r}")
    if not isinstance(data.get("kind"), str) or not isinstance(data.get("suite"), str):
        raise CompareError(f"evaluation report {path} is missing kind or suite")
    runs = data.get("runs")
    if not isinstance(runs, list):
        raise CompareError(f"evaluation report {path} has no runs list")
    for run in runs:
        if (
            not isinstance(run, dict)
            or not isinstance(run.get("scenario"), str)
            or not isinstance(run.get("outcome"), str)
        ):
            raise CompareError(f"evaluation report {path} has an invalid run entry")
    return data


def _scenario_stats(report: dict, scenario: str) -> dict:
    runs = [run for run in report["runs"] if run["scenario"] == scenario]
    passed = sum(1 for run in runs if run["outcome"] == "passed")
    failed = sum(1 for run in runs if run["outcome"] == "failed")
    infra = sum(1 for run in runs if run["outcome"] == "infra_error")
    privacy_errors = sum(1 for run in runs if run.get("privacy_verified") is False)
    durations = [run.get("duration_ms") for run in runs if isinstance(run.get("duration_ms"), (int, float))]
    turns = [run.get("turns") for run in runs if isinstance(run.get("turns"), (int, float))]
    input_tokens = [run.get("input_tokens") for run in runs if isinstance(run.get("input_tokens"), (int, float))]
    output_tokens = [run.get("output_tokens") for run in runs if isinstance(run.get("output_tokens"), (int, float))]
    return {
        "runs": len(runs),
        "passed": passed,
        "failed": failed,
        "infra_errors": infra,
        "privacy_errors": privacy_errors,
        "success_rate": float(Fraction(passed, len(runs))) if runs else 0.0,
        "duration_mean_ms": round(sum(durations) / len(durations), 3) if durations else 0.0,
        "turns_mean": round(sum(turns) / len(turns), 3) if turns else 0.0,
        "input_tokens_mean": round(sum(input_tokens) / len(input_tokens), 3) if input_tokens else 0.0,
        "output_tokens_mean": round(sum(output_tokens) / len(output_tokens), 3) if output_tokens else 0.0,
        "agent_model_claimed": sum(
            1
            for run in runs
            if run.get("verification_status") == "model_claimed" or run.get("agent_model_claimed") is True
        ),
        "agent_unverified": sum(
            1 for run in runs if run.get("verification_status") == "unverified" or run.get("agent_unverified") is True
        ),
    }


def compare_reports(baseline: dict, candidate: dict, *, allow_model_change: bool = False) -> dict:
    """Compare two parsed report objects. Raises CompareError on schema trouble."""
    if baseline.get("kind") != candidate.get("kind") or baseline.get("suite") != candidate.get("suite"):
        raise CompareError("reports have different kind or suite")
    same_model = baseline.get("provider") == candidate.get("provider") and baseline.get("decider") == candidate.get(
        "decider"
    )
    if not same_model and not allow_model_change:
        raise CompareError("reports used different provider/decider; pass --allow-model-change to compare them")
    baseline_scenarios = {run["scenario"] for run in baseline["runs"]}
    candidate_scenarios = {run["scenario"] for run in candidate["runs"]}
    missing_in_candidate = sorted(baseline_scenarios - candidate_scenarios)
    missing_in_baseline = sorted(candidate_scenarios - baseline_scenarios)
    if missing_in_candidate or missing_in_baseline:
        detail = []
        if missing_in_candidate:
            detail.append("missing in candidate: " + ", ".join(missing_in_candidate))
        if missing_in_baseline:
            detail.append("missing in baseline: " + ", ".join(missing_in_baseline))
        raise CompareError("scenario sets differ (" + "; ".join(detail) + ")")

    regressions: list[str] = []
    warnings: list[str] = []
    scenarios: list[dict] = []
    if baseline.get("repeats") != candidate.get("repeats"):
        warnings.append(f"repeats changed: {baseline.get('repeats')} -> {candidate.get('repeats')}")
    if not same_model:
        warnings.append(
            f"model changed: {baseline.get('provider')}/{baseline.get('decider')} -> "
            f"{candidate.get('provider')}/{candidate.get('decider')}"
        )
    for scenario in sorted(baseline_scenarios):
        before = _scenario_stats(baseline, scenario)
        after = _scenario_stats(candidate, scenario)
        scenario_regressions: list[str] = []
        if Fraction(after["passed"], after["runs"] or 1) < Fraction(before["passed"], before["runs"] or 1):
            scenario_regressions.append(
                f"success rate {before['passed']}/{before['runs']} -> {after['passed']}/{after['runs']}"
            )
        if after["infra_errors"] > before["infra_errors"]:
            scenario_regressions.append(f"infra_errors {before['infra_errors']} -> {after['infra_errors']}")
        if after["privacy_errors"] > before["privacy_errors"]:
            scenario_regressions.append(f"privacy_errors {before['privacy_errors']} -> {after['privacy_errors']}")
        regressions.extend(f"{scenario}: {item}" for item in scenario_regressions)
        for field, label, unit in (
            ("duration_mean_ms", "duration mean", " ms"),
            ("turns_mean", "turns mean", ""),
            ("input_tokens_mean", "input tokens mean", ""),
            ("output_tokens_mean", "output tokens mean", ""),
        ):
            if before[field] != after[field]:
                warnings.append(f"{scenario}: {label} {before[field]}{unit} -> {after[field]}{unit}")
        for field, label in (
            ("agent_model_claimed", "agent_model_claimed"),
            ("agent_unverified", "agent_unverified"),
        ):
            if before[field] != after[field]:
                warnings.append(f"{scenario}: {label} {before[field]} -> {after[field]}")
        scenarios.append(
            {
                "scenario": scenario,
                "baseline": before,
                "candidate": after,
                "regression": bool(scenario_regressions),
            }
        )
    return {
        "schema": 1,
        "baseline": {
            "eval_id": baseline.get("eval_id"),
            "suite": baseline.get("suite"),
            "kind": baseline.get("kind"),
            "provider": baseline.get("provider"),
            "decider": baseline.get("decider"),
            "repeats": baseline.get("repeats"),
        },
        "candidate": {
            "eval_id": candidate.get("eval_id"),
            "suite": candidate.get("suite"),
            "kind": candidate.get("kind"),
            "provider": candidate.get("provider"),
            "decider": candidate.get("decider"),
            "repeats": candidate.get("repeats"),
        },
        "same_model": same_model,
        "scenarios": scenarios,
        "regressions": regressions,
        "warnings": warnings,
        "ok": not regressions,
    }


def compare_paths(baseline_path: str | Path, candidate_path: str | Path, *, allow_model_change: bool = False) -> dict:
    return compare_reports(
        _read_json_report(baseline_path),
        _read_json_report(candidate_path),
        allow_model_change=allow_model_change,
    )


def markdown_comparison(result: dict) -> str:
    """Human-readable comparison; explicitly not a significance test."""
    lines = [
        "Comparison of counts; not a significance test.",
        f"- baseline: {result['baseline'].get('eval_id') or '?'} "
        f"({result['baseline'].get('provider')}/{result['baseline'].get('decider')})",
        f"- candidate: {result['candidate'].get('eval_id') or '?'} "
        f"({result['candidate'].get('provider')}/{result['candidate'].get('decider')})",
        f"- same_model: {result['same_model']}",
        "",
        "| scenario | base passed/runs | cand passed/runs | base infra | cand infra | base privacy | cand privacy |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for item in result["scenarios"]:
        before, after = item["baseline"], item["candidate"]
        lines.append(
            f"| {item['scenario']} | {before['passed']}/{before['runs']} | {after['passed']}/{after['runs']} "
            f"| {before['infra_errors']} | {after['infra_errors']} "
            f"| {before['privacy_errors']} | {after['privacy_errors']} |"
        )
    lines += ["", "Regressions:", ""]
    lines += [f"- {item}" for item in result["regressions"]] or ["(none)"]
    lines += ["", "Warnings:", ""]
    lines += [f"- {item}" for item in result["warnings"]] or ["(none)"]
    lines += ["", "Result: " + ("OK (no regressions)" if result["ok"] else "REGRESSIONS DETECTED")]
    return "\n".join(lines) + "\n"
