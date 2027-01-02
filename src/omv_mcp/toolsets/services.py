"""omv_list_services and omv_list_updates: what runs on the NAS and what is waiting to be upgraded. Both read only.

``omv_list_services`` is ``Services.getStatus`` (one row per service: name, title, enabled, running). Asked for one
service it adds that service's key settings, from ``SSH.get`` or the service's ``getSettings``. Settings are never
passed through: each service has an explicit allow-list of keys below, because these objects hold free text
(``extraoptions``), host names, and for some services secrets. A key not on the list is dropped.

``omv_list_updates`` is ``Apt.enumerateUpgraded``. It lists, it does not refresh the package index and it does not
install: installing is ``omv_install_updates`` (``toolsets/updates.py``), and refreshing is a background job
(``omv_start_job``, kind ``refresh_updates``).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Annotated, Any, NotRequired, TypedDict

from pydantic import Field

from ..app import get_client, mcp
from ..errors import OmvError, OmvRpcError
from ..remote import tier
from ..tools import READ_ONLY

Scalar = bool | int | float | str

MAX_TEXT = 64  # a settings value longer than this is free text, not a setting
DEFAULT_PACKAGES = 100
MAX_PACKAGES = 500

REFRESH_HINT = (
    "This is the list as of the NAS's last package index refresh; this server only reads it and never refreshes the "
    "index or installs anything. To look for newer packages, call omv_start_job with kind refresh_updates, wait for "
    "it with omv_get_job, then call this tool again."
)


@dataclass(frozen=True)
class SettingsSource:
    """Where one service's settings come from, and the only keys of them that may leave this module."""

    service: str  # the RPC service
    method: str  # SSH.get, otherwise getSettings
    optional: str | None  # the name in client.OPTIONAL_SERVICES when the NAS may not have it, else None
    keys: tuple[str, ...]


# ASSUMPTION O-SERVICES-STATUS: these keys are what the settings objects hold on OMV 7 and 8. A key that is missing
# is left out of the answer. Deliberately NOT listed: extraoptions (arbitrary configuration text; only whether it is
# set is reported), serverstring and winsserver (free text and a host name), and anything else not named here.
_SSH = SettingsSource(
    "SSH",
    "get",
    None,
    (
        "enable",
        "port",
        "permitrootlogin",
        "tcpforwarding",
        "compression",
        "passwordauthentication",
        "pubkeyauthentication",
    ),
)
_SMB = SettingsSource(
    "SMB",
    "getSettings",
    "SMB",
    (
        "enable",
        "workgroup",
        "loglevel",
        "usesendfile",
        "aio",
        "nullpasswords",
        "localmaster",
        "timeserver",
        "winssupport",
        "homesenable",
        "homesbrowseable",
    ),
)
_NFS = SettingsSource("NFS", "getSettings", "NFS", ("enable", "numproc"))
_RSYNCD = SettingsSource("Rsyncd", "getSettings", "Rsyncd", ("enable", "port"))
# ASSUMPTION O-DLNA-LIST: never extraoptions (arbitrary configuration text).
_MINIDLNA = SettingsSource(
    "MiniDLNA",
    "getSettings",
    "MiniDLNA",
    ("enable", "name", "port", "netinterface", "strict", "tivo", "widelinks", "rootcontainer", "loglevel"),
)

# ASSUMPTION O-SERVICES-STATUS: keyed by the name Services.getStatus uses, folded to lower case (OMV 8.2.7 names SMB
# `samba`, and not every name is lower case). One per line.
SETTINGS: dict[str, SettingsSource] = {
    "ssh": _SSH,
    "samba": _SMB,
    "nfs": _NFS,
    "rsyncd": _RSYNCD,
    "minidlna": _MINIDLNA,
}
# Other names for a service, folded to lower case: what a person may call it, or what another OMV may report. Each
# maps to the name above. One per line.
ALIASES: dict[str, str] = {
    "smb": "samba",  # the protocol, and the RPC service (SMB.getSettings); OMV 8.2.7 reports the service as samba
    "rsync": "rsyncd",  # in case OMV names it without the d
    "dlna": "minidlna",  # the protocol
}
HAS_SETTINGS = ("ssh", "samba", "nfs", "rsyncd", "minidlna")  # for the tool's description


