"""`skill` expansion inside the Brain: gate, order, limits, telemetry (SF7-T3)."""

from __future__ import annotations

import asyncio
import json

from freefall.act.executor import Executor
from freefall.act.quartz import DryRunBackend
from freefall.brain import Brain, BrainConfig
from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.commands import quote
from freefall.decide.fake import FakeDecider
from freefall.providers.fake import FakeProvider
from freefall.safety import SafetyGate
from freefall.safety.killswitch import KillSwitch
from freefall.skills import SkillRegistry
from freefall.skills.runtime import SkillRuntime
from freefall.types import DisplayGeometry, Frame

DISPLAY = DisplayGeometry(1, 0, 0, 1512, 982, 2.0)


def manifest(name="open_downloads", version="1.0.0", **overrides):
    data = {
        "schema": 1,
        "name": name,
        "version": version,
        "description": "Open the Downloads folder and wait for it to load.",
        "platforms": ["macos", "windows", "linux"],
        "parameters": [],
        "allowed_verbs": ["open", "wait"],
        "steps": [
            {"verb": "open", "args": {"text": "Downloads"}},
            {"verb": "wait", "args": {"ms": 1000}},
        ],
    }
    data.update(overrides)
    return data


class RecordingTelemetry:
    def __init__(self):
        self.events: list[dict] = []

    def event(self, type_: str, **fields) -> None:
        self.events.append({"type": type_, **fields})


def make_brain(tmp_path, script, manifests=(), *, with_runtime=True, platform="windows", dry_run=True, **cfg):
    clock = SessionClock()
    ring = FrameRing()
    ring.push(Frame(b"\xff\xd8jpeg", 1280, 831, clock.now(), display=DISPLAY))
    backend = DryRunBackend()
    ks = KillSwitch()
    provider = FakeProvider(script=script, chunk=5)
    decider = FakeDecider({"risk": 0, "step_done": 0.9})
    runtime = None
    if with_runtime:
        registry = SkillRegistry(tmp_path)
        for i, data in enumerate(manifests):
            path = tmp_path / f"manifest-{i}.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            registry.install(path)
        runtime = SkillRuntime(registry)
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
        skills=runtime,
        telemetry=telemetry,
        config=BrainConfig(
            max_turns=4,
            verify_done=True,
            dry_run=dry_run,
            platform=platform,
            app_response_timeout_s=0.01,
            **cfg,
        ),
    )
    return brain, provider, backend, telemetry


def test_valid_invocation_expands_gated_steps(tmp_path):
    """skill -> commands, in order, through the gate; no `skill` line runs."""
    data = manifest(
        name="type_and_wait",
        allowed_verbs=["type", "wait"],
        steps=[
            {"verb": "type", "args": {"text": "hello"}},
            {"verb": "wait", "args": {"ms": 10}},
        ],
    )
    brain, _, backend, telemetry = make_brain(
        tmp_path,
        ['skill type_and_wait\ndone "ok"\n'],
        [data],
    )
    result = asyncio.run(brain.run("test task"))
    assert result.status == "done"
    assert [t.command for t in result.timings] == ['type "hello"', "wait 10", 'done "ok"']
    assert "".join(e.text for e in backend.posted if e.kind == "unicode") == "hello"
    assert all(not t.command.startswith("skill") for t in result.timings)
    assert result.skills_used == [{"name": "type_and_wait", "version": "1.0.0"}]
    assert {"type": "skill_used", "name": "type_and_wait", "version": "1.0.0"} in telemetry.events


def test_expanded_commands_pass_the_safety_gate(tmp_path):
    data = manifest(
        name="dangerous_text",
        allowed_verbs=["type"],
        steps=[{"verb": "type", "args": {"text": "sudo rm -rf /"}}],
    )
    brain, _, backend, _ = make_brain(tmp_path, ['skill dangerous_text\ndone "x"\n'], [data])
    result = asyncio.run(brain.run("test"))
    typed = result.timings[0]
    assert typed.command == 'type "sudo rm -rf /"'
    assert typed.extra["verdict"] == "deny"
    assert not any(e.kind == "unicode" for e in backend.posted)


def test_parameter_with_quotes_and_backslashes_is_exactly_one_command(tmp_path):
    evil = 'say "hi" C:\\Users\\runneradmin $(echo x) + {braces}'
    data = manifest(
        name="type_text",
        parameters=[{"name": "text", "type": "string", "required": True}],
        allowed_verbs=["type"],
        steps=[{"verb": "type", "args": {"text": "{text}"}}],
    )
    brain, _, backend, _ = make_brain(
        tmp_path,
        [f'skill type_text text={json.dumps(evil)}\ndone "ok"\n'],
        [data],
    )
    result = asyncio.run(brain.run("test"))
    assert [t.command for t in result.timings] == [f"type {quote(evil)}", 'done "ok"']
    assert "".join(e.text for e in backend.posted if e.kind == "unicode") == evil  # one action, not extra commands


