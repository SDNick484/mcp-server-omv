"""omv_get_status: what is configured, what is enabled, and what the NAS says about itself.

It always answers. With no host set it says what to set and makes no NAS call (which is also what the stdio
smoke test relies on). With a host it asks ``System.getInformation`` and detects the NAS's capabilities
(``client.capabilities()``); if the NAS cannot be reached, the answer still has the configuration part and says
what went wrong in ``error``.
"""

from __future__ import annotations

from typing import Any, NotRequired, TypedDict

from ..app import get_client, get_settings, mcp
from ..client import Capabilities, dirty_modules
from ..errors import OmvError, OmvRpcError
from ..remote import tier
from ..sizes import Size, size
from ..tools import READ_ONLY

NOT_CONFIGURED = (
    "No NAS is configured. Set OMV_HOST to its address (and OMV_SSH_USER and OMV_SSH_KEY for the account "
    "created for this server), then restart. The README has the NAS-side setup."
)


class Load(TypedDict):
    one_minute: float
    five_minutes: float
    fifteen_minutes: float


class Memory(TypedDict, total=False):
    total: Size
    used: Size
    available: Size  # what programs could still use; the number to watch
    free: Size  # completely unused; usually far below available on a NAS that caches files


class CapabilitiesInfo(TypedDict):
    supported: bool  # the major is 7 or 8; on any other major reads may work but are untested
    plugins: list[str]  # installed plugin packages
    services: dict[str, bool]  # optional services this NAS has: MdMgmt, SMB, NFS, Rsyncd, Smart, Apt, MiniDLNA


class Status(TypedDict):
    configured: bool  # false: OMV_HOST is not set (or was invalid); every NAS tool says what to set
    writes_enabled: bool  # OMV_ALLOW_WRITES; off by default
    dry_run: bool  # true: write tools report what they would send and send nothing
    problems: list[str]  # what is wrong with the configuration, one sentence each
    hint: NotRequired[str]  # only when nothing is configured: what to do
    reachable: NotRequired[bool]  # whether OMV answered; absent when no NAS call was made
    error: NotRequired[str]  # why the NAS part is missing or partial, in one sentence
    notes: NotRequired[list[str]]
    hostname: NotRequired[str]
    version: NotRequired[str]  # as OMV reports it, for example "7.7.24-7 (Sandworm)"
    omv_major: NotRequired[int]
    uptime_seconds: NotRequired[int]
    uptime: NotRequired[str]  # "14 days, 3 hours"
    load: NotRequired[Load]
    memory: NotRequired[Memory]
    pending_changes: NotRequired[bool]  # configuration staged in OMV and not applied yet
    dirty_modules: NotRequired[list[str]]  # which modules are waiting to be applied
    reboot_required: NotRequired[bool]
    updates_available: NotRequired[int]  # upgradable packages, as of the NAS's last package index refresh
    capabilities: NotRequired[CapabilitiesInfo]


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def _duration(seconds: int) -> str:
    """``93784`` is ``1 day, 2 hours``: the two largest non-zero units."""
    units = (("day", 86400), ("hour", 3600), ("minute", 60), ("second", 1))
    parts: list[str] = []
    for name, length in units:
        count, seconds = divmod(seconds, length)
        if count:
            parts.append(f"{count} {name}{'' if count == 1 else 's'}")
    return ", ".join(parts[:2]) or "0 seconds"


def _load(value: Any) -> Load | None:
    # ASSUMPTION O-INFO-FIELDS: loadAverage is {"1min", "5min", "15min"} (a list of three is read the same way)
    if isinstance(value, dict):
        raw = [value.get("1min"), value.get("5min"), value.get("15min")]
    elif isinstance(value, list) and len(value) == 3:
        raw = list(value)
    else:
        return None
    one, five, fifteen = (_number(v) for v in raw)
    if one is None or five is None or fifteen is None:
        return None
    return {"one_minute": one, "five_minutes": five, "fifteen_minutes": fifteen}


