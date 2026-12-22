"""The storage tools: omv_list_disks, omv_get_disk_health, omv_list_filesystems, and omv_list_raid_arrays.

Every NAS answer comes from the FakeRunner (tests/fixtures/omv7 and omv8, or a scripted answer): nothing contacts
a NAS. Fixtures have the NAS `nas`: a system disk, two data disks, and an external NVMe drive.
"""

from __future__ import annotations

import json

import pytest
from mcp import Client

from omv_mcp import server
from omv_mcp.toolsets.storage import mask

pytestmark = pytest.mark.anyio

SERIALS = ("50026B7785D0A001", "WD-WCC7K0DEMO01", "WD-WCC7K0DEMO02", "DEMO0000000000000001")
BOTH = pytest.mark.parametrize("fake_runner", [7, 8], indirect=True)


async def call(tool: str, args: dict | None = None) -> dict:
    async with Client(server.mcp) as c:
        result = await c.call_tool(tool, args or {})
    assert not result.is_error, result
    assert result.structured_content is not None
    return result.structured_content


async def refused(tool: str, args: dict) -> str:
    async with Client(server.mcp) as c:
        result = await c.call_tool(tool, args)
    assert result.is_error
    return result.content[0].text  # type: ignore[union-attr]


def storage_calls(fake) -> list[tuple[str, str]]:
    return [(s, m) for s, m, _ in fake.calls if s in ("DiskMgmt", "Smart", "FileSystemMgmt", "MdMgmt")]


# --- omv_list_disks --------------------------------------------------------------------------------
@BOTH
async def test_list_disks_joins_smart_to_each_disk(fake_runner):
    out = await call("omv_list_disks")
    assert out["count"] == 4 and out["smart_available"] is True
    # the omv8 fixture has /dev/sdc asleep (O-SMART-NOCHECK, below); the omv7 one has no powermode at all
    assert ("notes" in out) is (fake_runner.major == 8)
    by_device = {d["device"]: d for d in out["disks"]}
    assert list(by_device) == ["/dev/sda", "/dev/sdb", "/dev/sdc", "/dev/sdd"]
    sdb = by_device["/dev/sdb"]
    assert sdb["model"] == "WDC WD40EFRX-68N32N0" and sdb["vendor"] == "ATA" and sdb["name"] == "sdb"
    assert sdb["size"] == {"bytes": 4000787030016, "human": "3.6 TiB"}
    assert sdb["temperature_c"] == 36 and sdb["smart_status"] == "GOOD" and sdb["smart_monitored"] is True
    assert sdb["system_disk"] is False and sdb["raid_member"] is False
    assert by_device["/dev/sda"]["system_disk"] is True
    assert by_device["/dev/sdd"]["model"] == "ASM236X NVME" and by_device["/dev/sdd"]["smart_monitored"] is False
    assert fake_runner.calls_to("Smart", "getList")[-1]["limit"] > 0  # paged through the shared helper
    assert "power_mode" not in sdb if fake_runner.major == 7 else sdb["power_mode"] == "ACTIVE"


@BOTH
async def test_serials_are_masked_unless_asked(fake_runner):
    out = await call("omv_list_disks")
    text = json.dumps(out)
    assert not any(s in text for s in SERIALS)
    assert out["disks"][1]["serial"] == "***********MO01"
    full = await call("omv_list_disks", {"include_serial": True})
    assert [d["serial"] for d in full["disks"]] == list(SERIALS)


def test_mask_keeps_the_last_four_and_never_more():
    assert mask("WD-WCC7K0DEMO01") == "***********MO01"
    assert mask("abc") == "abc"  # nothing worth hiding that the length does not give away
    assert mask("") == ""


async def test_list_disks_without_the_smart_service_says_so(fake_runner):
    fake_runner.fail("Smart", "getList", 0, "RPC service 'Smart' not found.")
    out = await call("omv_list_disks")
    assert out["smart_available"] is False and out["count"] == 4
    assert all("smart_status" not in d and "temperature_c" not in d for d in out["disks"])
    assert any("no SMART service" in n for n in out["notes"])
    assert fake_runner.calls_to("Smart", "getInformation") == []


