"""Run one ``omv-rpc`` call on the NAS over SSH. Section 2 of docs/plans/v1.md.

The only remote command this module can build is::

    sudo -n /usr/sbin/omv-rpc -u admin <service> <method> <params>

(without ``sudo -n`` when ``OMV_SUDO=0``), with every part passed through ``shlex.quote`` and the params as
compact ASCII JSON, so the NAS's login shell sees exactly eight words and nothing it would expand. Service and
method names must match ``NAME`` or no process starts. The system ``ssh`` runs it, started with
``asyncio.create_subprocess_exec`` (never a local shell), with stdin closed so it can never read the MCP stdio
stream, and with forwarding, agent, X11, and TTY requests turned off whatever ``~/.ssh/config`` says.

``SshRunner.run`` takes a ``policy.Permit``, which only ``policy.check`` makes: there is no way to run a bare
service and method. ``client.OmvClient.call`` is what tools use.

One call at a time per NAS (an ``asyncio.Lock``), each under ``OMV_TIMEOUT``; on timeout or cancellation the
``ssh`` process is killed. Every way a call can fail maps to one ``OmvError`` subclass with a sentence saying
what to check (``Failure`` lists them). OMV's error trace is logged at DEBUG only and never returned.
"""

from __future__ import annotations

import asyncio
import contextlib
import enum
import json
import logging
import re
import shlex
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, Protocol

from .config import Settings
from .errors import OmvError, OmvRpcError, OmvTransportError

if TYPE_CHECKING:
    from .policy import Permit

log = logging.getLogger(__name__)

# Service and method names. ASCII only: \Z rather than $, so a trailing newline does not match.
NAME = re.compile(r"[A-Za-z][A-Za-z0-9]{0,63}\Z", re.ASCII)

OMV_RPC = "/usr/sbin/omv-rpc"  # absolute, so sudoers can name exactly this file. ASSUMPTION O-SUDO
MAX_PARAMS = 64 * 1024  # bytes of JSON; far above anything a tool sends, far below any command-line limit
CONNECT_TIMEOUT = 10  # seconds for the TCP and SSH handshake, inside the per-call timeout
_MESSAGE_CAP = 300  # characters of OMV's error message passed on


class Runner(Protocol):
    """What ``OmvClient`` calls: the real ``SshRunner``, or the tests' ``FakeRunner``."""

    async def run(self, permit: Permit) -> Any:
        """Send the permitted call and return OMV's decoded JSON result, or raise an ``OmvError``."""
        ...


class Failure(enum.Enum):
    """Every way a call can fail before OMV answers, and what to tell the person."""

    NOT_CONFIGURED = "not-configured"
    NO_SSH = "no-ssh"
    TIMEOUT = "timeout"
    HOST_KEY = "host-key"
    AUTH = "auth"
    DNS = "dns"
    REFUSED = "refused"
    UNREACHABLE = "unreachable"
    SSH = "ssh"
    SUDO = "sudo"
    NO_OMV_RPC = "no-omv-rpc"
    RPC_UNREADABLE = "rpc-unreadable"
    BAD_OUTPUT = "bad-output"
    EXIT = "exit"


_MESSAGES: dict[Failure, str] = {
    Failure.NOT_CONFIGURED: (
        "No NAS is configured. Set OMV_HOST to its address (and OMV_SSH_USER and OMV_SSH_KEY for the account "
        "created for this server), then restart."
    ),
    Failure.NO_SSH: (
        "The ssh client was not found on the machine running this server; install OpenSSH so the ssh command is "
        "on its PATH."
    ),
    Failure.TIMEOUT: (
        "The NAS did not answer within {timeout} s, so the call was stopped; check that the NAS is up, or raise "
        "OMV_TIMEOUT if this call is slow."
    ),
    Failure.HOST_KEY: (
        "The NAS's SSH host key does not match the one trusted before; if the NAS was reinstalled, remove its old "
        "line from known_hosts, and otherwise do not connect until you know why it changed."
    ),
    Failure.AUTH: (
        "The NAS refused the SSH login; check OMV_SSH_USER and OMV_SSH_KEY, that the key is in that account's "
        "authorized_keys on the NAS, and that the account is in the NAS's _ssh group."
    ),
    Failure.DNS: "The NAS's name could not be resolved; check the spelling of OMV_HOST and that DNS can find it.",
    Failure.REFUSED: (
        "The NAS refused the SSH connection; check OMV_SSH_PORT and that SSH is enabled on the NAS (Services, SSH "
        "in the OMV web UI)."
    ),
    Failure.UNREACHABLE: (
        "Could not reach the NAS over SSH; check OMV_HOST and OMV_SSH_PORT, and that the NAS is on and on the network."
    ),
    Failure.SSH: (
        "SSH to the NAS failed; run the README's first-contact ssh command by hand to see why (the server log has "
        "ssh's message at debug level)."
    ),
    Failure.SUDO: (
        "sudo on the NAS would not run omv-rpc without a password; add the README's sudoers entry for "
        "/usr/sbin/omv-rpc for this account, or set OMV_SUDO=0 for an account in the openmediavault-engined group."
    ),
    Failure.NO_OMV_RPC: "/usr/sbin/omv-rpc was not found on the NAS; check that OMV_HOST is an OpenMediaVault NAS.",
    Failure.RPC_UNREADABLE: (
        "omv-rpc failed without an error this server can read; the server log has its output at debug level."
    ),
    Failure.BAD_OUTPUT: (
        "omv-rpc answered with something that is not JSON; the server log has its output at debug level."
    ),
    Failure.EXIT: "The command on the NAS exited with status {status}; the server log has its output at debug level.",
}