def canonical(name: str) -> str:
    """A service name folded to lower case, with an alias (``ALIASES``) taken to the name it stands for."""
    folded = name.strip().casefold()
    return ALIASES.get(folded, folded)


class Service(TypedDict):
    name: str  # OMV's service name as the NAS reports it, for example "samba" (not always lower case)
    title: NotRequired[str]  # how the web interface labels it, for example "SMB/CIFS"
    enabled: NotRequired[bool]  # switched on in OMV's configuration
    running: NotRequired[bool]  # the daemon is running now; enabled but not running is worth a look
    settings: NotRequired[dict[str, Scalar]]  # only when one service was asked for, and only allow-listed keys
    extra_options_set: NotRequired[bool]  # whether the service has extra options configured; their text is not shown


class ServiceList(TypedDict):
    count: int
    services: list[Service]
    notes: NotRequired[list[str]]


class Package(TypedDict):
    name: str
    candidate_version: NotRequired[str]  # the version an upgrade would install
    installed_version: NotRequired[str]  # the version installed now, when OMV says


class UpdateList(TypedDict):
    count: int  # every upgradable package, even when packages was cut to the limit
    packages: list[Package]
    truncated: bool  # packages holds only the first `limit` of count
    hint: str
    notes: NotRequired[list[str]]


def _flag(value: Any) -> bool | None:
    """OMV's booleans arrive as true/false, and sometimes as 1/0."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    return None


def _rows(result: Any) -> list[Any] | None:
    """The rows of an answer that is a list, or an object with the list under ``data``."""
    rows = result.get("data") if isinstance(result, dict) else result
    return rows if isinstance(rows, list) else None


def _service(row: Any) -> Service | None:
    # ASSUMPTION O-SERVICES-STATUS: each row of Services.getStatus has name, title, enabled, and running
    if not isinstance(row, dict) or not isinstance(row.get("name"), str) or not row["name"]:
        return None
    service: Service = {"name": row["name"]}
    if isinstance(row.get("title"), str):
        service["title"] = row["title"]
    enabled, running = _flag(row.get("enabled")), _flag(row.get("running"))
    if enabled is not None:
        service["enabled"] = enabled
    if running is not None:
        service["running"] = running
    return service


def pick_settings(source: SettingsSource, raw: Mapping[str, Any]) -> dict[str, Scalar]:
    """The allow-listed keys of a settings object that hold a short scalar, in the allow-list's order."""
    picked: dict[str, Scalar] = {}
    for key in source.keys:
        value = raw.get(key)
        if isinstance(value, bool | int | float) or (isinstance(value, str) and len(value) <= MAX_TEXT):
            picked[key] = value
    return picked


async def _settings_for(service: Service) -> tuple[dict[str, Scalar] | None, bool | None, str | None]:
    """The settings of one service as ``(settings, extra_options_set, note)``; the note says why there are none."""
    source = SETTINGS.get(canonical(service["name"]))
    if source is None:
        return None, None, f"This server shows no settings for {service['name']}; only {', '.join(HAS_SETTINGS)}."
    client = get_client()
    if source.optional is not None and not await client.has_service(source.optional):
        return None, None, f"The NAS has no {source.service} service, so there are no settings to show."
    try:
        raw = await client.call(source.service, source.method)
    except OmvRpcError as exc:
        return None, None, f"The settings of {service['name']} could not be read: {exc}"
    if not isinstance(raw, dict):
        return None, None, f"OMV answered {source.service}.{source.method} with something that is not an object."
    extra = raw.get("extraoptions")
    return pick_settings(source, raw), (bool(extra) if isinstance(extra, str | type(None)) else None), None


