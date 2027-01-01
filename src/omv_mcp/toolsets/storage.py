"""Storage health: disks, SMART, filesystems, and RAID. Four read tools.

``omv_list_disks`` joins ``DiskMgmt.enumerateDevices`` with ``Smart.getList``; ``omv_get_disk_health`` reads one
disk's SMART information, attributes, and self-test log, for a device file that must be in the disk list;
``omv_list_filesystems`` reads ``FileSystemMgmt.enumerateFilesystems`` (an external drive shows up here, with its
usage); ``omv_list_raid_arrays`` reads ``MdMgmt.enumerateDevices`` and says ``available: false``, without calling
``MdMgmt``, when the md plugin is not installed.

Every field name below is what the OMV source led us to expect and has not been seen on a real NAS (assumptions
``O-DISK-FIELDS``, ``O-SMART-FIELDS``, ``O-FS-FIELDS``, ``O-MD-PLUGIN``). So each field is read defensively: one that
is missing or the wrong type is left out of the answer, never guessed, and a part that cannot be read becomes a
sentence in ``notes``.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Annotated, Any, NotRequired, TypedDict

from pydantic import Field

from ..app import get_client, mcp
from ..client import OmvClient, is_not_found
from ..errors import OmvError, OmvRpcError
from ..remote import tier
from ..sizes import Size, size
from ..tools import READ_ONLY

# Counters that should stay at zero: a nonzero raw value is worth saying out loud. ASSUMPTION O-SMART-FIELDS (names).
_WATCHED_COUNTERS = (
    "Reallocated_Sector_Ct",
    "Reported_Uncorrect",
    "Current_Pending_Sector",
    "Offline_Uncorrectable",
)
_INFORMATION_TEXT_LIMIT = 8000
_TEXT_KEYS = ("output", "text", "information")
_SMART_SUPPORT_TEXT = re.compile(r"(?im)^[ \t]*smart support is:[ \t]*(\S+)")
_GOOD_STATUSES = ("GOOD", "PASSED", "OK")
SMART_UNAVAILABLE_NOTE = (
    "SMART is not available for this device, so there is no SMART health verdict for it. smart_status is shown as "
    "OMV reports it and is not evidence of a failing disk."
)
_SERIAL_LINE = re.compile(r"(?im)^([ \t]*(?:serial number|serial|lu wwn device id)[ \t]*:[ \t]*)(\S.*?)[ \t]*$")


# --- results ---------------------------------------------------------------------------------------
class Disk(TypedDict):
    device: str  # the device file, for example "/dev/sda"; what omv_get_disk_health takes
    name: NotRequired[str]  # "sda"
    model: NotRequired[str]
    vendor: NotRequired[str]
    size: NotRequired[Size]
    serial: NotRequired[str]  # masked to its last four characters unless include_serial was true
    system_disk: NotRequired[bool]  # holds the operating system
    raid_member: NotRequired[bool]
    read_only: NotRequired[bool]
    temperature_c: NotRequired[int]  # from SMART, in degrees Celsius
    smart_status: NotRequired[str]  # SMART's overall verdict as OMV words it, "GOOD" when healthy
    smart_monitored: NotRequired[bool]  # whether OMV's SMART monitoring is switched on for the disk
    smart_unavailable: NotRequired[bool]  # true when SMART gave no data for the disk: smart_status is then no verdict
    power_mode: NotRequired[str]  # OMV's word: "STANDBY" or "SLEEP" (left asleep, no SMART read), or what smartctl saw


class DiskList(TypedDict):
    count: int
    disks: list[Disk]
    smart_available: bool  # false: this NAS has no SMART service, so the SMART fields are absent
    notes: NotRequired[list[str]]


class Attribute(TypedDict):
    id: NotRequired[int]
    name: str
    value: NotRequired[int]  # normalized, higher is better; compare with threshold
    worst: NotRequired[int]
    threshold: NotRequired[int]
    raw: NotRequired[int | str]  # the vendor's raw number: counts of sectors, hours, degrees
    when_failed: NotRequired[str]  # only when the attribute has failed: "FAILING_NOW" or "In_the_past"


class SelfTest(TypedDict):
    number: NotRequired[int]  # 1 is the most recent
    test: NotRequired[str]  # "Short offline", "Extended offline"
    status: NotRequired[str]  # "Completed without error" when it passed
    passed: bool
    remaining_percent: NotRequired[int]  # of a test still running
    lifetime_hours: NotRequired[int]  # the disk's power-on hours when the test finished
    lba_of_first_error: NotRequired[str]


class DiskHealth(TypedDict):
    device: str
    model: NotRequired[str]
    size: NotRequired[Size]
    smart_status: NotRequired[str]  # as OMV words it; no verdict at all when smart_unavailable is true
    smart_unavailable: NotRequired[bool]  # true when SMART is not available for the disk (a note, not a concern)
    temperature_c: NotRequired[int]
    concerns: list[str]  # what looks wrong, one sentence each; empty when nothing does
    information: NotRequired[dict[str, str]]  # SMART's identity block (model, firmware, capacity, rotation rate, ...)
    information_text: NotRequired[str]  # the same when OMV sends it as text
    attributes: list[Attribute]
    self_tests: list[SelfTest]
    notes: NotRequired[list[str]]


class Filesystem(TypedDict):
    device: str  # "/dev/sdd1"
    uuid: NotRequired[str]
    label: NotRequired[str]
    type: NotRequired[str]  # ext4, xfs, btrfs, ...
    mounted: bool
    mount_point: NotRequired[str]
    size: NotRequired[Size]  # absent when it is not mounted: OMV cannot say
    used: NotRequired[Size]
    available: NotRequired[Size]
    percent_used: NotRequired[int]
    read_only: NotRequired[bool]
    disk: NotRequired[str]  # the disk it is on, as listed by omv_list_disks
    disk_model: NotRequired[str]  # tells an external drive from an internal one


class FilesystemList(TypedDict):
    count: int
    filesystems: list[Filesystem]
    notes: NotRequired[list[str]]


class RaidMember(TypedDict):
    device: str
    state: NotRequired[str]


class RaidArray(TypedDict):
    device: str  # "/dev/md0"
    name: NotRequired[str]
    level: NotRequired[str]  # "raid1", "raid5", ...
    size: NotRequired[Size]
    state: NotRequired[str]  # as OMV words it: "clean", "active, degraded", "clean, resyncing"
    degraded: NotRequired[bool]  # true when the state says degraded
    members: list[RaidMember]


class RaidList(TypedDict):
    available: bool  # false: the md plugin is not installed, so OMV has no RAID management to ask
    reason: NotRequired[str]  # why it is not available
    count: int
    arrays: list[RaidArray]
    notes: NotRequired[list[str]]


# --- reading what OMV sent -------------------------------------------------------------------------
def _rows(result: Any, source: str) -> list[dict[str, Any]]:
    """The object rows of a list answer: a bare list, or ``{total, data}``. Anything else is an error."""
    data = result.get("data") if isinstance(result, dict) else result
    if not isinstance(data, list):
        raise OmvError(f"OMV answered {source} with something that is not a list of rows.")
    return [row for row in data if isinstance(row, dict)]


def _text(value: Any) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def _flag(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str) and value.strip().lower() in ("0", "1", "true", "false"):
        return value.strip().lower() in ("1", "true")
    return None


def _int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return int(value)
    if isinstance(value, str):
        try:
            return int(float(value.strip()))
        except ValueError:
            return None
    return None


def _count(value: Any) -> int | None:
    """A non-negative whole number (a percentage, hours): ``-1`` and the like are OMV's way of saying unknown."""
    number = _int(value)
    return number if number is not None and number >= 0 else None


