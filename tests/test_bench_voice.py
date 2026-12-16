"""Faro F3 deterministic harness: voice -> first visible change after a local scroll.

Everything here runs offline: a synthetic WAV through the real session wire,
the fake speech-to-text, a local decider, and the synthetic colour-band
fixture (no screen, microphone, model, key or outside network).
"""

from __future__ import annotations

import asyncio
import getpass
import json
import platform
import time

import pytest

from freefall import bench_voice as bv
from freefall.cli import build_parser
from freefall.config import Config

from brain_host import as_brain_host
from test_voice_local import offline  # noqa: F401  (fixture: blocks non-loopback network)

CHUNK_40MS = b"\x00\x10" * 960  # 40 ms at 24 kHz, voiced
SILENCE_40MS = b"\0\0" * 960


def local_cfg(**kw):
    values = dict(
        provider="fake:bench",
        decider="local",
        stt="fake:scroll down",
        stt_language="en",
        max_seconds=10,
        log_sessions=False,
        experience_enabled=False,
    )
    values.update(kw)
    return Config(**values)


def voice_args(tmp_path, *extra, trials="1", warmup="0", timeout="10"):
    return build_parser().parse_args(
        [
            "bench",
            "voice",
            "--simulated",
            "--trials",
            trials,
            "--warmup",
            warmup,
            "--out",
            str(tmp_path),
            "--timeout",
            timeout,
            *extra,
        ]
    )


def make_row(**kw):
    base = dict(
        schema=bv.SCHEMA,
        trial=1,
        warmup=False,
        command=bv.EXPECTED_COMMAND,
        stt="fake:scroll down",
        stt_ms=None,
        voice_end_to_dispatch_ms=None,
        voice_end_to_first_change_ms=None,
        correct=False,
        frame_seq=None,
        frame_width=None,
        frame_height=None,
        commit="c",
        os="o",
        python="p",
        notes=[],
    )
    base.update(kw)
    return bv.TrialResult(**base)


# ------------------------------------------------------------------ CLI
def test_cli_exposes_bench_voice_and_keeps_capture_and_live():
    parser = build_parser()
    assert parser.parse_args(["bench"]).target == "capture"
    live = parser.parse_args(["bench", "live", "--runs", "2"])
    assert live.target == "live" and live.runs == 2
    args = parser.parse_args(
        [
            "bench",
            "voice",
            "--simulated",
            "--trials",
            "3",
            "--warmup",
            "0",
            "--wav",
            "x.wav",
            "--stt",
            "fake:scroll down",
            "--out",
            "out",
        ]
    )
    assert args.target == "voice"
    assert (args.trials, args.warmup, args.simulated) == (3, 0, True)
    assert (args.wav, args.stt, args.out) == ("x.wav", "fake:scroll down", "out")


def test_bench_voice_help_lists_the_documented_flags(capsys):
    parser = build_parser()
    with pytest.raises(SystemExit) as exc:
        parser.parse_args(["bench", "voice", "--help"])
    assert exc.value.code == 0
    text = capsys.readouterr().out
    for flag in ("--wav", "--stt", "--trials", "--warmup", "--out", "--simulated"):
        assert flag in text, flag


def test_bench_voice_usage_errors_and_blocked_real_run(tmp_path, capsys):
    def call(**kw):
        values = dict(
            simulated=True,
            trials=1,
            warmup=0,
            wav=None,
            stt=None,
            out=str(tmp_path),
            decider=None,
            timeout=1.0,
        )
        values.update(kw)
        return bv.bench_voice(type("Args", (), values)(), local_cfg())

    assert call(trials=0) == 2
    assert "--trials" in capsys.readouterr().err
    assert call(warmup=-1) == 2
    assert "--warmup" in capsys.readouterr().err
    assert call(simulated=False) == 2
    err = capsys.readouterr().err
    assert "no measurement was taken" in err.lower()
    assert call(stt="whisper-local") == 2
    assert "fake speech-to-text" in capsys.readouterr().err
    assert call(decider="openai:gpt-6-luna") == 2
    assert "decider" in capsys.readouterr().err
    assert call(wav=str(tmp_path / "missing.wav")) == 2
    assert "missing WAV" in capsys.readouterr().err
    assert not (tmp_path / "voice.jsonl").exists()
    assert not (tmp_path / "summary.json").exists()


