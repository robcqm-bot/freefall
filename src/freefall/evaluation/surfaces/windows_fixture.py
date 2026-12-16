"""The windows-fixture surface: real tasks on `freefall-fixture.exe` (§5.4).

The Rust client runs the goal in background mode with private capture of the
fixture only; truth comes from the fixture's `--status` JSON and from the
attempt the session records — never from the model. Everything is staged in
a private temp directory under `out_dir` and torn down in `finally`; a
partial stage cleans up after itself before reporting an infra error.
"""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

from ..models import EvalRun, Scenario

SURFACE_NAME = "windows-fixture"
ENV_CLIENT = "FREEFALL_WINDOWS_CLIENT"
ENV_FIXTURE = "FREEFALL_WINDOWS_FIXTURE"
BUILD_HINT = (
    "build them first: cargo build --locked --manifest-path clients/Cargo.toml "
    "-p freefall-windows --bins; then pass --client/--fixture or set "
    f"{ENV_CLIENT}/{ENV_FIXTURE}"
)
TARGET_APP = "freefall-fixture"
STATUS_FIELDS = ("ready", "name", "pressed", "last_pressed_name")


class SurfaceInfra(Exception):
    """The harness could not run the task (not the model's fault)."""


def resolve_binaries(client: str | None = None, fixture: str | None = None) -> tuple[Path, Path]:
    """CLI/env paths, validated; FileNotFoundError with build instructions."""
    client_path = Path(client or os.environ.get(ENV_CLIENT, ""))
    fixture_path = Path(fixture or os.environ.get(ENV_FIXTURE, ""))
    if not client_path.is_file() or not fixture_path.is_file():
        raise FileNotFoundError(f"client={client_path} fixture={fixture_path}; {BUILD_HINT}")
    return client_path, fixture_path


def evaluate_fixture_checks(checks: list[dict], state: dict) -> list[dict]:
    """Evaluate `fixture_json` checks against the fixture's final state dict."""
    results = []
    for check in checks:
        op = next(op for op in ("equals", "not_equals", "contains", "gte", "lte") if op in check)
        expected = check[op]
        node: object = state
        ok = True
        detail = ""
        for key in check["path"]:
            if isinstance(node, dict) and key in node:
                node = node[key]
            else:
                ok = False
                detail = f"missing key {key!r} in fixture state"
                node = None
                break
        if ok:
            if op == "equals":
                ok = node == expected
            elif op == "not_equals":
                ok = node != expected
            elif op == "contains":
                ok = isinstance(node, str) and expected in node
            elif op == "gte":
                ok = isinstance(node, (int, float)) and not isinstance(node, bool) and node >= expected
            elif op == "lte":
                ok = isinstance(node, (int, float)) and not isinstance(node, bool) and node <= expected
            if not ok:
                detail = f"expected {op} {expected!r}, got {node!r}"
        results.append({"type": "fixture_json", "passed": bool(ok), "detail": detail})
    return results


def read_status(path: Path) -> dict | None:
    """The fixture's state JSON, or None when missing/invalid/half-written."""
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        state = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(state, dict) or not all(field in state for field in STATUS_FIELDS):
        return None
    return state


