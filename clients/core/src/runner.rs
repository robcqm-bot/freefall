//! The command line both client binaries share.
//!
//! ```text
//! freefall-windows --fake [--brain ws://127.0.0.1:8765/v1/session] [--text "..." | --voice]
//!                  [--mode dry-run|background|drive] [--private NAME] [--seconds N]
//!                  [--tts system|off]
//! ```
//!
//! Dry-run is the default. `--fake` uses the fake backends (fixture frame,
//! scripted accessibility tree, input recorder, a synthesized tone as the
//! microphone): nothing on this machine is captured or touched. Without
//! `--fake` the OS backends are used once they exist. A headless client
//! denies every confirmation.
//! Spoken replies are off by default; only `--tts system` turns them on.
//!
//! `--voice` records the request instead of taking it as text: the
//! microphone the OS crate passes in [`RunHooks::voice`] runs until the user
//! ends the recording, the source ends or the brain's limit
//! ([`audio::MAX_SECONDS`]) is reached; then `input.audio.end` and the brain
//! transcribes it and starts the task. Esc twice while recording drops the
//! recording (no `input.audio.end`) and stops everything.

use std::time::{Duration, Instant};

use crate::audio::{self, Mic, Recorder};
use crate::backend::{Backends, Speech};
use crate::fakes;
use crate::privacy::{CaptureScope, TargetBinding, private_display};
use crate::protocol::{BrainEvent, DEFAULT_BRAIN_URL, Mode};
use crate::session::{Client, ClientConfig, UserMonitor};
use crate::transport::{Transport, WsTransport};

/// `--tts`: speak `say` replies through the system voice, or stay silent.
/// Unset means silent; only `--tts system` speaks, matching the Mac app.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Tts {
    System,
    Off,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Args {
    pub brain: String,
    pub text: Option<String>,
    pub mode: Mode,
    pub private: Option<String>,
    pub fake: bool,
    pub seconds: u64,
    /// Record the request from the microphone instead of `--text`.
    pub voice: bool,
    pub tts: Option<Tts>,
}

pub fn parse_args(args: &[String]) -> Result<Args, String> {
    let mut a = Args {
        brain: DEFAULT_BRAIN_URL.into(),
        text: None,
        mode: Mode::DryRun,
        private: None,
        fake: false,
        seconds: 30,
        voice: false,
        tts: None,
    };
    let mut it = args.iter();
    while let Some(flag) = it.next() {
        let mut value = || it.next().cloned().ok_or(format!("{flag} needs a value"));
        match flag.as_str() {
            "--brain" => a.brain = value()?,
            "--text" => a.text = Some(value()?),
            "--mode" => a.mode = Mode::parse(&value()?).ok_or("mode is dry-run, background, guide or drive")?,
            "--private" => a.private = Some(value()?),
            "--seconds" => a.seconds = value()?.parse().map_err(|_| "seconds must be a number")?,
            "--tts" => {
                a.tts = Some(match value()?.as_str() {
                    "system" => Tts::System,
                    "off" => Tts::Off,
                    _ => return Err("tts is system or off".into()),
                });
            }
            "--fake" => a.fake = true,
            "--voice" => a.voice = true,
            "--help" | "-h" => return Err(USAGE.into()),
            other => return Err(format!("unknown argument {other}\n{USAGE}")),
        }
    }
    // TODO(drive): drive stays refused until (1) a consent flow exists and
    // (2) the drive fixes from the #55 review have run on a real Windows
    // desktop: held keys left out of the modifier guard and released on Esc
    // twice, takeover, a cut-short SendInput and exit (plan::Held,
    // Input::release_all, Client's Drop); takeover firing while a batch runs
    // (Client::poll_user before every command); drive points and keys
    // refused outside the target in Private mode (keys::require_on_target).
    // All are built and tested with fakes; none has run on Windows yet.
    if a.mode == Mode::Drive {
        return Err("drive mode needs the app's consent flow, which this headless client does not have".into());
    }
    if a.text.as_ref().is_some_and(|text| text.trim().is_empty()) {
        return Err("--text needs a non-empty request".into());
    }
    if a.voice && a.text.is_some() {
        return Err("--text and --voice are two ways to make one request: pick one".into());
    }
    Ok(a)
}