# --------------------------------------------------------------- clocks / marks
def test_t0_is_recorded_as_each_voiced_block_arrives_not_estimated_later():
    marks = bv.VoiceBenchMarks()
    marks.audio_chunk(SILENCE_40MS, 1.0)
    marks.audio_chunk(CHUNK_40MS, 1.04)
    marks.audio_chunk(SILENCE_40MS, 1.08)
    marks.audio_chunk(CHUNK_40MS, 1.12)
    marks.audio_chunk(SILENCE_40MS, 1.16)
    assert marks.chunks == 5 and marks.voiced_chunks == 2
    assert marks.t0 == pytest.approx(1.16)  # last voiced block: arrived 1.12, lasts 40 ms
    marks.audio_end(1.2)
    assert marks.t_audio_end == pytest.approx(1.2)
    assert marks.t0 == pytest.approx(1.16)  # the release does not move T0
    marks.stt_done(25.04, source="full")
    assert (marks.stt_ms, marks.stt_source) == (25.0, "full")
    marks.dispatched("scroll", "scroll 160 100 0 360", 1.26)
    timings = marks.timings(1.31)
    assert timings == {
        "stt_ms": 25.0,
        "stt_source": "full",
        "voice_end_to_dispatch_ms": 100.0,
        "voice_end_to_first_change_ms": 150.0,
        "partial_intent": False,
    }
    # Only the first command is the measured dispatch.
    marks.dispatched("press", "press return", 1.4)
    assert marks.dispatch_count == 2 and marks.t_dispatch == pytest.approx(1.26)


def test_silence_has_no_t0_and_no_timing():
    marks = bv.VoiceBenchMarks()
    marks.audio_chunk(SILENCE_40MS, 2.0)
    marks.audio_end(3.0)
    marks.stt_done(0.0, source="silence")
    assert marks.t0 is None
    assert marks.timings(3.5) == {
        "stt_ms": 0.0,
        "stt_source": "silence",
        "voice_end_to_dispatch_ms": None,
        "voice_end_to_first_change_ms": None,
        "partial_intent": False,
    }


def test_partial_intent_keeps_the_real_time_and_is_labelled():
    marks = bv.VoiceBenchMarks()
    marks.audio_chunk(CHUNK_40MS, 1.0)  # T0 so far: 1.04
    marks.dispatched("scroll", "scroll 160 100 0 360", 1.02)  # fired while the speaker went on
    marks.audio_chunk(CHUNK_40MS, 1.05)  # T0 becomes 1.09
    marks.audio_end(1.2)
    marks.stt_done(5.0, source="full")
    assert marks.partial_intent is True
    row = bv.finish_row(make_row(result="correct"), marks, type("Frame", (), {"t": 1.2})())
    assert row.partial_intent is True
    assert row.voice_end_to_dispatch_ms == -70.0  # real value, not hidden or clipped at zero
    assert row.voice_end_to_first_change_ms == 110.0
    assert any("partial intent" in note for note in row.notes)
    assert row.correct is True and row.valid is True

    normal = bv.VoiceBenchMarks()
    normal.audio_chunk(CHUNK_40MS, 1.0)
    normal.audio_end(1.1)
    normal.dispatched("scroll", "scroll 160 100 0 360", 1.2)
    assert normal.partial_intent is False


def test_missing_timings_are_not_valid_and_the_fixture_failure_is_counted():
    marks = bv.VoiceBenchMarks()
    marks.audio_chunk(CHUNK_40MS, 1.0)
    marks.audio_end(1.1)
    marks.dispatched("scroll", "scroll 160 100 0 360", 1.2)
    marks.stt_done(5.0, source="full")
    row = bv.finish_row(make_row(result="error"), marks)
    assert row.correct is False and row.valid is False
    assert row.voice_end_to_first_change_ms is None
    assert row.voice_end_to_dispatch_ms == 160.0


