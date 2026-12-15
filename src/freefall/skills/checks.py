"""File checks for skill preconditions and postconditions (§4.4).

Read-only queries on the brain's host: no shell, no network, no engine, no
environment-variable expansion and no writes. A check result carries the
resolved local path for the attempt evidence, never file contents.
"""

from __future__ import annotations

from pathlib import Path

from .model import PLACEHOLDER_RE

MAX_FILE_BYTES = 1024 * 1024


def interpolate(text: str, params: dict[str, str]) -> str:
    """Substitute every `{param}` with its validated invocation value."""

    def replace(match) -> str:
        name = match.group(1)
        if name not in params:
            raise ValueError(f"unknown placeholder parameter {name!r}")
        return params[name]

    return PLACEHOLDER_RE.sub(replace, text)


def resolve_checks(checks: list[dict] | tuple[dict, ...], params: dict[str, str]) -> list[dict]:
    """Return checks with `{param}` placeholders substituted (no ~ expansion)."""
    resolved: list[dict] = []
    for check in checks:
        item = {"type": check["type"], "path": interpolate(check["path"], params)}
        if check["type"] == "file_contains":
            item["text"] = interpolate(check.get("text", ""), params)
        resolved.append(item)
    return resolved


def _expand_home(raw: str, home: Path) -> Path:
    """Expand a leading `~` against `home`; never environment variables."""
    if raw == "~":
        return home
    if raw.startswith("~/") or raw.startswith("~\\"):
        return home / raw[2:]
    if raw.startswith("~"):
        try:
            return Path(raw).expanduser()
        except (KeyError, RuntimeError):
            return Path(raw)
    return Path(raw)


def _result(check_type: str, passed: bool, detail: str, path: str) -> dict:
    return {"type": check_type, "passed": bool(passed), "detail": detail, "path": path}


def evaluate_resolved_checks(checks: list[dict] | tuple[dict, ...], *, home: Path | None = None) -> list[dict]:
    """Evaluate checks whose placeholders are already substituted.

    Identical resolved checks (type, expanded path, text) are evaluated once,
    preserving order. Any filesystem failure is a failed check, never an
    exception leaking content or paths into feedback.
    """
    home = Path.home() if home is None else Path(home)
    results: list[dict] = []
    seen: set[tuple[str, str, str]] = set()
    for check in checks:
        check_type = check.get("type", "")
        raw_path = check.get("path", "")
        text = check.get("text", "")
        try:
            expanded = _expand_home(raw_path, home)
            path_text = str(expanded)
        except (OSError, ValueError, TypeError):
            results.append(_result(check_type, False, "invalid path", str(raw_path)))
            continue
        key = (check_type, path_text, text if check_type == "file_contains" else "")
        if key in seen:
            continue
        seen.add(key)
        if not expanded.is_absolute():
            results.append(_result(check_type, False, "path is not absolute", path_text))
            continue
        try:
            if check_type == "file_exists":
                passed = expanded.is_file()
                detail = "" if passed else "file not found"
            elif check_type == "file_absent":
                passed = not expanded.exists()
                detail = "" if passed else "path exists"
            elif check_type == "dir_exists":
                passed = expanded.is_dir()
                detail = "" if passed else "directory not found"
            elif check_type == "file_contains":
                if not expanded.is_file():
                    results.append(_result(check_type, False, "not a regular file", path_text))
                    continue
                size = expanded.stat().st_size
                if size > MAX_FILE_BYTES:
                    results.append(_result(check_type, False, "file larger than 1 MiB", path_text))
                    continue
                with expanded.open("rb") as fh:
                    data = fh.read(MAX_FILE_BYTES + 1)
                if len(data) > MAX_FILE_BYTES:
                    results.append(_result(check_type, False, "file larger than 1 MiB", path_text))
                    continue
                try:
                    content = data.decode("utf-8")
                except UnicodeDecodeError:
                    results.append(_result(check_type, False, "file is not valid UTF-8", path_text))
                    continue
                passed = text in content
                detail = "" if passed else "text not found"
            else:
                passed = False
                detail = "unsupported check type"
        except PermissionError:
            passed = False
            detail = "permission denied"
        except OSError:
            passed = False
            detail = "cannot read path"
        results.append(_result(check_type, passed, detail, path_text))
    return results


def evaluate_checks(
    checks: list[dict] | tuple[dict, ...], params: dict[str, str], *, home: Path | None = None
) -> list[dict]:
    """Interpolate and evaluate checks; the public entry point for callers."""
    return evaluate_resolved_checks(resolve_checks(checks, params), home=home)
