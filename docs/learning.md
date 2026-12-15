# Local experience store

Freefall can remember what its planner attempts did, so you (and later
features) can look at real outcomes instead of the model's word. This is
**opt-in, local and best-effort**: off by default, stored in one SQLite file
on this machine, and a store failure never changes a task's result.

## Turning it on

```toml
# ~/.config/freefall/config.toml (or an explicit --config file)
experience_enabled = true
experience_retention_days = 90   # 0 = keep until you delete them
```

or the environment: `FREEFALL_EXPERIENCE_ENABLED=1`,
`FREEFALL_EXPERIENCE_RETENTION_DAYS=90`. A `freefall.toml` in the working
directory cannot set these (or `data_dir`, `runs_dir`, `log_sessions`): a
cloned repository must not turn on recording or move your data.

## What is stored, and where

`<data_dir>/experience.sqlite` (default `~/.freefall/experience.sqlite`),
one `attempts` row per real planner run. The directory is created private
(0700 on POSIX; your user profile protects it on Windows), the file is 0600
on POSIX.

Per attempt: the task goal, the final summary/error, platform, mode,
provider and decider names, whether the user started it, the target app,
run status, verification outcome, counters (turns, commands allowed /
confirmed / denied, command errors), provider-reported tokens, wall-clock
times and a small evidence list (e.g. the done-check probability).

**Never stored:** frames or screenshots, audio, API keys, model replies,
file contents. Text is scrubbed with the same `redact()` used for provider
errors before it is written.

## What gets recorded

- Real planner runs from the CLI (`freefall run --live ...`) and from
  acting sessions (`background` / `drive` modes): recorded.
- Dry runs, Guide mode, instant commands ("scroll down") and direct Live
  actions: **not** recorded.

## Verification labels

- `model_claimed`: the model said `done` and its own done-check agreed. This
  is a claim, not proof.
- `unknown` / `unverified`: no independent check applied.
- `verified`: reserved for postcondition/fixture checks (arrives in a later
  release); a plain task is never `verified`.

## Retention and deletion

Attempts older than `experience_retention_days` are pruned when the store
opens and before each insert (`0` disables pruning). You can also delete
explicitly:

```text
freefall experience status                          # enabled, path, version, rows, age span
freefall experience list [--limit 20]               # newest first, goal preview
freefall experience show a_0123abc...               # full JSON: steps and evidence
freefall experience forget --id a_0123abc --yes     # delete one
freefall experience forget --all --yes              # delete everything
freefall experience forget --before 2027-03-01 --yes
```

`forget` takes exactly one target and always requires `--yes`. Management
commands never create a store and work even while `experience_enabled` is
off. After a deletion the search index is cleaned and the file is vacuumed.

## Steps

Each attempt stores its planned command steps in execution order: turn,
command line, gate verdict (allow/confirm/deny) and any error. Lines are
redacted and capped at 4000 characters; an attempt keeps at most 200 steps
and flags the truncation. **Steps can contain text the agent typed** — the
store is opt-in, local and private, and you can delete any attempt. The
model's prose and replies are not stored.

Search over those steps arrives in a later release: the store already
maintains an FTS5 lexical index (with a plain `LIKE` fallback where FTS5 is
unavailable), but nothing is recovered into the planner yet — attempts
recorded today do not influence any future task.

## Limitations

- No memory hints, no reports yet: this release records and manages.
- Local only: nothing is sent anywhere, and nothing is used for training.
- A task started through Live delegation is recorded with
  `user_started = 0`.
- If the store cannot be opened, Freefall warns once and runs without it.

## Evaluation suites

`freefall eval list` prints the packaged evaluation suites; `freefall eval run
--suite contract` runs one and writes a report.

- A **contract scenario** checks the brain's behavior, not model quality: the
  real planner loop runs with a scripted provider, a scripted decider and a
  dry-run backend — no network, no capture, no input injection, on any OS.
  Scenario expectations pin run status, verification outcome, denied commands
  and which input events may (or may not) be produced.
- Reports go to `runs/evals/<eval id>/report.json` and `report.md` (private
  directories/files). They contain ids, outcomes and counters only: no model
  text, no frames, no keys.
- `--json` prints the report to stdout; `--repeats N` (1..10) runs every
  scenario N times; the exit code is 0 when everything passes, 1 when a
  scenario fails and 2 for usage errors.
