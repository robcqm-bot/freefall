"""Attempt recording through the CLI and through Session.plan directly."""

import asyncio
import sys
from types import SimpleNamespace

import pytest

from freefall.config import Config
from freefall.experience import ExperienceStore
from freefall.providers.fake import FakeProvider
from freefall.server.session import Session

requires_live_backend = pytest.mark.skipif(
    sys.platform not in ("darwin", "win32"),
    reason="the CLI live input backend exists only on macOS and Windows",
)


def rows(store):
    return store._db.execute("SELECT * FROM attempts ORDER BY ended_at, id").fetchall()


def make_session(tmp_path, mode="background", **cfg_over):
    cfg = Config(provider="fake", decider="local", data_dir=str(tmp_path), experience_enabled=True, **cfg_over)
    s = Session(cfg)
    s.mode = mode

    async def noop(*a, **k):
        return None

    s.fresh = noop
    s.publish_tasks = noop
    s.label = noop
    s.remember = lambda *a, **k: None
    return s


class FakeBrain:
    def __init__(self, outcome):
        self.cfg = SimpleNamespace(guide=False)
        self.provider = SimpleNamespace(name="fake:scripted")
        self.decider = SimpleNamespace(name="local")
        self.said = []
        self.confirmed = []
        self._outcome = outcome

    async def run(self, title):
        if isinstance(self._outcome, BaseException):
            raise self._outcome
        return self._outcome


def fake_result(status="done", summary="ok", verified_p=None):
    return SimpleNamespace(
        status=status,
        summary=summary,
        turns=1,
        commands=1,
        timings=[],
        error=None,
        verified_p=verified_p,
        input_tokens=None,
        output_tokens=None,
    )


def test_background_plan_records_an_attempt(tmp_path):
    s = make_session(tmp_path, mode="background")
    store = s.experience
    try:
        t = s.tasks.add("open the downloads folder", activate=True)
        s.user_tasks.add(t.id)
        asyncio.run(s.plan(FakeBrain(fake_result()), t))
        rows_ = rows(store)
        assert len(rows_) == 1
        names = [d[0] for d in store._db.execute("SELECT * FROM attempts LIMIT 0").description]
        row = dict(zip(names, rows_[0]))
        assert row["session_id"] == s.id
        assert row["task_id"] == t.id
        assert row["mode"] == "background"
        assert row["provider"] == "fake:scripted"
        assert row["decider"] == "local"
        assert row["user_started"] == 1
        assert row["run_status"] == "done"
        assert row["goal"] == "open the downloads folder"
    finally:
        store.close()


def test_dry_run_and_guide_record_nothing(tmp_path):
    for mode in ("dry-run", "guide"):
        s = make_session(tmp_path, mode=mode)
        store = s.experience
        try:
            t = s.tasks.add("find the cheapest flight", activate=True)
            asyncio.run(s.plan(FakeBrain(fake_result()), t))
            assert rows(store) == []
        finally:
            store.close()


def test_session_timeout_records_timeout(tmp_path):
    s = make_session(tmp_path, mode="background")
    store = s.experience
    try:
        t = s.tasks.add("slow task", activate=True)
        asyncio.run(s.plan(FakeBrain(TimeoutError()), t))
        rows_ = rows(store)
        assert len(rows_) == 1
        names = [d[0] for d in store._db.execute("SELECT * FROM attempts LIMIT 0").description]
        row = dict(zip(names, rows_[0]))
        assert row["run_status"] == "timeout"
        assert (row["verification_kind"], row["verification_status"]) == ("none", "not_applicable")
        assert t.id in s.stopped
    finally:
        store.close()


def test_session_cancel_records_stopped_and_propagates(tmp_path):
    s = make_session(tmp_path, mode="background")
    store = s.experience
    try:
        t = s.tasks.add("cancellable task", activate=True)
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(s.plan(FakeBrain(asyncio.CancelledError()), t))
        names = [d[0] for d in store._db.execute("SELECT * FROM attempts LIMIT 0").description]
        row = dict(zip(names, rows(store)[0]))
        assert row["run_status"] == "stopped"
    finally:
        store.close()


def test_session_crash_records_error_and_keeps_flow(tmp_path):
    s = make_session(tmp_path, mode="background")
    store = s.experience
    try:
        t = s.tasks.add("crashing task", activate=True)
        asyncio.run(s.plan(FakeBrain(ValueError("boom")), t))
        names = [d[0] for d in store._db.execute("SELECT * FROM attempts LIMIT 0").description]
        row = dict(zip(names, rows(store)[0]))
        assert row["run_status"] == "error"
        assert "ValueError" in (row["error"] or "")
        assert t.id in s.stopped
    finally:
        store.close()


def test_session_store_open_failure_warns_and_continues(tmp_path, monkeypatch, capsys):
    cfg = Config(provider="fake", decider="local", data_dir=str(tmp_path), experience_enabled=True)

    def boom(cfg):
        raise OSError("cannot create")

    monkeypatch.setattr("freefall.experience.open_for_runtime", boom)
    s = Session(cfg)
    assert s.experience is None
    assert "experience store unavailable" in capsys.readouterr().err


