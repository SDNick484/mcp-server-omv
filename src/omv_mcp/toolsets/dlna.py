"""MiniDLNA: ``omv_get_dlna`` (read), ``omv_create_dlna_share`` and ``omv_set_dlna`` (write, staged only).

The service comes from the openmediavault-minidlna plugin, which most NASes do not have. Its settings hold
``extraoptions``, free configuration text: only whether it is set is ever reported, and it is never sent (the call
policy refuses a non-empty one), so the settings of a NAS that has some are changed in the web interface only.
DLNA has no login. Removing a share is not offered (the policy denies ``MiniDLNA.deleteShare``).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Any, NotRequired, TypedDict

from pydantic import Field

from ..app import get_client, get_settings, mcp
from ..client import OmvClient
from ..errors import OmvError, OmvRpcError
from ..remote import tier
from ..tools import ACT, READ_ONLY
from ..validate import NEW_UUID
from .changes import StageResult, pending_after, stage_check
from .shares import (
    DLNA_MTYPES,
    DlnaContent,
    SharedFolderArg,
    _flag,
    _folder_name,
    _folder_names,
    _rows,
    _service_enabled,
    _stage,
    _text,
    _validate_folder_ref,
    dlna_content,
    list_shared_folder_rows,
    require_shared_folder,
)

PACKAGE = "openmediavault-minidlna"
# ASSUMPTION O-DLNA-SET: every field MiniDLNA.setSettings requires, as getSettings names them
SETTING_KEYS = (
    "enable",
    "name",
    "port",
    "netinterface",
    "strict",
    "tivo",
    "widelinks",
    "rootcontainer",
    "loglevel",
    "extraoptions",
)

NO_LOGIN = "DLNA has no login, so anyone on the network can browse the folder."
ABSENT = f"MiniDLNA is not available on this NAS (the {PACKAGE} plugin provides it)."
NOT_RUNNING = (
    "MiniDLNA is enabled but not running. If that change was applied already, omv_set_dlna enabled=true followed by "
    "omv_apply_changes should start it, and `journalctl -u minidlna` on the NAS says why it stopped."
)
NOT_RUNNING_EXTRA = (
    "MiniDLNA is enabled but not running. It has extra options, so start it from the web interface; `journalctl -u "
    "minidlna` on the NAS says why it stopped."
)

ContentArg = Annotated[
    DlnaContent, Field(description="What DLNA clients see of the folder: audio, images, video, or all media.")
]


class DlnaFolder(TypedDict):
    shared_folder: str
    content: NotRequired[DlnaContent]  # left out when OMV sent a kind this server does not know


class Dlna(TypedDict):
    available: bool  # the NAS has the MiniDLNA service
    folders: list[DlnaFolder]
    enabled: NotRequired[bool]  # switched on in OMV's configuration
    running: NotRequired[bool]  # the daemon is up now
    server_name: NotRequired[str]  # the name DLNA clients show; NAS text
    port: NotRequired[int]
    network_interface: NotRequired[str]  # NAS text
    extra_options_set: NotRequired[bool]  # whether extra options are configured; their text is not shown
    notes: NotRequired[list[str]]


async def _settings(client: OmvClient) -> Mapping[str, Any]:
    # ASSUMPTION O-DLNA-LIST: getSettings returns an object with the SETTING_KEYS
    settings = await client.call("MiniDLNA", "getSettings")
    if not isinstance(settings, dict):
        raise OmvError("OMV answered MiniDLNA.getSettings with something that is not an object.")
    return settings


def _extra_set(settings: Mapping[str, Any]) -> bool:
    return settings.get("extraoptions") not in (None, "")


async def _running(client: OmvClient) -> bool | None:
    """Whether the daemon is up, from Services.getStatus; None when OMV does not say."""
    # ASSUMPTION O-DLNA-LIST, O-SERVICES-STATUS: a row named minidlna with a boolean running
    try:
        result = await client.call("Services", "getStatus", {"start": 0, "limit": None})
    except OmvRpcError:
        return None
    rows = result.get("data") if isinstance(result, dict) else result
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict) and str(row.get("name")).casefold() == "minidlna":
            return _flag(row.get("running"))
    return None


async def _share_rows(client: OmvClient) -> list[dict[str, Any]]:
    # ASSUMPTION O-DLNA-LIST: getShareList is a list RPC; rows have sharedfolderref, mtype, and sharedfoldername
    return _rows(await client.list_all("MiniDLNA", "getShareList"))


@mcp.tool(title="Get DLNA (MiniDLNA) state", annotations=READ_ONLY)
@tier("read")
async def omv_get_dlna() -> Dlna:
    """The NAS's DLNA media server (MiniDLNA): whether it is on and running, and which shared folders it serves.

    Use it when asked "is DLNA on?", "what can my TV see on the NAS?", or "is the media server running?"; for SMB
    and NFS shares, omv_list_shares.

    available says the NAS has MiniDLNA (a plugin; without it nothing else is reported). enabled is the switch in
    OMV's configuration, running whether the daemon is up now. folders lists each shared folder served and its
    content: audio, images, video, or all. server_name, port, and network_interface are the NAS's own text or
    numbers; extra_options_set only says whether extra options exist. notes says what to do when it is enabled and
    not running. Read only.
    """
    client = get_client()
    if not await client.has_service("MiniDLNA"):
        return {"available": False, "folders": [], "notes": [ABSENT]}
    settings = await _settings(client)
    names = _folder_names(await list_shared_folder_rows(client))
    folders: list[DlnaFolder] = []
    for row in await _share_rows(client):
        folder: DlnaFolder = {"shared_folder": _folder_name(row, names)}
        if (content := dlna_content(row)) is not None:
            folder["content"] = content
        folders.append(folder)
    folders.sort(key=lambda f: f["shared_folder"].casefold())

    extra = _extra_set(settings)
    answer: Dlna = {"available": True, "folders": folders, "extra_options_set": extra}
    enabled, running = _flag(settings.get("enable")), await _running(client)
    if enabled is not None:
        answer["enabled"] = enabled
    if running is not None:
        answer["running"] = running
    if (name := _text(settings.get("name"))) is not None:
        answer["server_name"] = name
    port = settings.get("port")
    if isinstance(port, int) and not isinstance(port, bool):
        answer["port"] = port
    if (interface := _text(settings.get("netinterface"))) is not None:
        answer["network_interface"] = interface
    if enabled and running is False:
        answer["notes"] = [NOT_RUNNING_EXTRA if extra else NOT_RUNNING]
    return answer


def _disabled_note(enabled: bool | None) -> str:
    if enabled is False:
        return (
            " The MiniDLNA service is disabled, so the folder is not served until it is enabled (omv_set_dlna); this "
            "tool does not enable it."
        )
    if enabled is None:
        return " Whether the MiniDLNA service is enabled could not be read."
    return ""


@mcp.tool(title="Share a folder over DLNA", annotations=ACT)
@tier("everyday")
async def omv_create_dlna_share(shared_folder: SharedFolderArg, content: ContentArg = "all") -> StageResult:
    """Serve an existing shared folder over DLNA (MiniDLNA) to TVs and media players. Staged, not applied.

    Use it when asked "share my Pictures folder over DLNA", "let the TV see the films", or "add a folder to the
    media server"; for computers' file sharing, omv_create_smb_share.

    DLNA has no login: anyone on the network can browse the folder, so say so to the person. content is audio,
    images, video, or all. The same folder and content again returns outcome unchanged; a folder already served with
    other content is refused (change or remove it in the web interface). Does not enable a disabled service; the
    detail says so. Apply with omv_apply_changes. Needs OMV_ALLOW_WRITES=1 and the MiniDLNA plugin.
    """
    client = get_client()
    stage_check(client, "MiniDLNA", "setShare")
    _validate_folder_ref(shared_folder)
    if not await client.has_service("MiniDLNA"):
        raise OmvError(ABSENT)
    folder = await require_shared_folder(client, shared_folder)
    ref = folder.get("uuid")
    if not isinstance(ref, str):
        raise OmvError("OMV listed that shared folder without a uuid, so a share of it cannot be created.")
    note = f" {NO_LOGIN}" + _disabled_note(await _service_enabled(client, "MiniDLNA"))

    existing = [row for row in await _share_rows(client) if row.get("sharedfolderref") == ref]
    if existing:
        current = dlna_content(existing[0])
        if len(existing) == 1 and current == content:
            return {
                "outcome": "unchanged",
                "detail": f"That shared folder is already served with content {content}; nothing was sent." + note,
                "pending": await pending_after(client),
            }
        shown = current or "one this server does not know"
        raise OmvError(
            f"That shared folder already has a DLNA share, with content {shown}; change or remove it in the web "
            "interface."
        )

    what = f"a DLNA share of the shared folder (content {content})"
    if get_settings().dry_run:
        return {
            "outcome": "dry_run",
            "detail": f"Dry run: this would create {what} (MiniDLNA.setShare), and sent nothing." + note,
            "pending": await pending_after(client),
        }
    # ASSUMPTION O-DLNA-SET: setShare takes these three, NEW_UUID creates, and the call only stages
    params = {"uuid": NEW_UUID, "sharedfolderref": ref, "mtype": DLNA_MTYPES[content]}
    args = {"shared_folder": shared_folder, "content": content}
    pending = await _stage(client, "MiniDLNA", "setShare", params, "omv_create_dlna_share", args)
    return {
        "outcome": "staged",
        "detail": f"Staged: {what}. It takes effect after omv_apply_changes." + note,
        "pending": pending,
    }


@mcp.tool(title="Turn DLNA on or off", annotations=ACT)
@tier("everyday")
async def omv_set_dlna(
    enabled: Annotated[bool, Field(description="true turns the DLNA media server on, false turns it off.")],
) -> StageResult:
    """Turn the NAS's DLNA media server (MiniDLNA) on or off. Staged, not applied.

    Use it when asked "turn on DLNA", "stop the media server", or "DLNA is not running, start it"; to see its state
    first, omv_get_dlna.

    Only the enable switch changes; every other setting is sent back as it was read. Enabled and running, or
    disabled and not running, returns outcome unchanged. Enabled but not running stages the same settings again, so
    that the apply starts it. Refused when MiniDLNA has extra options (use the web interface). DLNA has no login.
    Apply with omv_apply_changes. Needs OMV_ALLOW_WRITES=1 and the MiniDLNA plugin.
    """
    client = get_client()
    stage_check(client, "MiniDLNA", "setSettings")
    if not await client.has_service("MiniDLNA"):
        raise OmvError(ABSENT)
    settings = await _settings(client)
    current = _flag(settings.get("enable"))
    running = await _running(client)
    word = "enabled" if enabled else "disabled"
    if current is enabled and running is enabled:
        state = "running" if running else "stopped"
        return {
            "outcome": "unchanged",
            "detail": f"MiniDLNA is already {word} and {state}; nothing was sent.",
            "pending": await pending_after(client),
        }
    if _extra_set(settings):
        raise OmvError(
            "MiniDLNA has extra options, which this server will not send and would lose by leaving out; turn it on "
            "or off in the web interface."
        )
    if any(key not in settings for key in SETTING_KEYS):
        raise OmvError("OMV's MiniDLNA settings lack a field that saving them needs; use the web interface.")

    what = f"MiniDLNA {word}"
    note = f" {NO_LOGIN}" if enabled else ""
    if current is enabled:
        # ASSUMPTION O-DLNA-START: an apply starts an enabled, stopped daemon even when no setting changed
        seen = "could not be read as running or stopped" if running is None else "is not in that state now"
        what = f"MiniDLNA {word}, as it already is configured (it {seen}), so that the apply acts on it"
    if get_settings().dry_run:
        return {
            "outcome": "dry_run",
            "detail": f"Dry run: this would save {what} (MiniDLNA.setSettings), and sent nothing." + note,
            "pending": await pending_after(client),
        }
    params = {key: settings[key] for key in SETTING_KEYS} | {"enable": enabled, "extraoptions": ""}
    pending = await _stage(client, "MiniDLNA", "setSettings", params, "omv_set_dlna", {"enabled": enabled})
    return {
        "outcome": "staged",
        "detail": f"Staged: {what}. It takes effect after omv_apply_changes." + note,
        "pending": pending,
    }
