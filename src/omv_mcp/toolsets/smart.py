"""omv_create_smart_schedule: stage a SMART self-test schedule for a disk, so omv_start_job can run a test on it.

OMV has no run-a-test-now call: ``Smart.executeScheduledTest`` runs a test that has a schedule, and
``omv_start_job`` kind ``smart_test`` finds one by disk and type. This tool creates that schedule, disabled unless
asked (a disabled schedule never fires by itself, and ``executeScheduledTest`` runs it anyway: ASSUMPTION
O-SMART-EXECUTE). It stages the change like the share tools do and never applies it.

The schedule fields OMV insists on (``hour``, ``dayofmonth``, ``month``, ``dayofweek``) are not chosen by the
caller: they are fixed at 03:00 on 1 January, so an enabled schedule would run once a year and a disabled one never.
The disk must be one OMV lists that SMART can read, and its device file is always the one OMV reported, never the text
the caller gave.
"""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field

from ..app import get_client, get_settings, mcp
from ..errors import OmvError
from ..remote import tier
from ..tools import ACT
from ..validate import NEW_UUID
from .changes import StageResult, pending_after, stage_check
from .jobs import _SAFE, TEST_TYPES, TestType
from .shares import CommentArg, _stage, _validate_comment
from .storage import (
    _device_files,
    _disk_rows,
    _find_disk,
    _index,
    _no_smart_data,
    _primary_device,
    _smart_rows,
    _text,
)

# ASSUMPTION O-SMART-SCHEDULE-SET: the schedule's type letters are the ones getScheduleList returns (O-SMART-EXECUTE).
TEST_LETTERS = {name: letter for letter, name in TEST_TYPES.items()}

# ASSUMPTION O-SMART-SCHEDULE-SET: Smart.setScheduledTest takes cron-like fields as strings, "*" meaning every. These
# are fixed: 03:00 on 1 January, a time that fires at most once a year, and never when the schedule is disabled.
SCHEDULE_TIME = {"hour": "3", "dayofmonth": "1", "month": "1", "dayofweek": "*"}
SCHEDULE_TIME_TEXT = "03:00 on 1 January"

DiskArg = Annotated[
    str,
    Field(
        description="The disk, as omv_list_disks gives it: its device file such as /dev/sda, or sda.",
        min_length=1,
        max_length=255,
    ),
]
TestKindArg = Annotated[TestType, Field(description="Which self-test: short, long, conveyance, or offline.")]
EnabledArg = Annotated[
    bool,
    Field(
        description=f"true to switch the schedule on, so OMV also runs it by itself ({SCHEDULE_TIME_TEXT} each year); "
        "false (the default) keeps it off, which still lets omv_start_job run the test."
    ),
]


@mcp.tool(title="Create a SMART test schedule", annotations=ACT)
@tier("everyday")
async def omv_create_smart_schedule(
    disk: DiskArg,
    test: TestKindArg,
    enabled: EnabledArg = False,
    comment: CommentArg = None,
) -> StageResult:
    """Create a SMART self-test schedule for a disk, switched off unless asked, so omv_start_job can run a test on it.

    Use it when the person says "run a long SMART test on sda", "test this disk" or "set up a SMART test for my NAS
    disk" and omv_start_job kind smart_test says the disk has no scheduled test. Then call omv_start_job with the same
    disk and test. The disk must be one omv_list_disks shows that SMART can read; a disk without SMART data is
    refused. A disk may have one schedule per test type: refuses when it already has this type's (omv_start_job runs
    it). The schedule time is fixed, 03:00 on 1 January, because OMV requires one; with enabled false (the default)
    it never fires by itself. The comment is data. The change is staged and applied only by omv_apply_changes
    (omv_get_pending_changes lists what is waiting); if omv_start_job cannot find or start the test before that,
    apply first. Needs OMV_ALLOW_WRITES=1.
    """
    client = get_client()
    stage_check(client, "Smart", "setScheduledTest")
    text = _validate_comment(comment)
    if not await client.has_service("Smart"):
        raise OmvError("This NAS has no SMART service, so a SMART test cannot be scheduled.")

    row = _find_disk(await _disk_rows(client), disk)
    primary = _primary_device(row)
    if primary is None:
        raise OmvError("OMV lists that disk without a device file, so a test cannot be scheduled for it.")
    shown = primary if _SAFE.fullmatch(primary) else "that disk"  # NAS text goes in a sentence only when plain
    notes: list[str] = []
    smart_rows = await _smart_rows(client, notes)
    if smart_rows is None:
        raise OmvError(
            "SMART could not be read on the NAS, so a test cannot be scheduled; omv_get_disk_health says more."
        )
    smart = _index(smart_rows).get(primary)
    if smart is None or _no_smart_data(smart):
        raise OmvError(
            f"SMART has no data for {shown} (a virtual disk or some USB bridges have none), so a SMART test "
            "cannot be scheduled for it; omv_get_disk_health says more."
        )
    # The device file OMV's SMART list reports is the one its schedules name; fall back to the disk list's.
    device = _text(smart.get("devicefile")) or primary

    # ASSUMPTION O-SMART-SCHEDULE-SET: rows of Smart.getScheduleList name the disk by ``devicefile`` and the test by
    # ``type`` (O-SMART-EXECUTE); a schedule is the same disk when its device file is any spelling OMV gave for it.
    names = _device_files(row) | _device_files(smart)
    letter = TEST_LETTERS[test]
    for existing in await client.list_all("Smart", "getScheduleList"):
        if isinstance(existing, dict) and existing.get("devicefile") in names and existing.get("type") == letter:
            raise OmvError(
                f"{shown} already has a scheduled {test} test; omv_start_job kind smart_test runs it "
                "(omv_get_pending_changes shows a schedule staged and not applied yet)."
            )

    # ASSUMPTION O-SMART-SCHEDULE-SET: these are Smart.setScheduledTest's fields, and a new schedule's uuid is NEW_UUID.
    params: dict[str, Any] = {
        "uuid": NEW_UUID,
        "enable": enabled,
        "devicefile": device,
        "type": letter,
        **SCHEDULE_TIME,
        "comment": text,
    }
    state = "enabled" if enabled else "disabled"
    what = f"a {state} {test} SMART test schedule for {shown} at {SCHEDULE_TIME_TEXT}"
    if get_settings().dry_run:
        return {
            "outcome": "dry_run",
            "detail": f"Dry run: this would create {what} (Smart.setScheduledTest), and sent nothing.",
            "pending": await pending_after(client),
        }
    args = {"disk": primary, "test": test, "enabled": enabled, "comment": text or None}
    pending = await _stage(client, "Smart", "setScheduledTest", params, "omv_create_smart_schedule", args)
    # ASSUMPTION O-SMART-SCHEDULE-RUN: executeScheduledTest may run a schedule that is staged and not applied.
    return {
        "outcome": "staged",
        "detail": (
            f"Staged: {what}. Run it now with omv_start_job kind smart_test target {shown} test {test}; if that "
            "cannot find or start the test, apply with omv_apply_changes first and try again."
        ),
        "pending": pending,
    }