# ------------------------------------------------------------------- CLI path
class FakeBackend:
    name = "mss"

    def grab(self, display, max_edge):
        from PIL import Image

        return Image.new("RGB", (64, 48), "white")


class FakeCapturer:
    def __init__(self, *a, **k):
        self.stats = {"grabs": 1, "kept": 1, "grab_ms": 1.0, "encode_ms": 1.0, "errors": 0}
        self.last_error = None

    def start(self):
        pass

    def stop(self):
        pass


class FakeMonitor:
    def __init__(self, *a, **k):
        self.error = None

    def start(self):
        return self

    def idle_for(self):
        return float("inf")

    def stop(self):
        pass


class FakeBrainCli:
    def __init__(self, **kwargs):
        self.interrupt = lambda *a: None

    async def run(self, task):
        return SimpleNamespace(
            status="done",
            summary="ok",
            turns=1,
            commands=0,
            timings=[],
            error=None,
            verified_p=None,
            input_tokens=None,
            output_tokens=None,
        )


def cli_args(live):
    return SimpleNamespace(
        live=live,
        yes_live=True,
        no_tap=False,
        text="test task",
        voice=False,
        voice_file=None,
        quiet=True,
        no_confirm=True,
        provider=None,
        decider=None,
        max_turns=None,
        fps=None,
        display=None,
        runs_dir=None,
        key_env=None,
        config=None,
        pointer=None,
        capture_backend="auto",
        exclude_app=None,
        stt=None,
    )


def patch_cli_stack(monkeypatch):
    from freefall.types import DisplayGeometry

    monkeypatch.setattr("freefall.providers.get_provider", lambda *_: FakeProvider(script=['done "ok"\n']))
    monkeypatch.setattr("freefall.capture.backends.make_backend", lambda *a, **k: FakeBackend())
    monkeypatch.setattr(
        "freefall.capture.displays.pick_display",
        lambda *_: DisplayGeometry(1, 0, 0, 64, 48, 1.0),
    )
    monkeypatch.setattr("freefall.capture.displays.cursor_position", lambda: (0, 0))
    monkeypatch.setattr("freefall.capture.capturer.Capturer", FakeCapturer)
    monkeypatch.setattr("freefall.brain.Brain", FakeBrainCli)
    monkeypatch.setattr("freefall.act.interrupt.UserInputMonitor", FakeMonitor)


def run_cli(monkeypatch, tmp_path, live):
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("FREEFALL_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("FREEFALL_EXPERIENCE_ENABLED", "1")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-12345678")
    patch_cli_stack(monkeypatch)
    from freefall.cli import cmd_run

    return cmd_run(cli_args(live))


@requires_live_backend
def test_cli_live_records_an_attempt(tmp_path, monkeypatch):
    assert run_cli(monkeypatch, tmp_path, live=True) == 0
    store = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    try:
        rows_ = rows(store)
        assert len(rows_) == 1
        names = [d[0] for d in store._db.execute("SELECT * FROM attempts LIMIT 0").description]
        row = dict(zip(names, rows_[0]))
        assert row["mode"] == "live"
        assert row["goal"] == "test task"
        assert row["user_started"] == 1
    finally:
        store.close()


def test_cli_dry_run_opens_but_records_nothing(tmp_path, monkeypatch):
    assert run_cli(monkeypatch, tmp_path, live=False) == 0
    store = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    try:
        assert rows(store) == []
    finally:
        store.close()


def test_cli_disabled_creates_no_store(tmp_path, monkeypatch):
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("FREEFALL_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.delenv("FREEFALL_EXPERIENCE_ENABLED", raising=False)
    patch_cli_stack(monkeypatch)
    from freefall.cli import cmd_run

    assert cmd_run(cli_args(live=False)) == 0
    assert not (tmp_path / "experience.sqlite").exists()


@requires_live_backend
def test_cli_memory_callback_wiring(tmp_path, monkeypatch):
    """The CLI passes a recall callback when the store is enabled, None otherwise."""

    class RecordingBrain:
        instances = []

        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)
            self.interrupt = lambda *a: None
            RecordingBrain.instances.append(self)

        async def run(self, task):
            return SimpleNamespace(
                status="done",
                summary="ok",
                turns=1,
                commands=0,
                timings=[],
                error=None,
                verified_p=None,
                input_tokens=None,
                output_tokens=None,
            )

    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("FREEFALL_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("FREEFALL_EXPERIENCE_ENABLED", "1")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-12345678")
    patch_cli_stack(monkeypatch)
    monkeypatch.setattr("freefall.brain.Brain", RecordingBrain)
    from freefall.cli import cmd_run

    assert cmd_run(cli_args(live=True)) == 0
    brain = RecordingBrain.instances[-1]
    assert callable(brain.memory)
    hint = brain.memory("open the downloads folder")  # empty store: no hint, no crash
    assert hint is None

    # Disabled: no callback at all.
    RecordingBrain.instances.clear()
    monkeypatch.setenv("FREEFALL_EXPERIENCE_ENABLED", "0")
    assert cmd_run(cli_args(live=True)) == 0
    brain = RecordingBrain.instances[-1]
    assert brain.memory is None
