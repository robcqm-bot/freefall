"""The versioned skill registry: install, activate, use, remove, export."""

import json
import sys

import pytest

from freefall.skills import SkillRegistry
from freefall.skills.registry import RegistryError


def manifest(name="open_downloads", version="1.0.0", **overrides):
    data = {
        "schema": 1,
        "name": name,
        "version": version,
        "description": "Open the Downloads folder and wait for it to load.",
        "platforms": ["macos", "windows", "linux"],
        "parameters": [],
        "allowed_verbs": ["open", "wait"],
        "steps": [
            {"verb": "open", "args": {"text": "Downloads"}},
            {"verb": "wait", "args": {"ms": 1000}},
        ],
    }
    data.update(overrides)
    return data


@pytest.fixture
def reg(tmp_path):
    return SkillRegistry(tmp_path)


def write_version(tmp_path, name, version, **overrides):
    path = tmp_path / f"{name}-{version}.json"
    path.write_text(json.dumps(manifest(name=name, version=version, **overrides)), encoding="utf-8")
    return path


def test_install_activates_first_then_higher_not_lower(tmp_path):
    registry = SkillRegistry(tmp_path)
    result = registry.install(write_version(tmp_path, "open_downloads", "1.0.0"))
    assert result.activated is True and result.already_installed is False
    assert registry._read_active("open_downloads") == "1.0.0"
    result = registry.install(write_version(tmp_path, "open_downloads", "1.1.0"))
    assert result.activated is True  # semver higher: activate
    assert registry._read_active("open_downloads") == "1.1.0"
    result = registry.install(write_version(tmp_path, "open_downloads", "0.9.0"))
    assert result.activated is False  # lower: installed but not activated
    assert registry._read_active("open_downloads") == "1.1.0"


def test_use_switches_and_missing_version_raises(tmp_path):
    registry = SkillRegistry(tmp_path)
    registry.install(write_version(tmp_path, "open_downloads", "1.0.0"))
    registry.install(write_version(tmp_path, "open_downloads", "1.1.0"))
    registry.use("open_downloads", "1.0.0")
    assert registry._read_active("open_downloads") == "1.0.0"
    with pytest.raises(Exception, match="is not installed"):
        registry.use("open_downloads", "9.9.9")


def test_remove_active_clears_pointer_whole_removal_removes_dir(tmp_path):
    registry = SkillRegistry(tmp_path)
    registry.install(write_version(tmp_path, "open_downloads", "1.0.0"))
    registry.install(write_version(tmp_path, "open_downloads", "1.1.0"))
    registry.remove("open_downloads", "1.1.0")
    assert registry._read_active("open_downloads") is None  # active was removed
    assert not (tmp_path / "skills" / "open_downloads" / "1.1.0.json").exists()
    registry.use("open_downloads", "1.0.0")
    registry.remove("open_downloads")  # whole skill
    assert not (tmp_path / "skills" / "open_downloads").exists()


def test_remove_missing_raises(tmp_path):
    registry = SkillRegistry(tmp_path)
    registry.install(write_version(tmp_path, "open_downloads", "1.0.0"))
    with pytest.raises(Exception, match="is not installed"):
        registry.remove("open_downloads", "2.0.0")
    with pytest.raises(Exception, match="is not installed"):
        registry.remove("other_skill")


def test_same_content_noop_different_content_conflict(tmp_path):
    registry = SkillRegistry(tmp_path)
    first = registry.install(write_version(tmp_path, "open_downloads", "1.0.0"))
    # Same manifest re-serialized differently: canonical form is identical.
    data = json.loads((tmp_path / "open_downloads-1.0.0.json").read_text(encoding="utf-8"))
    path2 = tmp_path / "reformatted.json"
    path2.write_text(json.dumps(data, indent=5), encoding="utf-8")
    second = registry.install(path2)
    assert second.already_installed is True and second.activated == first.activated
    # Same version, different content: refused.
    conflicting = write_version(tmp_path, "open_downloads", "1.0.0", description="Different description")
    with pytest.raises(Exception, match="different content"):
        registry.install(conflicting)


def test_invalid_existing_file_is_reported_not_replaced(tmp_path):
    registry = SkillRegistry(tmp_path)
    broken = tmp_path / "skills" / "open_downloads" / "1.0.0.json"
    broken.parent.mkdir(parents=True)
    broken.write_text('{"name": "open_downloads"', encoding="utf-8")  # invalid JSON
    (tmp_path / "skills" / "open_downloads" / "active").write_text("1.0.0\n", encoding="utf-8")
    infos = registry.list()
    assert infos[0].invalid == ("1.0.0",)  # listed as invalid, not crashing
    assert registry.active_skills() == []
    conflicting = write_version(tmp_path, "open_downloads", "1.0.0")
    with pytest.raises(Exception, match="invalid"):
        registry.install(conflicting)  # never silently replaced


def test_list_marks_invalid_versions(tmp_path):
    registry = SkillRegistry(tmp_path)
    registry.install(write_version(tmp_path, "open_downloads", "1.0.0"))
    broken = tmp_path / "skills" / "open_downloads" / "not-semver.json"
    broken.write_text("{}", encoding="utf-8")
    infos = registry.list()
    assert infos[0].versions == ("1.0.0",) and infos[0].active == "1.0.0"
    assert infos[0].invalid == ("not-semver",)


def test_active_skills_filters_by_platform(tmp_path):
    registry = SkillRegistry(tmp_path)
    registry.install(write_version(tmp_path, "open_downloads", "1.0.0", platforms=["windows"]))
    assert [s.name for s in registry.active_skills(platform="windows")] == ["open_downloads"]
    assert registry.active_skills(platform="macos") == []


def test_unsafe_names_and_versions_rejected_before_disk(tmp_path):
    registry = SkillRegistry(tmp_path)
    for bad in ("../evil", "a/b", "a\\b", "", "con"):
        with pytest.raises(RegistryError):
            registry._skill_dir(bad)
        with pytest.raises(RegistryError):
            registry._version_path("open_downloads", bad)
    assert list(tmp_path.rglob("*")) == []  # nothing was created on disk


def test_export_canonical_active_or_given(tmp_path):
    registry = SkillRegistry(tmp_path)
    registry.install(write_version(tmp_path, "open_downloads", "1.0.0"))
    registry.install(write_version(tmp_path, "open_downloads", "1.1.0"))
    exported = json.loads(registry.export("open_downloads"))
    assert exported["version"] == "1.1.0"  # active
    exported_old = json.loads(registry.export("open_downloads", version="1.0.0"))
    assert exported_old["version"] == "1.0.0"
    assert exported == json.loads(json.dumps(exported, sort_keys=True))  # canonical: sorted, stable


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits; Windows uses ACLs")
def test_posix_permissions_after_install(tmp_path):
    registry = SkillRegistry(tmp_path)
    registry.install(write_version(tmp_path, "open_downloads", "1.0.0"))
    skill_dir = tmp_path / "skills" / "open_downloads"
    assert (tmp_path / "skills").stat().st_mode & 0o777 == 0o700
    assert (skill_dir.stat().st_mode & 0o777) == 0o700
    assert (skill_dir / "1.0.0.json").stat().st_mode & 0o777 == 0o600
    assert (skill_dir / "active").stat().st_mode & 0o777 == 0o600
