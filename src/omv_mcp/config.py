"""Settings: which NAS, which SSH account, and what the server may do.

Every setting is an environment variable. Each can also be a key in ``config.json`` in the config
directory (``OMV_CONFIG_DIR``, default ``$XDG_CONFIG_HOME/mcp-server-omv``): the key is the variable's
name without the ``OMV_`` prefix, in lower case (``ssh_user``, ``allow_writes``). The environment wins.

Loading never fails. Anything wrong becomes a sentence in ``Settings.problems`` (logged at startup and
reported by ``omv_get_status``) and that one setting falls back to its default, so a typo cannot stop
the server from starting. A bad ``OMV_HOST`` leaves the server unconfigured instead of guessing.

The writes switch is off by default and nothing here turns it on except an explicit ``OMV_ALLOW_WRITES=1``
(or ``"allow_writes": true`` in ``config.json``). README's settings table is checked against these defaults
by tests/test_config.py.
"""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

# OMV's own socket timeout for an RPC call is 180 s; ours has to fire first.
MAX_TIMEOUT = 170

# Environment variable -> Settings field. One per line: a new setting adds a line here, a row to the README
# settings table, and a field below. tests/test_config.py checks that the three agree.
SETTINGS_ENV: dict[str, str] = {
    "OMV_HOST": "host",
    "OMV_SSH_USER": "ssh_user",
    "OMV_SSH_PORT": "ssh_port",
    "OMV_SSH_KEY": "ssh_key",
    "OMV_SSH_KNOWN_HOSTS": "ssh_known_hosts",
    "OMV_SUDO": "sudo",
    "OMV_TIMEOUT": "timeout",
    "OMV_ALLOW_WRITES": "allow_writes",
    "OMV_DRY_RUN": "dry_run",
    "OMV_LOG_UNREDACTED": "log_unredacted",
}

_HOST = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,252}$")  # no leading "-": it would be read as an ssh option
_USER = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]{0,31}$")
_ON = ("1", "true", "yes", "on")
_OFF = ("0", "false", "no", "off")


def config_dir() -> Path:
    override = os.environ.get("OMV_CONFIG_DIR")
    if override:
        return Path(override).expanduser()
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "mcp-server-omv"


@dataclass(frozen=True)
class Settings:
    host: str | None = None  # None: not configured; every tool says what to set
    ssh_user: str = "omv-mcp"
    ssh_port: int = 22
    ssh_key: str | None = None  # None: ssh uses its own defaults
    sudo: bool = True  # run omv-rpc through `sudo -n`
    timeout: int = 60  # seconds per RPC call
    allow_writes: bool = False  # the write tier is off unless this is explicitly on
    dry_run: bool = False  # write tools report what they would send and send nothing
    log_unredacted: bool = False  # skip address masking in logs; secrets are always masked
    ssh_known_hosts: str | None = None  # None: ssh uses ~/.ssh/known_hosts (the service sets a file in its state dir)
    # Problems found while loading, as sentences; logged at startup and shown by omv_get_status.
    problems: tuple[str, ...] = ()

    @property
    def configured(self) -> bool:
        return self.host is not None


def _read_file(problems: list[str]) -> dict[str, Any]:
    path = config_dir() / "config.json"
    try:
        text = path.read_text()
    except FileNotFoundError:
        return {}
    except OSError as exc:
        problems.append(f"Could not read {path.name}: {exc.strerror or exc}.")
        return {}
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        problems.append(f"{path.name} is not valid JSON, so it was ignored.")
        return {}
    if not isinstance(data, dict):
        problems.append(f"{path.name} must hold a JSON object, so it was ignored.")
        return {}
    return data


def _raw(env: Mapping[str, str], data: dict[str, Any], name: str) -> Any:
    """The environment's value if it is set and not blank, else config.json's, else None."""
    value = env.get(name)
    if value is not None and value.strip():
        return value.strip()
    return data.get(SETTINGS_ENV[name])


def _flag(raw: Any, name: str, default: bool, problems: list[str]) -> bool:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    word = str(raw).strip().lower()
    if word in _ON:
        return True
    if word in _OFF:
        return False
    problems.append(f"{name} must be 1 or 0 (or on, off, true, false), not {str(raw)[:20]!r}; using {int(default)}.")
    return default


def _number(raw: Any, name: str, default: int, low: int, high: int, problems: list[str]) -> int:
    if raw is None:
        return default
    try:
        if isinstance(raw, bool):
            raise ValueError
        value = int(str(raw).strip())
    except ValueError:
        value = low - 1
    if not low <= value <= high:
        problems.append(f"{name} must be a whole number from {low} to {high}, not {str(raw)[:20]!r}; using {default}.")
        return default
    return value


def _text(raw: Any) -> str | None:
    return raw.strip() if isinstance(raw, str) and raw.strip() else None


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    env = os.environ if env is None else env
    problems: list[str] = []
    data = _read_file(problems)
    defaults = Settings()

    host = _text(_raw(env, data, "OMV_HOST"))
    if host is not None and not _HOST.match(host):
        problems.append("OMV_HOST must be a host name or address (letters, digits, dots, colons, and dashes only).")
        host = None
    user = _text(_raw(env, data, "OMV_SSH_USER")) or defaults.ssh_user
    if not _USER.match(user):
        problems.append(f"OMV_SSH_USER is not a valid account name; using {defaults.ssh_user}.")
        user = defaults.ssh_user

    return Settings(
        host=host,
        ssh_user=user,
        ssh_port=_number(_raw(env, data, "OMV_SSH_PORT"), "OMV_SSH_PORT", defaults.ssh_port, 1, 65535, problems),
        ssh_key=_text(_raw(env, data, "OMV_SSH_KEY")),
        sudo=_flag(_raw(env, data, "OMV_SUDO"), "OMV_SUDO", defaults.sudo, problems),
        timeout=_number(_raw(env, data, "OMV_TIMEOUT"), "OMV_TIMEOUT", defaults.timeout, 1, MAX_TIMEOUT, problems),
        allow_writes=_flag(_raw(env, data, "OMV_ALLOW_WRITES"), "OMV_ALLOW_WRITES", defaults.allow_writes, problems),
        dry_run=_flag(_raw(env, data, "OMV_DRY_RUN"), "OMV_DRY_RUN", defaults.dry_run, problems),
        log_unredacted=_flag(
            _raw(env, data, "OMV_LOG_UNREDACTED"), "OMV_LOG_UNREDACTED", defaults.log_unredacted, problems
        ),
        ssh_known_hosts=_text(_raw(env, data, "OMV_SSH_KNOWN_HOSTS")),
        problems=tuple(problems),
    )
