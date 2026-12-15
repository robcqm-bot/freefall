"""Brain-level preconditions and postconditions (SF8-T3)."""

from __future__ import annotations

import asyncio
import json

from freefall.act.executor import Executor
from freefall.act.quartz import DryRunBackend
from freefall.brain import Brain, BrainConfig
from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.decide.fake import FakeDecider
from freefall.experience import AttemptContext, ExperienceStore, map_verification, record_attempt
from freefall.providers.fake import FakeProvider
from freefall.safety import SafetyGate
from freefall.safety.killswitch import KillSwitch
from freefall.skills import SkillRegistry
from freefall.skills.runtime import SkillRuntime
from freefall.types import DisplayGeometry, Frame

DISPLAY = DisplayGeometry(1, 0, 0, 1512, 982, 2.0)


def manifest(name="guarded", **overrides):
    data = {
        "schema": 1,
        "name": name,
        "version": "1.0.0",
        "description": "A guarded skill.",
        "platforms": ["macos", "windows", "linux"],
        "parameters": [],
        "allowed_verbs": ["type"],
        "steps": [{"verb": "type", "args": {"text": "hello"}}],
    }
    data.update(overrides)
    return data


class RecordingTelemetry:
    def __init__(self):
        self.events: list[dict] = []

    def event(self, type_: str, **fields) -> None:
        self.events.append({"type": type_, **fields})


def make_brain(
    tmp_path,
    script,
    manifests,
    *,
    dry_run=False,
    max_turns=3,
    verify_done=True,
    early_done_threshold=None,
    decider=None,
):
    clock = SessionClock()
    ring = FrameRing()
    ring.push(Frame(b"\xff\xd8jpeg", 1280, 831, clock.now(), display=DISPLAY))
    backend = DryRunBackend()
    ks = KillSwitch()
    provider = FakeProvider(script=script, chunk=5)
    decider = decider or FakeDecider({"risk": 0, "step_done": 0.9})
    registry = SkillRegistry(tmp_path)
    for i, data in enumerate(manifests):
        path = tmp_path / f"manifest-{i}.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        registry.install(path)
    telemetry = RecordingTelemetry()
    brain = Brain(
        provider=provider,
        decider=decider,
        ring=ring,
        executor=Executor(backend, clock, ks),
        gate=SafetyGate(decider),
        clock=clock,
        killswitch=ks,
        printer=lambda msg: None,
        skills=SkillRuntime(registry),
        telemetry=telemetry,
        config=BrainConfig(
            max_turns=max_turns,
            verify_done=verify_done,
            dry_run=dry_run,
            platform="windows",
            app_response_timeout_s=0.01,
            early_done_threshold=early_done_threshold,
        ),
    )
    return brain, provider, backend, telemetry


def test_failed_precondition_blocks_expansion_and_names_only_the_type(tmp_path):
    missing = tmp_path / "missing-precondition.txt"
    data = manifest(preconditions=[{"type": "file_exists", "path": str(missing)}])
    brain, provider, backend, telemetry = make_brain(tmp_path, ["skill guarded\n", 'done "ok"\n'], [data], dry_run=True)
    result = asyncio.run(brain.run("task"))
    assert result.status == "done"
    assert result.skills_used == []
    assert [t.command for t in result.timings] == ['done "ok"']
    assert backend.posted == []
    rejected = [e for e in telemetry.events if e["type"] == "skill_rejected"]
    assert rejected and "file_exists" in rejected[0]["reason"]
    assert str(missing) not in json.dumps(rejected)
    context = provider.calls[1]["messages"][1].content
    assert "precondition check failed: file_exists" in context
    assert str(missing) not in context


def test_passing_precondition_expands_and_records_skill_used(tmp_path):
    present = tmp_path / "present.txt"
    present.write_text("x", encoding="utf-8")
    data = manifest(preconditions=[{"type": "file_exists", "path": str(present)}])
    brain, _, _, _ = make_brain(tmp_path, ['skill guarded\ndone "ok"\n'], [data], dry_run=True)
    result = asyncio.run(brain.run("task"))
    assert result.status == "done"
    assert result.skills_used == [{"name": "guarded", "version": "1.0.0"}]
    assert result.timings[0].command == 'type "hello"'


