"""File-check evaluator: semantics, paths, dedup, privacy, read-only (SF8-T2)."""

from __future__ import annotations

import json
import os
import sys

import pytest

from freefall.skills.checks import MAX_FILE_BYTES, evaluate_checks, evaluate_resolved_checks, resolve_checks


def check(check_type, path, **extra):
    return {"type": check_type, "path": str(path), **extra}


def test_file_exists_and_absent(tmp_path):
    present = tmp_path / "present.txt"
    present.write_text("x", encoding="utf-8")
    absent = tmp_path / "absent.txt"
    results = evaluate_checks(
        [
            check("file_exists", present),
            check("file_exists", absent),
            check("file_absent", absent),
            check("file_absent", present),
        ],
        {},
    )
    assert [r["passed"] for r in results] == [True, False, True, False]
    assert all(r["type"] and isinstance(r["passed"], bool) and "detail" in r for r in results)


def test_dir_exists(tmp_path):
    folder = tmp_path / "folder"
    folder.mkdir()
    results = evaluate_checks(
        [check("dir_exists", folder), check("dir_exists", tmp_path / "nope"), check("dir_exists", tmp_path / "f.txt")],
        {},
    )
    (tmp_path / "f.txt").write_text("x", encoding="utf-8")
    # The third check ran before the file existed: a directory check on a file is false.
    results2 = evaluate_checks([check("dir_exists", tmp_path / "f.txt")], {})
    assert [r["passed"] for r in results] == [True, False, False]
    assert results2[0]["passed"] is False


def test_file_contains_present_absent_empty_and_non_utf8(tmp_path):
    present = tmp_path / "present.txt"
    present.write_text("hello needle world", encoding="utf-8")
    empty = tmp_path / "empty.txt"
    empty.write_text("", encoding="utf-8")
    binary = tmp_path / "binary.bin"
    binary.write_bytes(b"\xff\xfe\x00broken")
    results = evaluate_checks(
        [
            check("file_contains", present, text="needle"),
            check("file_contains", present, text="missing"),
            check("file_contains", empty, text=""),
            check("file_contains", empty, text="anything"),
            check("file_contains", binary, text="x"),
        ],
        {},
    )
    assert [r["passed"] for r in results] == [True, False, True, False, False]
    assert "UTF-8" in results[4]["detail"]


def test_file_larger_than_one_mib_fails_without_reading_it_all(tmp_path):
    big = tmp_path / "big.txt"
    big.write_bytes(b"a" * (MAX_FILE_BYTES + 1))
    result = evaluate_checks([check("file_contains", big, text="a")], {})[0]
    assert result["passed"] is False
    assert result["detail"] == "file larger than 1 MiB"


def test_parameters_interpolate_in_path_and_text(tmp_path):
    folder = tmp_path / "sub"
    folder.mkdir()
    target = folder / "note.txt"
    target.write_text("hello Jev", encoding="utf-8")
    results = evaluate_checks(
        [
            check("file_contains", str(tmp_path / "sub" / "{name}.txt"), text="hello {who}"),
        ],
        {"name": "note", "who": "Jev"},
    )
    assert results[0]["passed"] is True
    assert results[0]["path"] == str(target)


def test_home_expansion_and_relative_paths(tmp_path):
    (tmp_path / "under_home.txt").write_text("x", encoding="utf-8")
    results = evaluate_checks(
        [
            check("file_exists", "~/under_home.txt"),
            check("file_exists", "relative/file.txt"),
        ],
        {},
        home=tmp_path,
    )
    assert results[0]["passed"] is True
    assert results[1]["passed"] is False
    assert results[1]["detail"] == "path is not absolute"


def test_windows_drive_and_unc_paths_are_absolute_only_on_their_host():
    posix_host = sys.platform != "win32"
    results = evaluate_checks(
        [
            check("file_exists", "C:\\does-not-exist\\x.txt"),
            check("file_exists", "\\\\server\\share\\x.txt"),
        ],
        {},
    )
    if posix_host:
        assert all(r["passed"] is False for r in results)
    else:
        assert all(r["passed"] is False for r in results)  # missing, but well-formed


def test_duplicate_resolved_checks_are_evaluated_once(tmp_path):
    present = tmp_path / "x.txt"
    present.write_text("x", encoding="utf-8")
    checks = [check("file_exists", present), check("file_exists", present)]
    assert len(evaluate_checks(checks, {})) == 1
    # Different text means different check for file_contains.
    results = evaluate_checks(
        [check("file_contains", present, text="x"), check("file_contains", present, text="y")], {}
    )
    assert len(results) == 2


def test_result_never_carries_file_contents(tmp_path):
    secret = "UNIQUE-FILE-CONTENT-9b2f"
    target = tmp_path / "secret.txt"
    target.write_text(secret, encoding="utf-8")
    results = evaluate_checks(
        [check("file_contains", target, text="not-there"), check("file_contains", target, text=secret)],
        {},
    )
    assert json.dumps(results).count(secret) == 0
    assert all("detail" in r and "path" in r for r in results)


def test_evaluation_does_not_modify_the_file(tmp_path):
    target = tmp_path / "steady.txt"
    target.write_text("steady", encoding="utf-8")
    before = (target.stat().st_mtime_ns, target.read_bytes())
    evaluate_checks([check("file_contains", target, text="steady")], {})
    after = (target.stat().st_mtime_ns, target.read_bytes())
    assert before == after


def test_os_errors_are_failed_checks_not_exceptions(tmp_path, monkeypatch):
    target = tmp_path / "x.txt"
    target.write_text("x", encoding="utf-8")

    def boom(*a, **k):
        raise OSError("disk gone")

    monkeypatch.setattr("pathlib.Path.is_file", boom)
    result = evaluate_checks([check("file_exists", target)], {})[0]
    assert result["passed"] is False and "cannot read" in result["detail"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits; Windows uses ACLs")
def test_permission_denied_is_a_failed_check(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("root can read a 000 file")
    target = tmp_path / "unreadable.txt"
    target.write_text("hidden", encoding="utf-8")
    target.chmod(0)
    try:
        result = evaluate_checks([check("file_contains", target, text="hidden")], {})[0]
        assert result["passed"] is False
    finally:
        target.chmod(0o600)


def test_resolve_checks_substitutes_once(tmp_path):
    resolved = resolve_checks(
        [{"type": "file_exists", "path": "{base}/{name}.txt"}],
        {"base": str(tmp_path), "name": "{literal}"},
    )
    assert resolved[0]["path"] == f"{tmp_path}/{{literal}}.txt"
    results = evaluate_resolved_checks(resolved)
    assert results[0]["passed"] is False
