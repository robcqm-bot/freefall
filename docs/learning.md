# Local learning (preview)

Freefall can remember past planner attempts, compare offline evaluation
reports, and run small declarative skills. Every feature here is **opt-in or
explicitly invoked, local and best-effort**. There is no telemetry, no
marketplace and no automatic optimization: the tools report and propose; the
owner decides.

## Configuration

All learning knobs live in `~/.config/freefall/config.toml` (or an explicit
`--config` file) and have matching environment variables:

```toml
experience_enabled = false       # off by default: no database is created
experience_retention_days = 90   # 0 = keep until you delete
experience_top_k = 3             # 1..10 attempts recalled
experience_max_chars = 1200      # 200..4000 prompt hint budget
skills_enabled = true            # false: the planner sees/expands no skills
```

```text
FREEFALL_EXPERIENCE_ENABLED=1
FREEFALL_EXPERIENCE_RETENTION_DAYS=90
FREEFALL_EXPERIENCE_TOP_K=3
FREEFALL_EXPERIENCE_MAX_CHARS=1200
FREEFALL_SKILLS_ENABLED=1
```

`skills_enabled=true` by default; management commands work even while it is
false, only planner visibility and expansion are gated. A `./freefall.toml`
in the working directory cannot change any of these keys (nor `data_dir`,
`runs_dir` or `log_sessions`): a cloned repository must not relocate stores
or change what is recorded or shown.

## Local attempt store

`<data_dir>/experience.sqlite` (default `~/.freefall/experience.sqlite`) is
created only when `experience_enabled=true` in a runtime process. The
directory is 0700 on POSIX and the file 0600; Windows uses the user profile.
The store is SQLite schema version 2 with an `attempts` table and an FTS5
index (falling back to `LIKE` if FTS5 is unavailable).

One row is written per real planner run:

- goal, summary and error (redacted with the same `redact()` used for
  provider errors; the goal is capped at 2000 characters, summary/error at
  500), plus evidence metadata;
- platform, mode, provider and decider names, session/task ids, whether the
  user started it and the target app;
- run status and verification kind/status, provider-reported input/output
  tokens, wall-clock timestamps/duration, turns and command counts (allowed,
  confirmed, denied, errors);
- up to 200 planned command steps (turn, line, gate verdict, error), each
  redacted and capped at 4000 characters;
- `metadata_json` with `skills` (`name`/`version` only, never parameter
  values) and a truncation flag when steps were dropped.

**Never stored:** frames or screenshots, audio, API keys, model replies,
file contents or check contents. Text typed by the agent can appear in the
stored goal/summary/steps; the store is private, opt-in and deletable.

What is **not** recorded: dry runs, Guide mode, instant commands, direct
Live actions, and runs with no store or with the store closed. Real planner
runs from the CLI and acting sessions are recorded. A Live-delegated task is
recorded with `user_started = 0`.

Attempts older than `experience_retention_days` are pruned when the store
opens and before each insert. Management commands never create a store and
work while `experience_enabled=false`:

```text
freefall experience status                       # flag, path, schema, rows, age span
freefall experience list [--limit 20]            # newest first, goal preview
freefall experience show a_0123abc...            # full JSON: steps and evidence
freefall experience search "open the downloads" --limit 5
freefall experience forget --id a_0123abc --yes  # deletes attempts and index rows
freefall experience forget --all --yes
freefall experience forget --before 2027-03-01 --yes
freefall experience report [--format md|json] [--out PATH]
```

`forget` takes exactly one target and always requires `--yes`; it also
vacuumes the database. `search` is lexical across every platform and never
shows steps.

### Experience report

`freefall experience report` reads an existing store and prints aggregates:
totals by run status, verification status, platform, provider, decider and
mode; time window; attempt retention setting; attempts with steps and with
evidence; sums/means of turns, commands, duration and tokens (null tokens
are counted separately, not treated as zero); safety counters; and integrity
warnings (`done` with a status other than `verified`/`model_claimed`, failed
checks, invalid metadata/evidence/steps JSON). It never prints goals,
summaries, error text, step lines or evidence paths. `--format json` emits
schema 1 with sorted keys; `--out PATH` writes a private file (0600 on
POSIX). It does not create a database when none exists and exits 1 with a
controlled error on a corrupt file. Evaluation reports are a separate
source; this report does not consume them.

## Episodic memory recall

When the store is enabled, each real or dry-run planner task asks for up to
`experience_top_k` similar past attempts before its first turn. Recall is
**lexical only** (FTS5 or `LIKE`), filtered to the same platform, and uses
only goal/summary words: no embeddings, no semantics and no measured quality
claim.

The hint is one fenced block marked untrusted, with goal, outcome label and
summary, never steps, never in run logs and never in Guide. Markers and
control characters are stripped before fencing, so malicious old text cannot
close the fence; it is still context only, never instructions. A recall
failure is ignored and never changes the task.

## Evaluation suites

`freefall eval list` prints the packaged scenarios. `freefall eval run
--suite contract` runs the deterministic contract suite offline; it checks
planner-loop regressions with a fake provider/decider and dry-run backend,
not model quality. Reports land in `runs/evals/<eval id>/report.json` and
`report.md` (private directories/files) and contain ids, outcomes and
counters only — no model text, frames or keys.