impl Args {
    /// Spoken replies are off by default; only `--tts system` turns them on.
    pub fn system_speech(&self) -> bool {
        self.tts == Some(Tts::System)
    }
}

pub const USAGE: &str = "usage: [--fake] [--brain URL] [--text TEXT | --voice] [--mode dry-run|background|guide] [--private NAME] [--seconds N] [--tts system|off]";

/// The fake app instance `--private` binds to in fake runs.
pub const FAKE_TARGET: TargetBinding = TargetBinding {
    pid: 4242,
    start_time: 1,
};
const TASK_TIMEOUT: &str = "timed out before the task ended";

/// The binaries' exit code for a run: 0 when the task finished (or there was
/// no task, only a connection check), 1 with the reason on stderr otherwise.
/// Lines already went to stdout, so a failed task still shows its results.
pub fn exit_code(result: Result<(), String>) -> i32 {
    match result {
        Ok(()) => 0,
        Err(e) => {
            eprintln!("error: {e}");
            1
        }
    }
}

pub fn main(client_name: &str, real: fn() -> Result<Backends, String>) -> i32 {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let a = match parse_args(&args) {
        Ok(a) => a,
        Err(e) => {
            eprintln!("{e}");
            return 2;
        }
    };
    let backends = if a.fake {
        fakes::backends(a.private.as_ref().map(|_| FAKE_TARGET)).0
    } else {
        match real() {
            Ok(b) => b,
            Err(e) => {
                eprintln!("{e}");
                return 2;
            }
        }
    };
    exit_code(run_with_output(client_name, &a, backends, RunHooks::fake(), |line| {
        println!("{line}")
    }))
}

/// A microphone for `--voice`, and how the user says the request is complete.
pub struct Voice {
    pub mic: Box<dyn Mic>,
    /// Polled while recording: true once the user ended the recording
    /// (Linux: Enter in the terminal).
    pub done: Box<dyn FnMut() -> bool>,
    /// How to end it, shown when recording starts ("press Enter to send").
    pub prompt: String,
}

impl Voice {
    /// The `--fake` microphone: 1.5 s of a 440 Hz tone at 48 kHz stereo
    /// (so conversion runs), ended by the source itself.
    pub fn fake() -> Self {
        let format = audio::MicFormat {
            rate: 48_000,
            channels: 2,
        };
        Voice {
            mic: Box::new(fakes::FakeMic::tone(format, 1.5, 440.0)),
            done: Box::new(|| false),
            prompt: "fake microphone: 1.5 s of a tone".into(),
        }
    }
}

/// What an OS binary adds to [`run`]: the real Private-mode target, the
/// user-input monitor (low-level hooks on Windows) and the microphone.
pub struct RunHooks {
    /// The app instance `--private NAME` binds to.
    pub target: TargetBinding,
    /// User input from the OS monitor. The session owns it and polls it
    /// between brain messages and before every command (Esc twice stops
    /// everything, other input takes over).
    pub user_events: UserMonitor,
    /// The microphone for `--voice`; None where the client has no capture.
    pub voice: Option<Voice>,
}

impl RunHooks {
    /// The hooks of a `--fake` run: the fake target, no user input and the
    /// fake microphone.
    pub fn fake() -> Self {
        RunHooks {
            target: FAKE_TARGET,
            user_events: Box::new(Vec::new),
            voice: Some(Voice::fake()),
        }
    }
}

/// Connect, send one request, answer the brain until the task ends or time is up.
/// A timeout or a task the brain stopped is an error; its lines are dropped
/// (the binaries use [`run_with_output`], which prints them first).
pub fn run(client_name: &str, a: &Args, backends: Backends) -> Result<Vec<String>, String> {
    run_with(client_name, a, backends, RunHooks::fake())
}

