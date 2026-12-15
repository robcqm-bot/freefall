"""Learning-store configuration: opt-in defaults, validation and untrusted CWD keys."""

import sys
from pathlib import Path

import pytest

from freefall.config import CWD_CONFIG, Config, load_config


def _write(path, text):
    path.write_text(text, encoding="utf-8")
    return path


def test_defaults_are_off_and_90(tmp_path):
    cfg = load_config(_write(tmp_path / "empty.toml", ""))
    assert cfg.experience_enabled is False
    assert cfg.experience_retention_days == 90


def test_toml_type_rejections(tmp_path):
    with pytest.raises(Exception, match="experience_enabled"):
        load_config(_write(tmp_path / "a.toml", 'experience_enabled = "yes"\n'))
    for value in ("true", '"7"', "1.5"):
        with pytest.raises(Exception, match="experience_retention_days"):
            load_config(_write(tmp_path / "b.toml", f"experience_retention_days = {value}\n"))


def test_retention_range_rejected(tmp_path):
    for value in (-1, 3651):
        with pytest.raises(ValueError, match="experience_retention_days"):
            load_config(_write(tmp_path / "r.toml", f"experience_retention_days = {value}\n"))
    cfg = load_config(_write(tmp_path / "ok.toml", "experience_retention_days = 0\n"))
    assert cfg.experience_retention_days == 0


def test_env_overrides_apply(monkeypatch, tmp_path):
    monkeypatch.setenv("FREEFALL_EXPERIENCE_ENABLED", "1")
    monkeypatch.setenv("FREEFALL_EXPERIENCE_RETENTION_DAYS", "7")
    cfg = load_config(_write(tmp_path / "empty.toml", ""))
    assert cfg.experience_enabled is True
    assert cfg.experience_retention_days == 7


def test_cwd_config_cannot_set_them(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    user_config = tmp_path / "absent-user.toml"
    monkeypatch.setattr(sys.modules["freefall.config"], "CONFIG_PATHS", [user_config, CWD_CONFIG])
    (tmp_path / "freefall.toml").write_text(
        "data_dir = 'moved'\n"
        "runs_dir = 'moved-runs'\n"
        "log_sessions = true\n"
        "experience_enabled = true\n"
        "experience_retention_days = 7\n",
        encoding="utf-8",
    )
    cfg = load_config()
    assert cfg.experience_enabled is False
    assert cfg.experience_retention_days == 90
    assert cfg.data_dir == str(Path.home() / ".freefall")
    assert cfg.runs_dir == "runs"
    assert cfg.log_sessions is False
    assert "experience_enabled" in capsys.readouterr().err


def test_explicit_config_can_set_them(tmp_path):
    cfg = load_config(
        _write(
            tmp_path / "explicit.toml",
            f'data_dir = "{(tmp_path / "d").as_posix()}"\n'
            "experience_enabled = true\n"
            "experience_retention_days = 30\n",
        )
    )
    assert cfg.experience_enabled is True
    assert cfg.experience_retention_days == 30
    assert Path(cfg.data_dir) == tmp_path / "d"


def test_field_defaults_direct():
    cfg = Config()
    assert cfg.experience_enabled is False
    assert cfg.experience_retention_days == 90