async def test_list_disks_survives_a_smart_list_that_fails(fake_runner):
    # the probe during capability detection succeeds; the listing itself then fails
    fake_runner.script(
        "Smart", "getList", {"total": 1, "data": []}, fake_runner.rpc_error("Smart", "getList", 500, "boom")
    )
    out = await call("omv_list_disks")
    assert out["smart_available"] is False and out["count"] == 4
    assert any("SMART status could not be read" in n for n in out["notes"])


async def test_list_disks_accepts_a_data_wrapped_disk_list_and_skips_rows_without_a_device(fake_runner):
    fake_runner.answer(
        "DiskMgmt",
        "enumerateDevices",
        {"total": 2, "data": [{"model": "no device file"}, {"devicefile": "/dev/sdx", "size": 1024, "israid": 1}]},
    )
    out = await call("omv_list_disks")
    assert [d["device"] for d in out["disks"]] == ["/dev/sdx"]
    assert out["disks"][0]["size"] == {"bytes": 1024, "human": "1.0 KiB"}
    assert out["disks"][0]["raid_member"] is True and "smart_status" not in out["disks"][0]


async def test_list_disks_with_a_wrong_shape_is_an_error(fake_runner):
    fake_runner.answer("DiskMgmt", "enumerateDevices", {"unexpected": True})
    assert "not a list of rows" in await refused("omv_list_disks", {})


# --- omv_get_disk_health ---------------------------------------------------------------------------
@BOTH
async def test_disk_health_reports_the_smart_picture(fake_runner):
    out = await call("omv_get_disk_health", {"device": "/dev/sdb"})
    assert out["device"] == "/dev/sdb" and out["model"] == "WDC WD40EFRX-68N32N0"
    assert out["smart_status"] == "GOOD" and out["temperature_c"] == 36
    assert out["size"]["bytes"] == 4000787030016
    assert out["concerns"] == [] and "notes" not in out
    assert out["information"]["modelfamily"] == "Western Digital Red"
    assert out["information"]["serialnumber"] == "***********MO01"
    assert out["information"]["smartsupportenabled"] == "True"
    names = {a["name"]: a for a in out["attributes"]}
    assert names["Power_On_Hours"] == {
        "id": 9,
        "name": "Power_On_Hours",
        "value": 71,
        "worst": 71,
        "threshold": 0,
        "raw": 21874,
    }
    assert names["Reallocated_Sector_Ct"]["threshold"] == 140 and "when_failed" not in names["Reallocated_Sector_Ct"]
    assert out["self_tests"][0] == {
        "number": 1,
        "test": "Short offline",
        "status": "Completed without error",
        "passed": True,
        "lifetime_hours": 21874,
        "remaining_percent": 0,
    }
    assert not any(s in json.dumps(out) for s in SERIALS)
    for method in ("getInformation", "getAttributes", "getSelfTestLogs"):
        assert fake_runner.calls_to("Smart", method) == [{"devicefile": "/dev/sdb"}]


async def test_disk_health_takes_the_short_name_too(fake_runner):
    out = await call("omv_get_disk_health", {"device": "sdc"})
    assert out["device"] == "/dev/sdc" and out["temperature_c"] == 37
    assert fake_runner.calls_to("Smart", "getAttributes") == [{"devicefile": "/dev/sdc"}]


@BOTH
@pytest.mark.parametrize("device", ["/dev/sde", "sde", "/dev/sda1", "../../etc/passwd", "/dev/sdb; reboot", "md0"])
async def test_disk_health_refuses_a_device_not_in_the_disk_list(fake_runner, device):
    message = await refused("omv_get_disk_health", {"device": device})
    assert "is not a disk this NAS lists" in message
    assert "/dev/sda, /dev/sdb, /dev/sdc, /dev/sdd" in message and "omv_list_disks" in message
    assert fake_runner.calls_to("Smart", "getInformation") == []
    assert fake_runner.calls_to("Smart", "getAttributes") == []
    assert fake_runner.calls_to("Smart", "getSelfTestLogs") == []
    assert [c for c in fake_runner.calls if c[0] == "Smart" and c[1] != "getList"] == []