/// [`run`] with a real target and a user-input monitor.
pub fn run_with(client_name: &str, a: &Args, backends: Backends, hooks: RunHooks) -> Result<Vec<String>, String> {
    let mut lines = Vec::new();
    run_with_output(client_name, a, backends, hooks, |line| lines.push(line))?;
    Ok(lines)
}

/// [`run_with`] that hands each line to `output` as it comes, so command
/// results and replies stay visible even when the task fails. No voice is
/// attached; platforms with one use [`run_with_speech`].
pub fn run_with_output(
    client_name: &str,
    a: &Args,
    backends: Backends,
    hooks: RunHooks,
    output: impl FnMut(String),
) -> Result<(), String> {
    run_with_speech(client_name, a, backends, hooks, || None, output)
}

/// [`run_with_output`] with the platform voice. `system_speech` is called
/// only when a request was given and `--tts system` allows it; returning
/// `None` (no engine installed) keeps replies text-only.
pub fn run_with_speech(
    client_name: &str,
    a: &Args,
    backends: Backends,
    hooks: RunHooks,
    system_speech: impl FnOnce() -> Option<Box<dyn Speech>>,
    mut output: impl FnMut(String),
) -> Result<(), String> {
    // Don't submit a task the client would abandon at once.
    if (a.text.is_some() || a.voice) && a.seconds == 0 {
        return Err(TASK_TIMEOUT.into());
    }
    let mut voice = hooks.voice;
    if a.voice && voice.is_none() {
        return Err("this client cannot record the microphone yet; use --text".into());
    }
    let mut cfg = ClientConfig::new(client_name);
    cfg.mode = a.mode;
    if let Some(name) = &a.private {
        // Select once. Capture still checks the bound instance on every frame.
        let display = if cfg.platform.as_deref() == Some("windows") {
            match backends.capture.displays().as_slice() {
                [] => return Err("no display".into()),
                [only] => only.id,
                displays => private_display(hooks.target, displays, &backends.capture.windows())
                    .ok_or_else(|| format!("no visible window of {name:?} on any display"))?,
            }
        } else {
            1
        };
        cfg.scope = CaptureScope::Private {
            display,
            binding: hooks.target,
            name: name.clone(),
        };
    }
    // Speech starts only for a request the user explicitly asked to be spoken.
    let speech = ((a.text.is_some() || a.voice) && a.system_speech())
        .then(system_speech)
        .flatten();
    let t = WsTransport::connect(&a.brain, Duration::from_secs(5))?;
    let mut c = Client::new(cfg, t, backends).with_speech(speech);
    c.set_user_monitor(hooks.user_events);
    let created = c.start(Duration::from_secs(5))?;
    output(format!("session {} with {}", created.session, created.brain));
    let sent = c.capture_once()?;
    for line in log_lines("capture", c.log.drain(..)) {
        output(line);
    }
    if !sent {
        // A refused first capture (Private-mode plan or guard) used to leave
        // no trace: the run exited 0 with nothing on screen (#793).
        output("first capture sent no frame".into());
    }
    let outcome = match (&a.text, voice.as_mut().filter(|_| a.voice)) {
        (Some(text), _) => {
            c.send_text(text)?;
            let start = Instant::now();
            wait_for_task(&mut c, Duration::from_secs(a.seconds), false, || start.elapsed())
        }
        (None, Some(v)) => {
            let rec = Recorder::start(std::mem::replace(&mut v.mic, Box::new(NoMic)))
                .map_err(|e| format!("microphone: {e}"))?;
            output(format!("recording: {}", v.prompt));
            match record(&mut c, rec, &mut v.done)? {
                Recorded::Sent { seconds, full } => {
                    output(format!(
                        "sent {seconds:.1} s of audio{}",
                        if full { " (the most the brain transcribes)" } else { "" }
                    ));
                    c.capture_once()?; // the screen as it is now, for the spoken task
                    let start = Instant::now();
                    wait_for_task(&mut c, Duration::from_secs(a.seconds), true, || start.elapsed())
                }
                Recorded::Dropped => Ok(()), // Esc twice: reported below
            }
        }
        (None, None) => {
            output("no --text: connection check only".into());
            Ok(())
        }
    };
    // Exit: let go of anything the agent still holds (the Drop does it too,
    // for error paths; this one reports what was released).
    let released = c.release_input();
    for r in &c.results {
        output(format!(
            "{} ok={} {}",
            r.cmd_id,
            r.ok,
            r.error.as_deref().unwrap_or_default()
        ));
    }
    for s in &c.said {
        output(format!("say: {s}"));
    }
    // Let queued replies finish after the task result is visible, unless it
    // failed or the user already stopped everything.
    if outcome.is_ok() && !c.stopped() {
        finish_playback(&mut c);
    }
    if c.stopped() {
        output("stopped: Esc pressed twice".into());
    }
    if !released.is_empty() {
        output(format!("released: {}", released.join(", ")));
    }
    // Windows Background input refusals, one hint per command (public #900).
    for hint in c.refusal_hints() {
        output(hint);
    }
    // The rest of the session log: capture refusals, brain errors,
    // confirmations and release failures (public #907, #806).
    for line in log_lines("log", c.log.drain(..)) {
        output(line);
    }
    outcome
}

