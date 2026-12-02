"""Where settings come from, in what order, and that the README documents the defaults the code has."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from omv_mcp.config import MAX_TIMEOUT, SETTINGS_ENV, Settings, config_dir, load_settings

README = Path(__file__).parent.parent / "README.md"


def test_defaults():
    s = load_settings()
    assert s == Settings()
    assert (s.host, s.ssh_user, s.ssh_port, s.ssh_key, s.sudo, s.timeout) == (None, "omv-mcp", 22, None, True, 60)
    assert s.configured is False and s.problems == ()


def test_writes_are_off_by_default():
    assert Settings().allow_writes is False
    assert load_settings().allow_writes is False
    assert load_settings().dry_run is False


def test_environment_sets_every_setting(monkeypatch):
    monkeypatch.setenv("OMV_HOST", "nas.example.com")
    monkeypatch.setenv("OMV_SSH_USER", "svc-omv")
    monkeypatch.setenv("OMV_SSH_PORT", "2222")
    monkeypatch.setenv("OMV_SSH_KEY", "/keys/omv")
    monkeypatch.setenv("OMV_SUDO", "0")
    monkeypatch.setenv("OMV_TIMEOUT", "30")
    monkeypatch.setenv("OMV_ALLOW_WRITES", "1")
    monkeypatch.setenv("OMV_DRY_RUN", "on")
    monkeypatch.setenv("OMV_LOG_UNREDACTED", "true")
    assert load_settings() == Settings("nas.example.com", "svc-omv", 2222, "/keys/omv", False, 30, True, True, True)


def test_config_json_is_read(config_dir):
    (config_dir / "config.json").write_text(
        json.dumps({"host": "192.0.2.10", "ssh_port": 2200, "sudo": False, "allow_writes": True, "ssh_key": "/k"})
    )
    s = load_settings()
    assert (s.host, s.ssh_port, s.sudo, s.allow_writes, s.ssh_key) == ("192.0.2.10", 2200, False, True, "/k")
    assert s.problems == ()


def test_environment_beats_config_json(config_dir, monkeypatch):
    (config_dir / "config.json").write_text(json.dumps({"host": "192.0.2.10", "allow_writes": True}))
    monkeypatch.setenv("OMV_HOST", "nas.example.com")
    monkeypatch.setenv("OMV_ALLOW_WRITES", "0")
    s = load_settings()
    assert (s.host, s.allow_writes) == ("nas.example.com", False)


def test_a_blank_environment_value_falls_through_to_the_file(config_dir, monkeypatch):
    (config_dir / "config.json").write_text(json.dumps({"host": "192.0.2.10"}))
    monkeypatch.setenv("OMV_HOST", "  ")
    assert load_settings().host == "192.0.2.10"


@pytest.mark.parametrize("text", ["{not json", "[1, 2]", ""])
def test_a_corrupt_config_file_is_a_problem_not_a_crash(config_dir, text):
    (config_dir / "config.json").write_text(text)
    s = load_settings()
    assert s == Settings(problems=s.problems) and len(s.problems) == 1 and "config.json" in s.problems[0]


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("OMV_SSH_PORT", "0"),
        ("OMV_SSH_PORT", "65536"),
        ("OMV_SSH_PORT", "ssh"),
        ("OMV_TIMEOUT", "0"),
        ("OMV_TIMEOUT", str(MAX_TIMEOUT + 1)),
        ("OMV_TIMEOUT", "1.5"),
        ("OMV_ALLOW_WRITES", "maybe"),
        ("OMV_DRY_RUN", "2"),
        ("OMV_SUDO", "perhaps"),
    ],
)
def test_a_bad_value_is_reported_and_the_default_is_used(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    s = load_settings()
    assert s == Settings(problems=s.problems)
    assert len(s.problems) == 1 and name in s.problems[0]


@pytest.mark.parametrize("host", ["-oProxyCommand=x", "a b", "user@host", "host;ls", "nas/../x", "$(id)"])
def test_a_host_that_ssh_could_misread_leaves_the_server_unconfigured(monkeypatch, host):
    monkeypatch.setenv("OMV_HOST", host)
    s = load_settings()
    assert s.host is None and s.configured is False
    assert len(s.problems) == 1 and "OMV_HOST" in s.problems[0]


@pytest.mark.parametrize("host", ["nas.example.com", "192.0.2.10", "nas", "fd00::1", "nas-1.example.com"])
def test_ordinary_hosts_are_accepted(monkeypatch, host):
    monkeypatch.setenv("OMV_HOST", host)
    assert load_settings().host == host


@pytest.mark.parametrize("user", ["-oFoo", "a b", "root;x", "", "x" * 40])
def test_a_bad_account_name_falls_back_to_the_default(monkeypatch, user):
    monkeypatch.setenv("OMV_SSH_USER", user)
    s = load_settings()
    assert s.ssh_user == "omv-mcp"
    assert len(s.problems) == (1 if user.strip() else 0)


def test_the_config_directory(monkeypatch, tmp_path):
    monkeypatch.setenv("OMV_CONFIG_DIR", str(tmp_path / "x"))
    assert config_dir() == tmp_path / "x"
    monkeypatch.delenv("OMV_CONFIG_DIR")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert config_dir() == tmp_path / "xdg" / "mcp-server-omv"


# --- the README's settings table is the code's defaults ---------------------------------------
def readme_settings() -> dict[str, str]:
    """The README's settings table: variable -> the default cell, backticks removed."""
    section = README.read_text().split("## Configuration", 1)[1].split("\n## ", 1)[0]
    rows = re.findall(r"^\| `(OMV_[A-Z_]+)`\s*\| (.+?)\s*\|", section, re.M)
    return {name: default.strip("`").strip() for name, default in rows}


def documented_default(raw: str, current: object) -> object:
    """The README's text for a default, as the value the code holds (so `none`, `0`, `1`, `60` compare)."""
    if raw.lower() == "none":
        return None
    if isinstance(current, bool):
        return {"0": False, "1": True}[raw]
    if isinstance(current, int):
        return int(raw)
    return raw


def test_the_readme_lists_exactly_the_settings_the_code_reads():
    assert set(readme_settings()) == set(SETTINGS_ENV)


def test_every_settings_field_is_read_from_an_environment_variable():
    fields = set(Settings.__dataclass_fields__) - {"problems"}
    assert set(SETTINGS_ENV.values()) == fields


def test_every_readme_default_equals_config_py():
    defaults = Settings()
    documented = readme_settings()
    for name, field in SETTINGS_ENV.items():
        current = getattr(defaults, field)
        assert documented_default(documented[name], current) == current, name


def test_the_readme_says_writes_are_off_by_default():
    row = next(line for line in README.read_text().splitlines() if line.startswith("| `OMV_ALLOW_WRITES`"))
    assert "Off by default" in row
