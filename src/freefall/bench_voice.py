"""`freefall bench voice`: from the end of a spoken command to the first
visible change after a local scroll (Faro F3).

The deterministic harness here runs the real session wire in this process:
`Hub` and `Session`, a headless client over loopback WebSocket with a
synthetic, scrollable colour-band fixture, and a synthetic WAV injected as
the same binary media (kind 2, PCM16 24 kHz mono, 40 ms chunks) plus
`input.audio.end` that a client's push-to-talk sends. Speech-to-text is the
fake recognizer, the decider is local and no provider is built or called.
This is a harness self-check, not a measurement: the published F3 run needs
a desktop fixture window, a real headless client and a local Whisper server,
and stays blocked without them (see docs/benchmarks/voice-scroll.md).

Clocks, all on the session clock:
  T0            end of the last voiced block of the clip, recorded as the
                blocks arrive in `Session.media` (never estimated later)
  T_dispatch    the scroll line is handed to the client (`WireSink.execute`)
  T_first_change first frame after T_dispatch whose fixture band position
                matches the expected change from the scroll

Published latency is T_first_change - T0; `stt_ms` and T_dispatch - T0 are
reported separately. When an order fires before T0 (partial intent), the
trial keeps its real negative/positive times and is flagged, never hidden.
"""

from __future__ import annotations

import array
import asyncio
import copy
import json
import math
import platform
import struct
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw

from . import __version__
from .audio.sources import write_wav
from .audio.vad import rms_dbfs
from .bench_live import median, p95, read_wav
from .config import Config

SCHEMA = 1
WIRE_RATE = 24_000
CHUNK_S = 0.04
VOICED_DB = -40.0  # same energy threshold as bench_live.voiced_span
REQUIRED_VALID = 20  # the published F3 measurement needs at least this many valid trials
EXPECTED_COMMAND = "scroll_down"
HEADER = struct.Struct(">BdI")  # the wire's media header (server/session.py)
SIMULATED_NOTE = (
    "simulated: deterministic fixture, synthetic audio and fake STT; harness self-check, not a latency measurement"
)

# The deterministic fixture: a stack of colour bands, like a test window
# showing a known pattern. Positive scroll offset moves the bands up (scroll
# down); the offset is clamped at zero at the top.
BAND_PX = 24
BANDS = ((220, 40, 40), (40, 180, 60), (40, 80, 220), (230, 200, 30))
FIXTURE_WIDTH = 320
FIXTURE_HEIGHT = 200