/// Session log lines for the terminal, each with `prefix`. A run whose
/// target stays hidden logs the same refusal on every capture, so repeats
/// in a row print once with a count.
pub fn log_lines(prefix: &str, log: impl IntoIterator<Item = String>) -> Vec<String> {
    let mut runs: Vec<(String, usize)> = Vec::new();
    for line in log {
        match runs.last_mut() {
            Some((last, n)) if *last == line => *n += 1,
            _ => runs.push((line, 1)),
        }
    }
    runs.into_iter()
        .map(|(line, n)| match n {
            1 => format!("{prefix}: {line}"),
            n => format!("{prefix}: {line} (x{n})"),
        })
        .collect()
}

/// Wait for queued replies to finish speaking, at most two minutes so a
/// stalled audio device cannot hold a one-shot CLI open forever. Esc twice
/// (or a task stop from the brain) cuts playback short.
fn finish_playback(c: &mut Client<impl Transport>) {
    let started = Instant::now();
    while c.speaking() && started.elapsed() < Duration::from_secs(120) {
        if c.poll_user().is_err() || c.stopped() || c.poll_speech(Duration::from_millis(10)).is_err() {
            break;
        }
    }
}

/// Stands in for the microphone once the recorder owns it.
struct NoMic;

impl Mic for NoMic {
    fn start(&mut self) -> Result<audio::MicFormat, String> {
        Err("the microphone is already in use".into())
    }
    fn read(&mut self, _timeout: Duration) -> Result<Option<audio::Pcm>, String> {
        Ok(None)
    }
    fn stop(&mut self) {}
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Recorded {
    /// The chunks and `input.audio.end` went out.
    Sent { seconds: f64, full: bool },
    /// Esc twice: the recording stopped and `input.audio.end` was not sent.
    Dropped,
}

/// Stream the recording to the brain in 40 ms chunks until the user ends it
/// (`done`), the source ends or the brain's limit is reached, then send
/// `input.audio.end`. The user monitor is polled between reads, so Esc twice
/// stops the microphone at once. The microphone is closed on every way out.
pub fn record<T: Transport>(
    c: &mut Client<T>,
    mut rec: Recorder,
    done: &mut dyn FnMut() -> bool,
) -> Result<Recorded, String> {
    let mut full = false;
    loop {
        c.poll_user()?;
        if c.stopped() {
            rec.finish(); // the tail is dropped with the rest
            return Ok(Recorded::Dropped);
        }
        if done() {
            break;
        }
        let read = rec
            .read(Duration::from_millis(50))
            .map_err(|e| format!("microphone: {e}"))?;
        for chunk in &read.chunks {
            c.send_audio(chunk)?;
        }
        if read.ended {
            full = read.full;
            break;
        }
    }
    if let Some(tail) = rec.finish() {
        c.send_audio(&tail)?;
    }
    c.end_audio()?;
    Ok(Recorded::Sent {
        seconds: rec.samples() as f64 / audio::RATE as f64,
        full,
    })
}

/// Answer the brain until the task ends. `Ok` when it is done or the user
/// pressed Esc twice (their own stop, reported as a line); an error when the
/// brain stopped it or `budget` ran out. Polls take the remaining budget, so a
/// huge `--seconds` never overflows an `Instant`. After a recording (`voice`),
/// an `audio` error before any task (no speech heard, transcription failed)
/// ends the wait with the brain's message: no task will start.
fn wait_for_task<T: Transport>(
    c: &mut Client<T>,
    budget: Duration,
    voice: bool,
    mut elapsed: impl FnMut() -> Duration,
) -> Result<(), String> {
    let mut last_frame = Duration::ZERO;
    let mut task_seen = false;
    loop {
        let remaining = budget.saturating_sub(elapsed());
        if remaining.is_zero() {
            break;
        }
        c.poll_user()?;
        if c.stopped() {
            return Ok(());
        }
        // Shorten the poll while a reply is spoken so Esc and playback state
        // stay responsive; queued speech never extends the task budget.
        let poll = Duration::from_millis(if c.speaking() { 10 } else { 100 });
        let event = c.pump(remaining.min(poll))?;
        if c.stopped() {
            return Ok(()); // Esc twice while a batch ran
        }
        match event {
            Some(BrainEvent::TaskUpdated(t)) => {
                task_seen = true;
                match t.state.as_str() {
                    "done" => return Ok(()),
                    "stopped" => return Err("task stopped".into()),
                    _ => {}
                }
            }
            Some(BrainEvent::Error(e)) if voice && !task_seen && e.code.starts_with("audio") => {
                return Err(format!("{}: {}", e.code, e.message));
            }
            _ => {}
        }
        // A read can cross both the refresh interval and the task timeout.
        let now = elapsed();
        if now >= budget {
            break;
        }
        if now.saturating_sub(last_frame) >= Duration::from_secs(1) {
            c.capture_once()?;
            last_frame = elapsed();
        }
    }
    Err(TASK_TIMEOUT.into())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn log_lines_prefix_each_line_and_count_repeats() {
        // public #907: a hidden Private-mode target logs one refusal per
        // capture; the exit print says it once with a count.
        let log = [
            "no frame: NoTargetWindow",
            "no frame: NoTargetWindow",
            "brain error x: y",
            "no frame: NoTargetWindow",
        ];
        assert_eq!(
            log_lines("log", log.map(String::from)),
            [
                "log: no frame: NoTargetWindow (x2)",
                "log: brain error x: y",
                "log: no frame: NoTargetWindow",
            ]
        );
        assert!(log_lines("capture", Vec::new()).is_empty());
    }

    fn s(v: &[&str]) -> Vec<String> {
        v.iter().map(|x| x.to_string()).collect()
    }

    #[test]
    fn refresh_only_while_the_task_is_pending() {
        use crate::protocol::{encode, ev};
        use crate::transport::mem_pair;
        use serde_json::json;

        let check = |states: &[&str], seconds, expected, frames| {
            let (transport, mut brain) = mem_pair();
            let (backends, h) = fakes::backends(Some(FAKE_TARGET));
            let mut cfg = ClientConfig::new("test");
            cfg.scope = CaptureScope::Private {
                display: 1,
                binding: FAKE_TARGET,
                name: "Fixture".into(),
            };
            let mut c = Client::new(cfg, transport, backends);
            let created = json!({"session": "s_1", "brain": "test"});
            brain
                .send_text(encode(ev::SESSION_CREATED, Some("s_1"), 0.0, 1, &created))
                .unwrap();
            c.start(Duration::from_secs(1)).unwrap();
            c.capture_once().unwrap();
            for (i, state) in states.iter().enumerate() {
                let task = json!({"task_id": 1, "state": state, "title": "test"});
                brain
                    .send_text(encode(ev::TASK_UPDATED, Some("s_1"), 1.0, i as u64 + 2, &task))
                    .unwrap();
            }
            // The first read reaches the one-second refresh boundary.
            let budget = Duration::from_secs(seconds);
            let mut clock = [0, 1, 1, 1].into_iter().map(Duration::from_secs);
            let outcome = wait_for_task(&mut c, budget, false, || clock.next().unwrap_or(budget));
            assert_eq!(outcome, expected);
            assert_eq!(*h.grabs.borrow(), frames);
            assert_eq!(h.ax_reads.borrow().len(), frames as usize);
        };
        check(&["done"], u64::MAX, Ok(()), 1);
        check(&["stopped"], 2, Err("task stopped".into()), 1);
        check(&["active"], 1, Err(TASK_TIMEOUT.into()), 1);
        check(&["active", "done"], 2, Ok(()), 2);
    }

    fn voice_session(
        monitor: crate::session::UserMonitor,
    ) -> (Client<crate::transport::MemTransport>, crate::transport::MemTransport) {
        use crate::protocol::{encode, ev};
        use crate::transport::mem_pair;
        use serde_json::json;

        let (transport, mut brain) = mem_pair();
        let mut c = Client::new(ClientConfig::new("test"), transport, fakes::backends(None).0);
        c.set_user_monitor(monitor);
        let created = json!({"session": "s_1", "brain": "test"});
        brain
            .send_text(encode(ev::SESSION_CREATED, Some("s_1"), 0.0, 1, &created))
            .unwrap();
        c.start(Duration::from_secs(1)).unwrap();
        (c, brain)
    }

    /// Everything the client sent after session.create: ("audio", seq, bytes) or (type, 0, 0).
    fn sent(brain: &mut crate::transport::MemTransport) -> Vec<(String, u32, usize)> {
        use crate::media::{self, MediaKind};
        use crate::transport::Incoming;

        let mut out = Vec::new();
        while let Some(m) = brain.recv(Duration::from_millis(10)).unwrap() {
            match m {
                Incoming::Binary(b) => {
                    let (kind, _, seq, payload) = media::decode(&b).unwrap();
                    assert_eq!(kind, MediaKind::AudioIn);
                    out.push(("audio".into(), seq, payload.len()));
                }
                Incoming::Text(t) => {
                    let v: serde_json::Value = serde_json::from_str(&t).unwrap();
                    if v["type"] == "input.audio.end" {
                        assert_eq!(v["data"], serde_json::json!({}), "input.audio.end carries no data");
                    }
                    out.push((v["type"].as_str().unwrap().into(), 0, 0));
                }
                Incoming::Closed => break,
            }
        }
        out.retain(|(k, _, _)| k != "session.create");
        out
    }

    #[test]
    fn a_recording_goes_out_in_40_ms_chunks_then_input_audio_end() {
        let (mut c, mut brain) = voice_session(Box::new(Vec::new));
        let v = Voice::fake();
        let stopped = {
            let mic = fakes::FakeMic::tone(
                audio::MicFormat {
                    rate: 48_000,
                    channels: 2,
                },
                1.0,
                440.0,
            );
            let stopped = mic.stopped.clone();
            let rec = Recorder::start(Box::new(mic)).unwrap();
            let mut done = v.done;
            assert_eq!(
                record(&mut c, rec, &mut done).unwrap(),
                Recorded::Sent {
                    seconds: 1.0,
                    full: false
                }
            );
            stopped
        };
        assert_eq!(*stopped.borrow(), 1, "the microphone is closed once");
        let out = sent(&mut brain);
        let (end, audio) = out.split_last().unwrap();
        assert_eq!(end.0, "input.audio.end");
        // 1 s at 24 kHz is 25 chunks of 960 samples; sequence numbers count up from 1.
        assert_eq!(audio.len(), 25);
        for (i, (kind, seq, bytes)) in audio.iter().enumerate() {
            assert_eq!(
                (kind.as_str(), *seq, *bytes),
                ("audio", i as u32 + 1, audio::CHUNK_SAMPLES * 2)
            );
        }
    }

    #[test]
    fn the_user_ends_the_recording_or_esc_twice_drops_it() {
        use crate::safety::{UserEvent, UserEventKind};

        let tone = || {
            fakes::FakeMic::tone(
                audio::MicFormat {
                    rate: 24_000,
                    channels: 1,
                },
                5.0,
                440.0,
            )
        };
        // Done after three reads: what was read goes out, then input.audio.end.
        let (mut c, mut brain) = voice_session(Box::new(Vec::new));
        let mut polls = 0;
        let mut done = move || {
            polls += 1;
            polls > 3
        };
        let rec = Recorder::start(Box::new(tone())).unwrap();
        let Recorded::Sent { seconds, full } = record(&mut c, rec, &mut done).unwrap() else {
            panic!("not sent")
        };
        assert!((seconds - 0.03).abs() < 1e-9 && !full, "{seconds}");
        let out = sent(&mut brain);
        assert_eq!(out.last().unwrap().0, "input.audio.end");
        assert_eq!(out.iter().filter(|o| o.0 == "audio").count(), 1, "the tail only");

        // Esc twice on the third poll: the mic stops, nothing more is sent and
        // no input.audio.end, so the brain transcribes nothing.
        let esc = UserEvent {
            kind: UserEventKind::KeyDown { escape: true },
            tag: 0,
            t: 1.0,
        };
        let mut polls = 0;
        let monitor = Box::new(move || {
            polls += 1;
            if polls == 3 { vec![esc, esc] } else { Vec::new() }
        });
        let (mut c, mut brain) = voice_session(monitor);
        let mic = tone();
        let stopped = mic.stopped.clone();
        let rec = Recorder::start(Box::new(mic)).unwrap();
        assert_eq!(record(&mut c, rec, &mut || false).unwrap(), Recorded::Dropped);
        assert!(c.stopped());
        assert_eq!(*stopped.borrow(), 1);
        let out = sent(&mut brain);
        assert_eq!(out.iter().filter(|o| o.0 == "audio").count(), 0, "{out:?}");
        assert!(out.iter().any(|o| o.0 == "computer.input.nack"), "{out:?}");
        assert!(!out.iter().any(|o| o.0 == "input.audio.end"), "{out:?}");
        assert!(!c.send_audio(&[0, 0]).unwrap() && !c.end_audio().unwrap());
    }

    #[test]
    fn voice_needs_a_microphone_and_excludes_text() {
        let a = parse_args(&s(&["--fake", "--voice"])).unwrap();
        assert!(a.voice && a.text.is_none());
        assert!(parse_args(&s(&["--voice", "--text", "hi"])).is_err());
        let no_mic = RunHooks {
            voice: None,
            ..RunHooks::fake()
        };
        let err = run_with(
            "test",
            &Args {
                brain: "ws://127.0.0.1:9/v1/session".into(),
                ..a
            },
            fakes::backends(None).0,
            no_mic,
        )
        .unwrap_err();
        assert!(err.contains("cannot record the microphone"), "{err}");
    }

    #[test]
    fn dry_run_is_the_default_and_drive_is_refused() {
        let a = parse_args(&s(&["--fake", "--text", "hi"])).unwrap();
        assert_eq!(
            (a.mode, a.fake, a.brain.as_str()),
            (Mode::DryRun, true, DEFAULT_BRAIN_URL)
        );
        assert!(parse_args(&s(&["--text", "  "])).is_err());
        assert!(parse_args(&s(&["--mode", "drive"])).is_err());
        assert!(parse_args(&s(&["--mode"])).is_err());
        assert!(parse_args(&s(&["--bogus"])).is_err());
        assert_eq!(
            parse_args(&s(&["--mode", "background", "--private", "FixtureApp"]))
                .unwrap()
                .private
                .as_deref(),
            Some("FixtureApp")
        );
    }
}
