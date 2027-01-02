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
   configuration file as is. The one exception is ``EXTRAOPTIONS``: an origin may send one of a few fixed values
   as the top-level ``extraoptions`` of one method (``omv_create_nfs_share`` sends ``subtree_check`` or
   ``no_subtree_check`` to ``NFS.setShare``, which refuses an empty value). ``omv_rpc`` has no such entry.
5. **Read**: the method is ``get``, ``enumerate``, ``list``, ``is``, or ``has``, or starts with one of them
   followed by a capital letter, and does not end in ``Bg``; plus ``System.noop``. Allowed in every mode.
6. **Write**: everything else, including every method this module has never heard of (unknown is never a
   read). Allowed only with ``OMV_ALLOW_WRITES=1``.
7. **The escape hatch** (``Origin.RPC`` only, applied between rules 4 and 5): a read is allowed only on a core
   service in ``RPC_READS``, and a write only on a service in ``RPC_WRITES``, with the deny list still applying
   inside them. A plugin service is in neither, so ``omv_rpc`` can neither read a plugin's secrets (remote mount
   or bind passwords) nor reach a plugin write that runs commands or containers. A write outside ``RPC_WRITES``
   is refused as "not in v1" whatever the writes switch says, since turning it on would not help. The curated
   tools (``TOOL``, ``JOBS``, ``CHANGES``) are not limited by these lists: they call only what their code names.
8. **The escape hatch's params** (``Origin.RPC`` only): what the curated tools would refuse in their own
   arguments is refused here too, with group ``RPC_PARAMS_REFUSED``. For every call, read or write: no string
   anywhere in the params (keys included, at any depth) may hold a control character (below U+0020, or U+007F),
   since OMV writes many values into configuration files line by line. For a write that rules 1 to 7 and the
   writes switch allow (``RPC_PARAMS``, one rule per method): ``ShareMgmt.set`` needs a ``uuid``, a ``reldirpath``
   that ``omv_create_shared_folder`` would accept, and a uuid-shaped ``mntentref``; ``NFS.setShare`` needs a
   ``client`` that ``omv_create_nfs_share`` would accept (never ``*``, whose opt-in is that tool's
   ``allow_any_client``) and ``options`` from that tool's vocabulary (``validate.NFS_OPTIONS``); every ``SMB``
   write's ``hostsallow`` and ``hostsdeny``, when sent, are host names, addresses, and CIDR networks only. The
   checks are ``validate.py``'s, shared with the curated tools, not copies. One check needs the NAS and so is in
   ``omv_rpc`` itself, not here: ``ShareMgmt.set`` on an existing uuid may not change its ``reldirpath`` or
   ``mntentref``. A ``Smart`` call that names a disk is held to what ``omv_get_disk_health`` and
   ``omv_create_smart_schedule`` hold their disk to, for reads (``RPC_READ_PARAMS``) and writes alike: here its
   ``devicefile`` must be a non-empty string (required where the method is known to need it, checked when sent
   elsewhere), and ``omv_rpc`` itself then asks the NAS and sends on only a device file its disk list gives, with
   the tools' own ``storage._find_disk``. A scheduled test's ``uuid`` is not a device file and is left alone.