# ------------------------------------------------------------ fixture / audio
@pytest.mark.parametrize("band", [12, 24, 40])
def test_fixture_bands_change_on_downward_scroll_and_read_back_exactly(band):
    fx = bv.ScrollFixture(band=band)
    base_phase, base_mismatches = bv.band_phase(fx.render(), band=band)
    assert base_phase == 0
    assert base_mismatches <= 2
    assert fx.apply("scroll 160 100 0 360") is True
    assert fx.offset == 360
    phase, mismatches = bv.band_phase(fx.render(), band=band)
    assert phase == 360 % fx.period
    assert mismatches <= 2
    # Going up at the top does not move the fixture; other commands do not either.
    top = bv.ScrollFixture(band=band)
    assert top.apply("scroll 160 100 0 -360") is False and top.offset == 0
    assert top.apply("press return") is False
    assert bv.parse_scroll_line("scroll 160 100 0 360") == (0, 360)
    assert bv.parse_scroll_line("press return") is None


def test_synthetic_wav_is_local_voiced_and_long_enough_for_the_fake_stt(tmp_path):
    path = bv.synthetic_wav(tmp_path / "scroll.wav")
    pcm, rate = bv.read_wav(path)
    assert rate == bv.WIRE_RATE
    assert 0.8 <= len(pcm) / 2 / rate <= 1.0
    assert bv.has_voice(pcm, rate)
    assert bv.has_voice(CHUNK_40MS)
    assert not bv.has_voice(SILENCE_40MS)
    # FakeSTT grows its transcript with duration; two words need this much audio.
    assert len(pcm) / 2 / rate >= 2 / 3


def test_early_transcriber_reports_its_own_stt_duration(monkeypatch):
    from freefall.audio.early import EarlyTranscriber

    class SlowSTT:
        name = "slow"
        calls = 0
        elapsed_ms = 0.0

        async def transcribe(self, pcm, rate):
            SlowSTT.calls += 1
            t0 = time.perf_counter()
            await asyncio.sleep(0.03)
            SlowSTT.elapsed_ms = (time.perf_counter() - t0) * 1000
            return "scroll down"

    async def run():
        early = EarlyTranscriber(SlowSTT(), bv.WIRE_RATE)
        audio = bytearray()
        for _ in range(8):
            audio += CHUNK_40MS
            early.feed(CHUNK_40MS, audio)
        for _ in range(12):
            audio += SILENCE_40MS
            early.feed(SILENCE_40MS, audio)
        return await early.take(), early.stats

    text, stats = asyncio.run(run())
    assert text == "scroll down"
    assert SlowSTT.calls == 1
    assert stats.used == 1
    assert SlowSTT.elapsed_ms > 0
    assert abs(stats.last_ms - SlowSTT.elapsed_ms) < 5.0


