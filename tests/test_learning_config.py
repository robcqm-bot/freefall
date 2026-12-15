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
            f'data_dir = "{(tmp_path / "d").as_posix()}"\nexperience_enabled = true\nexperience_retention_days = 30\n',
        )
    )
    assert cfg.experience_enabled is True
    assert cfg.experience_retention_days == 30
    assert Path(cfg.data_dir) == tmp_path / "d"


def test_recall_defaults_and_ranges(tmp_path):
    cfg = load_config(_write(tmp_path / "d.toml", ""))
    assert cfg.experience_top_k == 3
    assert cfg.experience_max_chars == 1200
    bad_top_k = ["0", "11", '"3"', "true"]
    for i, value in enumerate(bad_top_k):
        with pytest.raises(ValueError, match="experience_top_k"):
            load_config(_write(tmp_path / f"k{i}.toml", f"experience_top_k = {value}\n"))
    bad_max = ["199", "4001", '"1200"', "false", "1.5"]
    for i, value in enumerate(bad_max):
        with pytest.raises(ValueError, match="experience_max_chars"):
            load_config(_write(tmp_path / f"m{i}.toml", f"experience_max_chars = {value}\n"))
    ok = load_config(_write(tmp_path / "ok.toml", "experience_top_k = 1\nexperience_max_chars = 200\n"))
    assert ok.experience_top_k == 1 and ok.experience_max_chars == 200


def test_recall_env_overrides(monkeypatch, tmp_path):
    monkeypatch.setenv("FREEFALL_EXPERIENCE_TOP_K", "5")
    monkeypatch.setenv("FREEFALL_EXPERIENCE_MAX_CHARS", "300")
    cfg = load_config(_write(tmp_path / "empty.toml", ""))
    assert cfg.experience_top_k == 5 and cfg.experience_max_chars == 300


def test_cwd_cannot_set_recall_keys(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys.modules["freefall.config"], "CONFIG_PATHS", [tmp_path / "absent-user.toml", CWD_CONFIG])
    (tmp_path / "freefall.toml").write_text("experience_top_k = 9\nexperience_max_chars = 3500\n", encoding="utf-8")
    cfg = load_config()
    assert cfg.experience_top_k == 3 and cfg.experience_max_chars == 1200
    assert "experience_top_k" in capsys.readouterr().err


def test_field_defaults_direct():
    cfg = Config()
    assert cfg.experience_enabled is False
    assert cfg.experience_retention_days == 90


def test_skills_enabled_defaults_true_and_is_protected(tmp_path, monkeypatch, capsys):
    cfg = load_config(_write(tmp_path / "d.toml", ""))
    assert cfg.skills_enabled is True
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys.modules["freefall.config"], "CONFIG_PATHS", [tmp_path / "absent.toml", CWD_CONFIG])
    (tmp_path / "freefall.toml").write_text("skills_enabled = false\n", encoding="utf-8")
    cfg = load_config()
    assert cfg.skills_enabled is True  # the CWD cannot turn skills off
    assert "skills_enabled" in capsys.readouterr().err
    monkeypatch.setenv("FREEFALL_SKILLS_ENABLED", "0")
    cfg = load_config()
    assert cfg.skills_enabled is False
