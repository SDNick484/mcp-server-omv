"""Shared fixtures. Tests never touch a NAS: the SSH runner is replaced by a fake that answers from fixtures."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

SETTINGS_VARIABLES = (
    "OMV_HOST",
    "OMV_SSH_USER",
    "OMV_SSH_PORT",
    "OMV_SSH_KEY",
    "OMV_SUDO",
    "OMV_TIMEOUT",
    "OMV_ALLOW_WRITES",
    "OMV_DRY_RUN",
    "OMV_LOG_UNREDACTED",
    "OMV_CONFIG_DIR",
)


# Async tests use anyio's plugin (pytest.mark.anyio), not pytest-asyncio: the MCP SDK's in-process Client
# needs fixture setup and teardown in one task.
@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def clean_settings_environment(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Path]:
    """No OMV_* variable from the developer's shell reaches a test, and the config directory is empty.

    Returns the config directory, so a test can write a ``config.json`` into it.
    """
    for name in SETTINGS_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    # Its own directory, not tmp_path: a test that lists tmp_path (the synced ones do) must not see it.
    config = tmp_path_factory.mktemp("omv-config")
    monkeypatch.setenv("OMV_CONFIG_DIR", str(config))
    yield config


@pytest.fixture
def config_dir(clean_settings_environment: Path) -> Path:
    return clean_settings_environment


class FakeRunner:
    """Placeholder. Task 2 replaces it with the real fake: it stands in for the SSH runner, records every
    ``(service, method, params)``, and answers from the recorded JSON fixtures in ``tests/fixtures/omv7/``
    and ``omv8/`` (``<Service>.<method>.json``, errors as ``<Service>.<method>.error.json``).

    Until then there is nothing to run it against, so it only records what it is asked to send.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []


@pytest.fixture
def fake_runner() -> FakeRunner:
    return FakeRunner()
