"""Attempt recording and the verification mapping (architecture doc §3).

One row per real planner run. The context manager is best-effort: a store
failure warns once and never changes the task's outcome. The verification
mapping lives here and nowhere else.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass

from ..redact import redact

MAX_GOAL_CHARS = 2000
MAX_SUMMARY_CHARS = 500
MAX_ERROR_CHARS = 500
MAX_STEP_CHARS = 4000
MAX_STEPS = 200


@dataclass(frozen=True)
class AttemptContext:
    """Who and what a recorded attempt is for (architecture doc §3.2)."""

    session_id: str
    task_id: int | None
    platform: str  # macos | windows | linux
    mode: str  # live | background | drive
    provider: str  # effective provider, e.g. "openrouter:..."
    decider: str  # effective task decider
    user_started: bool
    target_app: str | None


def map_verification(status: str, verified_p: float | None = None, checks: list | None = None) -> tuple[str, str]:
    """(verification_kind, verification_status) from a run outcome (§3.5)."""
    checks = list(checks or [])
    if status == "done":
        if checks:
            if all(c.get("passed") for c in checks):
                return "postcondition", "verified"
            return "postcondition", "unverified"
        if verified_p is not None:
            return "model", "model_claimed"
        return "none", "unknown"
    if status == "unverified":
        if checks:
            return "postcondition", "unverified"
        if verified_p is not None:
            return "model", "unverified"
        return "none", "unknown"
    return "none", "not_applicable"


def _counters(timings: list) -> dict:
    verdicts = [t.extra.get("verdict") for t in timings]
    return {
        "commands": len(timings),
        "commands_allowed": sum(1 for v in verdicts if v == "allow"),
        "commands_confirmed": sum(1 for v in verdicts if v == "confirm"),
        "commands_denied": sum(1 for v in verdicts if v == "deny"),
        "command_errors": sum(1 for t in timings if t.extra.get("error")),
        "steps": sum(
            1
            for t in timings
            if t.turn is not None and t.command and t.extra.get("verdict") is not None and t.extra.get("error")
        ),
    }


def _evidence(result) -> list[dict]:
    evidence: list[dict] = []
    if result.verified_p is not None:
        evidence.append({"type": "model_done_check", "probability": result.verified_p})
    for check in getattr(result, "checks", None) or []:
        item = {"type": check.get("type", ""), "passed": bool(check.get("passed")), "detail": check.get("detail", "")}
        if check.get("path"):
            item["path"] = check["path"]
        evidence.append(item)
    return evidence


def _clip(text: str | None, limit: int) -> str | None:
    if text is None:
        return None
    return redact(text)[:limit]


def _steps(timings: list) -> tuple[list[dict], bool]:
    """Planned command steps in execution order (architecture §3.7), each
    line redacted and capped; over MAX_STEPS the tail is dropped and the
    caller flags it in metadata."""
    steps = [
        {"turn": t.turn, "line": t.command, "verdict": t.extra.get("verdict"), "error": t.extra.get("error")}
        for t in timings
    ]
    truncated = len(steps) > MAX_STEPS
    kept = steps[:MAX_STEPS]
    for step in kept:
        step["line"] = redact(step["line"] or "")[:MAX_STEP_CHARS]
        if step["error"]:
            step["error"] = redact(step["error"])[:MAX_STEP_CHARS]
    return kept, truncated


class _AttemptRecorder:
    """Collects one attempt row and writes it at most once, best-effort."""

    def __init__(self, store, context: AttemptContext, goal: str, started_at: float):
        self.store = store
        self.context = context
        self.goal = goal
        self.started_at = started_at
        self.finished = False
        self._warned = False

    def _warn(self, message: str) -> None:
        if self._warned:
            return
        self._warned = True
        print(f"warning: experience store: {message}", file=sys.stderr, flush=True)

    def finish(self, result) -> None:
        """Record the attempt for `result` (the Brain's RunResult)."""
        self.finished = True
        self._write(result=result)

    def _row_for(self, result, run_status: str | None = None, error: Exception | None = None) -> dict:
        ended_at = time.time()
        if result is not None:
            kind, vstatus = map_verification(
                result.status, getattr(result, "verified_p", None), getattr(result, "checks", None)
            )
            summary = result.summary
            error_text = result.error
            timings = result.timings or []
            counters = _counters(timings)
            steps, steps_truncated = _steps(timings)
            input_tokens = getattr(result, "input_tokens", None)
            output_tokens = getattr(result, "output_tokens", None)
            turns = result.turns
            metadata: dict = {}
            if steps_truncated:
                metadata["steps_truncated"] = True
            skills_used = getattr(result, "skills_used", None) or []
            if skills_used:
                metadata["skills"] = [
                    {"name": s.get("name"), "version": s.get("version")} for s in skills_used if s.get("name")
                ]
        else:
            kind, vstatus = "none", "not_applicable"
            summary = None
            error_text = f"{type(error).__name__}: {error}" if error is not None else None
            counters = dict.fromkeys(
                ("commands", "commands_allowed", "commands_confirmed", "commands_denied", "command_errors", "steps"), 0
            )
            steps = []
            metadata = {}
            input_tokens = output_tokens = None
            turns = 0
            skills_used = []
        return {
            "id": "a_" + uuid.uuid4().hex,
            "session_id": self.context.session_id,
            "task_id": self.context.task_id,
            "goal": _clip(self.goal, MAX_GOAL_CHARS),
            "summary": _clip(summary, MAX_SUMMARY_CHARS),
            "error": _clip(error_text, MAX_ERROR_CHARS),
            "platform": self.context.platform,
            "mode": self.context.mode,
            "provider": self.context.provider,
            "decider": self.context.decider,
            "user_started": int(self.context.user_started),
            "target_app": self.context.target_app,
            "run_status": run_status or (result.status if result is not None else "error"),
            "verification_kind": kind,
            "verification_status": vstatus,
            "verified_p": getattr(result, "verified_p", None) if result is not None else None,
            "turns": turns,
            **counters,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "started_at": self.started_at,
            "ended_at": ended_at,
            "duration_ms": max(0, int((ended_at - self.started_at) * 1000)),
            "evidence_json": json.dumps(_evidence(result) if result is not None else []),
            "metadata_json": json.dumps(metadata),
            "steps_json": json.dumps(steps),
        }

    def _write(self, result, run_status: str | None = None, error: Exception | None = None) -> None:
        self.finished = True  # at most one row per attempt, even if the write fails
        try:
            self.store.record(self._row_for(result, run_status, error))
        except Exception as exc:
            self._warn(f"could not record the attempt ({type(exc).__name__}: {exc}); continuing without it")


@asynccontextmanager
async def record_attempt(store, context: AttemptContext, goal: str):
    """Record one attempt around `await brain.run(goal)` (architecture §3.3).

    `store is None` makes this a no-op. Call `recorder.finish(result)` while
    the body runs; leaving without it records a timeout, a stop or an error
    from the exception that ended the body, and re-raises it unchanged.
    """
    if store is None:
        yield None
        return
    recorder = _AttemptRecorder(store, context, goal, started_at=time.time())
    try:
        yield recorder
    except asyncio.CancelledError:
        recorder._write(result=None, run_status="stopped")
        raise
    except TimeoutError:
        recorder._write(result=None, run_status="timeout")
        raise
    except Exception as exc:
        recorder._write(result=None, run_status="error", error=exc)
        raise
    finally:
        if not recorder.finished:
            # The caller neither finished the result nor raised: record the
            # gap rather than losing the attempt silently.
            recorder._write(result=None, run_status="error")
