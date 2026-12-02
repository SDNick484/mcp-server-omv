"""Shared fixtures. Tests never touch a NAS: the SSH runner is replaced by a fake that answers from fixtures."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from omv_mcp import app
from omv_mcp.errors import OmvError
from omv_mcp.policy import Permit
from omv_mcp.runner import Failure, rpc_error, transport_error

FIXTURES = Path(__file__).parent / "fixtures"

SETTINGS_VARIABLES = (
    "OMV_HOST",
    "OMV_SSH_USER",
    "OMV_SSH_PORT",
    "OMV_SSH_KEY",
    "OMV_SSH_KNOWN_HOSTS",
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


class MissingAnswer(AssertionError):
    """A call the test gave the FakeRunner no answer for. Also fails the test at teardown, so it is never lost."""


def load_fixture(path: Path) -> Any:
    """A fixture's content: the file minus its ``_source`` key (required), or its ``_result`` when it has one.

    ``_result`` is for a result that is not a JSON object (``null``, a string, a list): such a file is
    ``{"_source": "...", "_result": <the result>}``. An error fixture is the object omv-rpc prints on stderr.
    """
    data = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict) and isinstance(data.get("_source"), str), f"{path}: needs a _source string"
    data = {k: v for k, v in data.items() if k != "_source"}
    if "_result" in data:
        assert set(data) == {"_result"}, f"{path}: _result must be the only other key"
        return data["_result"]
    return data


class FakeRunner:
    """Stands in for ``runner.SshRunner``: answers from fixtures and records every call. Nothing touches a NAS.

    The ``fake_runner`` fixture installs one for the server (``app.get_client()`` uses it) and sets ``OMV_HOST``
    to ``nas.example.com``. It takes the same ``Permit`` the real runner does, so every call through it has
    passed the policy. Use it like this::

        async def test_x(fake_runner):
            fake_runner.answer("System", "getInformation", {...})      # this result, every call
            fake_runner.script("Exec", "getOutput", r1, r2, error)     # one per call, in order; then answer/fail
            fake_runner.fail("Smart", "getList", 404, "RPC service 'Smart' not found.")   # OMV error, every call
            fake_runner.offline(Failure.UNREACHABLE)                   # every call fails before OMV
            ...
            assert fake_runner.calls == [("System", "getInformation", {})]
            assert fake_runner.calls_to("Exec", "getOutput") == [{"filename": "/tmp/bgstatusAbc", "pos": 0}]

    Without an override, a call is answered from ``tests/fixtures/omv<major>/<Service>.<method>.json``, or raises
    from ``<Service>.<method>.error.json`` (the error wins if both exist). ``major`` is 7 unless the test asks:
    ``@pytest.mark.parametrize("fake_runner", [7, 8], indirect=True)``. A scripted outcome that is an exception
    (``fake_runner.rpc_error(...)``, ``transport_error(...)``) is raised instead of returned.

    A call with no answer at all raises ``MissingAnswer`` naming the fixture to add, and fails the test at
    teardown even if a tool caught the error.
    """

    def __init__(self, major: int = 7) -> None:
        self.major = major
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.missing: list[str] = []
        self._answers: dict[tuple[str, str], Any] = {}
        self._scripts: dict[tuple[str, str], list[Any]] = {}
        self._offline: Failure | None = None

    # --- what the test sets up -------------------------------------------------------------------
    def answer(self, service: str, method: str, result: Any) -> None:
        self._answers[(service, method)] = result

    def script(self, service: str, method: str, *outcomes: Any) -> None:
        self._scripts.setdefault((service, method), []).extend(outcomes)

    def fail(self, service: str, method: str, code: int, message: str, trace: str = "") -> None:
        self._answers[(service, method)] = self.rpc_error(service, method, code, message, trace)

    def offline(self, kind: Failure = Failure.UNREACHABLE) -> None:
        self._offline = kind

    @staticmethod
    def rpc_error(service: str, method: str, code: int, message: str, trace: str = "") -> OmvError:
        """The error the real runner raises for this omv-rpc error output (same parser)."""
        stderr = json.dumps({"response": None, "error": {"code": code, "message": message, "trace": trace}})
        return rpc_error(stderr, service, method)

    # --- what the test checks --------------------------------------------------------------------
    def calls_to(self, service: str, method: str) -> list[dict[str, Any]]:
        return [p for s, m, p in self.calls if (s, m) == (service, method)]

    # --- the Runner protocol ---------------------------------------------------------------------
    async def run(self, permit: Permit) -> Any:
        service, method = permit.service, permit.method
        self.calls.append((service, method, permit.params))
        if self._offline is not None:
            raise transport_error(self._offline, timeout=60)
        script = self._scripts.get((service, method))
        if script:
            return self._outcome(script.pop(0))
        if (service, method) in self._answers:
            return self._outcome(self._answers[(service, method)])
        if script is not None:
            return self._missing(f"the script for {service}.{method} is used up (script more, or answer it too)")
        base = FIXTURES / f"omv{self.major}"
        error = base / f"{service}.{method}.error.json"
        if error.exists():
            raise rpc_error(json.dumps(load_fixture(error)), service, method)
        result = base / f"{service}.{method}.json"
        if result.exists():
            return load_fixture(result)
        return self._missing(
            f"no fixture {result.relative_to(FIXTURES.parent.parent).as_posix()} and no answer scripted"
        )

    def _outcome(self, outcome: Any) -> Any:
        if isinstance(outcome, BaseException):
            raise outcome
        return json.loads(json.dumps(outcome))  # a copy, as the real runner's decoded JSON would be

    def _missing(self, why: str) -> Any:
        self.missing.append(why)
        raise MissingAnswer(f"FakeRunner: {why}")


@pytest.fixture
def fake_runner(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeRunner]:
    """A FakeRunner behind ``app.get_client()``, with ``OMV_HOST=nas.example.com`` so the server is configured.

    OMV 7 unless parametrized indirectly: ``@pytest.mark.parametrize("fake_runner", [7, 8], indirect=True)``.
    """
    fake = FakeRunner(getattr(request, "param", 7))
    monkeypatch.setenv("OMV_HOST", "nas.example.com")
    monkeypatch.setattr(app, "make_runner", lambda _settings: fake)
    yield fake
    assert not fake.missing, f"FakeRunner had no answer for: {fake.missing}"