async def test_a_long_refused_device_is_cut_in_the_message(fake_runner):
    message = await refused("omv_get_disk_health", {"device": "x" * 200})
    assert "x" * 81 not in message and "..." in message


async def test_disk_health_needs_a_device(fake_runner):
    async with Client(server.mcp) as c:
        result = await c.call_tool("omv_get_disk_health", {"device": ""})
    assert result.is_error


async def test_disk_health_without_the_smart_service_is_refused_in_a_sentence(fake_runner):
    fake_runner.fail("Smart", "getList", 0, "RPC service 'Smart' not found.")
    assert "no SMART service" in await refused("omv_get_disk_health", {"device": "/dev/sda"})


async def test_disk_health_says_what_looks_wrong(fake_runner):
    fake_runner.answer(
        "Smart",
        "getList",
        {"total": 1, "data": [{"devicefile": "/dev/sdb", "temperature": 63, "overallstatus": "BAD_STATUS"}]},
    )
    fake_runner.answer(
        "Smart",
        "getAttributes",
        [
            {
                "id": 5,
                "attrname": "Reallocated_Sector_Ct",
                "value": 90,
                "worst": 90,
                "threshold": 140,
                "whenfailed": "FAILING_NOW",
                "rawvalue": "96",
            },
            {
                "id": 197,
                "attrname": "Current_Pending_Sector",
                "value": 200,
                "worst": 200,
                "treshold": 0,
                "whenfailed": "-",
                "rawvalue": 8,
            },
            {
                "id": 198,
                "attrname": "Offline_Uncorrectable",
                "value": 100,
                "worst": 100,
                "treshold": 0,
                "whenfailed": "-",
                "rawvalue": "0",
            },
        ],
    )
    fake_runner.answer(
        "Smart",
        "getSelfTestLogs",
        [
            {"num": 1, "description": "Extended offline", "status": "Self-test routine in progress", "remaining": 40},
            {"num": 2, "description": "Short offline", "status": "Completed: read failure", "lbaoffirsterror": "1234"},
            {"num": 3, "description": "Short offline", "status": "Completed without error"},
        ],
    )
    out = await call("omv_get_disk_health", {"device": "/dev/sdb"})
    concerns = " ".join(out["concerns"])
    assert "BAD_STATUS" in concerns and "63 degrees" in concerns
    assert "Reallocated_Sector_Ct (5) has failed (FAILING_NOW)" in concerns
    assert "Reallocated_Sector_Ct (5) is 96" in concerns and "Current_Pending_Sector (197) is 8" in concerns
    assert "Offline_Uncorrectable" not in concerns  # a zero counter is fine
    assert "Short offline (number 2) ended with: Completed: read failure" in concerns
    assert "in progress" not in concerns and len(out["concerns"]) == 6
    assert out["attributes"][0]["raw"] == 96 and out["attributes"][0]["when_failed"] == "FAILING_NOW"
    assert out["self_tests"][0]["remaining_percent"] == 40 and out["self_tests"][1]["lba_of_first_error"] == "1234"


async def test_disk_health_reads_information_given_as_text_and_masks_its_serial(fake_runner):
    text = (
        "Model Family:     Western Digital Red\nSerial Number:    WD-WCC7K0DEMO01\n"
        "LU WWN Device Id: 5 0014ee 2b3c4d5e6\n"
    )
    fake_runner.answer("Smart", "getInformation", {"devicefile": "/dev/sdb", "output": text})
    out = await call("omv_get_disk_health", {"device": "/dev/sdb"})
    assert "WD-WCC7K0DEMO01" not in json.dumps(out) and "0014ee" not in json.dumps(out)
    assert "Serial Number:    ***********MO01" in out["information_text"]
    assert out["information"] == {"devicefile": "/dev/sdb"}
    fake_runner.answer("Smart", "getInformation", "Serial Number: 1234567890\n")
    out = await call("omv_get_disk_health", {"device": "/dev/sdb"})
    assert out["information_text"] == "Serial Number: ******7890\n" and "information" not in out


async def test_disk_health_cuts_very_long_information_text(fake_runner):
    fake_runner.answer("Smart", "getInformation", "line\n" * 5000)
    out = await call("omv_get_disk_health", {"device": "/dev/sdb"})
    assert len(out["information_text"]) == 8000 and any("cut at 8000" in n for n in out["notes"])