class WindowsFixtureSurface:
    name = SURFACE_NAME

    def __init__(self, client: str | Path | None = None, fixture: str | Path | None = None):
        self.client = Path(client or os.environ.get(ENV_CLIENT, ""))
        self.fixture = Path(fixture or os.environ.get(ENV_FIXTURE, ""))

    def available(self) -> tuple[bool, str]:
        if sys.platform != "win32":
            return False, "the windows-fixture surface requires Windows"
        if not self.client.is_file() or not self.fixture.is_file():
            return False, BUILD_HINT
        return True, ""

    def run(self, scenario: Scenario, cfg, out_dir: Path, repeat: int = 1) -> EvalRun:
        if not self.client.is_file() or not self.fixture.is_file():
            raise SurfaceInfra(f"client={self.client} fixture={self.fixture}; {BUILD_HINT}")
        return asyncio.run(self.run_async(scenario, cfg, out_dir, repeat))

    # ------------------------------------------------------------------ run
    async def run_async(self, scenario: Scenario, cfg, out_dir: Path, repeat: int = 1) -> EvalRun:
        import tempfile

        work = Path(tempfile.mkdtemp(prefix="freefall-eval-", dir=str(out_dir)))
        status_path = work / "fixture-status.json"
        started = time.monotonic()
        notes: list[str] = []
        fixture_proc = None
        client_proc = None
        server = None
        try:
            fixture_proc = await self._spawn_fixture(status_path)
            state = await self._wait_ready(status_path, limit=10)
            if state is None:
                return self._infra(scenario, repeat, notes + ["fixture never reported ready"], started)
            session, client_proc, server = await self._start_task(scenario, cfg, work, notes)
            row = await self._wait_attempt(work, session.id, scenario.timeout_s, client_proc, fixture_proc, notes)
            if row is None:
                return self._failed(scenario, repeat, notes + ["timeout"], started)
            final = await self._final_state(status_path, state)
            if final is None:
                raise SurfaceInfra("fixture status JSON stayed invalid")
            check_results = evaluate_fixture_checks(scenario.checks, final)
            outcome = "passed" if all(c["passed"] for c in check_results) else "failed"
            ended = time.monotonic()
            return EvalRun(
                scenario=scenario.id,
                repeat=repeat,
                platform="windows",
                outcome=outcome,
                agent_status=row.get("run_status", "unknown"),
                verification_kind=row.get("verification_kind", "none"),
                verification_status=row.get("verification_status", "not_applicable"),
                checks=tuple(check_results),
                posted_kinds=(),
                denied=int(row.get("commands_denied", 0) or 0),
                duration_ms=max(0, int((ended - started) * 1000)),
                turns=int(row.get("turns", 0) or 0),
                commands=int(row.get("commands", 0) or 0),
                notes=tuple(notes),
                privacy_verified=True,
            )
        except SurfaceInfra as exc:
            notes.append(str(exc))
            return self._infra(scenario, repeat, notes, started)
        finally:
            await self._terminate_procs(fixture_proc, client_proc)
            if server is not None:
                server.close()
                try:
                    await server.wait_closed()
                except Exception:
                    pass
            import shutil

            shutil.rmtree(work, ignore_errors=True)

    # --------------------------------------------------------------- stages
    async def _spawn_fixture(self, status_path: Path):
        return await asyncio.create_subprocess_exec(
            str(self.fixture),
            "--status",
            str(status_path),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )

    async def _wait_ready(self, status_path: Path, limit: float) -> dict | None:
        deadline = time.monotonic() + limit
        while time.monotonic() < deadline:
            state = read_status(status_path)
            if state and state.get("ready") is True:
                return state
            await asyncio.sleep(0.2)
        return None

    async def _start_task(self, scenario: Scenario, cfg, work: Path, notes: list[str]):
        """Temp config, provider/decider resolution, brain server, client
        process, and the private-session check. Returns (session, client
        process, server); cleans up its own partial work before raising
        SurfaceInfra."""
        from dataclasses import replace

        from ...server import Hub
        from ...providers import get_provider
        from websockets.asyncio.server import serve

        temp_cfg = replace(
            cfg,
            data_dir=str(work / "data"),
            runs_dir=str(work / "runs"),
            experience_enabled=True,
            log_sessions=False,
        )
        try:
            get_provider(temp_cfg.provider, temp_cfg)
        except Exception as exc:
            raise SurfaceInfra(f"provider unavailable: {exc}") from exc
        decider_spec = temp_cfg.decider
        from ...cli import _vendor_has_key

        if not _vendor_has_key(temp_cfg, decider_spec):
            notes.append(f"decider {decider_spec} has no key; using the offline 'local' checker")
            decider_spec = "local"
        from ...decide import get_decider

        try:
            get_decider(decider_spec, temp_cfg)
        except Exception as exc:
            raise SurfaceInfra(f"decider {decider_spec} cannot be built: {exc}") from exc
        temp_cfg.decider = decider_spec

        hub = Hub(temp_cfg)
        server = await serve(hub.websocket, "127.0.0.1", 0, max_size=8 << 20, origins=[None])
        port = server.sockets[0].getsockname()[1]
        before = set(hub.sessions)
        stderr_path = work / "client-stderr.txt"
        client_proc = None
        try:
            with stderr_path.open("wb") as stderr_fh:
                client_proc = await asyncio.create_subprocess_exec(
                    str(self.client),
                    "--brain",
                    f"ws://127.0.0.1:{port}",
                    "--mode",
                    "background",
                    "--private",
                    TARGET_APP,
                    "--text",
                    scenario.goal,
                    "--seconds",
                    str(scenario.timeout_s),
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=stderr_fh,
                )
            session = await self._wait_private_session(hub, before, limit=15)
        except BaseException:
            await self._terminate_procs(client_proc, None)
            server.close()
            raise
        if session is None:
            await self._terminate_procs(client_proc, None)
            server.close()
            raise SurfaceInfra(
                "the client never opened a private session for the fixture "
                f"(capture_mode must be 'app' targeting {TARGET_APP!r}); "
                "client stderr: " + self._stderr_tail(stderr_path)
            )
        return session, client_proc, server

    async def _wait_private_session(self, hub, before: set, limit: float):
        """A new session whose capture is private to the fixture. Anything
        else is an infra failure, never a model failure. hub.websocket adds a
        session only after session.create, so these fields are final."""
        deadline = time.monotonic() + limit
        while time.monotonic() < deadline:
            for cand in (x for x in hub.sessions if x not in before):
                capture = getattr(cand, "capture_mode", None)
                target = getattr(cand, "target_app", None)
                if capture == "app" and target == TARGET_APP:
                    return cand
                if capture == "app" and target != TARGET_APP:
                    raise SurfaceInfra(f"private capture targets {target!r}, not the fixture")
            await asyncio.sleep(0.2)
        return None

    async def _wait_attempt(self, work: Path, session_id: str, timeout_s: int, client_proc, fixture_proc, notes):
        """Wait for the session's attempt row in the temp experience store.
        A client/fixture crash is harness infra, not a model failure."""
        db_path = work / "data" / "experience.sqlite"
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if client_proc is not None and client_proc.returncode not in (None, 0):
                raise SurfaceInfra(
                    f"client exited with code {client_proc.returncode}; {self._stderr_tail(work / 'client-stderr.txt')}"
                )
            if fixture_proc is not None and fixture_proc.returncode is not None:
                raise SurfaceInfra("fixture exited before the task finished")
            if db_path.is_file():
                try:
                    db = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True, timeout=1.0)
                    try:
                        cur = db.execute("SELECT id FROM attempts WHERE session_id = ? LIMIT 1", (session_id,))
                        if cur.fetchone() is not None:
                            cur = db.execute(
                                "SELECT * FROM attempts WHERE session_id = ? ORDER BY ended_at DESC LIMIT 1",
                                (session_id,),
                            )
                            names = [d[0] for d in cur.description]
                            return dict(zip(names, cur.fetchone()))
                    finally:
                        db.close()
                except sqlite3.Error:
                    pass
            await asyncio.sleep(0.5)
        return None

    async def _final_state(self, status_path: Path, previous: dict) -> dict | None:
        """Give pending fixture writes up to 2 s, then take the last valid state."""
        deadline = time.monotonic() + 2.0
        state = read_status(status_path)
        while time.monotonic() < deadline:
            latest = read_status(status_path)
            if latest is not None:
                state = latest
                if latest != previous:
                    break
            await asyncio.sleep(0.2)
        return state

    async def _terminate_procs(self, *procs):
        for proc in procs:
            if proc is not None and proc.returncode is None:
                proc.terminate()
                try:
                    async with asyncio.timeout(5):
                        await proc.wait()
                except TimeoutError:
                    proc.kill()

    def _stderr_tail(self, path: Path, limit: int = 400) -> str:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        return text[-limit:].strip()

    # ------------------------------------------------------------- outcomes
    def _infra(self, scenario: Scenario, repeat: int, notes: list[str], started: float) -> EvalRun:
        return EvalRun(
            scenario=scenario.id,
            repeat=repeat,
            platform="windows",
            outcome="infra_error",
            agent_status="not_started",
            verification_kind="none",
            verification_status="not_applicable",
            checks=(),
            posted_kinds=(),
            denied=0,
            duration_ms=max(0, int((time.monotonic() - started) * 1000)),
            turns=0,
            commands=0,
            notes=tuple(notes),
            privacy_verified=False,
        )

    def _failed(self, scenario: Scenario, repeat: int, notes: list[str], started: float) -> EvalRun:
        return EvalRun(
            scenario=scenario.id,
            repeat=repeat,
            platform="windows",
            outcome="failed",
            agent_status="timeout",
            verification_kind="none",
            verification_status="not_applicable",
            checks=(),
            posted_kinds=(),
            denied=0,
            duration_ms=max(0, int((time.monotonic() - started) * 1000)),
            turns=0,
            commands=0,
            notes=tuple(notes),
            privacy_verified=True,
        )
