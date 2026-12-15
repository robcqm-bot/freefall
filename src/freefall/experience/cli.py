"""`freefall experience`: manage the local attempt store (docs/learning.md).

Management commands open an existing store even when experience_enabled is
false, and never create one: querying a missing store is not an error. All
SQLite failures print and return 1 — no tracebacks reach the user.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

JSON_FIELDS = ("evidence_json", "metadata_json", "steps_json")


def run(args) -> int:
    handler = {
        "status": _status,
        "list": _list,
        "show": _show,
        "forget": _forget,
        "search": _search,
        "report": _report,
    }.get(getattr(args, "experience_cmd", ""))
    if handler is None:
        print("error: unknown experience subcommand", file=sys.stderr)
        return 2
    try:
        return handler(args)
    except sqlite3.Error as exc:
        print(f"error: experience store: {exc}", file=sys.stderr)
        return 1


def _data_dir(args) -> Path:
    from ..config import load_config

    return Path(load_config(getattr(args, "config", None)).data_dir)


def _store_path(args) -> Path:
    return _data_dir(args) / "experience.sqlite"


def _open_for_management(args):
    from .store import open_existing

    return open_existing(_store_path(args))


def _iso(timestamp: float | None) -> str:
    if timestamp is None:
        return "-"
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat(timespec="seconds")


def _row_pretty(row: dict) -> dict:
    pretty = dict(row)
    for name in JSON_FIELDS:
        try:
            pretty[name] = json.loads(row.get(name) or "[]")
        except json.JSONDecodeError:
            pass
    for stamp in ("started_at", "ended_at"):
        pretty[stamp] = _iso(row.get(stamp))
    return pretty


def _status(args) -> int:
    from ..config import load_config

    cfg = load_config(getattr(args, "config", None))
    path = _store_path(args)
    print(f"experience_enabled: {cfg.experience_enabled}")
    print(f"path: {path}")
    print(f"exists: {path.is_file()}")
    if path.is_file():
        store = _open_for_management(args)
        if store is None:
            print("exists: False")
            print("retention_days: -")
            return 0
        try:
            print(f"schema_version: {store.schema_version()}")
            print(f"rows: {store.count()}")
            span = store.oldest_newest()
            if span:
                print(f"oldest: {_iso(span[0])}")
                print(f"newest: {_iso(span[1])}")
        finally:
            store.close()
    print(f"retention_days: {cfg.experience_retention_days}")
    return 0


def _list(args) -> int:
    limit = getattr(args, "limit", 20)
    if limit < 1 or limit > 200:
        print("error: --limit must be an integer in 1..200", file=sys.stderr)
        return 2
    store = _open_for_management(args)
    if store is None:
        print("no experience store")
        return 0
    try:
        for row in store.list_rows(limit):
            goal = (row.get("goal") or "")[:80]
            print(
                f"{row['id']}\t{_iso(row.get('ended_at'))}\t{row.get('platform')}\t{row.get('mode')}"
                f"\t{row.get('run_status')}\t{row.get('verification_status')}\t{goal}"
            )
    finally:
        store.close()
    return 0


def _show(args) -> int:
    store = _open_for_management(args)
    if store is None:
        print("no experience store", file=sys.stderr)
        return 1
    try:
        row = store.get(args.id)
        if row is None:
            print(f"error: no attempt with id {args.id!r}", file=sys.stderr)
            return 1
        print(json.dumps(_row_pretty(row), indent=2, sort_keys=True))
        return 0
    finally:
        store.close()


def _search(args) -> int:
    from ..experience.retrieve import search as lexical_search
    from ..experience.retrieve import terms

    limit = getattr(args, "limit", 5)
    if limit < 1 or limit > 50:
        print("error: --limit must be an integer in 1..50", file=sys.stderr)
        return 2
    query = getattr(args, "query", "")
    if not terms(query):
        print("no searchable terms in the query (3+ character words)")
        return 0
    store = _open_for_management(args)
    if store is None:
        print("no experience store")
        return 0
    try:
        # Management search looks across every platform: no filter here.
        rows = lexical_search(store, query, limit=limit)
    finally:
        store.close()
    if not rows:
        print("no matching attempts")
        return 0
    for row in rows:
        goal = (row.get("goal") or "")[:120]
        print(f"{row['id']}\t{_iso(row.get('ended_at'))}\t{row.get('platform')}\t{row.get('run_status')}\t{goal}")
    return 0


def _forget(args) -> int:
    chosen = []
    if getattr(args, "id", None):
        chosen.append("id")
    if getattr(args, "all", False):
        chosen.append("all")
    if getattr(args, "before", None):
        chosen.append("before")
    if len(chosen) != 1:
        print("error: forget takes exactly one of --id, --all or --before", file=sys.stderr)
        return 2
    if not getattr(args, "yes", False):
        print("error: forgetting attempts is destructive; pass --yes", file=sys.stderr)
        return 2
    before = getattr(args, "before", None)
    timestamp = None
    if before is not None:
        try:
            timestamp = datetime.strptime(before, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()
        except ValueError:
            print(f"error: --before expects YYYY-MM-DD, got {before!r}", file=sys.stderr)
            return 2
    store = _open_for_management(args)
    if store is None:
        print(0)
        return 0
    try:
        if chosen == ["id"]:
            deleted = 1 if store.delete_attempt(args.id) else 0
        elif chosen == ["all"]:
            deleted = store.delete_all()
        else:
            deleted = store.delete_before(timestamp)
        store.vacuum()
    finally:
        store.close()
    print(deleted)
    return 0


def _report(args) -> int:
    from ..config import load_config
    from .report import build_report, report_json, report_markdown, write_report_text

    cfg = load_config(getattr(args, "config", None))
    path = Path(cfg.data_dir) / "experience.sqlite"
    fmt = getattr(args, "format", "md")
    store = _open_for_management(args)
    try:
        report = build_report(
            store,
            store_path=path,
            retention_days=cfg.experience_retention_days,
        )
    finally:
        if store is not None:
            store.close()
    text = report_json(report) + "\n" if fmt == "json" else report_markdown(report)
    out = getattr(args, "out", None)
    if out:
        try:
            write_report_text(text, out)
        except OSError as exc:
            print(f"error: cannot write report: {exc.strerror or exc}", file=sys.stderr)
            return 1
        print(f"wrote {out}")
    else:
        sys.stdout.write(text)
    return 0