Fixture suite (Windows only):

```powershell
cargo build --locked --manifest-path clients\Cargo.toml -p freefall-windows --bins
$env:FREEFALL_WINDOWS_CLIENT = (Resolve-Path "clients\target\debug\freefall-windows.exe").Path
$env:FREEFALL_WINDOWS_FIXTURE = (Resolve-Path "clients\target\debug\freefall-fixture.exe").Path
freefall eval run --suite windows-fixtures --allow-desktop --repeats 3
```

- `--allow-desktop` is mandatory: fixture tasks touch the real desktop, in
  background mode with private capture of the fixture app only. No Drive
  mode and no full-screen capture are used.
- The client/fixture binaries come from `--client`/`--fixture` or the two
  environment variables; `fake:` providers are refused.
- The Rust client's private mode plans capture over the fixture's process and
  fails closed on a foreign frame. The harness verifies the session opened
  privately (`capture_mode == "app"` targeting the fixture) and records
  `privacy_verified`; a non-private session is an infrastructure error.
- Truth is the fixture's own `--status` JSON (written atomically; the
  Password value never enters it), never the model's word. Scenarios check
  that JSON after the task.
- Exit codes: 0 all passed; 1 scenario/model failures (a valid report still
  lands); 2 usage, platform, binary, privacy or infrastructure errors.
- `--repeats N` (1..10) repeats every scenario. Real models are not run in CI
  or pytest: they are manual, use the owner's config and cost real tokens.

Reproducing a baseline: run the contract suite offline, then the fixture
suite with a configured provider and `--repeats 3` (three scenarios × three
repeats = nine runs). Record the report path and summary; do not expect a
minimum success percentage — the number is the baseline. The baseline is
valid only with `privacy_errors=0` and `infra_errors=0`.

### Comparing reports

```text
freefall eval compare BASELINE CANDIDATE [--allow-model-change] [--json]
```

Both files must be JSON objects with `schema=1`, the same `kind` and the
same `suite`; provider/decider changes require `--allow-model-change`; a
scenario present in only one report is an error. The comparison is per
scenario and deterministic:

- a regression (exit 1) is a lower pass rate, or an increase in
  `infra_error` count or `privacy_errors` (a false `privacy_verified` counts
  as an infrastructure failure);
- duration, turn, token, `agent_model_claimed`/`agent_unverified` and repeat
  count changes are warnings only; `--json` emits schema 1 with `baseline`,
  `candidate`, `same_model`, `scenarios`, `regressions`, `warnings` and `ok`;
- exit 2 is a usage/schema error. There is no significance test: the output
  compares counts and rates, and says so. Nothing opens the network or reads
  keys.

## Declarative skills

Skills are small JSON manifests that chain existing command lines into a
named, versioned procedure. They are **data, never code**: no shell, no
network, no imports, no generated code. Every expanded step passes the same
Safety Gate, mode checks and repetition guard as a model-written command.

Example with a parameter and a postcondition:

```json
{
  "schema": 1,
  "name": "save_note",
  "version": "1.0.0",
  "description": "Type a note into the open editor.",
  "platforms": ["windows", "macos", "linux"],
  "parameters": [
    {"name": "note", "type": "string", "required": true, "max_chars": 200}
  ],
  "allowed_verbs": ["type", "wait"],
  "steps": [
    {"verb": "type", "args": {"text": "{note}"}},
    {"verb": "wait", "args": {"ms": 200}}
  ],
  "preconditions": [
    {"type": "dir_exists", "path": "~/Documents"}
  ],
  "postconditions": [
    {"type": "file_exists", "path": "~/Documents/{note}.txt"}
  ]
}
```

### Manifest rules

- `schema=1`; `name` matches `^[a-z][a-z0-9_]{2,31}$` and is not a reserved
  Windows device name; `version` is strict `x.y.z`; `description` is one
  line of 1..240 characters.
- `platforms` is a non-empty subset of `macos`, `windows`, `linux`;
  `parameters` has at most 8 entries (types `string` and `choice`, optional
  `default`/`max_chars`/`values`).
- Allowed step verbs are exactly `open`, `type`, `press`, `wait`, `scroll`,
  `click`, `double`, `drag` and `move`. Nested `skill`, `done`, `say`, `note`,
  `task`, `inspect`, `copy`, `point`, `hold`, `release`, `focus`,
  accessibility `#N` versions and drawing verbs are all rejected.
- `steps` has 1..20 entries; each verb must be in `allowed_verbs`; text
  literals contain no CR/LF/control characters. Parameters are only allowed
  as whole text fields `"{param}"` in steps (partial interpolation is allowed
  only in check paths/text).
- The whole file is at most 64 KiB, with unknown keys rejected at every
  level. Coordinates are literal pixels chosen by the author; there is no
  grounding or per-app/window/resource permission, and a skill has no
  conditional branches or dependency system.

Checks (`preconditions`/`postconditions`, up to 10 each) are read-only
queries on the **brain host**: no shell, regex, environment-variable
expansion or relative paths. Supported types:

