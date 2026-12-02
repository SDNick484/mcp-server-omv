"""Which OMV RPC calls this server may make, and when. Section 4 of docs/plans/v1.md.

``check()`` is the only thing that mints a ``Permit``, and a ``Permit`` is the only thing the runner accepts
(``runner.Runner.run``). So every call, from a curated tool or from ``omv_rpc``, is decided here, and a call
this module refuses cannot reach the NAS: there is no runner method that takes a bare service and method.
``client.OmvClient.call`` is the one place that calls ``check`` and then the runner.

The rules, in the order they are applied:

1. The service and method must match ``runner.NAME`` and the params must be a JSON object. Anything else is
   refused before anything else is looked at.
2. **Grants**: a few calls belong to one part of this server only (``GRANTS``, by ``Origin``). The job tools
   may call ``Exec.getOutput`` and ``Exec.stop`` with a ``/tmp/bgstatus...`` filename, and the change tools
   may call ``Config.applyChanges``, ``applyChangesBg``, and ``revertChanges``. The origin is a keyword
   argument that server code sets; nothing the model sends can choose it, and ``omv_rpc`` passes
   ``Origin.RPC``, which has no grants.
3. **The deny list** (``DENY``): refused in every mode, whatever the writes switch says. It is data, one entry
   per line, with a reason per group (``GROUPS``). Matching ignores case, in case OMV's dispatch does.
4. A non-empty ``extraoptions`` value anywhere in the params is refused: it is pasted into a service's
   configuration file as is.
5. **Read**: the method is ``get``, ``enumerate``, ``list``, ``is``, or ``has``, or starts with one of them
   followed by a capital letter, and does not end in ``Bg``; plus ``System.noop``. Allowed in every mode.
6. **Write**: everything else, including every method this module has never heard of (unknown is never a
   read). Allowed only with ``OMV_ALLOW_WRITES=1``.

A ``Permit`` carries the params as the exact JSON text that was checked, so nothing can change them between
the check and the call.
"""

from __future__ import annotations

import enum
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from .runner import NAME

__all__ = [
    "DENY",
    "GRANTS",
    "GROUPS",
    "BG_FILENAME",
    "Decision",
    "Deny",
    "Grant",
    "Origin",
    "Permit",
    "check",
    "is_read",
]


class Origin(enum.Enum):
    """Who is asking. Set by server code, never by the model."""

    TOOL = "tool"  # a curated tool: the read and write rules, no grants
    RPC = "omv_rpc"  # the escape hatch, with model-chosen service and method: the same rules, no grants, ever
    JOBS = "tool:jobs"  # the background job tools (Task 8)
    CHANGES = "tool:changes"  # the pending-change tools (Task 6)


Kind = Literal["read", "write", "granted", "denied"]

# OMV's status file for a background job (docs/plans/v1.md section 3; Task 8 adds its assumption).
BG_FILENAME = re.compile(r"/tmp/bgstatus[A-Za-z0-9]+", re.ASCII)

_READ_PREFIXES = ("get", "enumerate", "list", "is", "has")
_ALWAYS_READ = {("System", "noop")}
_MAX_DEPTH = 32  # params nested deeper than this are refused rather than walked

# The deny groups: why each entry is refused. A test asserts each group in section 4 is here.
GROUPS: dict[str, str] = {
    "internal-jobs": "only this server's job tools call Exec methods, with a status file they started",
    "internal-changes": "only this server's change tools apply or revert pending changes (omv_apply_changes and "
    "omv_revert_changes)",
    "command": "it can run arbitrary commands on the NAS",
    "packages": "it installs, removes, or reconfigures software",
    "accounts": "it changes accounts, keys, certificates, or how people log in",
    "destruction": "it can destroy data",
    "availability": "it can take the NAS or its network offline",
    "sensitive": "it can return secrets, keys, raw configuration, or files",
    "extraoptions": "a non-empty extraoptions value is written into a service's configuration file as is",
}