async def test_disk_health_answers_with_what_it_could_read(fake_runner):
    # a USB bridge that does not pass SMART through: each part fails, the answer still says which
    for method in ("getInformation", "getAttributes", "getSelfTestLogs"):
        fake_runner.fail("Smart", method, 500, "Failed to execute smartctl: exit 4")
    out = await call("omv_get_disk_health", {"device": "/dev/sdd"})
    assert out["device"] == "/dev/sdd" and out["model"] == "ASM236X NVME"
    assert out["attributes"] == [] and out["self_tests"] == []
    assert len(out["notes"]) == 3 and all("/dev/sdd" in n for n in out["notes"])
    assert "Traceback" not in json.dumps(out)


async def test_disk_health_for_a_disk_smart_does_not_list(fake_runner):
    fake_runner.answer("Smart", "getList", {"total": 0, "data": []})
    out = await call("omv_get_disk_health", {"device": "/dev/sdb"})
    assert "smart_status" not in out and "temperature_c" not in out
    assert any("SMART does not list /dev/sdb" in n for n in out["notes"])


# --- SMART unavailable (issue #41) -----------------------------------------------------------------
UNAVAILABLE_TEXT = "Unavailable - device lacks SMART capability."


def virtual_disk(fake, *, information: object | None = None) -> None:
    """What hardware run 1 saw for a virtual disk: BAD_STATUS, monitoring off, no temperature, no attributes."""
    fake.answer(
        "Smart",
        "getList",
        {
            "total": 1,
            "data": [
                {
                    "devicefile": "/dev/sdb",
                    "model": "QEMU HARDDISK",
                    "temperature": "0",
                    "overallstatus": "BAD_STATUS",
                    "monitor": False,
                }
            ],
        },
    )
    fake.answer(
        "Smart",
        "getInformation",
        {"devicefile": "/dev/sdb", "smartsupportis": UNAVAILABLE_TEXT} if information is None else information,
    )
    fake.answer("Smart", "getAttributes", [])
    fake.answer("Smart", "getSelfTestLogs", [])


async def test_disk_health_of_a_disk_without_smart_is_a_note_not_a_concern(fake_runner):
    virtual_disk(fake_runner)
    out = await call("omv_get_disk_health", {"device": "/dev/sdb"})
    assert out["smart_unavailable"] is True and out["concerns"] == []
    assert out["smart_status"] == "BAD_STATUS"  # the raw word stays visible, as data
    assert out["information"]["smartsupportis"] == UNAVAILABLE_TEXT
    assert out["notes"][0].startswith("SMART is not available for this device")
    assert "failing disk" in out["notes"][0]
    assert UNAVAILABLE_TEXT not in " ".join(out["notes"])  # the note is ours, never the NAS's words
    assert out["attributes"] == [] and out["self_tests"] == []


async def test_disk_health_reads_unavailable_from_information_text(fake_runner):
    virtual_disk(fake_runner, information={"output": "Model: X\nSMART support is: Unavailable - no capability\n"})
    out = await call("omv_get_disk_health", {"device": "/dev/sdb"})
    assert out["smart_unavailable"] is True and out["concerns"] == []
    virtual_disk(fake_runner, information="SMART support is:     Unavailable - device lacks SMART capability.\n")
    out = await call("omv_get_disk_health", {"device": "/dev/sdb"})
    assert out["smart_unavailable"] is True and out["concerns"] == []


async def test_disk_health_unavailable_without_a_support_line_needs_empty_attributes_and_monitoring_off(fake_runner):
    virtual_disk(fake_runner, information={"devicefile": "/dev/sdb"})  # nothing about support
    out = await call("omv_get_disk_health", {"device": "/dev/sdb"})
    assert out["smart_unavailable"] is True and out["concerns"] == []


async def test_disk_health_that_cannot_read_attributes_is_not_called_unavailable(fake_runner):
    virtual_disk(fake_runner, information={"devicefile": "/dev/sdb"})
    fake_runner.fail("Smart", "getAttributes", 500, "Failed to execute smartctl: exit 4")
    out = await call("omv_get_disk_health", {"device": "/dev/sdb"})
    assert "smart_unavailable" not in out
    assert any("SMART's overall status is BAD_STATUS" in c for c in out["concerns"])