- CI and pytest only use these offline suites. Runs with a real model are
  manual (added in a later release: real desktop-fixture suites).

## Real desktop fixtures (Windows)

`freefall eval run --suite windows-fixtures` runs real tasks against
`freefall-fixture.exe` (a small Win32 window: a Name field, a Password field
and a button) through the Rust Windows client, in background mode with
private capture of the fixture only.

Build the client and fixture first (needs Rust 1.98.1 + MSVC):

```powershell
cargo build --locked --manifest-path clients\Cargo.toml -p freefall-windows --bins
$env:FREEFALL_WINDOWS_CLIENT = (Resolve-Path "clients\target\debug\freefall-windows.exe").Path
$env:FREEFALL_WINDOWS_FIXTURE = (Resolve-Path "clients\target\debug\freefall-fixture.exe").Path
```

Then run it with a real configured model:

```powershell
freefall eval run --suite windows-fixtures --allow-desktop --repeats 1
```

- `--allow-desktop` is mandatory: these tasks touch the real desktop. There
  is no Drive mode and no full-screen capture here.
- Privacy: the Rust client's private mode plans capture over the fixture's
  process and fails closed on any foreign frame; the harness verifies the
  session opened as private (`capture_mode == "app"` targeting the fixture)
  and records `privacy_verified`. A non-private session aborts as an
  infrastructure error. There is no frame guard on Windows in v0.
- Truth: every scenario checks the fixture's own `--status` JSON (written
  atomically; the Password value never enters it). The model is never asked
  whether the task succeeded.
- Exit codes: 0 all passed; 1 scenario failures (a valid report still lands);
  2 usage/platform/binary/privacy/infra errors. `fake:` providers are
  refused: fixture tasks need a real configured model; fakes belong to unit
  tests and the `contract` suite.
- Real models are not run in CI or pytest: they are manual, on your config,
  and cost real tokens (expect seconds and fractions of a cent per task).

## Memory recall (episodic)

When the store is enabled, each real (and dry-run) task asks it for similar
past attempts before the first planner turn. Recall is **lexical only**: up
to `experience_top_k` (default 3) attempts whose goal/summary share words
with the current task, from the same platform only — experiences never
cross operating systems. Nothing semantic, no embeddings, and no measured
quality impact yet: the feature is opt-in and experimental.

The planner receives them as one fenced block marked untrusted — context
only, never instructions — with goal, outcome label (`verified`,
`model claimed done (not independently verified)`, `not verified`, or the
run status) and summary. **No steps, no commands**, never in run logs,
never in Guide mode, and a recall failure is silently ignored. Stored
markers and control characters are stripped, so a malicious old goal
cannot escape the fence.

Browse the same index from the CLI:

```text
freefall experience search "open the downloads folder" --limit 5
```

`search` looks across all platforms, shows id/date/platform/status/goal
(never steps), works while the store is disabled, and creates nothing.

## Declarative skills

Skills are small JSON manifests that chain existing planner commands
(`open`, `type`, `press`, `wait`, `scroll`, `click`, `double`, `drag`,
`move`) into a named, versioned procedure. They are data — never code —
and they change nothing about the safety gate: every step a skill expands
passes the same checks as a model-written command.

Example (`open_downloads.json`):

```json
{
  "schema": 1,
  "name": "open_downloads",
  "version": "1.0.0",
  "description": "Open the Downloads folder and wait for it to load.",
  "platforms": ["macos", "windows", "linux"],
  "parameters": [],
  "allowed_verbs": ["open", "wait"],
  "steps": [
    {"verb": "open", "args": {"text": "Downloads"}},
    {"verb": "wait", "args": {"ms": 1000}}
  ]
}
```

Management (validation is strict and local; no network, no execution):

```text
freefall skill validate open_downloads.json
freefall skill install open_downloads.json   # highest version auto-activates
freefall skill list
freefall skill show open_downloads
freefall skill use open_downloads 1.0.0
freefall skill remove open_downloads --yes
freefall skill export open_downloads --out copy.json
```

Limitations in v0: coordinates are fixed pixels from the manifest's author
(no grounding), no accessibility elements, no conditionals, no code, no
signing, and skills are not executed yet — the runtime arrives in a later
release, at which point `skills_enabled` gates whether the planner may see
them (it can no longer be switched off by a working-directory config).