# Groups refused because v1 does not offer them; the rest have their own wording.
_NOT_IN_V1 = {"command", "packages", "accounts", "destruction", "availability", "extraoptions"}


@dataclass(frozen=True)
class Deny:
    group: str
    service: str
    method: str  # a method name, or "*" for every method of the service
    writes_only: bool = False  # with "*": only the methods that are not reads


# One entry per line. The first match decides the reason, so the internal groups come first (Config.applyChanges
# is "internal", not "sensitive") and the sensitive reads last.
DENY: tuple[Deny, ...] = (
    Deny("internal-jobs", "Exec", "*"),
    Deny("internal-changes", "Config", "applyChanges"),
    Deny("internal-changes", "Config", "applyChangesBg"),
    Deny("internal-changes", "Config", "revertChanges"),
    Deny("command", "Cron", "*", writes_only=True),
    Deny("command", "Cron", "execute"),
    Deny("command", "Config", "set"),
    Deny("command", "Config", "delete"),
    Deny("command", "Rsync", "set"),
    Deny("command", "Rsync", "delete"),
    Deny("command", "Rsync", "execute"),
    Deny("command", "PowerMgmt", "setScheduledJob"),
    Deny("command", "PowerMgmt", "executeScheduledJob"),
    Deny("command", "EnvVars", "*", writes_only=True),
    Deny("command", "Rsyncd", "setModule"),
    Deny("packages", "Apt", "install"),
    Deny("packages", "Apt", "upgrade"),
    Deny("packages", "Apt", "upload"),
    Deny("packages", "Apt", "setSoftwareSettings"),
    Deny("packages", "Plugin", "install"),
    Deny("packages", "Plugin", "remove"),
    Deny("packages", "Plugin", "upload"),
    Deny("accounts", "UserMgmt", "*", writes_only=True),
    Deny("accounts", "CertificateMgmt", "*"),
    Deny("accounts", "WebGui", "setSettings"),
    Deny("accounts", "SSH", "set"),
    Deny("destruction", "DiskMgmt", "wipe"),
    Deny("destruction", "FileSystemMgmt", "create"),
    Deny("destruction", "FileSystemMgmt", "createBtrfs"),
    Deny("destruction", "FileSystemMgmt", "grow"),
    Deny("destruction", "FileSystemMgmt", "umountByFsName"),
    Deny("destruction", "FileSystemMgmt", "umountByDir"),
    Deny("destruction", "FsTab", "set"),
    Deny("destruction", "FsTab", "delete"),
    Deny("destruction", "MdMgmt", "*", writes_only=True),
    Deny("destruction", "ShareMgmt", "delete"),
    Deny("destruction", "ShareMgmt", "deleteSnapshot"),
    Deny("destruction", "ShareMgmt", "restoreSnapshot"),
    Deny("destruction", "ShareMgmt", "setFileACL"),
    Deny("destruction", "SMB", "deleteShare"),
    Deny("destruction", "NFS", "deleteShare"),
    Deny("destruction", "SMB", "emptyRecycleBin"),
    Deny("destruction", "LogFile", "clear"),
    Deny("destruction", "Quota", "set"),
    Deny("availability", "System", "reboot"),
    Deny("availability", "System", "shutdown"),
    Deny("availability", "System", "standby"),
    Deny("availability", "System", "suspend"),
    Deny("availability", "System", "hibernate"),
    Deny("availability", "System", "setDate"),
    Deny("availability", "Network", "*", writes_only=True),
    Deny("availability", "Iptables", "*", writes_only=True),
    # Every Config method not granted above (get and getlist return raw config objects, secrets included).
    Deny("sensitive", "Config", "*"),
    Deny("sensitive", "CertificateMgmt", "*"),
    Deny("sensitive", "FolderBrowser", "*"),
    Deny("sensitive", "LogFile", "getContent"),
    Deny("sensitive", "System", "getDiagnosticReport"),
    Deny("sensitive", "EmailNotification", "get"),
    Deny("sensitive", "Apt", "getChangeLog"),
    Deny("sensitive", "UserMgmt", "authUser"),
)