def test_passing_postcondition_accepts_done_as_verified(tmp_path):
    present = tmp_path / "present.txt"
    present.write_text("x", encoding="utf-8")
    data = manifest(postconditions=[{"type": "file_exists", "path": str(present)}])
    brain, _, _, telemetry = make_brain(tmp_path, ['skill guarded\ndone "ok"\n'], [data], dry_run=False)
    result = asyncio.run(brain.run("task"))
    assert result.status == "done"
    assert result.checks == [{"type": "file_exists", "passed": True, "detail": "", "path": str(present)}]
    assert map_verification(result.status, result.verified_p, result.checks) == ("postcondition", "verified")
    assert any(
        e["type"] == "postcondition" and e.get("check_type") == "file_exists" and e["passed"] is True
        for e in telemetry.events
    )
    assert all("path" not in e for e in telemetry.events if e["type"] == "postcondition")


def test_failing_postcondition_blocks_done_and_is_unverified_when_turns_run_out(tmp_path):
    missing = tmp_path / "missing-postcondition.txt"
    data = manifest(postconditions=[{"type": "file_exists", "path": str(missing)}])
    brain, provider, _, telemetry = make_brain(
        tmp_path,
        ['skill guarded\ndone "bad"\n', 'done "again"\n'],
        [data],
        dry_run=False,
        max_turns=2,
    )
    result = asyncio.run(brain.run("task"))
    assert result.status == "unverified"
    assert result.turns == 2
    assert result.summary == "again"
    assert "postcondition" in result.error and "file_exists" in result.error
    assert result.checks and result.checks[0]["passed"] is False
    assert map_verification(result.status, result.verified_p, result.checks) == ("postcondition", "unverified")
    feedback = provider.calls[1]["messages"][1].content
    assert "Postcondition checks failed: file_exists" in feedback
    assert str(missing) not in feedback
    postevents = [e for e in telemetry.events if e["type"] == "postcondition"]
    assert postevents and all("path" not in e for e in postevents)


def test_failed_postcondition_continues_when_turns_remain(tmp_path):
    missing = tmp_path / "missing-postcondition.txt"
    data = manifest(postconditions=[{"type": "file_exists", "path": str(missing)}])
    brain, provider, _, _ = make_brain(
        tmp_path,
        ['skill guarded\ndone "bad"\n', 'done "ok"\n'],
        [data],
        dry_run=False,
        max_turns=3,
    )
    result = asyncio.run(brain.run("task"))
    assert result.status == "unverified"
    assert len(provider.calls) == 3
    assert "Postcondition checks failed" in provider.calls[1]["messages"][1].content


def test_skill_without_checks_keeps_model_claimed_behavior(tmp_path):
    brain, _, _, _ = make_brain(tmp_path, ['skill guarded\ndone "ok"\n'], [manifest()], dry_run=False)
    result = asyncio.run(brain.run("task"))
    assert result.status == "done"
    assert result.checks == []
    assert map_verification(result.status, result.verified_p, result.checks) == ("model", "model_claimed")


def test_dry_run_never_evaluates_postconditions(tmp_path):
    missing = tmp_path / "missing-postcondition.txt"
    data = manifest(postconditions=[{"type": "file_exists", "path": str(missing)}])
    brain, _, _, telemetry = make_brain(tmp_path, ['skill guarded\ndone "ok"\n'], [data], dry_run=True)
    result = asyncio.run(brain.run("task"))
    assert result.status == "done"
    assert result.checks == []
    assert not any(e["type"] == "postcondition" for e in telemetry.events)
    assert map_verification(result.status, result.verified_p, result.checks) == ("model", "model_claimed")


def test_multiple_skills_accumulate_and_dedup_postconditions(tmp_path):
    present = tmp_path / "present.txt"
    present.write_text("x", encoding="utf-8")
    same = {"type": "file_exists", "path": str(present)}
    a = manifest(name="skill_a", postconditions=[same])
    b = manifest(name="skill_b", postconditions=[same])
    brain, _, _, _ = make_brain(tmp_path, ['skill skill_a\nskill skill_b\ndone "ok"\n'], [a, b], dry_run=False)
    result = asyncio.run(brain.run("task"))
    assert result.status == "done"
    assert len(result.checks) == 1


def test_one_failing_postcondition_blocks_verified_even_if_others_pass(tmp_path):
    present = tmp_path / "present.txt"
    present.write_text("x", encoding="utf-8")
    missing = tmp_path / "missing.txt"
    a = manifest(name="skill_a", postconditions=[{"type": "file_exists", "path": str(present)}])
    b = manifest(name="skill_b", postconditions=[{"type": "file_exists", "path": str(missing)}])
    brain, _, _, _ = make_brain(
        tmp_path, ['skill skill_a\nskill skill_b\ndone "ok"\n'], [a, b], dry_run=False, max_turns=1
    )
    result = asyncio.run(brain.run("task"))
    assert result.status == "unverified"
    assert [c["passed"] for c in result.checks] == [True, False]