def _memory(info: dict[str, Any]) -> Memory:
    memory: Memory = {}
    for field, key in (("total", "memTotal"), ("used", "memUsed"), ("available", "memAvailable"), ("free", "memFree")):
        sized = size(info.get(key))
        if sized is not None:
            memory[field] = sized  # type: ignore[literal-required]
    return memory


def _fill_from_information(status: Status, info: dict[str, Any]) -> None:
    """The NAS's own words, as ``System.getInformation`` sends them. ASSUMPTION O-INFO-FIELDS."""
    if isinstance(info.get("hostname"), str):
        status["hostname"] = info["hostname"]
    if isinstance(info.get("version"), str):
        status["version"] = info["version"]
    uptime = _number(info.get("uptime"))
    if uptime is not None and uptime >= 0:
        status["uptime_seconds"] = int(uptime)
        status["uptime"] = _duration(int(uptime))
    load = _load(info.get("loadAverage"))
    if load is not None:
        status["load"] = load
    memory = _memory(info)
    if memory:
        status["memory"] = memory
    if isinstance(info.get("configDirty"), bool):
        status["pending_changes"] = info["configDirty"]
    modules = dirty_modules(info.get("dirtyModules"))  # ASSUMPTION O-INFO-FIELDS: a list, or an object when dirty
    if modules is not None:
        status["dirty_modules"] = modules
    if isinstance(info.get("rebootRequired"), bool):
        status["reboot_required"] = info["rebootRequired"]
    updates = _number(info.get("availablePkgUpdates"))
    if updates is not None and updates >= 0:
        status["updates_available"] = int(updates)


def _capabilities_info(caps: Capabilities) -> CapabilitiesInfo:
    return {"supported": caps.supported, "plugins": sorted(caps.plugins), "services": dict(caps.services)}


@mcp.tool(title="Get server and NAS status", annotations=READ_ONLY)
@tier("read")
async def omv_get_status() -> Status:
    """Start here. Says whether a NAS is configured and reachable, what it is, and what this server may do.

    Use it when asked "is the NAS up?", "what version is it running?", or "can you change things?"; call it first in
    any session.

    Reports the OpenMediaVault version and major (7 or 8), host name, uptime, load, memory, whether configuration
    changes are staged and waiting to be applied (pending_changes, dirty_modules), whether a reboot is needed, how
    many package updates are waiting, and capabilities: the installed plugins and which optional services this NAS
    has (MdMgmt for RAID, SMB, NFS, Rsyncd, Smart, Apt, MiniDLNA), found by looking and not by the version number.
    writes_enabled false means every write tool refuses until the person sets OMV_ALLOW_WRITES=1. dry_run true
    means write tools report what they would send instead of sending it. problems lists configuration mistakes,
    each with what to fix. If the NAS cannot be reached this still answers: error says why and what to check.
    """
    s = get_settings()
    status: Status = {
        "configured": s.configured,
        "writes_enabled": s.allow_writes,
        "dry_run": s.dry_run,
        "problems": list(s.problems),
    }
    if not s.configured:
        status["hint"] = NOT_CONFIGURED
        return status

    client = get_client()
    try:
        info = await client.call("System", "getInformation")
        if not isinstance(info, dict):
            raise OmvError("OMV answered System.getInformation with something that is not an object.")
    except OmvError as exc:
        status["reachable"] = isinstance(exc, OmvRpcError)  # an RPC error means SSH and sudo worked
        status["error"] = str(exc)
        return status
    status["reachable"] = True
    _fill_from_information(status, info)

    try:
        caps = await client.capabilities(info=info)
    except OmvError as exc:
        status["error"] = f"Capabilities could not be detected: {exc}"
        return status
    if caps.omv_major is not None:
        status["omv_major"] = caps.omv_major
    status["capabilities"] = _capabilities_info(caps)
    if not caps.supported:
        status["notes"] = [
            f"OMV {caps.omv_major if caps.omv_major is not None else 'of an unreadable version'} is not supported: "
            "this server was written for OMV 7 and 8. Reads may still work; do not trust a write."
        ]
    return status
