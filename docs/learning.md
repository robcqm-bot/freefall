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
opens and before each insert (`0` disables pruning). There is no CLI for
deletion yet; to forget everything now, quit Freefall and delete
`~/.freefall/experience.sqlite`.

## Limitations

- No search, no memory hints, no reports yet: this release only records.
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