async def test_disk_health_with_smart_available_and_a_bad_status_is_still_a_concern(fake_runner):
    # SMART says it is available: an empty attribute table and monitoring off do not hide the verdict
    virtual_disk(
        fake_runner, information={"devicefile": "/dev/sdb", "smartsupportis": "Available - SMART support is: Enabled"}
    )
    out = await call("omv_get_disk_health", {"device": "/dev/sdb"})
    assert "smart_unavailable" not in out
    assert out["concerns"] == ["SMART's overall status is BAD_STATUS, not GOOD."]
    assert "notes" not in out


async def test_disk_health_with_monitoring_on_and_a_bad_status_is_still_a_concern(fake_runner):
    virtual_disk(fake_runner, information={"devicefile": "/dev/sdb"})
    fake_runner.answer(
        "Smart",
        "getList",
        {
            "total": 1,
            "data": [{"devicefile": "/dev/sdb", "temperature": 40, "overallstatus": "BAD_STATUS", "monitor": True}],
        },
    )
    out = await call("omv_get_disk_health", {"device": "/dev/sdb"})
    assert "smart_unavailable" not in out
    assert out["concerns"] == ["SMART's overall status is BAD_STATUS, not GOOD."]


async def test_disk_health_good_with_monitoring_off_and_no_attributes_is_not_unavailable(fake_runner):
    virtual_disk(fake_runner, information={"devicefile": "/dev/sdb"})
    fake_runner.answer(
        "Smart",
        "getList",
        {
            "total": 1,
            "data": [{"devicefile": "/dev/sdb", "temperature": 30, "overallstatus": "GOOD", "monitor": False}],
        },
    )
    out = await call("omv_get_disk_health", {"device": "/dev/sdb"})
    assert "smart_unavailable" not in out and out["concerns"] == []


@BOTH
async def test_a_healthy_smart_disk_is_never_marked_unavailable(fake_runner):
    out = await call("omv_get_disk_health", {"device": "/dev/sdb"})
    assert "smart_unavailable" not in out and out["concerns"] == [] and "notes" not in out
    listed = await call("omv_list_disks")
    assert all("smart_unavailable" not in d for d in listed["disks"])
    assert not any("SMART is not available" in n for n in listed.get("notes", []))  # omv8's /dev/sdc is asleep


async def test_list_disks_marks_a_disk_smart_has_no_data_on(fake_runner):
    virtual_disk(fake_runner)
    out = await call("omv_list_disks")
    sdb = next(d for d in out["disks"] if d["device"] == "/dev/sdb")
    assert sdb["smart_unavailable"] is True and sdb["smart_status"] == "BAD_STATUS" and sdb["smart_monitored"] is False
    assert all("smart_unavailable" not in d for d in out["disks"] if d["device"] != "/dev/sdb")
    assert any("SMART is not available for 1 of these disks" in n for n in out["notes"])


async def test_list_disks_with_a_bad_status_and_a_temperature_is_not_marked(fake_runner):
    fake_runner.answer(
        "Smart",
        "getList",
        {
            "total": 1,
            "data": [{"devicefile": "/dev/sdb", "temperature": 41, "overallstatus": "BAD_STATUS", "monitor": False}],
        },
    )
    out = await call("omv_list_disks")
    sdb = next(d for d in out["disks"] if d["device"] == "/dev/sdb")
    assert sdb["smart_status"] == "BAD_STATUS" and "smart_unavailable" not in sdb and "notes" not in out


# --- sleeping disks (assumption O-SMART-NOCHECK) ---------------------------------------------------
def smart_list(*rows: dict) -> dict:
    return {"total": len(rows), "data": list(rows)}


ASLEEP_ROW = {
    "devicefile": "/dev/sdb",
    "devicemodel": "WDC WD40EFRX-68N32N0",
    "temperature": "",
    "overallstatus": False,
    "monitor": True,
    "powermode": "STANDBY",
}
AWAKE_ROW = {
    "devicefile": "/dev/sda",
    "temperature": 31,
    "overallstatus": "GOOD",
    "monitor": True,
    "powermode": "ACTIVE",
}


