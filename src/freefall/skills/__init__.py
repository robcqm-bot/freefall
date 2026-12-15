"""Declarative skills: validated data manifests, versioned on disk (§4)."""

from .model import Skill, canonical_json, is_valid_name, is_valid_version, load_skill, skill_from, validate_skill
from .registry import InstallResult, SkillInfo, SkillRegistry

__all__ = [
    "InstallResult",
    "Skill",
    "SkillInfo",
    "SkillRegistry",
    "canonical_json",
    "is_valid_name",
    "is_valid_version",
    "load_skill",
    "skill_from",
    "validate_skill",
]