def mask(serial: str) -> str:
    """A serial number with all but its last four characters starred: enough to tell two disks apart."""
    return "*" * max(len(serial) - 4, 0) + serial[-4:]


def _mask_text(text: str) -> str:
    return _SERIAL_LINE.sub(lambda m: m.group(1) + mask(m.group(2)), text)


def _put(target: Mapping[str, Any], key: str, value: Any) -> None:
    if value is not None:
        target[key] = value  # type: ignore[index]


def _device_files(row: Mapping[str, Any]) -> set[str]:
    return {v for k in ("devicefile", "canonicaldevicefile", "devicefilebyid") if (v := _text(row.get(k))) is not None}


def _primary_device(row: Mapping[str, Any]) -> str | None:
    return _text(row.get("devicefile")) or _text(row.get("canonicaldevicefile"))


def _index(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Rows by each of their device file spellings, so a join works whichever one the other list uses."""
    found: dict[str, dict[str, Any]] = {}
    for row in rows:
        for name in _device_files(row):
            found.setdefault(name, row)
    return found


async def _disk_rows(client: OmvClient) -> list[dict[str, Any]]:
    # ASSUMPTION O-DISK-FIELDS: DiskMgmt.enumerateDevices (no params) lists the disks, each with devicefile,
    # canonicaldevicefile, devicename, vendor, model, serialnumber, size (bytes), israid, isroot, isreadonly
    return _rows(await client.call("DiskMgmt", "enumerateDevices"), "DiskMgmt.enumerateDevices")


# ASSUMPTION O-SMART-NOCHECK: OMV 8.9.4 and later answer Smart.getList with a ``powermode`` on every row, and skip
# the disks the optional ``nocheck`` names; older versions ignore the parameter and send no ``powermode``.
NOCHECK = "standby"
_ASLEEP = frozenset({"STANDBY", "SLEEP"})
_REFUSED_PARAMS = re.compile(r"invalid|validat|parameter|nocheck|additional|unknown|not allowed|unexpected", re.I)


def _power_mode(smart: Mapping[str, Any] | None) -> str | None:
    """The row's ``powermode`` in upper case, or None when it has none or OMV says UNKNOWN (``nocheck`` not sent)."""
    mode = _text((smart or {}).get("powermode"))
    if mode is None or mode.upper() == "UNKNOWN":
        return None
    return mode.upper()


def _asleep(smart: Mapping[str, Any] | None) -> bool:
    """Whether a ``Smart.getList`` row is one OMV skipped because the disk was in standby or sleep."""
    return _power_mode(smart) in _ASLEEP


async def _smart_rows(
    client: OmvClient, notes: list[str], *, wake_sleeping: bool = False
) -> list[dict[str, Any]] | None:
    """Smart.getList's rows, or None (with a note saying why) when SMART cannot be asked.

    Unless ``wake_sleeping``, the call carries ``nocheck: "standby"``, so OMV 8.9.4 and later do not spin up a disk
    only to read its SMART status (O-SMART-NOCHECK). When OMV refuses that parameter, it asks again without it.
    """
    if not await client.has_service("Smart"):
        notes.append("This NAS has no SMART service, so SMART status and temperature are not shown.")
        return None
    params: dict[str, Any] = {} if wake_sleeping else {"nocheck": NOCHECK}
    try:
        # ASSUMPTION O-SMART-FIELDS: Smart.getList rows carry devicefile, canonicaldevicefile, devicemodel,
        # serialnumber, temperature (Celsius), overallstatus ("GOOD" when healthy), and monitor (bool)
        return [row for row in await client.list_all("Smart", "getList", params) if isinstance(row, dict)]
    except OmvRpcError as exc:
        if params and not is_not_found(exc) and _REFUSED_PARAMS.search(exc.omv_message):
            # ASSUMPTION O-SMART-NOCHECK: a version that validates its parameters strictly refuses ``nocheck``
            notes.append(
                "This OMV did not accept the option that leaves sleeping disks asleep, so every disk was read and "
                "a sleeping one may have been spun up."
            )
            return await _smart_rows(client, notes, wake_sleeping=True)
        notes.append(f"SMART status could not be read: {exc}")
        return None


def _good(status: str | None) -> bool:
    return status is not None and status.upper() in _GOOD_STATUSES


def _no_smart_data(smart: Mapping[str, Any]) -> bool:
    """Whether a ``Smart.getList`` row reads as a disk SMART has nothing on: a non-GOOD status, monitoring off, and
    no temperature. A disk SMART can read has a temperature, so this is not a failing disk's row.

    ASSUMPTION O-SMART-FIELDS: hardware run 1 saw this row (BAD_STATUS, monitor false, temperature "0") on every
    disk of a NAS whose virtual disks have no SMART capability; real SMART disks were never seen.
    """
    if _asleep(smart):
        return False  # OMV skipped this disk (O-SMART-NOCHECK): its empty fields mean "not read", not "no SMART"
    status = _text(smart.get("overallstatus"))
    temperature = _int(smart.get("temperature"))
    return (
        status is not None
        and not _good(status)
        and _flag(smart.get("monitor")) is False
        and (temperature is None or temperature <= 0)
    )


def _support(fields: Mapping[str, str] | None, text: str | None) -> bool | None:
    """What SMART's identity block says about SMART support: False when it says unavailable, True when it says
    anything else, None when it does not say. Only the first word is read, never echoed.

    ASSUMPTION O-SMART-FIELDS: hardware run 1 saw ``smartsupportis`` start with "Unavailable" on a disk without
    SMART capability; the text form (a "SMART support is:" line) and the wording of an available disk were not seen.
    """
    for key, value in (fields or {}).items():
        if key.lower().replace("_", "").replace("-", "") == "smartsupportis" and value.strip():
            return not value.strip().lower().startswith("unavailable")
    match = _SMART_SUPPORT_TEXT.search(text or "")
    return not match.group(1).lower().startswith("unavailable") if match else None


def _disk(row: Mapping[str, Any], smart: Mapping[str, Any] | None, include_serial: bool) -> Disk | None:
    device = _primary_device(row)
    if device is None:
        return None
    disk: Disk = {"device": device}
    _put(disk, "name", _text(row.get("devicename")))
    _put(disk, "model", _text(row.get("model")) or _text((smart or {}).get("devicemodel")))
    _put(disk, "vendor", _text(row.get("vendor")))
    _put(disk, "size", size(row.get("size")))
    serial = _text(row.get("serialnumber")) or _text((smart or {}).get("serialnumber"))
    if serial is not None:
        disk["serial"] = serial if include_serial else mask(serial)
    _put(disk, "system_disk", _flag(row.get("isroot")))
    _put(disk, "raid_member", _flag(row.get("israid")))
    _put(disk, "read_only", _flag(row.get("isreadonly")))
    if smart is not None:
        _put(disk, "power_mode", _power_mode(smart))
        _put(disk, "smart_monitored", _flag(smart.get("monitor")))
        if _asleep(smart):
            return disk  # skipped by OMV (O-SMART-NOCHECK): no temperature or verdict was read, so none is shown
        temperature = _int(smart.get("temperature"))
        if temperature is not None and temperature > 0:
            disk["temperature_c"] = temperature
        _put(disk, "smart_status", _text(smart.get("overallstatus")))
        if _no_smart_data(smart):
            disk["smart_unavailable"] = True
    return disk


# --- omv_list_disks --------------------------------------------------------------------------------
@mcp.tool(title="List disks", annotations=READ_ONLY)
@tier("read")
async def omv_list_disks(
    include_serial: Annotated[
        bool,
        Field(description="True shows full serial numbers; by default they are masked to the last four characters."),
    ] = False,
    wake_sleeping: Annotated[
        bool,
        Field(
            description=(
                "True reads SMART from every disk, which spins up the ones in standby or sleep; by default "
                "sleeping disks are left asleep and shown with power_mode and no SMART fields."
            )
        ),
    ] = False,
) -> DiskList:
    """List the NAS's physical disks: model, size, serial (masked), temperature, and SMART's overall verdict.

    Use it when asked "what drives are in the NAS?", "how hot are the disks?", or "is a drive failing?"; for one
    disk's SMART detail, omv_get_disk_health.

    Each disk's device is what omv_get_disk_health takes for the full SMART picture. system_disk marks the one
    holding the operating system; raid_member a disk inside a RAID array. smart_status is SMART's overall verdict
    as OMV words it ("GOOD" when healthy) and smart_monitored whether OMV's SMART monitoring is on for the disk;
    a disk SMART does not list has neither. smart_unavailable is true for a disk SMART seems to have no data on
    (no temperature, monitoring off, and a non-GOOD status, as on a virtual disk): its smart_status, often
    BAD_STATUS, is then probably not a verdict, so check that disk with omv_get_disk_health before calling it
    failing. A disk in standby or sleep is left asleep: it shows power_mode ("STANDBY" or "SLEEP") and no
    smart_status or temperature_c, a note names it, and that is not a failing disk and not a disk without SMART.
    Pass wake_sleeping true only when the person wants those numbers and accepts spinning the disks up. The serial
    is masked to its last four characters unless
    include_serial is true; ask for it only when the person needs to match a physical label. Filesystems and
    their free space are in omv_list_filesystems, not here.
    """
    client = get_client()
    rows = await _disk_rows(client)
    notes: list[str] = []
    smart_rows = await _smart_rows(client, notes, wake_sleeping=wake_sleeping)
    smart_by_device = _index(smart_rows) if smart_rows is not None else {}
    disks: list[Disk] = []
    for row in rows:
        smart = next((smart_by_device[name] for name in sorted(_device_files(row)) if name in smart_by_device), None)
        disk = _disk(row, smart, include_serial)
        if disk is not None:
            disks.append(disk)
    result: DiskList = {"count": len(disks), "disks": disks, "smart_available": smart_rows is not None}
    asleep = [d["device"] for d in disks if d.get("power_mode") in _ASLEEP]
    if asleep:
        notes.append(
            f"{len(asleep)} of these disks ({', '.join(asleep)}) are in standby or sleep and were left asleep "
            "(power_mode says which), so they show no smart_status or temperature_c. That is not a fault. To read "
            "them anyway, which spins them up, ask again with wake_sleeping true."
        )
    unavailable = sum(1 for d in disks if d.get("smart_unavailable"))
    if unavailable:
        notes.append(
            f"SMART is not available for {unavailable} of these disks (smart_unavailable is true): SMART gave no "
            "temperature and monitoring is off, so their smart_status is probably OMV's word for no data, not a "
            "verdict on the disk. omv_get_disk_health confirms it for each disk."
        )
    if notes:
        result["notes"] = notes
    return result


# --- omv_get_disk_health ---------------------------------------------------------------------------
def _find_disk(rows: list[dict[str, Any]], device: str) -> dict[str, Any]:
    """The disk row for ``device`` (``/dev/sda`` or ``sda``), or an OmvError listing the devices there are.

    Only the device file OMV itself reported is ever sent on in a SMART call, never the text the caller gave.
    """
    wanted = device.strip()
    if not wanted.startswith("/"):
        wanted = f"/dev/{wanted}"
    for row in rows:
        if wanted in _device_files(row):
            return row
    known = sorted(name for row in rows if (name := _primary_device(row)) is not None)
    shown = repr(device if len(device) <= 80 else device[:80] + "...")
    raise OmvError(
        f"{shown} is not a disk this NAS lists. Use one of: {', '.join(known) or 'no disks listed'} "
        "(omv_list_disks has them)."
    )


def _information(raw: Any) -> tuple[dict[str, str] | None, str | None]:
    """SMART's identity block as ``(fields, text)``: OMV's answer may be an object, text, or an object holding text.

    Serial numbers and WWNs are masked either way. ASSUMPTION O-SMART-FIELDS: the shape is not known.
    """
    fields: dict[str, str] = {}
    text: str | None = None
    if isinstance(raw, str):
        text = raw
    elif isinstance(raw, dict):
        for key, value in raw.items():
            if key in _TEXT_KEYS and isinstance(value, str) and "\n" in value:
                text = value
            elif isinstance(value, str | int | float | bool):
                flat = str(key).lower().replace("_", "").replace("-", "")
                shown = str(value).strip()
                fields[str(key)] = mask(shown) if ("serial" in flat or "wwn" in flat) and shown else shown
    return fields or None, _mask_text(text) if text is not None else None


def _attribute(row: Mapping[str, Any]) -> Attribute | None:
    name = _text(row.get("attrname")) or _text(row.get("name"))
    if name is None:
        return None
    attribute: Attribute = {"name": name}
    _put(attribute, "id", _count(row.get("id")))
    _put(attribute, "value", _count(row.get("value")))
    _put(attribute, "worst", _count(row.get("worst")))
    # OMV spells the threshold column "treshold"; take either
    _put(attribute, "threshold", _count(row.get("treshold", row.get("threshold"))))
    raw = row.get("rawvalue")
    if isinstance(raw, bool):
        raw = None
    elif isinstance(raw, str):
        raw = raw.strip()
        raw = int(raw) if raw.isascii() and raw.isdigit() else (raw or None)
    elif isinstance(raw, float) and raw == int(raw):
        raw = int(raw)
    elif not isinstance(raw, int):
        raw = None
    _put(attribute, "raw", raw)
    failed = _text(row.get("whenfailed"))
    if failed is not None and failed != "-":
        attribute["when_failed"] = failed
    return attribute


def _self_test(row: Mapping[str, Any]) -> SelfTest:
    status = _text(row.get("status"))
    test: SelfTest = {"passed": status is not None and status.lower().startswith("completed without error")}
    _put(test, "number", _count(row.get("num")))
    _put(test, "test", _text(row.get("description")))
    _put(test, "status", status)
    _put(test, "remaining_percent", _count(row.get("remaining")))
    _put(test, "lifetime_hours", _count(row.get("lifetime")))
    lba = _text(row.get("lbaoffirsterror"))
    if lba is not None and lba != "-":
        test["lba_of_first_error"] = lba
    return test


def _concerns(
    smart_status: str | None, attributes: list[Attribute], self_tests: list[SelfTest], temperature: int | None
) -> list[str]:
    concerns: list[str] = []
    if smart_status is not None and smart_status.upper() not in ("GOOD", "PASSED", "OK"):
        concerns.append(f"SMART's overall status is {smart_status}, not GOOD.")
    for attribute in attributes:
        label = f"attribute {attribute['name']}" + (f" ({attribute['id']})" if "id" in attribute else "")
        if "when_failed" in attribute:
            concerns.append(f"{label} has failed ({attribute['when_failed']}).")
        raw = attribute.get("raw")
        if attribute["name"] in _WATCHED_COUNTERS and isinstance(raw, int) and raw > 0:
            concerns.append(f"{label} is {raw}; it should stay at 0.")
    for test in self_tests:
        status = test.get("status", "").lower()
        if not test["passed"] and "in progress" not in status:
            kind = test.get("test", "a self-test")
            concerns.append(f"{kind} (number {test.get('number', '?')}) ended with: {test.get('status', 'no status')}.")
    if temperature is not None and temperature >= 60:
        concerns.append(f"The disk is at {temperature} degrees Celsius.")
    return concerns


@mcp.tool(title="Get disk health", annotations=READ_ONLY)
@tier("read")
async def omv_get_disk_health(
    device: Annotated[
        str,
        Field(
            description="The disk's device file as omv_list_disks gives it, for example /dev/sda; sda also works.",
            min_length=1,
            max_length=255,
        ),
    ],
) -> DiskHealth:
    """One disk's SMART picture: overall status, temperature, identity block, attributes, and self-test log.

    Use it when asked "is /dev/sda failing?", "show the SMART data for this disk", or "did the self-test pass?"; to
    find the device names, omv_list_disks.

    device must be a disk omv_list_disks lists; anything else is refused. concerns says in plain sentences what
    looks wrong (a non-GOOD overall status, a failed attribute, a nonzero reallocated, pending, or uncorrectable
    sector count, a failed self-test) and is empty when nothing does; start there. When SMART is not available
    for the disk (its information says so, or it has no attributes and monitoring is off, as on a virtual disk),
    smart_unavailable is true and notes says so: that is a note, not a concern, and smart_status (often
    BAD_STATUS then) is OMV's raw word for it and no verdict, so do not call the disk failing.
    attributes are the SMART table: value is normalized (higher is better, compare with threshold) and raw is
    the vendor's number. self_tests lists the disk's own tests, most recent first. A disk SMART cannot
    read (some USB bridges) answers with what it could and a note for each part that failed.
    Reading only: this never starts a self-test. It does read the disk, so it spins up a disk that is asleep.
    """
    client = get_client()
    rows = await _disk_rows(client)
    row = _find_disk(rows, device)
    devicefile = _primary_device(row)
    if devicefile is None:
        raise OmvError(f"OMV lists {device!r} without a device file, so it cannot be asked about its SMART data.")
    if not await client.has_service("Smart"):
        raise OmvError("This NAS has no SMART service, so there is no disk health to read.")

    notes: list[str] = []
    health: DiskHealth = {"device": devicefile, "concerns": [], "attributes": [], "self_tests": []}
    _put(health, "model", _text(row.get("model")))
    _put(health, "size", size(row.get("size")))

    smart_rows = await _smart_rows(client, notes, wake_sleeping=True)  # reads this disk in full anyway
    smart = _index(smart_rows).get(devicefile) if smart_rows is not None else None
    if smart is not None:
        _put(health, "smart_status", _text(smart.get("overallstatus")))
        temperature = _int(smart.get("temperature"))
        if temperature is not None and temperature > 0:
            health["temperature_c"] = temperature
        if "model" not in health:
            _put(health, "model", _text(smart.get("devicemodel")))
    elif smart_rows is not None:
        notes.append(f"SMART does not list {devicefile}, so there is no overall status or temperature for it.")

    async def part(method: str) -> Any | None:
        try:
            return await client.call("Smart", method, {"devicefile": devicefile})
        except OmvRpcError as exc:
            notes.append(f"Smart.{method} failed for {devicefile}: {exc}")
            return None

    raw_information = await part("getInformation")
    if raw_information is not None:
        fields, text = _information(raw_information)
        _put(health, "information", fields)
        if text is not None:
            if len(text) > _INFORMATION_TEXT_LIMIT:
                text = text[:_INFORMATION_TEXT_LIMIT]
                notes.append(f"The SMART information text was cut at {_INFORMATION_TEXT_LIMIT} characters.")
            health["information_text"] = text
    raw_attributes = await part("getAttributes")
    if raw_attributes is not None:
        # ASSUMPTION O-SMART-FIELDS: rows with id, attrname, value, worst, treshold, whenfailed, rawvalue
        health["attributes"] = [
            a for row in _rows(raw_attributes, "Smart.getAttributes") if (a := _attribute(row)) is not None
        ]
    raw_tests = await part("getSelfTestLogs")
    if raw_tests is not None:
        # ASSUMPTION O-SMART-FIELDS: rows with num, description, status, remaining, lifetime, lbaoffirsterror
        health["self_tests"] = [_self_test(row) for row in _rows(raw_tests, "Smart.getSelfTestLogs")]

    support = _support(health.get("information"), health.get("information_text"))
    unavailable = support is False or (
        support is None
        and smart is not None
        and raw_attributes is not None
        and not health["attributes"]
        and _flag(smart.get("monitor")) is False
        and not _good(health.get("smart_status"))
        and "smart_status" in health
    )
    if unavailable:
        # ASSUMPTION O-SMART-FIELDS: unavailable, by smartsupportis or by no attributes with monitoring off
        health["smart_unavailable"] = True
        notes.insert(0, SMART_UNAVAILABLE_NOTE)
    health["concerns"] = _concerns(
        None if unavailable else health.get("smart_status"),
        health["attributes"],
        health["self_tests"],
        health.get("temperature_c"),
    )
    if notes:
        health["notes"] = notes
    return health


# --- omv_list_filesystems --------------------------------------------------------------------------
def _filesystem(row: Mapping[str, Any], models: Mapping[str, str]) -> Filesystem | None:
    device = _text(row.get("devicefile"))
    if device is None:
        return None
    mounted = _flag(row.get("mounted")) is True
    fs: Filesystem = {"device": device, "mounted": mounted}
    _put(fs, "uuid", _text(row.get("uuid")))
    _put(fs, "label", _text(row.get("label")))
    _put(fs, "type", _text(row.get("type")))
    _put(fs, "read_only", _flag(row.get("propreadonly")))
    if mounted:
        _put(fs, "mount_point", _text(row.get("mountpoint")))
        # An unmounted filesystem has no usage; OMV may send -1 for it, which sizes reads as unknown.
        total, used, free = size(row.get("size")), size(row.get("used")), size(row.get("available"))
        _put(fs, "size", total)
        _put(fs, "used", used)
        _put(fs, "available", free)
        percent = _count(row.get("percentage"))
        if percent is None and total is not None and used is not None and total["bytes"] > 0:
            percent = round(used["bytes"] * 100 / total["bytes"])
        _put(fs, "percent_used", percent)
    disk = _text(row.get("parentdevicefile"))
    if disk is not None:
        fs["disk"] = disk
        _put(fs, "disk_model", models.get(disk))
    return fs


@mcp.tool(title="List filesystems", annotations=READ_ONLY)
@tier("read")
async def omv_list_filesystems(
    mounted_only: Annotated[bool, Field(description="True leaves out filesystems that are not mounted.")] = False,
) -> FilesystemList:
    """List the NAS's filesystems: label, type, mount point, size, used, available, percent used, and mounted.

    Use it when asked "how full is the NAS?", "how much space is left?", or "is the USB drive mounted?"; for the
    drives themselves, omv_list_disks.

    This is where free space is, and where an external or USB drive shows up (disk_model names the drive under
    it; omv_list_disks has the drive itself). An unmounted filesystem has no mount point or usage. read_only is
    set when OMV marks the filesystem read-only. Shared folders live on a mounted filesystem, so a share with
    no room left means a filesystem here at or near 100 percent.
    """
    client = get_client()
    # ASSUMPTION O-FS-FIELDS: FileSystemMgmt.enumerateFilesystems (no params) lists devicefile, parentdevicefile,
    # uuid, label, type, mounted, mountpoint, size, used, available (bytes, as numbers or digit strings), percentage
    rows = _rows(await client.call("FileSystemMgmt", "enumerateFilesystems"), "FileSystemMgmt.enumerateFilesystems")
    notes: list[str] = []
    models: dict[str, str] = {}
    try:  # naming the disk under each filesystem is a convenience: the list stands without it
        for disk in await _disk_rows(client):
            # Every spelling: a filesystem names its disk as /dev/sda where DiskMgmt's devicefile is a by-id path.
            if (model := _text(disk.get("model"))) is not None:
                models |= dict.fromkeys(_device_files(disk), model)
    except OmvRpcError as exc:
        notes.append(f"The disks under the filesystems could not be named: {exc}")
    filesystems: list[Filesystem] = []
    for row in rows:
        fs = _filesystem(row, models)
        if fs is not None and (fs["mounted"] or not mounted_only):
            filesystems.append(fs)
    result: FilesystemList = {"count": len(filesystems), "filesystems": filesystems}
    if notes:
        result["notes"] = notes
    return result


# --- omv_list_raid_arrays --------------------------------------------------------------------------
NO_MD_PLUGIN = (
    "The md plugin (openmediavault-md) is not installed on this NAS, so OpenMediaVault has no RAID management to "
    "ask. Install the plugin from the OMV web interface to manage RAID arrays; this server does not install plugins."
)


def _member(value: Any) -> RaidMember | None:
    if isinstance(value, str):
        device = _text(value)
        return {"device": device} if device is not None else None
    if isinstance(value, dict) and (device := _text(value.get("devicefile"))) is not None:
        member: RaidMember = {"device": device}
        _put(member, "state", _text(value.get("state")))
        return member
    return None


def _array(row: Mapping[str, Any]) -> RaidArray | None:
    device = _text(row.get("devicefile"))
    if device is None:
        return None
    members = row.get("devices")
    array: RaidArray = {
        "device": device,
        "members": [m for value in members if (m := _member(value)) is not None] if isinstance(members, list) else [],
    }
    _put(array, "name", _text(row.get("name")))
    _put(array, "level", _text(row.get("level")))
    _put(array, "size", size(row.get("size")))
    state = _text(row.get("state"))
    if state is not None:
        array["state"] = state
        array["degraded"] = "degraded" in state.lower()
    return array


@mcp.tool(title="List RAID arrays", annotations=READ_ONLY)
@tier("read")
async def omv_list_raid_arrays() -> RaidList:
    """List the NAS's software RAID (md) arrays: level, size, state, and member devices.

    Use it when asked "is the RAID healthy?", "is an array degraded?", or "which disks are in the array?".

    available false means the md plugin is not installed, so there is no RAID management to ask; reason says so,
    and nothing about RAID is wrong. With the plugin and no arrays, available is true and arrays is empty.
    state is OMV's own wording ("clean", "active, degraded", "clean, resyncing"); degraded is true when it says
    degraded, which means a member is missing or failed and the array has lost its redundancy. Only arrays OMV's
    md plugin manages are listed.
    """
    client = get_client()
    if not await client.has_service("MdMgmt"):
        return {"available": False, "reason": NO_MD_PLUGIN, "count": 0, "arrays": []}
    try:
        # ASSUMPTION O-MD-PLUGIN: MdMgmt.enumerateDevices (no params), from openmediavault-md, lists the arrays with
        # devicefile, name, level, size (bytes), state, and devices (member device files, or objects with devicefile
        # and state); the service is absent exactly when the plugin is not installed
        rows = _rows(await client.call("MdMgmt", "enumerateDevices"), "MdMgmt.enumerateDevices")
    except OmvRpcError as exc:
        if is_not_found(exc):  # ASSUMPTION O-404-MISSING: the plugin went away since the capabilities were read
            return {"available": False, "reason": NO_MD_PLUGIN, "count": 0, "arrays": []}
        raise
    arrays = [a for row in rows if (a := _array(row)) is not None]
    result: RaidList = {"available": True, "count": len(arrays), "arrays": arrays}
    if not arrays:
        result["notes"] = ["The md plugin is installed and there are no RAID arrays."]
    return result