@BOTH
async def test_list_disks_asks_smart_not_to_wake_sleeping_disks_by_default(fake_runner):
    await call("omv_list_disks")
    assert [p["nocheck"] for p in fake_runner.calls_to("Smart", "getList")[1:]] == ["standby"]


@BOTH
async def test_wake_sleeping_leaves_nocheck_out(fake_runner):
    await call("omv_list_disks", {"wake_sleeping": True})
    reads = fake_runner.calls_to("Smart", "getList")[1:]  # the first call is the capability probe
    assert reads and all("nocheck" not in p for p in reads)


async def test_a_sleeping_disk_is_reported_as_asleep_not_failing_and_not_without_smart(fake_runner):
    fake_runner.answer("Smart", "getList", smart_list(AWAKE_ROW, ASLEEP_ROW))
    out = await call("omv_list_disks")
    by_device = {d["device"]: d for d in out["disks"]}
    sleeping = by_device["/dev/sdb"]
    assert sleeping["power_mode"] == "STANDBY" and sleeping["smart_monitored"] is True
    assert not {"smart_status", "temperature_c", "smart_unavailable"} & set(sleeping)
    assert by_device["/dev/sda"]["power_mode"] == "ACTIVE" and by_device["/dev/sda"]["smart_status"] == "GOOD"
    assert len(out["notes"]) == 1
    note = out["notes"][0]
    assert "/dev/sdb" in note and "/dev/sda" not in note and "wake_sleeping" in note and "not a fault" in note


@pytest.mark.parametrize("mode", ["STANDBY", "SLEEP", "standby"])
async def test_both_asleep_words_count(fake_runner, mode):
    fake_runner.answer("Smart", "getList", smart_list(ASLEEP_ROW | {"powermode": mode}))
    sleeping = next(d for d in (await call("omv_list_disks"))["disks"] if d["device"] == "/dev/sdb")
    assert sleeping["power_mode"] == mode.upper() and "smart_status" not in sleeping


async def test_a_sleeping_row_is_not_read_as_no_smart_data(fake_runner):
    # the same fields without a powermode are what a virtual disk looks like (smart_unavailable); asleep they are not
    row = {"devicefile": "/dev/sdb", "temperature": "", "overallstatus": "BAD_STATUS", "monitor": False}
    fake_runner.answer("Smart", "getList", smart_list(row | {"powermode": "SLEEP"}))
    asleep = (await call("omv_list_disks"))["disks"]
    assert all("smart_unavailable" not in d for d in asleep)
    fake_runner.answer("Smart", "getList", smart_list(row | {"powermode": "ACTIVE"}))
    awake = next(d for d in (await call("omv_list_disks"))["disks"] if d["device"] == "/dev/sdb")
    assert awake["smart_unavailable"] is True


async def test_a_row_without_powermode_reads_as_before(fake_runner):
    out = await call("omv_list_disks")  # the omv7 fixture has no powermode
    assert all("power_mode" not in d for d in out["disks"]) and "notes" not in out
    sdb = next(d for d in out["disks"] if d["device"] == "/dev/sdb")
    assert sdb["temperature_c"] == 36 and sdb["smart_status"] == "GOOD"


async def test_powermode_unknown_is_not_shown(fake_runner):
    fake_runner.answer("Smart", "getList", smart_list(AWAKE_ROW | {"powermode": "UNKNOWN"}))
    sda = next(d for d in (await call("omv_list_disks"))["disks"] if d["device"] == "/dev/sda")
    assert "power_mode" not in sda and sda["smart_status"] == "GOOD"


@pytest.mark.parametrize("message", ["Failed to validate parameters: unknown property 'nocheck'", "Invalid params"])
async def test_a_refused_nocheck_is_asked_again_without_it_and_says_so(fake_runner, message):
    fake_runner.script(
        "Smart",
        "getList",
        {"total": 0, "data": []},  # the capability probe
        fake_runner.rpc_error("Smart", "getList", 0, message),
        smart_list(AWAKE_ROW),
    )
    out = await call("omv_list_disks")
    reads = fake_runner.calls_to("Smart", "getList")[1:]
    assert ["nocheck" in p for p in reads] == [True, False]
    assert out["smart_available"] is True and out["disks"][0]["smart_status"] == "GOOD"
    assert len(out["notes"]) == 1 and "did not accept" in out["notes"][0]


