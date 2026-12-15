"""RunResult token accounting: sum provider-reported tokens across turns."""

import asyncio
from types import SimpleNamespace

from freefall.act.executor import Executor
from freefall.act.quartz import DryRunBackend
from freefall.brain import Brain, BrainConfig
from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.decide.fake import FakeDecider
from freefall.providers.fake import FakeProvider
from freefall.safety.gate import SafetyGate
from freefall.safety.killswitch import KillSwitch
from freefall.types import DisplayGeometry, Frame

DISPLAY = DisplayGeometry(1, 0, 0, 1512, 982, 2.0)


class TokenProvider:
    """FakeProvider whose timing reports a per-turn (input, output) pair."""

    def __init__(self, inner, per_turn):
        self.inner = inner
        self.per_turn = list(per_turn)
        self.turn_seen = 0
        self._timing = SimpleNamespace(
            request_start=1.0, first_token_at=1.5, input_tokens=None, output_tokens=None
        )

    @property
    def name(self):
        return self.inner.name

    @property
    def timing(self):
        return self._timing

    async def stream(self, messages, **kwargs):
        async for chunk in self.inner.stream(messages, **kwargs):
            yield chunk
        pair = self.per_turn[min(self.turn_seen, len(self.per_turn) - 1)]
        self.turn_seen += 1
        if pair is None:
            self._timing.input_tokens = None
            self._timing.output_tokens = None
        else:
            self._timing.input_tokens, self._timing.output_tokens = pair


def make(script, per_turn, **cfg):
    clock = SessionClock()
    ring = FrameRing()
    ring.push(Frame(b"\xff\xd8jpeg", 1280, 831, clock.now(), display=DISPLAY))
    ks = KillSwitch()
    inner = FakeProvider(script=script, chunk=5)
    decider = FakeDecider({"risk": 0, "step_done": 0.9})
    brain = Brain(
        provider=TokenProvider(inner, per_turn),
        decider=decider,
        ring=ring,
        executor=Executor(DryRunBackend(), clock, ks),
        gate=SafetyGate(decider),
        clock=clock,
        killswitch=ks,
        config=BrainConfig(**{"max_turns": 3, **cfg}),
        printer=lambda msg: None,
    )
    return brain


def test_single_turn_tokens_are_reported():
    brain = make('done "ok"\n', [(10, 5)])
    result = asyncio.run(brain.run("test"))
    assert result.status == "done"
    assert result.input_tokens == 10 and result.output_tokens == 5


def test_tokens_sum_across_turns():
    brain = make(["click 10 10\n", 'done "ok"\n'], [(10, 5), (7, 3)])
    result = asyncio.run(brain.run("test"))
    assert result.status == "done"
    assert result.input_tokens == 17 and result.output_tokens == 8


def test_no_report_stays_none():
    brain = make('done "ok"\n', [None])
    result = asyncio.run(brain.run("test"))
    assert result.status == "done"
    assert result.input_tokens is None and result.output_tokens is None


def test_partial_reporting_keeps_the_sum():
    brain = make(["click 10 10\n", 'done "ok"\n'], [(10, 5), (None, None)])
    result = asyncio.run(brain.run("test"))
    assert result.status == "done"
    assert result.input_tokens == 10 and result.output_tokens == 5
    assert result.commands == 2  # the click and the done line
    assert result.summary == "ok"