@mcp.tool(title="List services", annotations=READ_ONLY)
@tier("read")
async def omv_list_services(
    name: Annotated[
        str | None,
        Field(
            description="One service's name from the list, for example samba (smb also finds it), to add its key "
            "settings. Matched ignoring case. Without it every service is listed, without settings.",
            max_length=64,
        ),
    ] = None,
) -> ServiceList:
    """List the NAS's services (SMB, NFS, SSH, the rsync server, and whatever else OpenMediaVault runs).

    Use it when asked "is Samba running?", "is SSH on?", or "which services are enabled?"; for the shares
    themselves, omv_list_shares.

    Each has a name, a title, enabled (switched on in OMV's configuration), and running (the daemon is up now). A
    service that is enabled but not running needs a look; one that was just enabled may be waiting for pending
    changes to be applied (omv_get_status says). Names are the NAS's own (SMB is samba). Give name to see one
    service's key settings (ssh, samba, nfs, rsyncd, or minidlna; smb finds samba, dlna finds minidlna): a short
    allow-list such as enabled, port, and whether password login is allowed. Free-text options and anything secret
    are never shown; extra_options_set only says whether any are configured. Read only.
    """
    client = get_client()
    result = await client.call("Services", "getStatus", {"start": 0, "limit": None})
    rows = _rows(result)
    if rows is None:
        raise OmvError("OMV answered Services.getStatus with something that is not a list of services.")
    services = [s for s in (_service(row) for row in rows) if s is not None]
    services.sort(key=lambda s: s["name"])
    if name is None:
        return {"count": len(services), "services": services}

    wanted = name.strip().casefold()
    # The name exactly as the NAS reports it (ignoring case), else another name for the same service (smb, samba).
    match = [s for s in services if s["name"].casefold() == wanted]
    match = match or [s for s in services if canonical(s["name"]) == canonical(wanted)]
    if not match:
        known = ", ".join(s["name"] for s in services) or "none"
        raise OmvError(f"The NAS reports no service named {name!r}. It reports: {known}.")
    service = match[0]
    settings, extra_set, note = await _settings_for(service)
    if settings is not None:
        service["settings"] = settings
    if extra_set is not None:
        service["extra_options_set"] = extra_set
    answer: ServiceList = {"count": 1, "services": [service]}
    if note is not None:
        answer["notes"] = [note]
    return answer


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _package(row: Any) -> Package | None:
    # ASSUMPTION O-APT-LIST: each row of Apt.enumerateUpgraded has a name and a version (the candidate); the
    # installed version is oldversion (seen on 8.2.7), or installedversion (the source's name, not seen)
    if not isinstance(row, dict) or _text(row.get("name")) is None:
        return None
    package: Package = {"name": row["name"]}
    candidate = _text(row.get("version"))
    installed = _text(row.get("oldversion")) or _text(row.get("installedversion"))
    if candidate is not None:
        package["candidate_version"] = candidate
    if installed is not None:
        package["installed_version"] = installed
    return package


@mcp.tool(title="List package updates", annotations=READ_ONLY)
@tier("read")
async def omv_list_updates(
    limit: Annotated[
        int,
        Field(
            description="At most this many packages are listed; count is always the full number.", ge=1, le=MAX_PACKAGES
        ),
    ] = DEFAULT_PACKAGES,
) -> UpdateList:
    """List the packages the NAS could upgrade: name, the version installed now, the version an upgrade installs.

    Use it when asked "are there updates?", "is the NAS up to date?", or "what would an upgrade install?"; to
    refresh the list first, omv_start_job.

    count is every upgradable package, packages is the first `limit` of them by name, and truncated says if some are
    left out. The list is as of the NAS's last package index refresh, which this tool does not do; the hint says how
    to refresh it. Nothing is installed or changed; omv_install_updates installs them, after the person has seen this
    list. Read only.
    """
    client = get_client()
    if not await client.has_service("Apt"):
        raise OmvError("The NAS has no package service (Apt), so there is no update list to read.")
    result = await client.call("Apt", "enumerateUpgraded")
    rows = _rows(result)
    if rows is None:
        raise OmvError("OMV answered Apt.enumerateUpgraded with something that is not a list of packages.")
    packages = [p for p in (_package(row) for row in rows) if p is not None]
    packages.sort(key=lambda p: p["name"])
    answer: UpdateList = {
        "count": len(packages),
        "packages": packages[:limit],
        "truncated": len(packages) > limit,
        "hint": REFRESH_HINT,
    }
    skipped = len(rows) - len(packages)
    if skipped:
        answer["notes"] = [f"{skipped} entries had no package name and were left out."]
    return answer
