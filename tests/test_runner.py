"""The SSH runner (runner.py) against a stub ``ssh``, and the FakeRunner and fixtures the other tests use.

The stub is ``tests/stub_ssh.py`` run by the current Python, passed to ``SshRunner`` as its ssh command, so this
works on any OS without touching PATH and never opens a connection. It records its argv, so these tests see
exactly what ``ssh`` would have been given, and the remote command is checked by splitting it the way a POSIX
login shell would (``shlex.split``).

ASSUMPTION O-RPC-CLI, O-RPC-ERROR, O-SUDO: the stub answers the way these say omv-rpc, OMV, and sudo do.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import re
import shlex
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from mcp import Client

from omv_mcp import app, runner, server
from omv_mcp.client import OmvClient
from omv_mcp.config import Settings
from omv_mcp.errors import OmvDenied, OmvError, OmvRpcError, OmvTransportError
from omv_mcp.policy import Origin, check
from omv_mcp.runner import Failure, SshRunner, remote_command, ssh_argv, transport_error

from .conftest import FIXTURES, FakeRunner, MissingAnswer, load_fixture

STUB = Path(__file__).parent / "stub_ssh.py"
SSH = (sys.executable, str(STUB))
OPTIONS = [
    "-o",
    "BatchMode=yes",
    "-o",
    "StrictHostKeyChecking=accept-new",
    "-o",
    "ConnectTimeout=10",
    "-o",
    "ClearAllForwardings=yes",
    "-o",
    "ForwardAgent=no",
    "-o",
    "ForwardX11=no",
    "-o",
    "RequestTTY=no",
    "-o",
    "PermitLocalCommand=no",
]


def settings(**changes: Any) -> Settings:
    base = Settings(host="nas.example.com", ssh_user="omv-mcp", ssh_key="/keys/omv-mcp", timeout=20)
    return dataclasses.replace(base, **changes)


class Stub:
    def __init__(self, log: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.log = log
        self._monkeypatch = monkeypatch

    def plan(self, **plan: Any) -> None:
        self._monkeypatch.setenv("STUB_SSH_PLAN", json.dumps(plan))

    def events(self) -> list[dict[str, Any]]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]

    def argvs(self) -> list[list[str]]:
        return [e["argv"] for e in self.events() if e["event"] == "start"]


@pytest.fixture
def stub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Stub:
    log = tmp_path / "ssh.log"
    monkeypatch.setenv("STUB_SSH_LOG", str(log))
    monkeypatch.delenv("STUB_SSH_PLAN", raising=False)
    return Stub(log, monkeypatch)


@pytest.fixture
def spawned(monkeypatch: pytest.MonkeyPatch) -> list[tuple[tuple[Any, ...], dict[str, Any], Any]]:
    """Every process the runner starts: (argv, keyword arguments, the Process)."""
    started: list[tuple[tuple[Any, ...], dict[str, Any], Any]] = []
    real = asyncio.create_subprocess_exec

    async def spy(*args: Any, **kwargs: Any) -> Any:
        proc = await real(*args, **kwargs)
        started.append((args, kwargs, proc))
        return proc

    monkeypatch.setattr(runner.asyncio, "create_subprocess_exec", spy)
    return started


def permit(service: str, method: str, params: dict[str, Any] | None = None, writes: bool = True):
    decision = check(service, method, params or {}, writes)
    assert decision.permit is not None, decision.reason
    return decision.permit


# --- the command line ---------------------------------------------------------------------------
def test_the_argv_is_ssh_options_destination_and_one_remote_word():
    argv = ssh_argv(settings(ssh_port=2222), "REMOTE", ("ssh",))
    assert argv == [
        "ssh",
        *OPTIONS,
        "-p",
        "2222",
        "-i",
        "/keys/omv-mcp",
        "-o",
        "IdentitiesOnly=yes",
        "omv-mcp@nas.example.com",
        "--",
        "REMOTE",
    ]


def test_without_a_key_ssh_uses_its_own_defaults():
    argv = ssh_argv(settings(ssh_key=None), "REMOTE")
    assert "-i" not in argv and "IdentitiesOnly=yes" not in argv
    assert argv[-3:] == ["omv-mcp@nas.example.com", "--", "REMOTE"]


def test_without_a_known_hosts_file_ssh_uses_its_own():
    assert not [o for o in ssh_argv(settings(), "REMOTE") if o.startswith("UserKnownHostsFile")]


@pytest.mark.parametrize(
    "path, option",
    [
        ("/var/lib/mcp-server-omv/known_hosts", "UserKnownHostsFile=/var/lib/mcp-server-omv/known_hosts"),
        ("/srv/state dir/known_hosts", 'UserKnownHostsFile="/srv/state dir/known_hosts"'),
        ("/srv/100%/known_hosts", "UserKnownHostsFile=/srv/100%%/known_hosts"),
        ('/srv/a"b/known_hosts', 'UserKnownHostsFile="/srv/a\\"b/known_hosts"'),
    ],
)
def test_a_known_hosts_file_is_one_option_value(path, option):
    argv = ssh_argv(settings(ssh_known_hosts=path), "REMOTE")
    i = argv.index(option)
    assert argv[i - 1] == "-o" and i < argv.index("--")


@pytest.mark.anyio
async def test_the_known_hosts_file_reaches_ssh(stub):
    s = settings(ssh_known_hosts="/var/lib/mcp-server-omv/known_hosts")
    await SshRunner(s, ssh=SSH).run(permit("System", "noop"))
    (argv,) = stub.argvs()
    assert argv[:-1] == ssh_argv(s, "X", ())[:-1]
    i = argv.index("UserKnownHostsFile=/var/lib/mcp-server-omv/known_hosts")
    assert argv[i - 1] == "-o" and i < argv.index("--")
    assert "StrictHostKeyChecking=accept-new" in argv


def test_the_connect_timeout_never_exceeds_the_call_timeout():
    assert "ConnectTimeout=3" in ssh_argv(settings(timeout=3), "REMOTE")


def test_the_remote_command_is_the_omv_rpc_line_and_nothing_else():
    command = remote_command("System", "getInformation", "{}", sudo=True)
    assert command == "sudo -n /usr/sbin/omv-rpc -u admin System getInformation '{}'"
    assert shlex.split(remote_command("System", "noop", "{}", sudo=False)) == [
        "/usr/sbin/omv-rpc",
        "-u",
        "admin",
        "System",
        "noop",
        "{}",
    ]


HOSTILE_PARAMS = [
    {"name": "'; reboot; echo '"},
    {"name": "$(reboot)", "comment": "`id`", "x": "${IFS}"},
    {"name": "a\nb\r\nc\x00d\te"},
    {"name": "\\'\\\"\\\\", "q": '"'},
    {"name": "-o ProxyCommand=evil", "y": "--"},
    {"name": "ünïcødé ☃ 𝄞"},
    {"name": "*", "glob": "~root/.ssh/*", "semi": ";|&><"},
    {"nested": [{"deep": {"x": "' \" $ ` \\"}}], "n": 1, "f": 1.5, "b": True, "z": None},
]


@pytest.mark.anyio
@pytest.mark.parametrize("params", HOSTILE_PARAMS)
@pytest.mark.parametrize("sudo", [True, False])
async def test_hostile_params_reach_omv_rpc_as_one_word(stub, params, sudo):
    s = settings(sudo=sudo)
    await SshRunner(s, ssh=SSH).run(permit("Foo", "getThing", params))
    (argv,) = stub.argvs()
    assert argv[:-1] == ssh_argv(s, "X", ())[:-1]  # everything but the remote command is fixed
    remote = argv[-1]
    assert remote.isascii() and "\n" not in remote and "\x00" not in remote
    words = shlex.split(remote)
    prefix = ["sudo", "-n"] if sudo else []
    assert words[:-1] == [*prefix, "/usr/sbin/omv-rpc", "-u", "admin", "Foo", "getThing"]
    assert json.loads(words[-1]) == params


HOSTILE_NAMES = [
    ("System;reboot", "noop"),
    ("System", "noop;reboot"),
    ("System", "noop reboot"),
    ("System", "noop\n"),
    ("System", "$(reboot)"),
    ("-oProxyCommand=x", "noop"),
    ("System", "-u"),
    ("", "noop"),
    ("System", ""),
    ("1System", "noop"),
    ("Systém", "noop"),
    ("System", "noop٣"),
    ("A" * 65, "noop"),
    ("System", "B" * 65),
    ("System", "../../bin/sh"),
]


@pytest.mark.anyio
@pytest.mark.parametrize("service, method", HOSTILE_NAMES)
async def test_names_outside_the_pattern_never_start_a_process(stub, spawned, service, method):
    # The runner's own check, under the policy's: called directly, it still refuses before spawning.
    with pytest.raises(OmvError, match="not a valid OMV"):
        await SshRunner(settings(), ssh=SSH)._exec(service, method, "{}")
    # And through the client, where the policy refuses first.
    with pytest.raises(OmvDenied):
        await OmvClient(settings(), SshRunner(settings(), ssh=SSH)).call(service, method, origin=Origin.RPC)
    assert spawned == [] and stub.events() == []


@pytest.mark.anyio
@pytest.mark.parametrize(
    "params_json", ["[]", "1", '"x"', "not json", "{" + '"a":"' + "x" * 70_000 + '"}', '{"a":"é"}']
)
async def test_params_that_are_not_a_small_ascii_object_never_start_a_process(stub, spawned, params_json):
    with pytest.raises(OmvError):
        await SshRunner(settings(), ssh=SSH)._exec("System", "noop", params_json)
    assert spawned == [] and stub.events() == []


def test_the_runner_takes_nothing_but_a_permit():
    public = {name for name in dir(SshRunner) if not name.startswith("_")}
    assert public == {"run"}


# --- running it -----------------------------------------------------------------------------------
@pytest.mark.anyio
async def test_success_returns_the_decoded_result(stub, spawned):
    stub.plan(stdout='{"hostname":"nas","version":"7.7.24-7 (Sandworm)"}\n')
    result = await SshRunner(settings(), ssh=SSH).run(permit("System", "getInformation"))
    assert result == {"hostname": "nas", "version": "7.7.24-7 (Sandworm)"}
    ((args, kwargs, _proc),) = spawned
    assert list(args) == [*SSH, *ssh_argv(settings(), remote_command("System", "getInformation", "{}", sudo=True), ())]
    # stdin closed: ssh must never read the MCP stdio stream
    assert kwargs["stdin"] == asyncio.subprocess.DEVNULL


@pytest.mark.anyio
async def test_null_and_empty_output_are_none(stub):
    r = SshRunner(settings(), ssh=SSH)
    assert await r.run(permit("System", "noop")) is None
    stub.plan(stdout="")
    assert await r.run(permit("System", "noop")) is None


@pytest.mark.anyio
async def test_the_client_runs_through_the_policy_then_the_stub(stub):
    client = OmvClient(settings(), SshRunner(settings(), ssh=SSH))
    assert await client.call("System", "noop") is None
    with pytest.raises(OmvDenied, match="not in v1"):
        await client.call("System", "reboot")
    with pytest.raises(OmvDenied, match="OMV_ALLOW_WRITES=1"):
        await client.call("ShareMgmt", "set", {"name": "x"})
    assert len(stub.argvs()) == 1


@pytest.mark.anyio
async def test_nothing_runs_without_a_nas_configured(stub, spawned):
    with pytest.raises(OmvTransportError, match="OMV_HOST") as caught:
        await OmvClient(Settings(), SshRunner(Settings(), ssh=SSH)).call("System", "noop")
    assert caught.value.kind == "not-configured"
    with pytest.raises(OmvTransportError, match="OMV_HOST"):
        await SshRunner(Settings(), ssh=SSH).run(permit("System", "noop"))
    assert spawned == []


# --- every failure has its own message --------------------------------------------------------------
TRACE = "#0 /usr/share/php/openmediavault/rpc/rpc.inc(186): SECRET-TRACE-LINE"
RPC_ERROR = json.dumps(
    {"response": None, "error": {"code": 0, "message": "RPC service 'Foo' not found.", "trace": TRACE}}
)

FAILURES = [
    (255, "Host key verification failed.\n", Failure.HOST_KEY),
    (255, "@@@ WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED! @@@\n", Failure.HOST_KEY),
    (255, "omv-mcp@nas.example.com: Permission denied (publickey).\n", Failure.AUTH),
    (255, "ssh: Could not resolve hostname nas.example.com: Name or service not known\n", Failure.DNS),
    (255, "ssh: connect to host nas.example.com port 22: Connection refused\n", Failure.REFUSED),
    (255, "ssh: connect to host nas.example.com port 22: Connection timed out\n", Failure.UNREACHABLE),
    (255, "ssh: connect to host nas.example.com port 22: No route to host\n", Failure.UNREACHABLE),
    (255, "kex_exchange_identification: read: Connection reset by peer\n", Failure.SSH),
    (1, "sudo: a password is required\n", Failure.SUDO),
    (1, "sudo: a terminal is required to read the password\n", Failure.SUDO),
    (1, "Sorry, user omv-mcp is not allowed to execute '/usr/sbin/omv-rpc' as root on nas.\n", Failure.SUDO),
    (127, "sh: 1: /usr/sbin/omv-rpc: not found\n", Failure.NO_OMV_RPC),
    (1, "PHP Fatal error: something\n", Failure.RPC_UNREADABLE),
    (2, "", Failure.EXIT),
]


@pytest.mark.anyio
@pytest.mark.parametrize("exit_code, stderr, kind", FAILURES)
async def test_each_failure_maps_to_its_own_error(stub, exit_code, stderr, kind):
    stub.plan(stdout="", stderr=stderr, exit=exit_code)
    with pytest.raises(OmvTransportError) as caught:
        await SshRunner(settings(), ssh=SSH).run(permit("System", "noop"))
    assert caught.value.kind == kind.value
    assert str(caught.value) == str(transport_error(kind, status=exit_code))
    assert "nas.example.com" not in str(caught.value)  # the host stays out of what the model sees


def test_the_failure_messages_are_distinct_single_sentences():
    messages = [str(transport_error(kind, timeout=60, status=2)) for kind in Failure]
    assert len(set(messages)) == len(messages)
    for message in messages:
        assert message.endswith(".") and "\n" not in message, message


@pytest.mark.anyio
async def test_non_json_output_is_reported_not_returned(stub):
    stub.plan(stdout="Warning: something\n{}")
    with pytest.raises(OmvTransportError) as caught:
        await SshRunner(settings(), ssh=SSH).run(permit("System", "noop"))
    assert caught.value.kind == "bad-output"


@pytest.mark.anyio
async def test_a_missing_ssh_client_is_named(spawned):
    missing = (str(Path(__file__).parent / "no-such-ssh-client"),)
    with pytest.raises(OmvTransportError, match="ssh client was not found") as caught:
        await SshRunner(settings(), ssh=missing).run(permit("System", "noop"))
    assert caught.value.kind == "no-ssh"


@pytest.mark.anyio
async def test_an_rpc_error_carries_code_and_message_and_never_the_trace(stub, caplog):
    stub.plan(stdout="", stderr=RPC_ERROR + "\n", exit=1)
    caplog.set_level(logging.DEBUG, logger="omv_mcp")
    with pytest.raises(OmvRpcError) as caught:
        await SshRunner(settings(), ssh=SSH).run(permit("Foo", "getThing"))
    error = caught.value
    assert error.code == 0 and (error.service, error.method) == ("Foo", "getThing")
    assert str(error) == "OMV refused Foo.getThing (error 0): RPC service 'Foo' not found."
    assert "SECRET-TRACE-LINE" not in str(error)
    above_debug = [r.getMessage() for r in caplog.records if r.levelno > logging.DEBUG]
    assert not any("SECRET-TRACE-LINE" in m for m in above_debug)
    assert any("SECRET-TRACE-LINE" in r.getMessage() for r in caplog.records)  # kept at DEBUG for diagnosis


@pytest.mark.anyio
async def test_an_rpc_error_after_php_notices_is_still_read(stub):
    stub.plan(stdout="", stderr="PHP Notice: x in y on line 3\n" + RPC_ERROR + "\n", exit=1)
    with pytest.raises(OmvRpcError, match="error 0"):
        await SshRunner(settings(), ssh=SSH).run(permit("Foo", "getThing"))


@pytest.mark.anyio
async def test_a_long_rpc_message_is_cut_to_one_line(stub):
    message = "first line " + "x" * 1000 + "\nsecond line"
    stub.plan(stdout="", stderr=json.dumps({"response": None, "error": {"code": 5000, "message": message}}), exit=1)
    with pytest.raises(OmvRpcError) as caught:
        await SshRunner(settings(), ssh=SSH).run(permit("Foo", "getThing"))
    assert "second line" not in str(caught.value) and len(str(caught.value)) < 400


# --- timeout, cancellation, and one call at a time ------------------------------------------------------
@pytest.mark.anyio
async def test_a_timeout_kills_the_process(stub, spawned):
    stub.plan(sleep=30)
    started = time.monotonic()
    with pytest.raises(OmvTransportError, match="within 1 s") as caught:
        await SshRunner(settings(timeout=1), ssh=SSH).run(permit("System", "noop"))
    assert caught.value.kind == "timeout"
    assert time.monotonic() - started < 15
    ((_args, _kwargs, proc),) = spawned
    assert proc.returncode is not None  # killed and reaped, not left running
    assert [e["event"] for e in stub.events()] == ["start"]  # it never got to answer


@pytest.mark.anyio
async def test_cancellation_kills_the_process(stub, spawned):
    stub.plan(sleep=30)
    task = asyncio.ensure_future(SshRunner(settings(), ssh=SSH).run(permit("System", "noop")))
    deadline = time.monotonic() + 15
    while not stub.events() and time.monotonic() < deadline:
        await asyncio.sleep(0.05)
    assert stub.events(), "the stub never started"
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    ((_args, _kwargs, proc),) = spawned
    assert proc.returncode is not None
    assert [e["event"] for e in stub.events()] == ["start"]


@pytest.mark.anyio
async def test_one_call_at_a_time(stub):
    stub.plan(sleep=0.3)
    r = SshRunner(settings(), ssh=SSH)
    await asyncio.gather(*(r.run(permit("System", "noop")) for _ in range(3)))
    events = stub.events()
    assert [e["event"] for e in events] == ["start", "end"] * 3
    for start, end in zip(events[::2], events[1::2], strict=True):
        assert start["pid"] == end["pid"]


# --- app.get_client() ---------------------------------------------------------------------------------
@pytest.mark.anyio
async def test_get_client_is_one_client_per_run_built_with_the_swappable_runner(fake_runner):
    async with Client(server.mcp):
        client = app.get_client()
        assert app.get_client() is client
        assert client.settings.host == "nas.example.com"
        assert await client.call("System", "noop") is None
    assert fake_runner.calls == [("System", "noop", {})]
    assert app._client is None  # dropped when the server stops


def test_by_default_the_server_runs_the_real_runner():
    assert app.make_runner is SshRunner


# --- the FakeRunner the tool tests use ------------------------------------------------------------------
@pytest.mark.anyio
@pytest.mark.parametrize("fake_runner", [7, 8], indirect=True)
async def test_the_fake_answers_from_the_fixtures_of_its_major(fake_runner):
    client = OmvClient(settings(), fake_runner)
    # OMV 8's answer was recorded on a real NAS (a JSON string); OMV 7's is still the hand-built null
    assert (await client.call("System", "noop") is None) == (fake_runner.major == 7)
    assert fake_runner.major in (7, 8)
    assert fake_runner.calls == [("System", "noop", {})]


@pytest.mark.anyio
async def test_the_fake_takes_answers_scripts_and_errors(fake_runner):
    client = OmvClient(settings(), fake_runner)
    fake_runner.answer("System", "getInformation", {"version": "8.8.1-1 (Synchrony)"})
    assert await client.call("System", "getInformation") == {"version": "8.8.1-1 (Synchrony)"}
    assert await client.call("System", "getInformation") == {"version": "8.8.1-1 (Synchrony)"}

    fake_runner.script("Foo", "getThing", {"n": 1}, fake_runner.rpc_error("Foo", "getThing", 500, "boom"), {"n": 3})
    fake_runner.answer("Foo", "getThing", {"n": "after"})
    assert await client.call("Foo", "getThing") == {"n": 1}
    with pytest.raises(OmvRpcError, match="boom"):
        await client.call("Foo", "getThing")
    assert await client.call("Foo", "getThing") == {"n": 3}
    assert await client.call("Foo", "getThing") == {"n": "after"}

    fake_runner.fail("Smart", "getList", 0, "RPC service 'Smart' not found.")
    with pytest.raises(OmvRpcError) as caught:
        await client.call("Smart", "getList", {"start": 0, "limit": None})
    assert caught.value.code == 0
    assert fake_runner.calls_to("Smart", "getList") == [{"start": 0, "limit": None}]


@pytest.mark.anyio
async def test_the_fake_goes_offline(fake_runner):
    fake_runner.offline(Failure.AUTH)
    with pytest.raises(OmvTransportError) as caught:
        await OmvClient(settings(), fake_runner).call("System", "noop")
    assert caught.value.kind == "auth"


@pytest.mark.anyio
async def test_the_fake_fails_loudly_on_a_missing_answer():
    fake = FakeRunner()
    client = OmvClient(settings(), fake)
    with pytest.raises(MissingAnswer, match=r"tests/fixtures/omv7/Foo\.getNothing\.json"):
        await client.call("Foo", "getNothing")
    fake.script("Foo", "getOnce", {"n": 1})
    await client.call("Foo", "getOnce")
    with pytest.raises(MissingAnswer, match="used up"):
        await client.call("Foo", "getOnce")
    assert len(fake.missing) == 2  # the fake_runner fixture fails the test at teardown on these


@pytest.mark.anyio
async def test_the_fake_raises_error_fixtures_through_the_real_parser(tmp_path, monkeypatch):
    import tests.conftest as conftest

    (tmp_path / "omv7").mkdir()
    error = {"_source": "test", "response": None, "error": {"code": 0, "message": "gone", "trace": TRACE}}
    (tmp_path / "omv7" / "Foo.getGone.error.json").write_text(json.dumps(error))
    (tmp_path / "omv7" / "Foo.getGone.json").write_text(json.dumps({"_source": "test", "x": 1}))
    monkeypatch.setattr(conftest, "FIXTURES", tmp_path)
    with pytest.raises(OmvRpcError) as caught:
        await OmvClient(settings(), FakeRunner()).call("Foo", "getGone")
    assert caught.value.code == 0 and "SECRET-TRACE-LINE" not in str(caught.value)


def test_a_fixture_without_its_source_does_not_load(tmp_path):
    path = tmp_path / "System.noop.json"
    path.write_text('{"_result": null}')
    with pytest.raises(AssertionError, match="_source"):
        load_fixture(path)


# --- the fixtures themselves --------------------------------------------------------------------------
FIXTURE_NAME = re.compile(r"(?P<service>[A-Za-z0-9]+)\.(?P<method>[A-Za-z0-9]+)(\.error)?\.json")


def fixture_files() -> list[Path]:
    return sorted(p for major in ("omv7", "omv8", "omv8-recorded") for p in (FIXTURES / major).glob("*.json"))


def test_every_fixture_is_named_loadable_and_sourced():
    files = fixture_files()
    assert files
    for path in files:
        m = FIXTURE_NAME.fullmatch(path.name)
        assert m and runner.NAME.fullmatch(m["service"]) and runner.NAME.fullmatch(m["method"]), path.name
        load_fixture(path)


def test_the_fixture_index_lists_every_file():
    text = (FIXTURES / "README.md").read_text(encoding="utf-8")
    listed = set(re.findall(r"^\| `(omv[78](?:-recorded)?/[^`]+)` \|", text, re.M))
    assert listed == {f"{p.parent.name}/{p.name}" for p in fixture_files()}
