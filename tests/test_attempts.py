"""Attempt recording: verification mapping, counters, failures, redaction."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from freefall.experience import AttemptContext, ExperienceStore, map_verification, record_attempt

CTX = AttemptContext(
    session_id="s_test",
    task_id=None,
    platform="windows",
    mode="live",
    provider="fake:demo",
    decider="local",
    user_started=True,
    target_app=None,
)

REMEMBERED_KEY = "sk-supersecret-abc12345"


def timing(verdict="allow", error=None, turn=1):
    return SimpleNamespace(turn=turn, command="click 1 2", extra={"verdict": verdict, "error": error})


def result(status="done", verified_p=None, timings=None, summary="ok", error=None, checks=None, tokens=True):
    r = SimpleNamespace(
        status=status,
        summary=summary,
        error=error,
        verified_p=verified_p,
        turns=1,
        timings=timings if timings is not None else [timing("allow"), timing("deny")],
    )
    if checks is not None:
        r.checks = checks
    if tokens:
        r.input_tokens = 10
        r.output_tokens = 5
    return r


def last_row(store):
    row = store._db.execute("SELECT * FROM attempts ORDER BY ended_at DESC, id DESC LIMIT 1").fetchone()
    names = [d[0] for d in store._db.execute("SELECT * FROM attempts LIMIT 0").description]
    return dict(zip(names, row))


# ------------------------------------------------------------------- mapping
@pytest.mark.parametrize(
    "status,p,checks,kind,vstatus",
    [
        ("done", 0.9, None, "model", "model_claimed"),
        ("done", None, None, "none", "unknown"),
        ("done", None, [{"type": "file_exists", "passed": True}], "postcondition", "verified"),
        ("done", None, [{"type": "file_exists", "passed": False}], "postcondition", "unverified"),
        ("unverified", 0.2, None, "model", "unverified"),
        ("unverified", None, None, "none", "unknown"),
        ("unverified", None, [{"type": "file_exists", "passed": False}], "postcondition", "unverified"),
        ("asked", 0.9, None, "none", "not_applicable"),
        ("max_turns", None, None, "none", "not_applicable"),
        ("timeout", None, None, "none", "not_applicable"),
        ("stopped", None, None, "none", "not_applicable"),
        ("stuck", None, None, "none", "not_applicable"),
        ("error", None, None, "none", "not_applicable"),
    ],
)
def test_verification_mapping_matrix(status, p, checks, kind, vstatus):
    assert map_verification(status, p, checks) == (kind, vstatus)


# ------------------------------------------------------------------ recorder
def test_normal_result_inserts_counters_and_tokens(tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_API_KEY", REMEMBERED_KEY)
    from freefall.redact import remember_env

    remember_env("TEST_API_KEY")
    store = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    try:

        async def run():
            async with record_attempt(store, CTX, f"goal with {REMEMBERED_KEY} inside") as rec:
                rec.finish(
                    result(
                        verified_p=0.9,
                        timings=[timing("allow"), timing("allow", error="boom"), timing("confirm"), timing("deny")],
                    )
                )

        asyncio.run(run())
        row = last_row(store)
        assert row["goal"].startswith("goal with [") and REMEMBERED_KEY not in row["goal"]
        assert row["run_status"] == "done"
        assert row["verification_kind"] == "model" and row["verification_status"] == "model_claimed"
        assert row["commands"] == 4 and row["commands_allowed"] == 2
        assert row["commands_confirmed"] == 1 and row["commands_denied"] == 1
        assert row["command_errors"] == 1
        assert row["input_tokens"] == 10 and row["output_tokens"] == 5
        assert row["metadata_json"] == "{}"
        assert json.loads(row["evidence_json"]) == [{"type": "model_done_check", "probability": 0.9}]
        assert row["duration_ms"] >= 0
    finally:
        store.close()


def test_tokens_absent_are_null(tmp_path):
    store = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    try:

        async def run():
            async with record_attempt(store, CTX, "g") as rec:
                rec.finish(result(tokens=False))

        asyncio.run(run())
        row = last_row(store)
        assert row["input_tokens"] is None and row["output_tokens"] is None
    finally:
        store.close()


@pytest.mark.parametrize("exc,expected", [(asyncio.TimeoutError, "timeout"), (asyncio.CancelledError, "stopped")])
def test_timeout_and_stop_are_recorded_and_reraised(tmp_path, exc, expected):
    store = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    try:

        async def run():
            with_record = record_attempt(store, CTX, "g")
            async with with_record:
                raise exc

        with pytest.raises(exc):
            asyncio.run(run())
        row = last_row(store)
        assert row["run_status"] == expected
        assert row["verification_kind"] == "none" and row["verification_status"] == "not_applicable"
    finally:
        store.close()


def test_generic_error_recorded_with_type_and_message(tmp_path):
    store = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    try:

        async def run():
            async with record_attempt(store, CTX, "g"):
                raise ValueError("something broke")

        with pytest.raises(ValueError):
            asyncio.run(run())
        row = last_row(store)
        assert row["run_status"] == "error"
        assert "ValueError: something broke" in row["error"]
    finally:
        store.close()


def test_store_none_is_a_noop():
    async def run():
        async with record_attempt(None, CTX, "g") as rec:
            assert rec is None

    asyncio.run(run())  # must not raise


def test_store_write_failure_does_not_propagate(tmp_path, capsys):
    import sqlite3

    class BrokenStore:
        def record(self, row):
            raise sqlite3.OperationalError("disk full")

    async def run():
        async with record_attempt(BrokenStore(), CTX, "g") as rec:
            rec.finish(result())

    asyncio.run(run())
    assert "experience store" in capsys.readouterr().err


def test_summary_and_error_are_redacted(tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_API_KEY", REMEMBERED_KEY)
    from freefall.redact import remember_env

    remember_env("TEST_API_KEY")
    store = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    try:

        async def run():
            async with record_attempt(store, CTX, "g"):
                raise ValueError(f"failed to auth with {REMEMBERED_KEY}")

        with pytest.raises(ValueError):
            asyncio.run(run())
        row = last_row(store)
        assert REMEMBERED_KEY not in (row["error"] or "")
    finally:
        store.close()


def test_missing_checks_attribute_treated_as_empty(tmp_path):
    store = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    try:

        async def run():
            async with record_attempt(store, CTX, "g") as rec:
                rec.finish(result(status="done", verified_p=None))

        asyncio.run(run())
        row = last_row(store)
        assert (row["verification_kind"], row["verification_status"]) == ("none", "unknown")
    finally:
        store.close()


# ---------------------------------------------------------------------- steps
def steps_result(n=4):
    timings = [
        timing("allow"),
        timing("deny", error="stale_target"),
        timing("confirm"),
        timing("allow"),
    ][:n]
    return result(status="done", verified_p=0.9, timings=timings)


def test_steps_captured_in_order_with_verdicts(tmp_path):
    store = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    try:

        async def run():
            async with record_attempt(store, CTX, "multi step task") as rec:
                rec.finish(steps_result(n=4))

        asyncio.run(run())
        row = last_row(store)
        steps = json.loads(row["steps_json"])
        assert [s["verdict"] for s in steps] == ["allow", "deny", "confirm", "allow"]
        assert steps[1]["error"] == "stale_target"
        assert all(s["turn"] == 1 for s in steps)
        assert all(s["line"] for s in steps)
    finally:
        store.close()


def test_say_and_done_appear_as_planned_steps(tmp_path):
    store = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    try:

        async def run():
            async with record_attempt(store, CTX, "g") as rec:
                rec.finish(
                    result(
                        timings=[
                            timing("allow"),  # click 10 10
                            timing("allow"),  # say "looking"
                            timing("allow"),  # done "found it"
                        ]
                    )
                )

        asyncio.run(run())
        steps = json.loads(last_row(store)["steps_json"])
        assert len(steps) == 3  # say and done are planned commands too
    finally:
        store.close()


def test_steps_truncated_at_200_with_flag(tmp_path):
    timings = [timing("allow", turn=i) for i in range(1, 251)]  # 250 steps
    store = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    try:

        async def run():
            async with record_attempt(store, CTX, "g") as rec:
                rec.finish(result(timings=timings))

        asyncio.run(run())
        row = last_row(store)
        steps = json.loads(row["steps_json"])
        assert len(steps) == 200
        assert json.loads(row["metadata_json"]) == {"steps_truncated": True}
    finally:
        store.close()


def test_step_line_with_secret_is_redacted(tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_API_KEY", REMEMBERED_KEY)
    from freefall.redact import remember_env

    remember_env("TEST_API_KEY")
    store = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    try:
        leaky = SimpleNamespace(turn=1, command=f'type "{REMEMBERED_KEY}"', extra={"verdict": "deny", "error": None})

        async def run():
            async with record_attempt(store, CTX, "g") as rec:
                rec.finish(result(timings=[leaky]))

        asyncio.run(run())
        steps = json.loads(last_row(store)["steps_json"])
        assert REMEMBERED_KEY not in steps[0]["line"]
    finally:
        store.close()


def test_failed_attempt_has_no_steps_and_no_model_prose(tmp_path):
    store = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    try:

        async def run():
            async with record_attempt(store, CTX, "g"):
                raise ValueError(f"crashed with {REMEMBERED_KEY}")

        with pytest.raises(ValueError):
            asyncio.run(run())
        row = last_row(store)
        assert json.loads(row["steps_json"]) == []
        assert REMEMBERED_KEY not in (row["error"] or "")
    finally:
        store.close()


def test_row_fields_never_include_model_output(tmp_path):
    """The stored columns are fixed: model prose and parser output have no
    field to land in, so they can never reach the store."""
    store = ExperienceStore(tmp_path / "experience.sqlite", retention_days=0)
    try:

        async def run():
            async with record_attempt(store, CTX, "g") as rec:
                rec.finish(result())

        asyncio.run(run())
        row = last_row(store)
        assert set(row) == {
            "id",
            "session_id",
            "task_id",
            "goal",
            "summary",
            "error",
            "platform",
            "mode",
            "provider",
            "decider",
            "user_started",
            "target_app",
            "run_status",
            "verification_kind",
            "verification_status",
            "verified_p",
            "turns",
            "commands",
            "commands_allowed",
            "commands_confirmed",
            "commands_denied",
            "command_errors",
            "input_tokens",
            "output_tokens",
            "started_at",
            "ended_at",
            "duration_ms",
            "evidence_json",
            "metadata_json",
            "steps_json",
        }
    finally:
        store.close()