@dataclass(frozen=True)
class Grant:
    """A call only one origin may make. Exact names (case matters), checked before the deny list."""

    origin: Origin
    service: str
    method: str
    needs_writes: bool  # true: still refused while OMV_ALLOW_WRITES is off
    bg_filename: bool = False  # true: params["filename"] must match BG_FILENAME


# One entry per line.
GRANTS: tuple[Grant, ...] = (
    Grant(Origin.JOBS, "Exec", "getOutput", needs_writes=False, bg_filename=True),
    Grant(Origin.JOBS, "Exec", "stop", needs_writes=False, bg_filename=True),
    # Task 8: refreshing the package index changes no configuration, so the job runs with writes off.
    Grant(Origin.JOBS, "Apt", "update", needs_writes=False),
    Grant(Origin.CHANGES, "Config", "applyChanges", needs_writes=True),
    Grant(Origin.CHANGES, "Config", "applyChangesBg", needs_writes=True),
    Grant(Origin.CHANGES, "Config", "revertChanges", needs_writes=True),
)

_MINT = object()  # only check() has it, so only check() can make a Permit


class Permit:
    """One call the policy allowed. Only ``check()`` makes these; the runner accepts nothing else.

    Read-only, and not a dataclass, so ``dataclasses.replace`` cannot turn a read into something else.
    """

    __slots__ = ("_kind", "_method", "_origin", "_params_json", "_service", "_writes_enabled")

    def __init__(
        self, token: object, service: str, method: str, params_json: str, kind: Kind, origin: Origin, writes: bool
    ) -> None:
        if token is not _MINT:
            raise TypeError("a Permit comes only from policy.check()")
        self._service = service
        self._method = method
        self._params_json = params_json
        self._kind = kind
        self._origin = origin
        self._writes_enabled = writes

    @property
    def service(self) -> str:
        return self._service

    @property
    def method(self) -> str:
        return self._method

    @property
    def params_json(self) -> str:
        """The params exactly as checked, as compact ASCII JSON: what the runner sends."""
        return self._params_json

    @property
    def params(self) -> dict[str, Any]:
        """A fresh copy of the params, decoded from ``params_json``."""
        value: dict[str, Any] = json.loads(self._params_json)
        return value

    @property
    def kind(self) -> Kind:
        return self._kind

    @property
    def origin(self) -> Origin:
        return self._origin

    @property
    def writes_enabled(self) -> bool:
        return self._writes_enabled

    def __repr__(self) -> str:
        return f"Permit({self._service}.{self._method}, {self._kind}, {self._origin.value})"


@dataclass(frozen=True)
class Decision:
    """What ``check()`` decided. ``permit`` is set exactly when the call is allowed."""

    service: str
    method: str
    kind: Kind  # "denied" only for the deny list and malformed calls; a write with writes off is "write"
    reason: str  # one sentence when refused, empty when allowed
    group: str | None = None  # the deny group, when the deny list or extraoptions refused it
    permit: Permit | None = None

    @property
    def allowed(self) -> bool:
        return self.permit is not None


def is_read(service: str, method: str) -> bool:
    """The read rule alone (rule 5): no deny list, no grants. ``check()`` is what decides."""
    if (service, method) in _ALWAYS_READ:
        return True
    if method.endswith("Bg"):
        return False
    for prefix in _READ_PREFIXES:
        rest = method[len(prefix) :]
        if method.startswith(prefix) and (not rest or rest[0].isupper()):
            return True
    return False


def _deny_entry(service: str, method: str) -> Deny | None:
    s, m = service.casefold(), method.casefold()
    for entry in DENY:
        if entry.service.casefold() != s:
            continue
        if entry.method == "*":
            if not entry.writes_only or not is_read(service, method):
                return entry
        elif entry.method.casefold() == m:
            return entry
    return None