# --------------------------------------------------------------- summary
def test_summary_excludes_warmups_counts_failures_and_stats_only_valid_trials():
    rows = [
        dict(
            warmup=True,
            valid=True,
            correct=True,
            result="correct",
            voice_end_to_first_change_ms=999.0,
            voice_end_to_dispatch_ms=900.0,
            stt_ms=800.0,
        ),
        dict(
            warmup=False,
            valid=True,
            correct=True,
            result="correct",
            voice_end_to_first_change_ms=300.0,
            voice_end_to_dispatch_ms=200.0,
            stt_ms=100.0,
        ),
        dict(
            warmup=False,
            valid=True,
            correct=True,
            result="correct",
            voice_end_to_first_change_ms=100.0,
            voice_end_to_dispatch_ms=50.0,
            stt_ms=25.0,
        ),
        dict(
            warmup=False,
            valid=False,
            correct=False,
            result="incorrect",
            voice_end_to_first_change_ms=None,
            voice_end_to_dispatch_ms=40.0,
            stt_ms=10.0,
        ),
        dict(
            warmup=False,
            valid=False,
            correct=False,
            result="error",
            voice_end_to_first_change_ms=None,
            voice_end_to_dispatch_ms=None,
            stt_ms=10.0,
        ),
    ]
    env = {"commit": "c", "os": "o", "python": "p"}
    summary = bv.summarize(rows, mode="simulated", stt="fake:scroll down", env=env, date="d")
    assert summary["trials"] == 5
    assert summary["warmups_excluded"] == 1 and summary["n"] == 4
    assert (summary["valid"], summary["correct"], summary["incorrect"], summary["errors"]) == (2, 2, 1, 1)
    assert summary["voice_end_to_first_change_ms"] == {
        "n": 2,
        "min": 100.0,
        "median": 200.0,
        "max": 300.0,
        "p95": 300.0,
    }
    assert summary["voice_end_to_dispatch_ms"]["median"] == 125.0
    assert summary["stt_ms"]["min"] == 25.0
    assert summary["publishable"] is False
    assert summary["notes"] == [bv.SIMULATED_NOTE]

    twenty = [
        dict(
            warmup=False,
            valid=True,
            correct=True,
            result="correct",
            voice_end_to_first_change_ms=float(i),
            voice_end_to_dispatch_ms=float(i),
            stt_ms=1.0,
        )
        for i in range(1, 21)
    ]
    desktop = bv.summarize(twenty, mode="desktop", stt="whisper-local", env=env, date="d")
    assert desktop["valid"] == 20 and desktop["publishable"] is True
    assert desktop["voice_end_to_first_change_ms"]["p95"] == 19.0
    simulated = bv.summarize(twenty, mode="simulated", stt="fake:scroll down", env=env, date="d")
    assert simulated["publishable"] is False  # simulated self-checks never publish


def test_summary_text_reports_no_stats_without_valid_trials():
    summary = bv.summarize(
        [dict(warmup=False, valid=False, correct=False, result="error")],
        mode="simulated",
        stt="fake:scroll down",
        env={"commit": "c", "os": "o", "python": "p"},
        date="d",
    )
    text = bv.summary_text(summary)
    assert "0 valid" in text and "voice end -> first change (ms): -" in text
    assert "publishable: False" in text


# ------------------------------------------------------------- end to end
def test_simulated_cli_writes_jsonl_and_summary_without_private_data(offline, tmp_path, capsys, monkeypatch):  # noqa: F811
    as_brain_host(monkeypatch, bv.client_platform())
    args = voice_args(tmp_path, trials="2", warmup="1")
    assert bv.bench_voice(args, local_cfg()) == 0
    out = capsys.readouterr().out
    assert "simulated harness self-check" in out
    raw = (tmp_path / "voice.jsonl").read_text(encoding="utf-8")
    rows = [json.loads(line) for line in raw.splitlines() if line.strip()]
    assert len(rows) == 3
    assert [row["trial"] for row in rows] == [1, 2, 3]
    assert [row["warmup"] for row in rows] == [True, False, False]
    for row in rows:
        assert set(bv.REQUIRED_FIELDS) <= set(row)
        assert row["schema"] == bv.SCHEMA
        assert row["command"] == "scroll_down" and row["stt"] == "fake:scroll down"
        assert row["stt_ms"] is not None and row["stt_ms"] >= 0
        assert row["voice_end_to_dispatch_ms"] >= 0
        assert row["voice_end_to_first_change_ms"] >= row["voice_end_to_dispatch_ms"]
        assert row["correct"] is True and row["valid"] is True and row["result"] == "correct"
        assert row["partial_intent"] is False
        assert (row["frame_seq"], row["frame_width"], row["frame_height"]) == (2, 320, 200)
        assert row["commit"] and row["os"] and row["python"] and row["date"]
        assert bv.SIMULATED_NOTE in row["notes"]
        assert row["dispatched"] == "scroll 160 100 0 360"

    summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assert summary["mode"] == "simulated" and summary["publishable"] is False
    assert (summary["trials"], summary["warmups_excluded"], summary["n"]) == (3, 1, 2)
    assert (summary["valid"], summary["correct"], summary["incorrect"], summary["errors"]) == (2, 2, 0, 0)
    assert summary["voice_end_to_first_change_ms"]["n"] == 2
    stats = summary["voice_end_to_first_change_ms"]
    assert stats["min"] <= stats["median"] <= stats["max"] and stats["p95"] == stats["max"]
    assert summary["voice_end_to_dispatch_ms"]["n"] == 2 and summary["stt_ms"]["n"] == 2

    # No host name, user, keys, screen text, images or local paths in the raw data.
    for private in (platform.node(), getpass.getuser(), str(tmp_path), "data:image", "base64", "OPENAI_API_KEY"):
        if private:
            assert private not in raw, private


