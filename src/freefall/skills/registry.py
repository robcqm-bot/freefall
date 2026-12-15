"""Versioned local registry of validated skills (architecture §4.3).

Layout under `<data_dir>/skills/`:

    <name>/<version>.json   one validated manifest per version
    <name>/active           one line: the active version, or absent

Everything is local, explicit and atomic (temp file + replace); 0700/0600
on POSIX, the user profile on Windows. No network, no execution.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from .model import (
    Skill,
    canonical_json,
    is_valid_name,
    is_valid_version,
    load_skill,
    version_key,
)


class RegistryError(ValueError):
    """A registry operation failed (conflict, missing version, bad name)."""


@dataclass(frozen=True)
class InstallResult:
    name: str
    version: str
    activated: bool
    already_installed: bool


@dataclass(frozen=True)
class SkillInfo:
    name: str
    versions: tuple[str, ...]
    active: str | None
    invalid: tuple[str, ...]


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)


def _require_safe(name: str, version: str | None = None) -> None:
    if not is_valid_name(name):
        raise RegistryError(f"invalid skill name {name!r}")
    if version is not None and not is_valid_version(version):
        raise RegistryError(f"invalid skill version {version!r}")


class SkillRegistry:
    def __init__(self, data_dir: str | Path):
        self.root = Path(data_dir) / "skills"

    # ------------------------------------------------------------------ io
    def _skill_dir(self, name: str) -> Path:
        _require_safe(name)
        return self.root / name

    def _version_path(self, name: str, version: str) -> Path:
        _require_safe(name, version)
        return self._skill_dir(name) / f"{version}.json"

    def _active_path(self, name: str) -> Path:
        return self._skill_dir(name) / "active"

    def _ensure_dirs(self, name: str) -> Path:
        skill_dir = self._skill_dir(name)
        skill_dir.mkdir(parents=True, exist_ok=True)
        if sys.platform != "win32":
            try:
                os.chmod(skill_dir, 0o700)
            except OSError:
                pass
        if sys.platform != "win32":
            try:
                os.chmod(self.root, 0o700)
            except OSError:
                pass
        return skill_dir

    def _write_skill(self, name: str, version: str, canonical: str) -> None:
        skill_dir = self._ensure_dirs(name)
        target = self._version_path(name, version)
        _atomic_write(target, canonical + "\n")
        if sys.platform != "win32":
            try:
                os.chmod(target, 0o600)
            except OSError:
                pass

    def _set_active(self, name: str, version: str) -> None:
        self._ensure_dirs(name)
        _atomic_write(self._active_path(name), version + "\n")
        if sys.platform != "win32":
            try:
                os.chmod(self._active_path(name), 0o600)
            except OSError:
                pass

    def _clear_active(self, name: str) -> None:
        active = self._active_path(name)
        try:
            active.unlink()
        except FileNotFoundError:
            pass

    def _read_active(self, name: str) -> str | None:
        try:
            version = self._active_path(name).read_text(encoding="utf-8").strip()
        except OSError:
            return None
        return version or None

    # ------------------------------------------------------------- actions
    def install(self, path: str | Path) -> InstallResult:
        """Validate a manifest file and install it. Returns the outcome."""
        skill: Skill = load_skill(path)
        canonical = canonical_json(skill)
        version_path = self._version_path(skill.name, skill.version)
        already = False
        if version_path.is_file():
            try:
                existing = load_skill(version_path)
                if canonical_json(existing) == canonical:
                    already = True
                else:
                    raise RegistryError(
                        f"{skill.name} {skill.version} is already installed with different content"
                    )
            except ValueError as exc:
                # An invalid existing file is not silently replaced.
                raise RegistryError(
                    f"{skill.name} {skill.version} exists on disk but is invalid: {exc}"
                ) from exc
        if not already:
            self._write_skill(skill.name, skill.version, canonical)
        active = self._read_active(skill.name)
        activated = False
        if already:
            activated = active == skill.version
        elif active is None or version_key(skill.version) > version_key(active):
            self._set_active(skill.name, skill.version)
            activated = True
        return InstallResult(name=skill.name, version=skill.version, activated=activated, already_installed=already)

    def use(self, name: str, version: str) -> None:
        _require_safe(name, version)
        if not self._version_path(name, version).is_file():
            raise RegistryError(f"{name} {version} is not installed")
        self._set_active(name, version)

    def remove(self, name: str, version: str | None = None) -> None:
        _require_safe(name, version)  # version=None: the name alone is checked
        skill_dir = self._skill_dir(name)
        if not skill_dir.is_dir():
            raise RegistryError(f"{name} is not installed")
        active = self._read_active(name)
        if version is None:
            shutil.rmtree(skill_dir)
            return
        if not self._version_path(name, version).is_file():
            raise RegistryError(f"{name} {version} is not installed")
        self._version_path(name, version).unlink()
        if active == version:
            self._clear_active(name)

    def list(self) -> list[SkillInfo]:
        if not self.root.is_dir():
            return []
        infos: list[SkillInfo] = []
        for skill_dir in sorted(self.root.iterdir()):
            if not skill_dir.is_dir():
                continue
            name = skill_dir.name
            versions: list[str] = []
            invalid: list[str] = []
            active = self._read_active(name)
            for version_file in sorted(skill_dir.glob("*.json")):
                version = version_file.stem
                if not is_valid_version(version):
                    invalid.append(version)
                    continue
                versions.append(version)
                try:
                    load_skill(version_file)
                except ValueError:
                    versions.remove(version)
                    invalid.append(version)
            infos.append(
                SkillInfo(
                    name=name,
                    versions=tuple(sorted(versions, key=version_key)),
                    active=active if active in versions else None,
                    invalid=tuple(invalid),
                )
            )
        return infos

    def active_skills(self, platform: str | None = None) -> list[Skill]:
        """Valid, active, platform-compatible skills (used by the SF7 runtime)."""
        out: list[Skill] = []
        for info in self.list():
            if info.active is None or info.active in info.invalid:
                continue
            try:
                skill = load_skill(self._skill_dir(info.name) / f"{info.active}.json")
            except ValueError:
                continue
            if platform is None or platform in skill.platforms:
                out.append(skill)
        return out

    def export(self, name: str, version: str | None = None) -> str:
        _require_safe(name, version)
        active = self._read_active(name)
        chosen = version or active
        if not chosen:
            raise RegistryError(f"{name} has no active version to export")
        path = self._version_path(name, chosen)
        if not path.is_file():
            raise RegistryError(f"{name} {chosen} is not installed")
        skill = load_skill(path)
        return canonical_json(skill)