A ``Permit`` carries the params as the exact JSON text that was checked, so nothing can change them between
the check and the call.
"""

from __future__ import annotations

import enum
import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

from . import validate
from .errors import OmvError
from .runner import NAME

__all__ = [
    "DENY",
    "GRANTS",
    "GROUPS",
    "RPC_PARAMS",
    "RPC_PARAMS_REFUSED",
    "RPC_READ_PARAMS",
    "RPC_READS",
    "RPC_WRITES",
    "BG_FILENAME",
    "Decision",
    "Deny",
    "EXTRAOPTIONS",
    "ExtraOptions",
    "Grant",
    "Origin",
    "Permit",
    "check",
    "is_read",
    "names_device_file",
]


class Origin(enum.Enum):
    """Who is asking. Set by server code, never by the model."""

    TOOL = "tool"  # a curated tool: the read and write rules, no grants
    RPC = "omv_rpc"  # the escape hatch, with model-chosen service and method: the same rules, no grants, ever
    JOBS = "tool:jobs"  # the background job tools (Task 8)
    CHANGES = "tool:changes"  # the pending-change tools (Task 6)
    ACCOUNTS = "tool:accounts"  # the account listing tools (issue #14): the only reader of UserMgmt
    RSYNC = "tool:rsync"  # the rsync job tools (issue #15): list the jobs and run one, nothing else
    UPDATES = "tool:updates"  # omv_install_updates (issue #17)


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
    "sensitive": "it can return secrets, keys, raw configuration, log lines, or files",
    "extraoptions": "a non-empty extraoptions value is written into a service's configuration file as is",
}

# Groups refused because v1 does not offer them; the rest have their own wording.
_NOT_IN_V1 = {"command", "packages", "accounts", "destruction", "availability", "extraoptions"}


@dataclass(frozen=True)
class Deny:
    group: str
    service: str
    method: str  # a method name, "*" for every method of the service, or "set*" for every method starting "set"
    writes_only: bool = False  # with "*": only the methods that are not reads


# One entry per line. The first match decides the reason, so the internal groups come first (Config.applyChanges
# is "internal", not "sensitive") and the sensitive reads last.
DENY: tuple[Deny, ...] = (
    Deny("internal-jobs", "Exec", "*"),
    Deny("internal-changes", "Config", "applyChanges"),
    Deny("internal-changes", "Config", "applyChangesBg"),
    Deny("internal-changes", "Config", "revertChanges"),
    Deny("internal-changes", "Config", "revertChangesBg"),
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
    Deny("command", "ShareMgmt", "createScheduledSnapshotTask"),  # adds a cron job that runs as root
    Deny("packages", "Apt", "install"),
    Deny("packages", "Apt", "upgrade"),
    Deny("packages", "Apt", "upload"),
    Deny("packages", "Apt", "setSoftwareSettings"),
    Deny("packages", "Apt", "set*"),  # Apt.setSettings and the rest: where packages come from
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
    Deny("destruction", "FileSystemMgmt", "umount"),
    Deny("destruction", "FileSystemMgmt", "setMountPoint"),  # FsTab.set, as one call
    Deny("destruction", "FsTab", "set"),
    Deny("destruction", "FsTab", "delete"),
    Deny("destruction", "MdMgmt", "*", writes_only=True),
    Deny("destruction", "ShareMgmt", "delete"),
    Deny("destruction", "ShareMgmt", "deleteSnapshot"),
    Deny("destruction", "ShareMgmt", "restoreSnapshot"),
    Deny("destruction", "ShareMgmt", "setFileACL"),
    Deny("destruction", "ShareMgmt", "setSnapshotLifecycle"),  # turns on the hourly deletion of old snapshots
    Deny("destruction", "SMB", "deleteShare"),
    Deny("destruction", "NFS", "deleteShare"),
    Deny("destruction", "MiniDLNA", "deleteShare"),
    Deny("destruction", "SMB", "emptyRecycleBin"),
    Deny("destruction", "LogFile", "clear"),
    Deny("destruction", "Quota", "set"),
    Deny("destruction", "Quota", "setByTypeName"),
    Deny("destruction", "Quota", "delete"),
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
    Deny("sensitive", "LogFile", "*"),  # getList returns the same lines as getContent
    Deny("sensitive", "System", "getDiagnosticReport"),
    Deny("sensitive", "EmailNotification", "get"),
    Deny("sensitive", "Apt", "getChangeLog"),
    Deny("sensitive", "UserMgmt", "authUser"),
    # ASSUMPTION O-SECRET-KEYS: these return secrets (from memory of the OMV source; refusing them is safe either way).
    Deny("sensitive", "Rsync", "get"),  # rsync job passwords
    Deny("sensitive", "Rsync", "getList"),
    Deny("sensitive", "Rsyncd", "getModule"),  # rsync server module user secrets
    Deny("sensitive", "Rsyncd", "getModuleList"),
    Deny("sensitive", "Network", "getWirelessIface"),  # the Wi-Fi passphrase
    Deny("sensitive", "Network", "enumerateConfiguredDevices"),
    Deny("sensitive", "Network", "getInterfaceList"),  # the same configured devices, a page at a time
    # Issue #86: getInterface returns one configured device, Wi-Fi passphrase included, and OMV answers each of the
    # getEthernetIface, getBondIface, getBridgeIface, getVlanIface, and getWirelessIface calls with that same method.
    Deny("sensitive", "Network", "getInterface"),
    Deny("sensitive", "Network", "getEthernetIface"),
    Deny("sensitive", "Network", "getBondIface"),
    Deny("sensitive", "Network", "getBridgeIface"),
    Deny("sensitive", "Network", "getVlanIface"),
    Deny("sensitive", "Network", "getProxy"),  # the proxy user names and passwords for http, https, and ftp
    Deny("sensitive", "Syslog", "setSettings"),  # forwards the NAS's log lines to a host the caller names
    # Issue #14: account data leaves the NAS only through the account tools (Origin.ACCOUNTS, GRANTS), whose allow-lists
    # drop keys and e-mail addresses. These return SSH public keys and e-mail addresses (OMV source, rpc/usermgmt.inc).
    Deny("sensitive", "UserMgmt", "getUserList"),
    Deny("sensitive", "UserMgmt", "getUser"),
    Deny("sensitive", "UserMgmt", "getUserByContext"),
    # The other user and group reads: names, ids, memberships, and home directories, through the account tools only.
    Deny("sensitive", "UserMgmt", "enumerateUsers"),
    Deny("sensitive", "UserMgmt", "enumerateAllUsers"),
    Deny("sensitive", "UserMgmt", "enumerateSystemUsers"),
    Deny("sensitive", "UserMgmt", "getGroupList"),
    Deny("sensitive", "UserMgmt", "getGroup"),
    Deny("sensitive", "UserMgmt", "enumerateGroups"),
    Deny("sensitive", "UserMgmt", "enumerateAllGroups"),
    Deny("sensitive", "UserMgmt", "enumerateSystemGroups"),
)

# The escape hatch's reads (rule 7): Origin.RPC may read only these core services, one per line. Every service a
# curated tool or a capability probe reads is here, plus a few harmless ones. A plugin service is never here: its
# reads can carry secrets (a remote mount's password, an LDAP bind password). The deny list still applies.
RPC_READS: tuple[str, ...] = (
    "System",
    "Plugin",
    "DiskMgmt",
    "Smart",
    "FileSystemMgmt",
    "ShareMgmt",
    "SMB",
    "NFS",
    "Services",
    "SSH",
    "Rsyncd",
    "Apt",
    "Network",
    "PowerMgmt",
)

# The escape hatch's writes (rule 7): with OMV_ALLOW_WRITES=1, Origin.RPC may write only to these, one per line,
# with why. The deny list still applies inside them (SMB.deleteShare, Rsyncd.setModule, and the rest).
RPC_WRITES: dict[str, str] = {
    "SMB": "SMB settings and shares, staged like any OMV change",
    "NFS": "NFS settings and shares, staged like any OMV change",
    "ShareMgmt": "shared folders and their privileges; deleting and snapshot restores stay denied",
    "Smart": "SMART monitoring settings and self-tests, which read disks and change no data",
    "Rsyncd": "the rsync server's settings; its modules stay denied",
}

_RPC_WRITE_NAMES = ", ".join(list(RPC_WRITES)[:-1]) + ", and " + list(RPC_WRITES)[-1]

# Decision.group for a refusal by rule 7. Not deny groups (GROUPS), since no DENY entry has them.
RPC_READ_REFUSED = "rpc-reads"
RPC_WRITE_REFUSED = "rpc-writes"
RPC_PARAMS_REFUSED = "rpc-params"  # rule 8: the method is one omv_rpc may call, and these params are not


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
    # Issue #14: the account tools read users and groups, with writes off; every other origin is denied these reads.
    Grant(Origin.ACCOUNTS, "UserMgmt", "getUserList", needs_writes=False),
    Grant(Origin.ACCOUNTS, "UserMgmt", "getGroupList", needs_writes=False),
    Grant(Origin.ACCOUNTS, "UserMgmt", "enumerateAllGroups", needs_writes=False),  # gid to name, for primary groups
    # Issue #15: the job list carries passwords and extra options, so only the rsync tools read it, through an
    # allow-list; running a job the administrator configured runs rsync as root, so it needs writes on.
    Grant(Origin.RSYNC, "Rsync", "getList", needs_writes=False),
    Grant(Origin.RSYNC, "Rsync", "execute", needs_writes=True),
    # Issue #17: omv_install_updates upgrades every package (Apt.upgrade) or the upgradable ones it names
    # (Apt.install, sent only names Apt.enumerateUpgraded listed). The deny lines stay, so no other origin may.
    Grant(Origin.UPDATES, "Apt", "upgrade", needs_writes=True),
    Grant(Origin.UPDATES, "Apt", "install", needs_writes=True),
)


@dataclass(frozen=True)
class ExtraOptions:
    """The only non-empty ``extraoptions`` one origin may send to one method: exact names, exact values, and only
    as the top-level ``extraoptions`` key. Anything else non-empty, anywhere in the params, is still refused."""

    origin: Origin
    service: str
    method: str
    values: frozenset[str]


# One entry per line. Each value is an option word whose effect is documented and opens nothing the tool's own
# arguments do not; the README says why for each one.
EXTRAOPTIONS: tuple[ExtraOptions, ...] = (
    # ASSUMPTION O-NFS-SET: NFS.setShare refuses an empty extraoptions, so omv_create_nfs_share sends its subtree
    # choice there. subtree_check is the tool's default; no_subtree_check is exports(5)'s default since nfs-utils
    # 1.1.0, named explicitly. Neither widens the export.
    ExtraOptions(Origin.TOOL, "NFS", "setShare", frozenset({"subtree_check", "no_subtree_check"})),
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
    kind: Kind  # "denied" for the deny list, rules 7 and 8, and malformed calls; a write with writes off is "write"
    reason: str  # one sentence when refused, empty when allowed
    group: str | None = (
        None  # the deny group (or RPC_READ_REFUSED, RPC_WRITE_REFUSED, RPC_PARAMS_REFUSED) when one refused it
    )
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
        elif entry.method.endswith("*"):
            if m.startswith(entry.method[:-1].casefold()):
                return entry
        elif entry.method.casefold() == m:
            return entry
    return None


def _grant(origin: Origin, service: str, method: str) -> Grant | None:
    for g in GRANTS:
        if g.origin is origin and g.service == service and g.method == method:
            return g
    return None


def _allowed_extraoptions(origin: Origin, service: str, method: str, params: Mapping[str, Any]) -> bool:
    """Whether the params' ``extraoptions`` is one ``EXTRAOPTIONS`` lets this origin send to this method, with no
    other non-empty ``extraoptions`` anywhere else in the params."""
    value = params.get("extraoptions")
    if not isinstance(value, str):
        return False
    for entry in EXTRAOPTIONS:
        if (entry.origin, entry.service, entry.method) == (origin, service, method) and value in entry.values:
            rest = {key: child for key, child in params.items() if key != "extraoptions"}
            return _has_extraoptions(rest) is False
    return False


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


def _required_text(params: Mapping[str, Any], key: str) -> str:
    value = params.get(key)
    if not isinstance(value, str):
        raise OmvError(f"{key} is required, as a string.")
    return value


def _share_folder_params(params: Mapping[str, Any]) -> None:
    _required_text(params, "uuid")
    validate.relative_path(_required_text(params, "reldirpath"), "reldirpath")
    if not validate.UUID.fullmatch(_required_text(params, "mntentref")):
        raise OmvError("mntentref must be the uuid of a filesystem a shared folder can be created on.")


def _nfs_share_params(params: Mapping[str, Any]) -> None:
    if _required_text(params, "client") == "*":
        raise OmvError(
            "client '*' lets any host mount the share; omv_create_nfs_share with allow_any_client=true is the way to "
            "ask for that."
        )
    validate.nfs_client(params["client"], allow_any=False)
    if _required_text(params, "options") not in validate.NFS_OPTIONS:
        raise OmvError(
            "options must be one of " + ", ".join(sorted(validate.NFS_OPTIONS)) + ", the ones omv_create_nfs_share "
            "sends."
        )


def _smb_params(params: Mapping[str, Any]) -> None:
    for key in ("hostsallow", "hostsdeny"):
        if key in params:
            value = params[key]
            if not isinstance(value, str):
                raise OmvError(f"{key} must be a string.")
            validate.smb_hosts(value, key)


def _device_file_params(params: Mapping[str, Any]) -> None:
    """``devicefile`` is there, as text that is not empty. Whether it is a disk of this NAS takes the NAS, so
    ``omv_rpc`` asks that itself (``toolsets/rpc.py``), with the check ``omv_get_disk_health`` uses."""
    if not _required_text(params, "devicefile").strip():
        raise OmvError("devicefile cannot be empty: it is a disk's device file as omv_list_disks gives it.")


def _device_file_params_if_sent(params: Mapping[str, Any]) -> None:
    if "devicefile" in params:
        _device_file_params(params)


# Rule 8's per-method checks, one per line: (service, method or "*") to a check that raises OmvError. Exact names,
# since rule 7 already refused any other spelling of these services.
RPC_PARAMS: dict[tuple[str, str], Callable[[Mapping[str, Any]], None]] = {
    ("ShareMgmt", "set"): _share_folder_params,
    ("NFS", "setShare"): _nfs_share_params,
    ("SMB", "*"): _smb_params,
    ("Smart", "setScheduledTest"): _device_file_params,  # ASSUMPTION O-SMART-SCHEDULE-SET: it takes a devicefile
    ("Smart", "setDeviceSettings"): _device_file_params_if_sent,
}

# The same for reads, one per line. The three methods omv_get_disk_health calls need a devicefile.
# ASSUMPTION O-SMART-FIELDS: Smart.getInformation, getAttributes, and getSelfTestLogs take {devicefile}. For the
# other two, whose params no assumption records, a devicefile is checked when sent and never demanded.
RPC_READ_PARAMS: dict[tuple[str, str], Callable[[Mapping[str, Any]], None]] = {
    ("Smart", "getInformation"): _device_file_params,
    ("Smart", "getAttributes"): _device_file_params,
    ("Smart", "getSelfTestLogs"): _device_file_params,
    ("Smart", "getExtendedInformation"): _device_file_params_if_sent,
    ("Smart", "getDeviceSettings"): _device_file_params_if_sent,
}

_DEVICE_FILE_CHECKS = (_device_file_params, _device_file_params_if_sent)


def names_device_file(service: str, method: str) -> bool:
    """Whether rule 8 holds this method's ``devicefile`` to a disk the NAS lists (``omv_rpc`` does the asking)."""
    key = (service, method)
    return RPC_PARAMS.get(key) in _DEVICE_FILE_CHECKS or RPC_READ_PARAMS.get(key) in _DEVICE_FILE_CHECKS