def test_voice_route_runs_the_same_without_a_benchmark_attached(offline, tmp_path, monkeypatch):  # noqa: F811
    as_brain_host(monkeypatch, bv.client_platform())

    async def run():
        from websockets.asyncio.client import connect
        from websockets.asyncio.server import serve

        from freefall.server import Hub

        pcm, _ = bv.read_wav(bv.synthetic_wav(tmp_path / "scroll.wav"))
        hub = Hub(local_cfg())
        harness = bv.VoiceBench(
            local_cfg(),
            pcm=pcm,
            rate=bv.WIRE_RATE,
            out_dir=tmp_path,
            trials=1,
            warmup=0,
            stt="fake:scroll down",
        )
        fixture = bv.ScrollFixture()
        async with serve(hub.websocket, "127.0.0.1", 0, max_size=8 << 20, origins=[None]) as server:
            port = server.sockets[0].getsockname()[1]
            async with connect(f"ws://127.0.0.1:{port}/v1/session", max_size=8 << 20) as ws:
                client = bv.SimulatedClient(ws, fixture)
                reader = asyncio.create_task(client.run())
                try:
                    await client.send(
                        "session.create",
                        client="bench-voice",
                        displays=[dict(id=1, width_pt=320, height_pt=200, scale=1, origin=[0, 0])],
                        modes=["dry-run", "background"],
                        mode="background",
                        platform=bv.client_platform(),
                        target_app="ScrollFixture",
                    )
                    await client.wait_created(5)
                    deadline = time.monotonic() + 5
                    while not hub.sessions:
                        assert time.monotonic() < deadline
                        await asyncio.sleep(0.005)
                    s = next(iter(hub.sessions))
                    assert s.voice_bench is None  # no benchmark attached: every hook is skipped
                    await client.send_frame(fixture.render())
                    assert await s.ring.wait_first(5) is not None
                    await harness.stream_audio(s)
                    await s.receive(json.dumps({"type": "input.audio.end", "data": {}}))
                    async with asyncio.timeout(5):
                        while not client.lines:
                            await asyncio.sleep(0.005)
                    assert client.lines == ["scroll 160 100 0 360"]
                    assert fixture.offset == 360
                    assert s.voice_bench is None
                    assert not any(
                        "bench" in str(event.get("type", "")) or "voice_end" in str(event.get("type", ""))
                        for event in client.events
                    )
                finally:
                    reader.cancel()
                    await asyncio.gather(reader, return_exceptions=True)
                    await client.close_tasks()
                    if hub.sessions:
                        await next(iter(hub.sessions)).stop(False)

    asyncio.run(run())


def test_stt_duration_is_measured_through_the_session_hook(offline, tmp_path, monkeypatch, capsys):  # noqa: F811
    as_brain_host(monkeypatch, bv.client_platform())

    class SlowSTT:
        name = "fake"
        elapsed_ms = 0.0

        async def transcribe(self, pcm, rate):
            t0 = time.perf_counter()
            await asyncio.sleep(0.03)
            SlowSTT.elapsed_ms = (time.perf_counter() - t0) * 1000
            return "scroll down"

    monkeypatch.setattr("freefall.server.session.make_stt", lambda spec, cfg: SlowSTT())
    args = voice_args(tmp_path)
    assert bv.bench_voice(args, local_cfg()) == 0
    capsys.readouterr()
    row = json.loads((tmp_path / "voice.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert row["result"] == "correct" and row["valid"] is True
    assert row["stt_source"] == "full"
    assert SlowSTT.elapsed_ms > 0
    assert abs(row["stt_ms"] - SlowSTT.elapsed_ms) < 5.0
    assert row["voice_end_to_dispatch_ms"] >= row["stt_ms"]