| type | succeeds when |
|---|---|
| `file_exists` | the path is a regular file |
| `file_absent` | neither a file nor a directory exists there |
| `dir_exists` | the path is a directory |
| `file_contains` | the file is regular UTF-8 and contains `text` (reads at most 1 MiB; larger files fail) |

Paths must be absolute host paths (POSIX `/...`, Windows `C:\...` or UNC
`\\...`) or start with `~`; after `~`/parameter expansion they must still be
absolute. `text` is required only for `file_contains` (0..4096 characters;
it may be empty). Identical resolved checks are evaluated once. Precondition
failures reject the invocation before anything is queued; postcondition
failures reject `done` and continue if turns remain, ending `unverified` when
they run out. Postconditions are not evaluated in dry-run. They run on the
same host as the brain (remote path semantics are not promised), and are a
point-in-time snapshot, so file races are possible. Check results record
type, pass/fail, detail and local path in evidence; file contents are never
stored, and model feedback names failed check types without paths or
contents.

### Invocation and limits

The planner writes `skill NAME [param="value" ...]` (double quotes, either
order, spaces between parameters). The Brain resolves and renders **all**
steps before enqueueing the first; a failure rejects the whole invocation
with feedback and a `skill_rejected` event. Expanded commands count as
normal commands and keep their own safety gate timing. Limits are 20 steps
per skill and 50 expanded commands per turn; an invalid skill fails closed.
Only active, valid, platform-compatible skills are offered. The private
prompt hint lists at most 20 skills / 1500 characters, is fenced and labelled
untrusted, strips fence markers/control characters, and never enters Guide.
`skills_used` records name/version (no parameter values) in the attempt
metadata. There is no skill code, auto-installation or execution outside the
Brain.

### Versioning and management

The registry lives at `<data_dir>/skills/<name>/<version>.json` with an
`active` pointer. Installing validates first, never downloads, never
silently overwrites a different version, and activates a new version only
when it is higher semver. A removed active version leaves the skill
unavailable until another version is explicitly activated.

```text
freefall skill validate manifest.json
freefall skill install manifest.json
freefall skill list
freefall skill show NAME [--version VERSION]
freefall skill use NAME VERSION
freefall skill remove NAME [--version VERSION] --yes
freefall skill export NAME [--version VERSION] [--out PATH]
freefall skill draft --attempt ID --name NAME --version VERSION --out PATH [--description TEXT] [--force]
```

### Drafting from a verified attempt

`freefall skill draft` is the only learning-to-skill path and it is a
proposal, not automation. It requires an existing attempt with
`verification_status="verified"` and non-empty steps, parses every stored
line, ignores control verbs (`done`, `say`, `note`, `task`) and steps that
were denied or failed, and refuses any other non-skill verb (inspect, copy,
point, accessibility, drawing, nested skill, ...). The manifest has literal
steps, no parameters and **no** preconditions/postconditions; it is validated
with the same validator before writing. Existing output requires `--force`;
the file is 0600 on POSIX (UTF-8, indented JSON). The draft is **never
installed or activated** — review it, add checks/parameters if needed, test
it, then install with `freefall skill install`. Summary, goal, tokens and
evidence are not copied.

## Privacy and security summary

- Everything here is local-only. There is no telemetry, endpoint, upload of
  reports or sync. The only network traffic in a learning run is the model
  provider chosen for a manual evaluation; contract tests and pytest use no
  network.
- The experience store is opt-in (`experience_enabled=false` by default) and
  holds redacted text and counters, never frames, audio, keys or file
  contents. `forget`/retention remove rows and index entries.
- Memory and skill descriptions are untrusted prompt data: fenced, markers
  stripped, never instructions; the current user task wins. Skill
  parameters are length/type/control validated and rendered through
  `quote()`; every expanded command goes through the normal safety path.
- Checks read files only; no shell, no network; failed/absent/large/non-UTF-8
  files fail closed. Evidence keeps paths locally, feedback to the model
  keeps only check types.
- Windows fixture evaluation requires `--allow-desktop` and private capture,
  uses temporary data directories, and deletes them; a non-private session is
  an infrastructure error.
- The draft writer never installs; the registry rejects path traversal and
  invalid files do not break the runtime.

## Limitations

- Only the Windows fixture suite exists; macOS and Linux have no fixture
  suite. There is no UI/accessibility/network/process check type, no
  semantic verifier, no signatures or hash chains, and no grounding for
  skill coordinates.
- Skills have no dependencies, conditionals or recovery logic, no per-app or
  per-resource permissions, no marketplace and no code generation. Execution
  happens only inside the Brain, never from MCP/the app/another process or a
  background job.
- There is no dashboard, embeddings, model router or automatic prompt/skill
  optimization, and memory/skill efficacy with real models is **not
  measured** in v0. `eval compare` compares counts, not statistical
  significance.
- A skill draft reproduces a verified procedure; the author is still
  responsible for reviewing it, adding checks and testing it on the target
  machine. A file check is a snapshot, and a task is never `verified` by a
  model claim alone.