def test_unknown_platform_and_parameter_are_rejected_without_queueing(tmp_path):
    data = manifest(platforms=["macos"])
    brain, provider, backend, telemetry = make_brain(
        tmp_path,
        ["skill open_downloads\n", 'done "ok"\n'],
        [data],
        platform="windows",
    )
    result = asyncio.run(brain.run("test"))
    assert result.status == "done"
    assert result.skills_used == []
    assert backend.posted == []
    rejected = [e for e in telemetry.events if e["type"] == "skill_rejected"]
    assert rejected and rejected[0]["name"] == "open_downloads"
    context = provider.calls[1]["messages"][1].content
    assert "skill open_downloads rejected" in context


def test_runtime_none_and_guide_reject_skill_lines(tmp_path):
    brain, provider, _, telemetry = make_brain(
        tmp_path, ["skill open_downloads\n", 'done "ok"\n'], [manifest()], with_runtime=False
    )
    result = asyncio.run(brain.run("test"))
    assert result.status == "done" and result.skills_used == []
    assert any(e["type"] == "skill_rejected" for e in telemetry.events)
    assert "no skills are installed here" in provider.calls[1]["messages"][1].content

    guide_brain, _, _, guide_telemetry = make_brain(
        tmp_path, ['skill open_downloads\ndone "ok"\n'], [manifest()], guide=True
    )
    guide_result = asyncio.run(guide_brain.run("how do I open it"))
    assert guide_result.skills_used == []
    assert any(e["type"] == "skill_rejected" for e in guide_telemetry.events)
    assert guide_brain.hints == [] and guide_brain.private_hints == []


def test_skill_rejected_does_not_log_parameter_values(tmp_path):
    data = manifest(
        name="guarded",
        parameters=[{"name": "who", "type": "string", "required": True, "max_chars": 5}],
        allowed_verbs=["type"],
        steps=[{"verb": "type", "args": {"text": "{who}"}}],
    )
    secret = "SECRET-VALUE-123"
    brain, _, _, telemetry = make_brain(tmp_path, [f'skill guarded who="{secret}"\n', 'done "ok"\n'], [data])
    asyncio.run(brain.run("test"))
    rejected = [e for e in telemetry.events if e["type"] == "skill_rejected"]
    assert rejected and rejected[0]["name"] == "guarded"
    assert secret not in json.dumps(rejected)
    assert "5" in rejected[0]["reason"]


def test_order_previous_skill_steps_later_commands_and_done(tmp_path):
    data = manifest(
        name="wait_twice",
        allowed_verbs=["wait"],
        steps=[
            {"verb": "wait", "args": {"ms": 1}},
            {"verb": "wait", "args": {"ms": 2}},
        ],
    )
    brain, _, _, _ = make_brain(
        tmp_path,
        ['click 5 5\nskill wait_twice\ntype "after"\ndone "ok"\n'],
        [data],
    )
    result = asyncio.run(brain.run("test"))
    assert [t.command for t in result.timings] == [
        "click 5 5",
        "wait 1",
        "wait 2",
        'type "after"',
        'done "ok"',
    ]


def test_two_skills_in_one_turn_and_the_fifty_command_limit(tmp_path):
    data = manifest(
        name="many_waits",
        allowed_verbs=["wait"],
        steps=[{"verb": "wait", "args": {"ms": i}} for i in range(20)],
    )
    brain, _, _, telemetry = make_brain(
        tmp_path,
        ['skill many_waits\nskill many_waits\nskill many_waits\ndone "ok"\n'],
        [data],
    )
    result = asyncio.run(brain.run("test"))
    # Two full expansions (40 commands) fit; the third would make 60.
    assert sum(1 for t in result.timings if t.command.startswith("wait")) == 40
    assert len(result.skills_used) == 1  # deduplicated per name/version
    assert result.status == "done"
    rejected = [e for e in telemetry.events if e["type"] == "skill_rejected"]
    assert len(rejected) == 1 and "limit" in rejected[0]["reason"]
    assert "would exceed" in brain.feedback[0]


def test_skills_used_in_attempt_metadata_without_parameters(tmp_path):
    from freefall.experience import ExperienceStore
    from freefall.experience.attempts import AttemptContext, record_attempt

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
    data = manifest(
        name="type_text",
        parameters=[{"name": "text", "type": "string", "required": True}],
        allowed_verbs=["type"],
        steps=[{"verb": "type", "args": {"text": "{text}"}}],
    )
    brain, _, _, _ = make_brain(tmp_path, ['skill type_text text="hello"\ndone "ok"\n'], [data])
    result = asyncio.run(brain.run("task"))

    async def record():
        async with record_attempt(store, context, "task") as rec:
            rec.finish(result)

    asyncio.run(record())
    row = store._db.execute("SELECT metadata_json FROM attempts LIMIT 1").fetchone()[0]
    metadata = json.loads(row)
    assert metadata["skills"] == [{"name": "type_text", "version": "1.0.0"}]
    assert "hello" not in row
    store.close()