def _grant(origin: Origin, service: str, method: str) -> Grant | None:
    for g in GRANTS:
        if g.origin is origin and g.service == service and g.method == method:
            return g
    return None


def _has_extraoptions(value: Any, depth: int = 0) -> bool | None:
    """True if a non-empty ``extraoptions`` is anywhere in ``value``; None if it is nested too deeply to tell."""
    if depth > _MAX_DEPTH:
        return None
    if isinstance(value, dict):
        children = list(value.values())
        for key, child in value.items():
            if key.casefold() == "extraoptions" and child not in ("", None, [], {}):
                return True
    elif isinstance(value, list):
        children = value
    else:
        return False
    for child in children:
        found = _has_extraoptions(child, depth + 1)
        if found is not False:
            return found
    return False


def _deny(service: str, method: str, reason: str, group: str | None = None) -> Decision:
    return Decision(service, method, "denied", reason, group)


def check(
    service: str,
    method: str,
    params: Mapping[str, Any] | None,
    writes_enabled: bool,
    *,
    origin: Origin = Origin.TOOL,
) -> Decision:
    """Decide one call. Never raises for anything the caller sends; a refusal is a ``Decision`` with a reason."""
    if not isinstance(service, str) or not NAME.fullmatch(service):
        return _deny(str(service)[:64], str(method)[:64], "That is not a valid OMV service name.")
    if not isinstance(method, str) or not NAME.fullmatch(method):
        return _deny(service, str(method)[:64], "That is not a valid OMV method name.")
    name = f"{service}.{method}"

    if params is None:
        params = {}
    if not isinstance(params, Mapping):
        return _deny(service, method, f"The params for {name} must be a JSON object.")
    try:
        params_json = json.dumps(dict(params), ensure_ascii=True, separators=(",", ":"), allow_nan=False)
        checked = json.loads(params_json)
    except (TypeError, ValueError, RecursionError):
        return _deny(service, method, f"The params for {name} must be a JSON object of plain JSON values.")

    def allow(kind: Kind) -> Decision:
        permit = Permit(_MINT, service, method, params_json, kind, origin, writes_enabled)
        return Decision(service, method, kind, "", permit=permit)

    extra = _has_extraoptions(checked)
    if extra is None:
        return _deny(service, method, f"The params for {name} are nested too deeply.")

    grant = _grant(origin, service, method)
    if grant is not None:
        if grant.bg_filename:
            filename = checked.get("filename")
            if not isinstance(filename, str) or not BG_FILENAME.fullmatch(filename):
                return _deny(service, method, f"{name} takes only a background job's status file.")
        if extra:
            return _deny(service, method, f"{name} is refused: {GROUPS['extraoptions']}.", "extraoptions")
        if grant.needs_writes and not writes_enabled:
            return Decision(service, method, "write", _writes_off(name))
        return allow("granted")

    entry = _deny_entry(service, method)
    if entry is not None:
        why = GROUPS[entry.group]
        if entry.group in _NOT_IN_V1:
            reason = f"{name} is not in v1: {why}."
        elif entry.group == "sensitive":
            reason = f"{name} is refused in every mode: {why}."
        else:
            reason = f"{name} is not available here: {why}."
        return _deny(service, method, reason, entry.group)

    if extra:
        return _deny(
            service, method, f"{name} is not in v1 with extraoptions set: {GROUPS['extraoptions']}.", "extraoptions"
        )

    if is_read(service, method):
        return allow("read")
    if not writes_enabled:
        return Decision(service, method, "write", _writes_off(name))
    return allow("write")


def _writes_off(name: str) -> str:
    return (
        f"{name} changes the NAS, and writes are off; the person running this server can set OMV_ALLOW_WRITES=1 "
        "to allow it."
    )
