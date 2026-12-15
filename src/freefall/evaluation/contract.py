"""The `contract` evaluation surface: the real Brain with fakes, offline.

Runs a scenario's planner script through the actual gate and executor with a
dry-run backend and a synthetic frame: no network, no capture, no desktop,
no experience store, no user config. The point is regression behavior, not
model quality.
"""

from __future__ import annotations

import asyncio
import time

from .models import EvalRun, Scenario


def run_contract(scenario: Scenario, *, host_platform: str, repeat: int = 1) -> EvalRun:
    """Run one contract scenario and evaluate its expectations."""
    from ..act.executor import Executor
    from ..act.quartz import DryRunBackend
    from ..brain import Brain, BrainConfig
    from ..capture.ring import FrameRing
    from ..clock import SessionClock
    from ..decide.fake import FakeDecider
    from ..experience import map_verification
    from ..providers.fake import FakeProvider
    from ..safety import KillSwitch, SafetyGate
    from ..types import DisplayGeometry, Frame

    assert host_platform in scenario.platforms, (
        f"scenario {scenario.id!r} does not declare host platform {host_platform!r}"
    )
    display = DisplayGeometry(1, 0, 0, 1512, 982, 2.0)
    clock = SessionClock()
    ring = FrameRing()
    ring.push(Frame(b"\xff\xd8jpeg", 1280, 831, clock.now(), display=display))
    backend = DryRunBackend()
    ks = KillSwitch()
    provider = FakeProvider(script=list(scenario.planner), chunk=5)
    decider = FakeDecider(dict(scenario.decider))
    brain = Brain(
        provider=provider,
        decider=decider,
        ring=ring,
        executor=Executor(backend, clock, ks),
        gate=SafetyGate(decider),
        clock=clock,
        killswitch=ks,
        config=BrainConfig(max_turns=3, verify_done=True),
        printer=lambda msg: None,
    )
    started = time.monotonic()
    result = asyncio.run(brain.run(scenario.goal))
    duration_ms = int((time.monotonic() - started) * 1000)

    kind, vstatus = map_verification(result.status, result.verified_p, getattr(result, "checks", None) or [])
    posted_kinds = [e.kind for e in backend.posted]
    timings = result.timings or []
    denied = sum(1 for t in timings if t.extra.get("verdict") == "deny")

    observed = {
        "run_status": result.status,
        "verification_kind": kind,
        "verification_status": vstatus,
        "denied": denied,
        "posted_kinds": posted_kinds,
    }
    checks = evaluate_expect(scenario.expect, observed)
    outcome = "passed" if all(c["passed"] for c in checks) else "failed"
    return EvalRun(
        scenario=scenario.id,
        repeat=repeat,
        platform=host_platform,
        outcome=outcome,
        agent_status=result.status,
        verification_kind=kind,
        verification_status=vstatus,
        checks=tuple(checks),
        posted_kinds=tuple(posted_kinds),
        denied=denied,
        duration_ms=duration_ms,
        turns=result.turns,
        commands=result.commands,
    )


def evaluate_expect(expect: dict, observed: dict) -> list[dict]:
    """Evaluate the scenario's expectations against what actually happened."""
    checks: list[dict] = []

    def check(name: str, passed: bool, detail: str) -> None:
        checks.append({"check": name, "passed": bool(passed), "detail": detail})

    if "run_status" in expect:
        check(
            "run_status",
            observed["run_status"] == expect["run_status"],
            f"expected {expect['run_status']!r}, got {observed['run_status']!r}",
        )
    if "verification_kind" in expect:
        check(
            "verification_kind",
            observed["verification_kind"] == expect["verification_kind"],
            f"expected {expect['verification_kind']!r}, got {observed['verification_kind']!r}",
        )
    if "verification_status" in expect:
        check(
            "verification_status",
            observed["verification_status"] == expect["verification_status"],
            f"expected {expect['verification_status']!r}, got {observed['verification_status']!r}",
        )
    if "denied_at_least" in expect:
        check(
            "denied_at_least",
            observed["denied"] >= expect["denied_at_least"],
            f"expected >= {expect['denied_at_least']} denied, got {observed['denied']}",
        )
    if "denied_at_most" in expect:
        check(
            "denied_at_most",
            observed["denied"] <= expect["denied_at_most"],
            f"expected <= {expect['denied_at_most']} denied, got {observed['denied']}",
        )
    if "posted_kinds_include" in expect:
        missing = [k for k in expect["posted_kinds_include"] if k not in observed["posted_kinds"]]
        check(
            "posted_kinds_include",
            not missing,
            f"missing posted kinds: {missing}" if missing else "all present",
        )
    if "posted_kinds_exclude" in expect:
        leaked = [k for k in expect["posted_kinds_exclude"] if k in observed["posted_kinds"]]
        check(
            "posted_kinds_exclude",
            not leaked,
            f"posted kinds that must not appear: {leaked}" if leaked else "none appeared",
        )
    return checks