async def test_a_refusal_that_is_not_about_parameters_is_not_retried(fake_runner):
    fake_runner.script(
        "Smart", "getList", {"total": 0, "data": []}, fake_runner.rpc_error("Smart", "getList", 0, "disk exploded")
    )
    out = await call("omv_list_disks")
    assert len(fake_runner.calls_to("Smart", "getList")) == 2
    assert out["smart_available"] is False and "disk exploded" in out["notes"][0]


async def test_wake_sleeping_never_retries(fake_runner):
    fake_runner.script(
        "Smart", "getList", {"total": 0, "data": []}, fake_runner.rpc_error("Smart", "getList", 0, "Invalid params")
    )
    out = await call("omv_list_disks", {"wake_sleeping": True})
    assert len(fake_runner.calls_to("Smart", "getList")) == 2 and out["smart_available"] is False


async def test_disk_health_reads_the_disk_without_nocheck(fake_runner):
    await call("omv_get_disk_health", {"device": "/dev/sdb"})
    assert all("nocheck" not in p for p in fake_runner.calls_to("Smart", "getList")[1:])


# --- omv_list_filesystems --------------------------------------------------------------------------
@BOTH
async def test_list_filesystems_has_the_external_drive_with_its_usage(fake_runner):
    out = await call("omv_list_filesystems")
    assert out["count"] == 5 and "notes" not in out
    by_label = {f.get("label", ""): f for f in out["filesystems"]}
    external = by_label["external"]
    assert external["device"] == "/dev/sdd1" and external["type"] == "ext4" and external["mounted"] is True
    assert external["mount_point"].startswith("/srv/dev-disk-by-uuid-")
    assert external["size"] == {"bytes": 984468455424, "human": "916.9 GiB"}
    assert external["used"]["bytes"] == 412317138944
    assert external["available"]["bytes"] == 984468455424 - 412317138944
    assert external["percent_used"] == 42 and external["read_only"] is False
    assert external["disk"] == "/dev/sdd" and external["disk_model"] == "ASM236X NVME"
    assert by_label["data2"]["percent_used"] == 92
    assert by_label[""]["mount_point"] == "/" and by_label[""]["disk_model"] == "KINGSTON SA400S37240G"


async def test_an_unmounted_filesystem_has_no_usage(fake_runner):
    out = await call("omv_list_filesystems")
    old = next(f for f in out["filesystems"] if f["device"] == "/dev/sdd2")
    assert old["mounted"] is False and old["type"] == "ntfs" and old["label"] == "old-backup"
    for key in ("mount_point", "size", "used", "available", "percent_used"):
        assert key not in old
    only = await call("omv_list_filesystems", {"mounted_only": True})
    assert only["count"] == 4 and all(f["mounted"] for f in only["filesystems"])


async def test_percent_is_worked_out_when_omv_leaves_it_out(fake_runner):
    fake_runner.answer(
        "FileSystemMgmt",
        "enumerateFilesystems",
        {
            "data": [
                {
                    "devicefile": "/dev/sdz1",
                    "mounted": True,
                    "mountpoint": "/srv/x",
                    "size": 200,
                    "used": 50,
                    "available": 150,
                }
            ]
        },
    )
    out = await call("omv_list_filesystems")
    assert out["filesystems"][0]["percent_used"] == 25 and "disk" not in out["filesystems"][0]


async def test_filesystems_still_listed_when_the_disks_cannot_be_named(fake_runner):
    fake_runner.fail("DiskMgmt", "enumerateDevices", 500, "disk list failed")
    out = await call("omv_list_filesystems")
    assert out["count"] == 5 and all("disk_model" not in f for f in out["filesystems"])
    assert out["filesystems"][1]["disk"] == "/dev/sdb"
    assert any("could not be named" in n for n in out["notes"])