def transport_error(kind: Failure, **details: object) -> OmvTransportError:
    """The error for one ``Failure``. The tests' ``FakeRunner`` uses this too, so both say the same thing."""
    return OmvTransportError(_MESSAGES[kind].format(**details), kind=kind.value)


# ssh's own messages (exit 255), first match wins. OpenSSH wording, stable for many releases.
_SSH_STDERR: tuple[tuple[re.Pattern[str], Failure], ...] = (
    (re.compile(r"Host key verification failed|REMOTE HOST IDENTIFICATION HAS CHANGED", re.I), Failure.HOST_KEY),
    (re.compile(r"Permission denied", re.I), Failure.AUTH),
    (re.compile(r"Could not resolve hostname|Name or service not known|nodename nor servname", re.I), Failure.DNS),
    (re.compile(r"Connection refused", re.I), Failure.REFUSED),
    (re.compile(r"timed out|No route to host|Network is unreachable|Host is down", re.I), Failure.UNREACHABLE),
)
# sudo's refusals when it would need a password or the account may not run the command. ASSUMPTION O-SUDO
_SUDO_STDERR = re.compile(r"^(sudo: |Sorry, user )", re.M)


def check_name(value: str, what: str) -> str:
    if not isinstance(value, str) or not NAME.fullmatch(value):
        raise OmvError(f"That is not a valid OMV {what} name; it must be letters and digits, starting with a letter.")
    return value


def remote_command(service: str, method: str, params_json: str, *, sudo: bool) -> str:
    """The one command line this server sends to the NAS. Raises before anything runs if a part is invalid."""
    check_name(service, "service")
    check_name(method, "method")
    if len(params_json) > MAX_PARAMS or not params_json.isascii():
        raise OmvError(f"The params for {service}.{method} are too large to send.")
    try:
        decoded = json.loads(params_json)
    except ValueError:
        decoded = None
    if not isinstance(decoded, dict):
        raise OmvError(f"The params for {service}.{method} must be a JSON object.")
    # ASSUMPTION O-RPC-CLI: omv-rpc takes the context user with -u, then service, method, and the JSON params.
    words = [*(("sudo", "-n") if sudo else ()), OMV_RPC, "-u", "admin", service, method, params_json]
    return shlex.join(words)


def _ssh_option_path(path: str) -> str:
    """A path as one ``-o`` value: ``%`` doubled (ssh expands %-tokens there), quoted if it has spaces or quotes
    (ssh splits the value on whitespace, since UserKnownHostsFile may list several files)."""
    path = path.replace("%", "%%")
    if any(c.isspace() or c in "\"'\\" for c in path):
        return '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return path


def ssh_argv(settings: Settings, command: str, ssh: Sequence[str] = ("ssh",)) -> list[str]:
    """The local argv: ``ssh`` with fixed options, the destination, ``--``, and the remote command as one word."""
    if settings.host is None:
        raise transport_error(Failure.NOT_CONFIGURED)
    argv = [
        *ssh,
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=accept-new",
        "-o",
        f"ConnectTimeout={min(CONNECT_TIMEOUT, settings.timeout)}",
        # Whatever ~/.ssh/config says for this host: no forwarding, no agent, no X11, no TTY, no local command.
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
        "-p",
        str(settings.ssh_port),
    ]
    if settings.ssh_key:
        argv += ["-i", settings.ssh_key, "-o", "IdentitiesOnly=yes"]
    if settings.ssh_known_hosts:
        argv += ["-o", f"UserKnownHostsFile={_ssh_option_path(settings.ssh_known_hosts)}"]
    argv += [f"{settings.ssh_user}@{settings.host}", "--", command]
    return argv