def _rpc_params_problem(service: str, method: str, params: Mapping[str, Any], write: bool) -> str | None:
    """Rule 8: why these params are refused to ``omv_rpc``, in one sentence, or None."""
    name = f"{service}.{method}"
    if validate.control_text(params):
        return (
            f"{name} is refused through omv_rpc: a string in its params holds a control character (such as a line "
            "break), which OMV could write into a configuration file as a line of its own."
        )
    table = RPC_PARAMS if write else RPC_READ_PARAMS
    for key in ((service, method), (service, "*")):
        screen = table.get(key)
        if screen is not None:
            try:
                screen(params)
            except OmvError as exc:
                return f"{name} is refused through omv_rpc: {exc}"
    return None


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
    if extra and _allowed_extraoptions(origin, service, method, checked):
        extra = False  # rule 4's one exception, EXTRAOPTIONS; the other rules still apply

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

    read = is_read(service, method)
    if origin is Origin.RPC:
        # Rule 7. Exact names, so a service spelled another way is refused rather than guessed at.
        if read and service not in RPC_READS:
            return _deny(
                service,
                method,
                f"{name} is refused through omv_rpc: it reads only core OpenMediaVault services, and {service} is "
                "not one of them (a plugin service's reads can return secrets such as mount or bind passwords).",
                RPC_READ_REFUSED,
            )
        if not read and service not in RPC_WRITES:
            return _deny(
                service,
                method,
                f"{name} is not in v1 through omv_rpc: it changes only {_RPC_WRITE_NAMES}; other services are "
                "left to curated tools.",
                RPC_WRITE_REFUSED,
            )

    if origin is Origin.RPC and read:
        problem = _rpc_params_problem(service, method, checked, write=False)  # rule 8, reads
        if problem is not None:
            return _deny(service, method, problem, RPC_PARAMS_REFUSED)
    if read:
        return allow("read")
    if not writes_enabled:
        return Decision(service, method, "write", _writes_off(name))
    if origin is Origin.RPC:
        problem = _rpc_params_problem(service, method, checked, write=True)  # rule 8, writes
        if problem is not None:
            return _deny(service, method, problem, RPC_PARAMS_REFUSED)
    return allow("write")


def _writes_off(name: str) -> str:
    return (
        f"{name} changes the NAS, and writes are off; the person running this server can set OMV_ALLOW_WRITES=1 "
        "to allow it."
    )