# --- omv_list_raid_arrays --------------------------------------------------------------------------
async def test_raid_with_the_plugin_and_no_arrays(fake_runner):
    out = await call("omv_list_raid_arrays")
    assert out["available"] is True and out["count"] == 0 and out["arrays"] == []
    assert "reason" not in out and "no RAID arrays" in out["notes"][0]


@pytest.mark.parametrize("fake_runner", [8], indirect=True)
async def test_raid_without_the_md_plugin_says_so_and_never_calls_mdmgmt(fake_runner):
    out = await call("omv_list_raid_arrays")
    assert out["available"] is False and out["count"] == 0 and out["arrays"] == []
    assert "openmediavault-md" in out["reason"] and "not installed" in out["reason"]
    assert fake_runner.calls_to("MdMgmt", "enumerateDevices") == []
    assert [c for c in fake_runner.calls if c[0] == "MdMgmt"] == []


async def test_raid_arrays_with_a_degraded_one(fake_runner):
    fake_runner.answer(
        "MdMgmt",
        "enumerateDevices",
        [
            {
                "devicefile": "/dev/md0",
                "name": "nas:data",
                "level": "raid1",
                "size": "4000650887168",
                "state": "clean",
                "devices": ["/dev/sdb", "/dev/sdc"],
            },
            {
                "devicefile": "/dev/md1",
                "name": "nas:scratch",
                "level": "raid5",
                "size": 2000398934016,
                "state": "active, degraded",
                "devices": [
                    {"devicefile": "/dev/sdd", "state": "active sync"},
                    {"devicefile": "/dev/sde", "state": "faulty"},
                ],
            },
            {"name": "no device file"},
        ],
    )
    out = await call("omv_list_raid_arrays")
    assert out["available"] is True and out["count"] == 2 and "notes" not in out
    clean, degraded = out["arrays"]
    assert clean == {
        "device": "/dev/md0",
        "name": "nas:data",
        "level": "raid1",
        "state": "clean",
        "degraded": False,
        "size": {"bytes": 4000650887168, "human": "3.6 TiB"},
        "members": [{"device": "/dev/sdb"}, {"device": "/dev/sdc"}],
    }
    assert degraded["degraded"] is True and degraded["state"] == "active, degraded"
    assert degraded["members"] == [
        {"device": "/dev/sdd", "state": "active sync"},
        {"device": "/dev/sde", "state": "faulty"},
    ]


async def test_raid_treats_not_found_from_a_plugin_that_vanished_as_unavailable(fake_runner):
    fake_runner.fail("MdMgmt", "enumerateDevices", 0, "RPC service 'MdMgmt' not found.")
    out = await call("omv_list_raid_arrays")
    assert out["available"] is False and "openmediavault-md" in out["reason"]


async def test_raid_a_code_0_error_that_is_not_not_found_is_not_hidden(fake_runner):
    # OMV 8 answers every error with code 0: only "not found" means the plugin went away (O-404-MISSING).
    fake_runner.fail("MdMgmt", "enumerateDevices", 0, "Failed to execute command 'mdadm --detail --scan'.")
    assert "mdadm --detail" in await refused("omv_list_raid_arrays", {})


async def test_raid_other_errors_are_not_hidden(fake_runner):
    fake_runner.fail("MdMgmt", "enumerateDevices", 500, "mdadm failed")
    assert "mdadm failed" in await refused("omv_list_raid_arrays", {})


# --- all of it: reads only -------------------------------------------------------------------------
@BOTH
async def test_the_storage_tools_only_read(fake_runner):
    await call("omv_list_disks")
    await call("omv_get_disk_health", {"device": "/dev/sda"})
    await call("omv_list_filesystems")
    await call("omv_list_raid_arrays")
    methods = {m for s, m, _ in fake_runner.calls if s in ("DiskMgmt", "Smart", "FileSystemMgmt", "MdMgmt")}
    assert all(m.startswith(("get", "enumerate")) for m in methods), methods


async def test_nothing_configured_is_one_sentence_per_tool():
    for tool, args in (
        ("omv_list_disks", {}),
        ("omv_get_disk_health", {"device": "/dev/sda"}),
        ("omv_list_filesystems", {}),
        ("omv_list_raid_arrays", {}),
    ):
        assert "OMV_HOST" in await refused(tool, args)