REQUIRED_FIELDS = (
    "schema",
    "trial",
    "warmup",
    "command",
    "stt",
    "stt_ms",
    "voice_end_to_dispatch_ms",
    "voice_end_to_first_change_ms",
    "correct",
    "frame_seq",
    "frame_width",
    "frame_height",
    "commit",
    "os",
    "python",
    "notes",
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def git_commit() -> str:
    """The commit of this checkout, or "unknown" when there is no git."""
    root = Path(__file__).resolve().parents[2]
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    sha = out.stdout.strip()
    if out.returncode == 0 and len(sha) >= 7 and all(c in "0123456789abcdefABCDEF" for c in sha):
        return sha
    return "unknown"


def environment() -> dict:
    """Fields shared by every trial: no host name, user or path."""
    return {
        "commit": git_commit(),
        "os": f"{platform.system()} {platform.release()}".strip() or "unknown",
        "python": platform.python_version(),
    }


def client_platform() -> str:
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


# ------------------------------------------------------------------- fixture
class ScrollFixture:
    """A deterministic test fixture: colour bands whose position is the scroll
    offset. It renders JPEG frames like a client's capture and applies the
    scroll lines a client receives. It is a test double, not a product window."""

    def __init__(
        self,
        width: int = FIXTURE_WIDTH,
        height: int = FIXTURE_HEIGHT,
        band: int = BAND_PX,
        palette: tuple[tuple[int, int, int], ...] = BANDS,
    ):
        self.width, self.height, self.band, self.palette = width, height, band, palette
        self.offset = 0

    @property
    def period(self) -> int:
        return self.band * len(self.palette)

    def render(self, offset: int | None = None) -> bytes:
        off = self.offset if offset is None else int(offset)
        p = off % self.period
        n = len(self.palette)
        idx = (p // self.band) % n
        rem = p % self.band
        im = Image.new("RGB", (self.width, self.height))
        draw = ImageDraw.Draw(im)
        y = 0
        if rem:
            h = min(self.band - rem, self.height)
            draw.rectangle((0, y, self.width - 1, y + h - 1), fill=self.palette[idx])
            y += h
            idx = (idx + 1) % n
        while y < self.height:
            h = min(self.band, self.height - y)
            draw.rectangle((0, y, self.width - 1, y + h - 1), fill=self.palette[idx])
            y += h
            idx = (idx + 1) % n
        buf = BytesIO()
        im.save(buf, "JPEG", quality=85)
        return buf.getvalue()

    def apply(self, line: str) -> bool:
        """Run one client command line; True when the fixture picture changed."""
        parts = line.split()
        if len(parts) != 5 or parts[0] != "scroll":
            return False
        try:
            _, _, dx, dy = (int(p) for p in parts[1:])
        except ValueError:
            return False
        if dx:
            return False  # this fixture only scrolls vertically
        before = self.offset
        if dy > 0:
            self.offset += dy
        elif dy < 0:
            self.offset = max(0, self.offset + dy)
        return self.offset != before


def band_phase(jpeg: bytes, band: int = BAND_PX, palette: tuple[tuple[int, int, int], ...] = BANDS) -> tuple[int, int]:
    """(offset mod period, mismatched rows) read from the fixture's colour
    bands along the centre column. Tolerant of JPEG edges: the phase with the
    fewest rows not matching the nearest palette colour wins."""
    with Image.open(BytesIO(jpeg)) as image:
        rgb = image.convert("RGB")
        width, height = rgb.size
        x = width // 2
        column = [rgb.getpixel((x, y)) for y in range(height)]
    n = len(palette)
    period = band * n
    nearest = []
    for px in column:
        nearest.append(
            min(
                range(n),
                key=lambda i: (
                    (px[0] - palette[i][0]) ** 2 + (px[1] - palette[i][1]) ** 2 + (px[2] - palette[i][2]) ** 2
                ),
            )
        )
    best_phase, best_mismatches = 0, height + 1
    for phase in range(period):
        mismatches = 0
        for y, idx in enumerate(nearest):
            if idx != ((y + phase) // band) % n:
                mismatches += 1
                if mismatches >= best_mismatches:
                    break
        if mismatches < best_mismatches:
            best_phase, best_mismatches = phase, mismatches
    return best_phase, best_mismatches


def parse_scroll_line(line: str) -> tuple[int, int] | None:
    """(dx, dy) of a client `scroll` line, or None for any other line."""
    parts = line.split()
    if len(parts) != 5 or parts[0] != "scroll":
        return None
    try:
        x, y, dx, dy = (int(v) for v in parts[1:])
    except ValueError:
        return None
    return dx, dy


def has_voice(pcm: bytes, rate: int = WIRE_RATE, threshold_db: float = VOICED_DB) -> bool:
    """True when any 20 ms frame of the block is above the voice threshold."""
    if not pcm:
        return False
    step = max(2, int(rate // 50) * 2)
    for i in range(0, len(pcm), step):
        if rms_dbfs(pcm[i : i + step]) > threshold_db:
            return True
    return False


def synthetic_wav(path: str | Path, *, voice_s: float = 0.76, lead_s: float = 0.04, tail_s: float = 0.08) -> Path:
    """A deterministic local speech substitute: one tone with voiced energy
    followed by silence, never generated over the network. Fake STT ignores
    the samples; the energy keeps the real audio path (heard_speech, media
    blocks, T0 detection) exercised."""
    path = Path(path)
    rate = WIRE_RATE
    lead = int(rate * lead_s)
    n = int(rate * voice_s)
    tail = int(rate * tail_s)
    fade = max(1, int(rate * 0.01))
    samples = array.array("h", [0] * lead)
    for i in range(n):
        env = max(0.0, min(1.0, i / fade, (n - 1 - i) / fade))
        samples.append(int(8000.0 * env * math.sin(2.0 * math.pi * 220.0 * i / rate)))
    samples.extend([0] * tail)
    write_wav(path, samples.tobytes(), rate)
    return path


# --------------------------------------------------------------------- marks
@dataclass
class VoiceBenchMarks:
    """Per-trial benchmark marks on the session clock.

    Attached as `session.voice_bench` only by the harness. The session,
    dispatch and early-STT hooks call it only when it is not None, so a
    normal session has no extra work or protocol events. `T0` is recorded
    as each voiced block arrives (its ingest time plus its duration): the
    end of the last voiced block, not a value computed from the clip later.
    """

    rate: int = WIRE_RATE
    threshold_db: float = VOICED_DB
    chunks: int = 0
    voiced_chunks: int = 0
    t_last_voiced: float | None = None
    t_audio_end: float | None = None
    stt_ms: float | None = None
    stt_source: str | None = None
    t_dispatch: float | None = None
    dispatch_count: int = 0
    dispatch_verb: str | None = None
    dispatch_line: str | None = None

    def audio_chunk(self, payload: bytes, t: float) -> None:
        self.chunks += 1
        if has_voice(payload, self.rate, self.threshold_db):
            self.voiced_chunks += 1
            self.t_last_voiced = t + (len(payload) / 2.0) / self.rate

    def audio_end(self, t: float) -> None:
        self.t_audio_end = t

    def stt_done(self, ms: float, *, source: str | None = None) -> None:
        self.stt_ms = round(float(ms), 1)
        self.stt_source = source

    def dispatched(self, verb: str, line: str, t: float) -> None:
        if self.t_dispatch is None:
            self.t_dispatch = t
            self.dispatch_verb = verb
            self.dispatch_line = line
        self.dispatch_count += 1

    @property
    def t0(self) -> float | None:
        return self.t_last_voiced

    @property
    def partial_intent(self) -> bool:
        """The order fired before the end of the voice (a partial transcript)."""
        return self.t_dispatch is not None and self.t0 is not None and self.t_dispatch < self.t0

    def timings(self, first_change_t: float | None = None) -> dict:
        t0 = self.t0

        def gap(t: float | None) -> float | None:
            return None if t is None or t0 is None else round((t - t0) * 1000.0, 1)

        return {
            "stt_ms": self.stt_ms,
            "stt_source": self.stt_source,
            "voice_end_to_dispatch_ms": gap(self.t_dispatch),
            "voice_end_to_first_change_ms": gap(first_change_t),
            "partial_intent": self.partial_intent,
        }


# --------------------------------------------------------------------- rows
@dataclass
class TrialResult:
    schema: int
    trial: int
    warmup: bool
    command: str
    stt: str
    stt_ms: float | None
    voice_end_to_dispatch_ms: float | None
    voice_end_to_first_change_ms: float | None
    correct: bool
    frame_seq: int | None
    frame_width: int | None
    frame_height: int | None
    commit: str
    os: str
    python: str
    notes: list[str]
    mode: str = "simulated"
    date: str = ""
    valid: bool = False
    result: str = "error"
    partial_intent: bool = False
    stt_source: str | None = None
    dispatched: str | None = None


def finish_row(row: TrialResult, marks: VoiceBenchMarks, first_change=None) -> TrialResult:
    timings = marks.timings(first_change.t if first_change is not None else None)
    row.stt_ms = timings["stt_ms"]
    row.stt_source = timings["stt_source"]
    row.voice_end_to_dispatch_ms = timings["voice_end_to_dispatch_ms"]
    row.voice_end_to_first_change_ms = timings["voice_end_to_first_change_ms"]
    row.partial_intent = timings["partial_intent"]
    if row.partial_intent:
        row.notes.append(
            "partial intent: the order was dispatched before T0; the latency shown is the real measured value"
        )
    if marks.t0 is None:
        row.notes.append("no voiced audio detected in the streamed clip")
    row.correct = row.result == "correct"
    row.valid = bool(
        row.correct
        and row.stt_ms is not None
        and row.voice_end_to_dispatch_ms is not None
        and row.voice_end_to_first_change_ms is not None
    )
    return row


def _stats(values: list[float | None]) -> dict:
    vals = sorted(float(v) for v in values if v is not None)
    if not vals:
        return {"n": 0, "min": None, "median": None, "max": None, "p95": None}
    return {
        "n": len(vals),
        "min": round(vals[0], 1),
        "median": round(float(median(vals)), 1),
        "max": round(vals[-1], 1),
        "p95": round(float(p95(vals)), 1),
    }


def summarize(
    rows: list[dict],
    *,
    mode: str,
    stt: str,
    env: dict,
    date: str,
    version: str = __version__,
) -> dict:
    """Derived report: warm-ups excluded; valid, incorrect and failed trials counted."""
    warmups = [r for r in rows if r.get("warmup")]
    measured = [r for r in rows if not r.get("warmup")]
    valid = [r for r in measured if r.get("valid")]
    correct = [r for r in measured if r.get("correct")]
    incorrect = [r for r in measured if r.get("result") == "incorrect"]
    errors = [r for r in measured if r.get("result") == "error"]
    return {
        "schema": SCHEMA,
        "mode": mode,
        "command": EXPECTED_COMMAND,
        "stt": stt,
        "version": version,
        "commit": env.get("commit"),
        "os": env.get("os"),
        "python": env.get("python"),
        "date": date,
        "trials": len(rows),
        "warmups_excluded": len(warmups),
        "n": len(measured),
        "valid": len(valid),
        "correct": len(correct),
        "incorrect": len(incorrect),
        "errors": len(errors),
        "required_valid": REQUIRED_VALID,
        "publishable": bool(mode == "desktop" and len(valid) >= REQUIRED_VALID),
        "voice_end_to_first_change_ms": _stats([r.get("voice_end_to_first_change_ms") for r in valid]),
        "voice_end_to_dispatch_ms": _stats([r.get("voice_end_to_dispatch_ms") for r in valid]),
        "stt_ms": _stats([r.get("stt_ms") for r in valid]),
        "notes": [SIMULATED_NOTE] if mode == "simulated" else ["desktop fixture measurement; warm-ups excluded"],
    }


def summary_text(summary: dict) -> str:
    def row(name: str, key: str) -> str:
        stats = summary.get(key) or {}
        if not stats.get("n"):
            return f"  {name}: -"
        return (
            f"  {name}: min {stats['min']} / median {stats['median']} / p95 {stats['p95']} / max {stats['max']} "
            f"(n={stats['n']})"
        )

    lines = [
        f"bench voice ({summary.get('mode')}): {summary.get('n', 0)} measured trials, "
        f"{summary.get('valid', 0)} valid, {summary.get('correct', 0)} correct, "
        f"{summary.get('incorrect', 0)} incorrect, {summary.get('errors', 0)} errors, "
        f"{summary.get('warmups_excluded', 0)} warm-ups excluded",
        row("voice end -> first change (ms)", "voice_end_to_first_change_ms"),
        row("voice end -> dispatch (ms)", "voice_end_to_dispatch_ms"),
        row("stt (ms)", "stt_ms"),
        f"  publishable: {summary.get('publishable')} (needs {summary.get('required_valid')} valid trials on a real desktop run)",
    ]
    return "\n".join(lines)


# ------------------------------------------------------------------- client
class SimulatedClient:
    """Headless loopback client double: sends fixture frames and runs the
    scroll commands the brain delivers, then sends the changed frame."""

    def __init__(self, ws, fixture: ScrollFixture, *, render_ms: float = 30.0):
        self.ws = ws
        self.fixture = fixture
        self.render_ms = float(render_ms)
        self.origin = time.monotonic()
        self.seq = 0
        self.events: list[dict] = []
        self.lines: list[str] = []
        self.created = asyncio.Event()
        self._send_lock = asyncio.Lock()
        self._tasks: set[asyncio.Task] = set()

    def now(self) -> float:
        return time.monotonic() - self.origin

    async def send(self, kind: str, **data) -> None:
        msg = json.dumps(dict(type=kind, id="evt_bench", session="", ts=self.now(), data=data))
        async with self._send_lock:
            await self.ws.send(msg)

    async def send_frame(self, jpeg: bytes | None = None) -> int:
        if jpeg is None:
            jpeg = self.fixture.render()
        self.seq += 1
        seq = self.seq
        packet = HEADER.pack(1, self.now(), seq) + jpeg
        async with self._send_lock:
            await self.ws.send(packet)
        await self.send(
            "media.frame.meta",
            seq=seq,
            width=self.fixture.width,
            height=self.fixture.height,
            display=1,
            scale=1.0,
        )
        return seq

    async def wait_created(self, timeout: float) -> None:
        async with asyncio.timeout(timeout):
            await self.created.wait()

    async def run(self) -> None:
        from websockets.exceptions import ConnectionClosed

        try:
            async for raw in self.ws:
                if not isinstance(raw, str):
                    continue
                event = json.loads(raw)
                self.events.append(event)
                kind = event.get("type")
                if kind == "session.created":
                    self.created.set()
                elif kind == "computer.commands":
                    task = asyncio.create_task(self._execute(event["data"]["cmds"]))
                    self._tasks.add(task)
                    task.add_done_callback(self._tasks.discard)
        except ConnectionClosed:
            pass

    async def _execute(self, cmds: list[dict]) -> None:
        from websockets.exceptions import ConnectionClosed

        for cmd in cmds:
            line = cmd.get("line", "")
            self.lines.append(line)
            try:
                changed = self.fixture.apply(line)
            except Exception:
                changed = False
            try:
                await self.send(
                    "computer.command.results",
                    results=[dict(cmd_id=cmd["cmd_id"], at=self.now(), ok=True, error="")],
                )
                if changed:
                    await asyncio.sleep(self.render_ms / 1000.0)
                    await self.send_frame()
            except ConnectionClosed:
                pass

    async def close_tasks(self) -> None:
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


async def _wait_value(getter, timeout: float):
    deadline = time.monotonic() + timeout
    while True:
        value = getter()
        if value is not None:
            return value
        if time.monotonic() >= deadline:
            return None
        await asyncio.sleep(0.002)


# ------------------------------------------------------------------- bench
class VoiceBench:
    """Runs the F3 voice-to-first-change trials against an in-process Hub."""

    def __init__(
        self,
        cfg: Config,
        *,
        pcm: bytes,
        rate: int,
        out_dir: Path,
        trials: int,
        warmup: int,
        stt: str,
        timeout_s: float = 10.0,
        render_ms: float = 30.0,
        mode: str = "simulated",
        log=print,
    ):
        self.cfg = cfg
        self.pcm = pcm
        self.rate = rate
        self.out_dir = Path(out_dir)
        self.trials = int(trials)
        self.warmup = int(warmup)
        self.stt = stt
        self.timeout_s = float(timeout_s)
        self.render_ms = float(render_ms)
        self.mode = mode
        self.log = log
        self.hub = None
        self.uri = ""
        self.rows: list[dict] = []
        self.summary: dict | None = None

    def _new_row(self, trial: int, warmup: bool, env: dict, notes: list[str] | None = None) -> TrialResult:
        return TrialResult(
            schema=SCHEMA,
            trial=trial,
            warmup=warmup,
            command=EXPECTED_COMMAND,
            stt=self.stt,
            stt_ms=None,
            voice_end_to_dispatch_ms=None,
            voice_end_to_first_change_ms=None,
            correct=False,
            frame_seq=None,
            frame_width=None,
            frame_height=None,
            commit=env["commit"],
            os=env["os"],
            python=env["python"],
            notes=list(notes or []),
            mode=self.mode,
            date=utc_now(),
        )

    async def _new_session(self, before: set, timeout: float):
        deadline = time.monotonic() + timeout
        while True:
            new = set(self.hub.sessions) - before
            if new:
                return next(iter(new))
            if time.monotonic() >= deadline:
                raise TimeoutError("the client did not open a session")
            await asyncio.sleep(0.002)

    async def stream_audio(self, s) -> None:
        """Inject the WAV as binary media in 40 ms blocks at real-time pace."""
        step = int(WIRE_RATE * CHUNK_S) * 2
        chunks = [self.pcm[i : i + step] for i in range(0, len(self.pcm), step)]
        start = time.monotonic()
        for i, chunk in enumerate(chunks, 1):
            s.media(HEADER.pack(2, s.clock.now(), i) + chunk)
            delay = start + i * CHUNK_S - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)

    async def _one(self, trial: int, warmup: bool, env: dict) -> TrialResult:
        from websockets.asyncio.client import connect

        notes = [SIMULATED_NOTE] if self.mode == "simulated" else []
        row = self._new_row(trial, warmup, env, notes)
        marks = VoiceBenchMarks()
        fixture = ScrollFixture()
        before = set(self.hub.sessions)
        s = None
        async with connect(self.uri, max_size=8 << 20) as ws:
            client = SimulatedClient(ws, fixture, render_ms=self.render_ms)
            reader = asyncio.create_task(client.run())
            try:
                await client.send(
                    "session.create",
                    client="bench-voice",
                    displays=[
                        dict(
                            id=1,
                            width_pt=fixture.width,
                            height_pt=fixture.height,
                            scale=1,
                            origin=[0, 0],
                        )
                    ],
                    modes=["dry-run", "background"],
                    mode="background",
                    platform=client_platform(),
                    target_app="ScrollFixture",
                )
                await client.wait_created(self.timeout_s)
                s = await self._new_session(before, self.timeout_s)
                s.voice_bench = marks
                base_jpeg = fixture.render()
                base_phase, _ = band_phase(base_jpeg)
                base_seq = await client.send_frame(base_jpeg)
                if await s.ring.wait_for(lambda f: f.seq == base_seq, self.timeout_s) is None:
                    raise TimeoutError("the session did not accept the fixture's base frame")

                await self.stream_audio(s)
                await s.receive(json.dumps({"type": "input.audio.end", "data": {}}))
                t_dispatch = await _wait_value(lambda: marks.t_dispatch, self.timeout_s)
                if t_dispatch is None:
                    row.result = "error"
                    row.notes.append("no command was dispatched before the timeout")
                    return finish_row(row, marks)

                line = marks.dispatch_line or ""
                if marks.dispatch_verb == "scroll":
                    row.dispatched = line
                parsed = parse_scroll_line(line)
                if parsed is None:
                    row.result = "incorrect"
                    row.notes.append(
                        f"unexpected command dispatched: {marks.dispatch_verb or 'unknown'}"
                        + (f" {line!r}" if marks.dispatch_verb == "scroll" else "")
                    )
                    return finish_row(row, marks)
                row.dispatched = line
                _, dy = parsed
                if dy <= 0:
                    row.result = "incorrect"
                    row.notes.append("dispatched scroll was not downward")
                    return finish_row(row, marks)

                expected = (base_phase + dy) % fixture.period
                phases: dict[int, int] = {}

                def shows_expected(frame) -> bool:
                    if frame.seq <= base_seq or frame.t < t_dispatch:
                        return False
                    if frame.seq not in phases:
                        try:
                            phases[frame.seq] = band_phase(frame.jpeg)[0]
                        except Exception:
                            return False
                    return phases[frame.seq] == expected

                frame = await s.ring.wait_for(shows_expected, self.timeout_s)
                if frame is None:
                    changed = [f for f in s.ring.latest(s.cfg.ring_size) if f.seq > base_seq and f.t >= t_dispatch]
                    row.result = "error"
                    row.notes.append(
                        "fixture changed to an unexpected position"
                        if changed
                        else "fixture did not show the expected change"
                    )
                    return finish_row(row, marks)
                row.frame_seq = frame.seq
                row.frame_width = frame.width
                row.frame_height = frame.height
                row.result = "correct"
                return finish_row(row, marks, frame)
            finally:
                reader.cancel()
                await asyncio.gather(reader, return_exceptions=True)
                await client.close_tasks()
                if s is not None:
                    s.voice_bench = None  # detach before the hub closes the session

    async def run(self) -> list[dict]:
        from websockets.asyncio.server import serve

        from .server import Hub

        self.out_dir.mkdir(parents=True, exist_ok=True)
        env = environment()
        jsonl_path = self.out_dir / "voice.jsonl"
        self.hub = Hub(self.cfg)
        server = await serve(self.hub.websocket, "127.0.0.1", 0, max_size=8 << 20, origins=[None])
        try:
            port = server.sockets[0].getsockname()[1]
            self.uri = f"ws://127.0.0.1:{port}/v1/session"
            with jsonl_path.open("w", encoding="utf-8") as fh:
                for trial in range(1, self.warmup + self.trials + 1):
                    warmup = trial <= self.warmup
                    try:
                        row = await self._one(trial, warmup, env)
                    except Exception as exc:
                        row = self._new_row(
                            trial,
                            warmup,
                            env,
                            [SIMULATED_NOTE] if self.mode == "simulated" else [],
                        )
                        row.result = "error"
                        row.notes.append(f"trial failed: {type(exc).__name__}: {exc}"[:200])
                    data = asdict(row)
                    self.rows.append(data)
                    fh.write(json.dumps(data, ensure_ascii=False) + "\n")
                    fh.flush()
                    self.log(
                        f"trial {trial} {'warmup' if warmup else 'measured'}: {data['result']} "
                        f"end->change {data['voice_end_to_first_change_ms']} ms "
                        f"end->dispatch {data['voice_end_to_dispatch_ms']} ms stt {data['stt_ms']} ms"
                    )
        finally:
            server.close()
            await server.wait_closed()
        self.summary = summarize(self.rows, mode=self.mode, stt=self.stt, env=env, date=utc_now())
        (self.out_dir / "summary.json").write_text(json.dumps(self.summary, indent=1), encoding="utf-8")
        return self.rows


# --------------------------------------------------------------------- CLI
def bench_voice(args, cfg: Config) -> int:
    """`freefall bench voice`: deterministic self-check here; the real desktop
    run (desktop fixture + headless capture client + local Whisper) is not
    available in this build and refuses with code 2 instead of faking one."""
    trials = int(getattr(args, "trials", 20) or 0)
    warmup = int(getattr(args, "warmup", 1) if getattr(args, "warmup", 1) is not None else 0)
    if trials < 1:
        print("bench voice: --trials must be at least 1", file=sys.stderr)
        return 2
    if warmup < 0:
        print("bench voice: --warmup must be 0 or more", file=sys.stderr)
        return 2
    if not getattr(args, "simulated", False):
        print(
            "bench voice: the real desktop run is not available in this build: it needs a desktop fixture "
            "window with observable scroll, a headless client that captures and drives it, and a local "
            "Whisper server. No measurement was taken. Run with --simulated for the deterministic harness "
            "self-check (not a measurement).",
            file=sys.stderr,
        )
        return 2
    stt = getattr(args, "stt", None) or "fake:scroll down"
    if not stt.startswith("fake:"):
        print(
            "bench voice --simulated only uses the fake speech-to-text (--stt fake:<text> or omit it); "
            "no network or model is used",
            file=sys.stderr,
        )
        return 2
    decider = getattr(args, "decider", None)
    if decider and decider != "local" and not decider.startswith("fake"):
        print("bench voice needs a local or fake decider (--decider local|fake)", file=sys.stderr)
        return 2
    cfg = copy.copy(cfg)
    cfg.provider = "fake:bench"
    cfg.decider = decider or "local"
    cfg.stt = stt
    cfg.grounder = ""
    cfg.log_sessions = False
    cfg.experience_enabled = False
    out = Path(getattr(args, "out", None) or tempfile.mkdtemp(prefix="freefall-bench-voice-"))
    out.mkdir(parents=True, exist_ok=True)
    wav_arg = getattr(args, "wav", None)
    if wav_arg:
        wav = Path(wav_arg)
        if not wav.is_file():
            print(f"bench voice: missing WAV file: {wav}", file=sys.stderr)
            return 2
    else:
        wav = synthetic_wav(out / "synthetic-scroll.wav")
    try:
        pcm, _ = read_wav(wav)
    except Exception as exc:
        print(f"bench voice: cannot read WAV: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    if not pcm:
        print("bench voice: the WAV has no audio", file=sys.stderr)
        return 2
    timeout_s = float(getattr(args, "timeout", None) or 10.0)
    harness = VoiceBench(
        cfg,
        pcm=pcm,
        rate=WIRE_RATE,
        out_dir=out,
        trials=trials,
        warmup=warmup,
        stt=stt,
        timeout_s=timeout_s,
        mode="simulated",
    )
    rows = asyncio.run(harness.run())
    summary = harness.summary or {}
    print(summary_text(summary))
    if summary.get("mode") == "simulated":
        print(
            "note: simulated harness self-check: these numbers are not a latency measurement and cannot be published."
        )
    elif summary.get("valid", 0) < REQUIRED_VALID:
        print(
            f"note: not publishable: {summary.get('valid', 0)} valid non-warmup trials; "
            f"the published measurement requires at least {REQUIRED_VALID}."
        )
    print(f"raw: {out / 'voice.jsonl'}  summary: {out / 'summary.json'}")
    measured = [r for r in rows if not r["warmup"]]
    return 0 if measured and all(r["correct"] for r in measured) else 1
