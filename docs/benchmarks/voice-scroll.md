# Voice to first visible change (Faro F3 harness)

Status (16 December 2026): the deterministic part of the F3 harness is
implemented and tested. **No real measurement has been taken or published.**
The real run needs a desktop fixture window with observable scroll, a headless
client that captures and drives it, and a local Whisper server; that
environment is not available on the integration host. `freefall bench voice`
without `--simulated` refuses to run with exit code 2 instead of producing
numbers from a fake. This page therefore reports no latency figures.

## Clocks and what is reported

All clocks use the session's monotonic clock:

- **T0 (end of voice):** the end of the last voiced block of the clip. It is
  recorded as each binary media block arrives in `Session.media` (ingest time
  plus the block's duration), never estimated from the WAV afterwards.
- **T_dispatch:** the scroll line is handed to the client (or to the local
  executor) in `WireSink.execute`.
- **T_first_change:** the first frame delivered after T_dispatch whose fixture
  colour bands are at the position the scroll should produce, compared with
  the base frame.
- **Published latency:** `voice_end_to_first_change_ms = T_first_change - T0`.
  `voice_end_to_dispatch_ms = T_dispatch - T0` and `stt_ms` are reported
  separately.
- **Correctness:** `correct` is true only when the expected downward scroll
  was dispatched and executed and the fixture showed the expected change in
  the right direction. A wrong recognizer result and a fixture that does not
  change count and are reported; they are not averaged as valid trials.
- **Partial intent:** the push-to-talk session path does not plan anything
  before `input.audio.end` (early transcription only transcribes), so it does
  not dispatch before T0. If a pipeline or a future path does, the trial keeps
  its real dispatch time (possibly negative), sets `partial_intent` and adds
  a note; it is never hidden or discarded.

## Command

`freefall bench voice` is a target of the existing `bench` command; `capture`
and `live` are unchanged.

```sh
# Deterministic self-check: no screen, microphone, model or network.
freefall bench voice --simulated --trials 3 --warmup 1 --out runs/bench
```

The intended real run, once the desktop fixture/client and local Whisper are
available (currently refused by this build):

```sh
freefall bench voice --stt whisper-local --trials 20 --wav scroll.wav --out runs/bench
```

Flags:

| Flag | Meaning |
|---|---|
| `--wav PATH` | PCM16 mono WAV of the spoken scroll command. Without it, `--simulated` generates a local synthetic WAV (a tone with voice energy plus silence); a real run needs a real clip or a system voice, never the network. |
| `--stt SPEC` | Speech-to-text spec. A real run must use local speech-to-text (`whisper-local` or a local speech model); `--simulated` uses `fake:scroll down` by default and only accepts `fake:`. |
| `--trials N` | Measured trials, warm-ups excluded. Must be at least 1; the published measurement needs at least 20 valid trials. |
| `--warmup N` | Warm-up trials before the measured ones (default 1), recorded with `warmup: true` and excluded from the summary. |
| `--out DIR` | Output directory: `voice.jsonl` (one object per trial) and `summary.json`. Default: a temporary directory. |
| `--simulated` | Run the deterministic harness self-check: synthetic fixture, synthetic WAV and fake STT. Its output is never publishable. |
| `--decider SPEC` | `local` or a `fake:` decider (default `local` in the harness). No provider is built or called. |
| `--timeout S` | Per-trial wait limit. |

`--simulated` exits 0 only when every measured trial is correct; errors and
usage problems return non-zero. A run without `--simulated` prints the missing
desktop prerequisites and returns 2 without writing results. Simulated rows
carry a note saying they are a self-check, and their summary has
`"publishable": false`.

## Raw output

`voice.jsonl` has one JSON object per trial. Required fields:

| Field | Meaning |
|---|---|
| `schema` | Format version (1). |
| `trial` | Trial number, 1-based across warm-ups and measured trials. |
| `warmup` | `true` for a warm-up trial. |
| `command` | The expected command, `scroll_down`. |
| `stt` | Speech-to-text spec used. |
| `stt_ms` | Speech-to-text duration in ms, measured around the transcription call (or the early transcription's own duration). |
| `voice_end_to_dispatch_ms` | T_dispatch - T0 in ms. |
| `voice_end_to_first_change_ms` | T_first_change - T0 in ms. |
| `correct` | Expected scroll executed and fixture changed in the right direction. |
| `frame_seq`, `frame_width`, `frame_height` | The first-change frame, or `null` when there was none. |
| `commit`, `os`, `python` | Tree commit, operating system and Python version. |
| `notes` | Human-readable notes, including the simulated self-check note and any partial-intent flag. |

Extra fields: `mode` (`simulated`; `desktop` is reserved for the real run),
`date` (UTC ISO time), `result` (`correct`, `incorrect` or `error`), `valid`
(complete successful trial), `partial_intent`, `stt_source`
(`full`, `early` or `silence`) and `dispatched` (the scroll line, shown only
for a scroll command). The raw data never includes the host name, user name,
keys, images, screen text, audio or local paths.

`summary.json` excludes warm-ups from all counts and statistics. It reports
`trials` (all rows), `warmups_excluded`, `n` (measured rows), `valid`,
`correct`, `incorrect`, `errors`, `required_valid` (20), `publishable`, and
for `voice_end_to_first_change_ms`, `voice_end_to_dispatch_ms` and `stt_ms` a
block `{n, min, median, max, p95}` over valid trials. Percentiles use the
nearest-rank 95th percentile of `bench_live.p95`; with fewer than 20 samples
that is the slowest one. `publishable` is true only for a `desktop` run with
at least 20 valid trials; a simulated run is never publishable.

## Method of the deterministic harness

1. A `Hub` and `Session` run in this process. A simulated headless client
   connects over loopback WebSocket, creates a `background` session and sends
   the fixture's base frame.
2. The WAV is injected directly into the session as binary media kind 2
   (PCM16 24 kHz mono, 40 ms chunks at real-time pace), followed by
   `input.audio.end`; the client needs no microphone.
3. Speech-to-text is the fake recognizer; the decider is local; the provider
   is `fake:bench` and is never called. No key or network is used.
4. The deterministic fixture is a 320x200 synthetic window of four colour
   bands (24 px each). Its scroll offset moves the bands up for a positive
   `scroll ... dy`; the band phase is read back from the centre column of
   each JPEG frame. The client executes the delivered scroll, acknowledges
   it and, after the configured render delay (30 ms in the harness), sends
   the changed frame. The first frame after T_dispatch with the expected band
   position is T_first_change.
5. Instrumentation is inert unless the harness attaches
   `session.voice_bench` (`bench_voice.VoiceBenchMarks`): the hooks in
   `Session.media`, `input.audio.end` and `Session.listen`,
   `EarlyTranscriber`'s own STT timing and `WireSink.execute` are skipped in
   normal sessions. No protocol event is added or changed.

Tests: `tests/test_bench_voice.py` covers the CLI and help, usage errors,
the clock and partial-intent marks, the synthetic fixture and WAV, summary
statistics and warm-up exclusion, the full simulated path with JSONL/summary
validation and privacy checks, the unchanged route without a benchmark
attached, and STT timing. They use no screen, microphone, key or network
outside loopback. Run:

```sh
python -m pytest -p no:cacheprovider tests/test_bench_voice.py
python -m ruff check src tests
```

## Limits (read before publishing any figure)

- **No real run yet.** The real F3 measurement, raw JSONL and any latency
  table remain pending (T3 of the F3 sprint); none of the simulated output
  here is a measurement. If the needed environment is still missing, the gate
  stays blocked and no number is published.
- A real run must use synthetic or recorded speech through a desktop fixture
  window, a headless capture client, local Whisper with the server's warm or
  cold state declared, no provider network latency, one machine and one
  fixture, and no microphone unless explicitly reported as another row. It is
  not comparable to Skydive, OpenAI or OpenSky without a common method.
- The simulated harness measures only the in-process pipeline with its
  stand-ins (zero-latency fake STT, 30 ms fixture render delay); it does not
  measure real capture, OS input, Whisper or a model provider.
- Only a run whose rows and summary pass the field and privacy checks above
  may be cited; publish the raw JSONL with the summary and the platform,
  Python/Whisper versions and commit.