def test_verify_done_false_with_passing_checks_is_verified(tmp_path):
    present = tmp_path / "present.txt"
    present.write_text("x", encoding="utf-8")
    data = manifest(postconditions=[{"type": "file_exists", "path": str(present)}])
    brain, _, _, _ = make_brain(tmp_path, ['skill guarded\ndone "ok"\n'], [data], dry_run=False, verify_done=False)
    result = asyncio.run(brain.run("task"))
    assert result.status == "done"
    assert result.verified_p is None
    assert result.checks and result.checks[0]["passed"] is True
    assert map_verification(result.status, result.verified_p, result.checks) == ("postcondition", "verified")


def test_postconditions_are_evaluated_only_when_done_is_emitted(tmp_path):
    present = tmp_path / "present.txt"
    present.write_text("x", encoding="utf-8")
    data = manifest(postconditions=[{"type": "file_exists", "path": str(present)}])
    brain, _, _, telemetry = make_brain(
        tmp_path,
        ['skill guarded\nsay "nothing yet"\n', 'say "still here"\n'],
        [data],
        dry_run=False,
        max_turns=2,
    )
    result = asyncio.run(brain.run("task"))
    assert result.status == "asked"
    assert result.checks == []
    assert not any(e["type"] == "postcondition" for e in telemetry.events)


def test_result_checks_stay_empty_on_timeout(tmp_path):
    present = tmp_path / "present.txt"
    present.write_text("x", encoding="utf-8")
    data = manifest(postconditions=[{"type": "file_exists", "path": str(present)}])
    brain, _, _, _ = make_brain(tmp_path, ['skill guarded\nsay "wait"\n'], [data], dry_run=False, max_turns=2)
    brain.cfg.max_seconds = 0.0
    result = asyncio.run(brain.run("task"))
    assert result.status == "timeout"
    assert result.checks == []


def test_early_done_does_not_close_while_postconditions_are_pending(tmp_path):
    present = tmp_path / "present.txt"
    present.write_text("x", encoding="utf-8")
    data = manifest(postconditions=[{"type": "file_exists", "path": str(present)}])
    decider = FakeDecider({"risk": 0, "step_done": 0.9}, delay_s=0.1)
    brain, _, _, _ = make_brain(
        tmp_path,
        ["click 10 10\n", 'skill guarded\ndone "x"\n'],
        [data],
        dry_run=False,
        max_turns=2,
        early_done_threshold=0.8,
        decider=decider,
    )
    result = asyncio.run(brain.run("task"))
    assert result.status == "done"
    assert result.turns == 2
    assert result.summary == "x"
    assert len(result.checks) == 1 and result.checks[0]["passed"] is True


def test_checks_evidence_in_attempt_store(tmp_path):
    present = tmp_path / "present.txt"
    present.write_text("x", encoding="utf-8")
    data = manifest(postconditions=[{"type": "file_exists", "path": str(present)}])
    brain, _, _, _ = make_brain(tmp_path, ['skill guarded\ndone "ok"\n'], [data], dry_run=False)
    result = asyncio.run(brain.run("task"))
    store = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    context = AttemptContext(
        session_id="s",
        task_id=None,
        platform="windows",
        mode="live",
        provider="fake",
        decider="local",
        user_started=True,
        target_app=None,
    )

    async def record():
        async with record_attempt(store, context, "task") as rec:
            rec.finish(result)

    asyncio.run(record())
    row = store._db.execute("SELECT * FROM attempts LIMIT 1").fetchone()
    names = [d[0] for d in store._db.execute("SELECT * FROM attempts LIMIT 0").description]
    stored = dict(zip(names, row))
    assert (stored["verification_kind"], stored["verification_status"]) == ("postcondition", "verified")
    evidence = json.loads(stored["evidence_json"])
    file_evidence = next(item for item in evidence if item.get("type") == "file_exists")
    assert file_evidence["passed"] is True and file_evidence["path"] == str(present)
    assert stored["metadata_json"] and json.loads(stored["metadata_json"])["skills"] == [
        {"name": "guarded", "version": "1.0.0"}
    ]
    store.close()