def _first_line(text: str) -> str:
    line = text.strip().splitlines()[0] if text.strip() else ""
    return line[:_MESSAGE_CAP]


def rpc_error(stderr: str, service: str, method: str) -> OmvError:
    """Map what omv-rpc printed on stderr (exit 1) to an error. The trace is logged at DEBUG and dropped.

    ASSUMPTION O-RPC-ERROR: ``{"response":null,"error":{"code":N,"message":"...","trace":"..."}}``, possibly after
    other lines (PHP notices), so the last line that parses as that shape is the one used.
    """
    for line in [stderr.strip(), *reversed(stderr.strip().splitlines())]:
        try:
            data = json.loads(line)
        except ValueError:
            continue
        error = data.get("error") if isinstance(data, dict) else None
        if isinstance(error, dict) and isinstance(error.get("code"), int) and isinstance(error.get("message"), str):
            if error.get("trace"):
                log.debug("omv-rpc %s.%s trace: %s", service, method, error["trace"])
            code = int(error["code"])
            message = _first_line(error["message"]) or "no message"
            return OmvRpcError(
                f"OMV refused {service}.{method} (error {code}): {message}",
                code=code,
                service=service,
                method=method,
                omv_message=message,
            )
    log.debug("omv-rpc %s.%s failed with unreadable stderr: %s", service, method, stderr[:2000])
    return transport_error(Failure.RPC_UNREADABLE)


def classify(returncode: int, stdout: str, stderr: str, service: str, method: str) -> Any:
    """Turn one finished ``ssh`` run into OMV's result, or raise the error that says what went wrong."""
    if returncode == 0:
        # ASSUMPTION O-RPC-CLI: success is exit 0 with the bare JSON result on stdout.
        if not stdout.strip():
            return None
        try:
            return json.loads(stdout)
        except ValueError:
            log.debug("omv-rpc %s.%s printed non-JSON: %s", service, method, stdout[:2000])
            raise transport_error(Failure.BAD_OUTPUT) from None
    if returncode == 255:
        log.debug("ssh failed for %s.%s: %s", service, method, stderr[:2000])
        for pattern, kind in _SSH_STDERR:
            if pattern.search(stderr):
                raise transport_error(kind)
        raise transport_error(Failure.SSH)
    if returncode == 1 and _SUDO_STDERR.search(stderr) and '"error"' not in stderr:
        log.debug("sudo refused %s.%s: %s", service, method, stderr[:2000])
        raise transport_error(Failure.SUDO)
    if returncode == 1:
        raise rpc_error(stderr, service, method)
    if returncode == 127:
        raise transport_error(Failure.NO_OMV_RPC)
    log.debug("%s.%s exited %d: %s", service, method, returncode, stderr[:2000])
    raise transport_error(Failure.EXIT, status=returncode)


class SshRunner:
    """The real runner: one NAS, one call at a time, over the system ``ssh``.

    ``ssh`` is the command to run as the SSH client; tests pass a stub (``[sys.executable, "stub_ssh.py"]``).
    """

    def __init__(self, settings: Settings, ssh: Sequence[str] = ("ssh",)) -> None:
        self._settings = settings
        self._ssh = tuple(ssh)
        self._lock = asyncio.Lock()

    async def run(self, permit: Permit) -> Any:
        return await self._exec(permit.service, permit.method, permit.params_json)

    async def _exec(self, service: str, method: str, params_json: str) -> Any:
        # Validation first: a bad name or params raises here, before a process exists.
        command = remote_command(service, method, params_json, sudo=self._settings.sudo)
        argv = ssh_argv(self._settings, command, self._ssh)
        timeout = self._settings.timeout
        async with self._lock:
            log.debug("omv-rpc %s.%s", service, method)
            try:
                proc = await asyncio.create_subprocess_exec(
                    *argv,
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
            except FileNotFoundError:
                raise transport_error(Failure.NO_SSH) from None
            try:
                async with asyncio.timeout(timeout):
                    out, err = await proc.communicate()
            except TimeoutError:
                raise transport_error(Failure.TIMEOUT, timeout=timeout) from None
            finally:
                if proc.returncode is None:  # timed out or cancelled: never leave ssh running
                    with contextlib.suppress(ProcessLookupError):
                        proc.kill()
                    await proc.wait()
        assert proc.returncode is not None
        return classify(
            proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace"), service, method
        )
