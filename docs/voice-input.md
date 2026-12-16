# Voice input in the Rust clients

The shared audio seam and `--voice` come from upstream #558; the Linux
capture comes from #559. The macOS app keeps its own push-to-talk. The
Windows client has no microphone capture yet: `RunHooks.voice` is `None`
there and `--voice` exits with "this client cannot record the microphone
yet; use --text". That gap is deliberate, not a TTS-only Windows gate.

## Wire format and limits

- PCM16, 24 kHz, mono, little endian, sent as media kind 2 (`audio_in`) in
  40 ms chunks (960 samples, 1920 bytes). Audio has its own sequence
  counter; screen frames keep theirs.
- A recording is capped at 120 s (`MAX_SECONDS`), the brain's `MAX_TALK_S`.
  At the cap the recording stops and is sent.
- The microphone is closed on every way out: sent, Esc twice, a source that
  ends, an error, or the 120 s cap. After Esc twice no more audio and no
  `input.audio.end` are sent. Nothing is recorded before a request starts.
- `--text` and `--voice` are mutually exclusive; a plain run without either
  is a connection check and opens no microphone.

## Activation model

The Rust core does not implement a push-to-talk hotkey (that remains the
Faro F5/F6 proposal). `--voice` is a recording mode:

1. The Linux client finds `pw-record` (PipeWire), else `parecord`
   (PulseAudio or pipewire-pulse), before sharing anything; if neither is
   installed it reports that and records nothing. No crate is added: the
   tool is a child process writing raw s16le to stdout.
2. After `session.created` and the disclosure line, the runner starts the
   microphone. On Linux the user ends the recording with Enter (or closing
   stdin); the runner then sends the remaining chunk and
   `input.audio.end`.
3. Esc twice drops the recording (the child is killed, no
   `input.audio.end`) and stops the session.
4. The source ending (no more input, a failed tool with no audio) and the
   120 s cap also end the recording and send `input.audio.end`.

The fake backend (`--fake --voice`) plays 1.5 s of a synthesized 48 kHz
stereo tone so conversion, chunking and the end event are covered without
hardware. CI uses only fakes and synthesized PCM; it never opens a real
microphone.

## `input.audio.end` and the optional pointer

`protocol/freefall-protocol.v1.json` defines `InputAudioEnd`:
`additionalProperties: false`, with an optional `pointer` (`x`, `y`) that
uses the same `$defs/Pointer` shape as `client.state.pointer`. Both `{}` and
`{"pointer": {"x": 600, "y": 400}}` are valid v1; clients that sent `{}`
before still validate.

The macOS app sends the pointer at release, as it always did, and the brain
reads it for instant commands. The Rust clients do not track the OS pointer
(they never send `client.state`), so the core sends `{}` and leaves the
pointer for a later adjustment; a spoken instant command that needs a point
gets the brain's ordinary missing-pointer error. Both cases are covered by
the Python protocol/session tests and the Rust protocol/spec tests; the
Swift decoder covers both examples.

## Decision on upstream #200

#200 ("handle empty and overlapping input.audio.end gracefully") is **not**
integrated. It was written against an older brain where both cases raised
`ValueError`. The integrated upstream 9f629e4 already handles them with
explicit, tested outcomes: an empty end emits `error` code `audio_empty`
("No audio: hold the talk keys") and tells the client the session is still
usable; an end while the previous transcription runs emits `audio_busy`,
drops the new audio and never concatenates it
(`tests/test_issue264_ptt.py`). #200 would replace those with an Idle label
and cancel the in-flight transcription, reverting current upstream
behaviour and its tests. The decision is therefore to keep upstream as-is
and record #200 as superseded, not as an outstanding fix.
