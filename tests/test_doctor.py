"""check, doctor, /healthz, and the scrubbing that makes `doctor --dump` safe to share.

The NAS is the FakeRunner. The dump tests feed it deliberately dirty answers and look for every value that must
not survive.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import anyio
import pytest
from mcp import Client

from omv_mcp import cli, doctor, server
from omv_mcp.assumptions import ASSUMPTIONS, contradicted, unverified
from omv_mcp.client import OmvClient
from omv_mcp.config import load_settings
from omv_mcp.runner import Failure, transport_error
from tests.conftest import FIXTURES, FakeRunner, load_fixture

pytestmark = pytest.mark.anyio

IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
DOCUMENTATION = ("192.0.2.", "198.51.100.", "203.0.113.")


def namespace(**kwargs) -> argparse.Namespace:
    return argparse.Namespace(**{"dump": None, "json": False, "verbose": 0, **kwargs})


async def run(fake: FakeRunner, **kwargs) -> doctor.Report:
    return await doctor.run_doctor(OmvClient(load_settings(), fake), **kwargs)


# --- doctor ---------------------------------------------------------------------------------------
@pytest.mark.parametrize("fake_runner", [7, 8], indirect=True)
async def test_doctor_passes_layer_by_layer(fake_runner):
    report = await run(fake_runner)
    assert report.ok
    steps = [c.step for c in report.checks]
    assert steps[:4] == ["config", "connect", "version", "plugins"]
    assert [s for s in steps if s.startswith("service ")] == [f"service {n}" for n in fake_runner_services()]
    assert steps[-1] == "enabled"
    by_step = {c.step: c.detail for c in report.checks}
    assert f"major {fake_runner.major}" in by_step["version"]
    assert "the plugin list says so" in by_step["service MdMgmt"]
    assert "a probe call answered" in by_step["service SMB"]
    assert ("present" if fake_runner.major == 7 else "absent") in by_step["service MdMgmt"]
    assert "writes off" in by_step["enabled"]


def fake_runner_services() -> list[str]:
    from omv_mcp.client import SERVICE_NAMES

    return list(SERVICE_NAMES)


async def test_doctor_says_a_probe_was_told_the_service_does_not_exist(fake_runner):
    fake_runner.fail("NFS", "getSettings", 0, "RPC service 'NFS' not found.")
    report = await run(fake_runner)
    assert report.ok  # absent is an answer, not a failure
    detail = {c.step: c.detail for c in report.checks}["service NFS"]
    assert "NFS absent (a probe call was told it does not exist)" in detail


async def test_doctor_stops_at_the_first_layer_that_fails(fake_runner):
    fake_runner.offline(Failure.AUTH)
    report = await run(fake_runner)
    assert [c.step for c in report.checks] == ["config", "connect"]
    assert not report.ok and "refused the SSH login" in report.checks[1].detail
    assert "step 1" in report.checks[1].hint
    assert fake_runner.calls == [("System", "noop", {})]


async def test_doctor_with_nothing_configured_makes_no_call():
    class Fail(FakeRunner):
        async def run(self, permit):  # pragma: no cover - the test is that it is never reached
            raise AssertionError("no call expected")

    report = await doctor.run_doctor(OmvClient(load_settings(), Fail()))
    assert not report.ok and [c.step for c in report.checks] == ["config"]
    assert "OMV_HOST" in report.checks[0].detail


async def test_doctor_reports_setting_problems(fake_runner, monkeypatch):
    monkeypatch.setenv("OMV_TIMEOUT", "never")
    report = await run(fake_runner)
    assert not report.ok and "OMV_TIMEOUT" in report.checks[0].detail


async def test_doctor_warns_about_an_unsupported_major(fake_runner):
    info = load_fixture(FIXTURES / "omv7" / "System.getInformation.json")
    info["version"] = "9.0.0-1 (Next)"
    fake_runner.answer("System", "getInformation", info)
    report = await run(fake_runner)
    assert report.ok and any("not 7 or 8" in w for w in report.warnings)


async def test_doctor_fails_on_a_version_it_cannot_read(fake_runner):
    fake_runner.answer("System", "getInformation", {"hostname": "nas"})
    report = await run(fake_runner)
    assert not report.ok and report.checks[-1].step == "version"


async def test_doctor_lists_the_unverified_assumptions_and_says_when_hardware_contradicted_one(fake_runner):
    report = await run(fake_runner)
    still = unverified()
    assert len(report.unverified_assumptions) == len(still)
    assert len(report.contradicted_assumptions) == len(contradicted())
    text = doctor.render(report)
    assert f"Not yet confirmed on hardware: {len(still)}" in text and "All checks passed." in text
    assert f"{still[0].id} ({still[0].confidence})" in doctor.render(report, verbose=True)
    report.contradicted_assumptions = ["O-SUDO: a note"]
    assert "Contradicted on hardware" in doctor.render(report)


async def test_doctor_json_carries_the_assumptions(fake_runner):
    doc = json.loads(doctor.to_json(await run(fake_runner)))
    assert doc["ok"] is True and doc["assumptions"]["total"] == len(ASSUMPTIONS)
    assert doc["assumptions"]["unverified_count"] == len(unverified())
    assert doc["assumptions"]["contradicted_count"] == len(contradicted())


# --- the commands --------------------------------------------------------------------------------------
async def test_check_prints_one_ok_line(fake_runner, capsys):
    assert await cli._cmd_check(namespace()) == 0
    out = capsys.readouterr().out
    assert out.startswith("OK   OMV 7.7.24-7 (Sandworm) (major 7); services present: ") and out.count("\n") == 1
    assert "nas.example.com" not in out


async def test_check_says_what_failed(fake_runner, capsys):
    fake_runner.offline(Failure.REFUSED)
    assert await cli._cmd_check(namespace()) == 1
    err = capsys.readouterr().err
    assert err.startswith("FAIL ") and "refused the SSH connection" in err and "doctor" in err


async def test_check_with_no_host(capsys):
    assert await cli._cmd_check(namespace()) == 1
    assert "OMV_HOST" in capsys.readouterr().err


async def test_the_doctor_command_prints_the_report_or_json(fake_runner, capsys):
    assert await cli._cmd_doctor(namespace()) == 0
    assert "All checks passed." in capsys.readouterr().out
    assert await cli._cmd_doctor(namespace(json=True)) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True


async def test_the_doctor_command_fails_when_the_nas_is_not_there(fake_runner, capsys):
    fake_runner.offline()
    assert await cli._cmd_doctor(namespace()) == 1
    assert "Some checks failed" in capsys.readouterr().out


def test_the_commands_are_wired_into_main(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["check"])
    assert exc.value.code == 1 and "OMV_HOST" in capsys.readouterr().err
    with pytest.raises(SystemExit) as exc:
        cli.main(["doctor"])
    assert exc.value.code == 1
    args = cli.build_parser().parse_args(["doctor", "--dump", "out", "--json", "-v"])
    assert (args.dump, args.json, args.verbose) == ("out", True, 1)


# --- /healthz ----------------------------------------------------------------------------------------
async def test_health_is_true_with_nothing_to_ask():
    assert await cli.check_health() is True  # no client yet
    async with Client(server.mcp):
        assert await cli.check_health() is True  # a client is only built by the first tool that needs one


async def test_health_is_true_while_the_nas_answers_and_never_calls_it(fake_runner):
    async with Client(server.mcp) as c:
        await c.call_tool("omv_get_status", {})
        calls = len(fake_runner.calls)
        assert await cli.check_health() is True
    assert len(fake_runner.calls) == calls


class Clock:
    """``cli._monotonic`` for a test: time moves only when the test moves it."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    fake = Clock()
    monkeypatch.setattr(cli, "_monotonic", fake)
    monkeypatch.setattr(cli, "_probe", None)
    return fake


async def make_unreachable(c: Client, fake: FakeRunner) -> None:
    fake.script("System", "getInformation", transport_error(Failure.UNREACHABLE))
    await c.call_tool("omv_get_status", {})


def hold_noop(fake: FakeRunner, monkeypatch: pytest.MonkeyPatch) -> anyio.Event:
    """Make every ``System.noop`` wait until the returned event is set, so requests pile up behind it."""
    release = anyio.Event()
    run = fake.run

    async def held(permit):
        if (permit.service, permit.method) == ("System", "noop"):
            await release.wait()
        return await run(permit)

    monkeypatch.setattr(fake, "run", held)
    return release


async def ask_many(n: int, release: anyio.Event) -> list[bool]:
    results: list[bool] = []

    async def ask() -> None:
        results.append(await cli.check_health())

    async with anyio.create_task_group() as tg:
        for _ in range(n):
            tg.start_soon(ask)
        await anyio.wait_all_tasks_blocked()  # every request is in: one probing, the rest waiting for it
        release.set()
    return results


async def test_health_is_false_while_the_nas_is_unreachable_and_true_again_when_it_is_back(fake_runner, clock):
    async with Client(server.mcp) as c:
        await make_unreachable(c, fake_runner)
        fake_runner.answer("System", "noop", None)  # what it answers once the script below is used up
        fake_runner.script("System", "noop", transport_error(Failure.UNREACHABLE))
        assert await cli.check_health() is False  # it asked once more, and the NAS was still away
        clock.now += cli.HEALTH_PROBE_INTERVAL
        assert await cli.check_health() is True  # that answered (the fixture): back
        assert fake_runner.calls_to("System", "noop") == [{}, {}]


async def test_concurrent_health_checks_while_unreachable_share_one_probe(fake_runner, clock, monkeypatch):
    async with Client(server.mcp) as c:
        await make_unreachable(c, fake_runner)
        fake_runner.script("System", "noop", transport_error(Failure.UNREACHABLE))
        release = hold_noop(fake_runner, monkeypatch)
        assert await ask_many(25, release) == [False] * 25
        assert fake_runner.calls_to("System", "noop") == [{}]  # one probe for all of them

        clock.now += cli.HEALTH_PROBE_INTERVAL - 1
        assert await cli.check_health() is False  # still within the interval: its answer stands, no new probe
        assert fake_runner.calls_to("System", "noop") == [{}]

        clock.now += 1
        fake_runner.answer("System", "noop", None)
        assert await ask_many(25, release) == [True] * 25  # the interval is over: one more probe, and it answered
        assert fake_runner.calls_to("System", "noop") == [{}, {}]
        assert await cli.check_health() is True  # reachable again: answered without asking
        assert fake_runner.calls_to("System", "noop") == [{}, {}]


async def test_a_probe_that_raises_releases_its_waiters_and_counts_as_unhealthy(fake_runner, clock, monkeypatch):
    async with Client(server.mcp) as c:
        await make_unreachable(c, fake_runner)
        fake_runner.script("System", "noop", RuntimeError("not an OmvError"))
        release = hold_noop(fake_runner, monkeypatch)
        with anyio.fail_after(5):
            assert await ask_many(10, release) == [False] * 10
        assert await cli.check_health() is False  # cached as unhealthy for the interval
        assert fake_runner.calls_to("System", "noop") == [{}]

        clock.now += cli.HEALTH_PROBE_INTERVAL
        fake_runner.answer("System", "noop", None)
        assert await cli.check_health() is True  # the lock was released: the next probe ran
        assert fake_runner.calls_to("System", "noop") == [{}, {}]


async def test_a_failure_after_a_good_probe_is_not_hidden_by_it(fake_runner, clock):
    async with Client(server.mcp) as c:
        await make_unreachable(c, fake_runner)
        fake_runner.answer("System", "noop", None)
        assert await cli.check_health() is True
        await make_unreachable(c, fake_runner)  # a tool call fails again within the interval
        assert await cli.check_health() is False  # the known state, not the probe's old answer
        assert fake_runner.calls_to("System", "noop") == [{}]


async def test_a_new_client_gets_its_own_probe(fake_runner, clock):
    for _ in range(2):  # each server run builds a new client; the first run's probe must not answer for it
        async with Client(server.mcp) as c:
            await make_unreachable(c, fake_runner)
            fake_runner.script("System", "noop", transport_error(Failure.UNREACHABLE))
            assert await cli.check_health() is False
    assert fake_runner.calls_to("System", "noop") == [{}, {}]


# --- scrubbing --------------------------------------------------------------------------------------
KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIHGm7q2dummykeydummykeydummykeydummykey1 admin@laptop"
DIRTY = {
    "hostname": "secretnas.home.example.org",
    "interfaces": [
        {"name": "eth0", "address": "10.20.30.40", "netmask": "255.255.255.0", "gateway": "10.20.30.1"},
        {"name": "eth1", "address6": "2001:db8:85a3::8a2e:370:7334", "mac": "3C:ED:FB:12:34:56", "dns": "10.20.30.40"},
        {"name": "lo", "address": "127.0.0.1"},
    ],
    "devices": [
        {
            "devicefile": "/dev/sda",
            "serialnumber": "WD-WCC4N1234567",
            "wwn": "0x50014ee2b1234567",
            "devicefilebyid": "/dev/disk/by-id/ata-WDC_WD40EFRX-68N32N0_WD-WCC4N1234567",
            "devicelinks": [
                "/dev/disk/by-id/wwn-0x50014ee2b1234567",
                "/dev/disk/by-uuid/c0ffee00-1234-4abc-9def-0123456789ab",
            ],
            "description": "WDC WD40EFRX [/dev/sda, WD-WCC4N1234567]",
            "uuid": "79684322-3eac-11ea-a974-63a2d3b3a7ae",
        }
    ],
    "smart": (
        "Model Family: WDC\nSerial Number:    WD-WCC4N7654321\nLU WWN Device Id: 5 0014ee 2b7654321\n"
        "Firmware: 82.00A82\n"
    ),
    "users": [
        {
            "name": "sam",
            "email": "sam@example.org",
            "comment": "mail jordan.lee@mail.example.net now",
            "sshpubkeys": [KEY],
        }
    ],
    "api": {"password": "hunter2", "api_key": "k-1234", "token": 5, "note": "Authorization: Bearer abcdefghij123456"},
    "cert": "-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBgkqhkiG9w0BAQEFAASC\n-----END PRIVATE KEY-----",
    "bare": "adapter 3cedfb123456 up",
}
MUST_GO = [
    "secretnas",
    "10.20.30.40",
    "10.20.30.1",
    "2001:db8:85a3",
    "3C:ED:FB",
    "WD-WCC4N1234567",
    "50014ee2b1234567",
    "WD-WCC4N7654321",
    "2b7654321",
    "sam@example.org",
    "jordan.lee@mail.example.net",
    "AAAAC3NzaC1lZDI1",
    "admin@laptop",
    "hunter2",
    "k-1234",
    "abcdefghij123456",
    "MIIEvQIBADANBgkqhkiG9w0BAQEFAASC",
    "3cedfb12",
]


def test_scrub_removes_every_address_key_serial_and_email():
    text = json.dumps(doctor.scrub(DIRTY))
    for secret in MUST_GO:
        assert secret not in text, secret
    for found in IPV4.findall(text):
        assert found.startswith(DOCUMENTATION) or found in ("127.0.0.1", "255.255.255.0"), found


def test_scrub_keeps_what_the_fixtures_need():
    out = doctor.scrub(DIRTY)
    device = out["devices"][0]
    assert device["uuid"] == "79684322-3eac-11ea-a974-63a2d3b3a7ae"  # filesystem and object UUIDs are kept
    assert "c0ffee00-1234-4abc-9def-0123456789ab" in device["devicelinks"][1]
    assert device["devicefile"] == "/dev/sda" and device["serialnumber"] == "<redacted>"
    assert out["interfaces"][0]["netmask"] == "255.255.255.0" and out["interfaces"][2]["address"] == "127.0.0.1"
    assert out["hostname"] == "nas.example.com" and "Firmware: 82.00A82" in out["smart"]
    assert out["users"][0]["name"] == "sam" and out["users"][0]["email"] == "<redacted>"


def test_scrub_gives_the_same_address_the_same_placeholder():
    out = doctor.scrub(DIRTY)
    eth0, eth1 = out["interfaces"][0], out["interfaces"][1]
    assert eth1["dns"] == eth0["address"] and eth0["gateway"] != eth0["address"]
    assert eth0["address"].startswith("192.0.2.") and eth1["address6"].startswith("2001:db8::")
    assert eth1["mac"].startswith("00:00:5e:00:53:")


def test_scrub_masks_serials_wherever_they_were_seen():
    # The serial is learned from the "serialnumber" key and removed from the free text of another field too.
    out = doctor.scrub({"serialnumber": "ZXC123456789", "description": "disk ZXC123456789 in bay 2", "n": 5})
    assert "ZXC123456789" not in json.dumps(out) and out["n"] == 5


def test_scrub_keeps_numbers_and_plain_words_and_does_not_mutate_its_input():
    original = json.loads(json.dumps(DIRTY))
    out = doctor.scrub(DIRTY)
    assert original == DIRTY
    assert out["api"]["token"] == "<redacted>" and out["smart"].startswith("Model Family: WDC")
    assert doctor.scrub({"size": 4000787030016, "ok": True, "none": None}) == {
        "size": 4000787030016,
        "ok": True,
        "none": None,
    }


def test_scrub_leaves_look_alikes_alone():
    out = doctor.scrub(
        {
            "time": "10:23:45",
            "version": "7.7.24-7 (Sandworm)",
            "kernel": "Linux 6.12.43+deb12-amd64",
            "ip": "999.1.1.1",
            "loopback": "::1",
            "any": "0.0.0.0",
        }
    )
    assert out == {
        "time": "10:23:45",
        "version": "7.7.24-7 (Sandworm)",
        "kernel": "Linux 6.12.43+deb12-amd64",
        "ip": "999.1.1.1",
        "loopback": "::1",
        "any": "0.0.0.0",
    }


async def test_dump_writes_scrubbed_fixtures_under_the_major(fake_runner, tmp_path):
    info = load_fixture(FIXTURES / "omv7" / "System.getInformation.json")
    info.update(hostname="secretnas.home.example.org", address="10.20.30.40", email="sam@example.org")
    fake_runner.answer("System", "getInformation", info)
    fake_runner.answer(
        "Smart", "getList", {"total": 1, "data": [DIRTY["devices"][0] | {"serialnumber": "WD-WCC4N1234567"}]}
    )
    report = await run(fake_runner, dump_dir=tmp_path)
    assert report.ok and report.dumped
    files = sorted(p.name for p in (tmp_path / "omv7").iterdir())
    assert "System.getInformation.json" in files and "Plugin.enumeratePlugins.json" in files
    assert "System.noop.json" in files and "Smart.getList.json" in files
    listed = {f"{s}.{m}.json" for s, m, _ in doctor.DUMP_CALLS}
    assert set(files) == listed | {f"Smart.{method}.json" for method in doctor.DUMP_DISK_CALLS}
    text = "\n".join(p.read_text() for p in (tmp_path / "omv7").iterdir())
    for secret in ("secretnas", "10.20.30.40", "sam@example.org", "WD-WCC4N1234567", "50014ee2b1234567"):
        assert secret not in text, secret
    assert all(path.startswith(str(tmp_path)) for path in report.dumped)


async def test_dump_files_load_as_fixtures_and_say_where_they_came_from(fake_runner, tmp_path):
    await run(fake_runner, dump_dir=tmp_path)
    loaded = {p.name: load_fixture(p) for p in (tmp_path / "omv7").iterdir()}
    assert loaded["System.noop.json"] is None
    assert loaded["Plugin.enumeratePlugins.json"] == load_fixture(FIXTURES / "omv7" / "Plugin.enumeratePlugins.json")
    source = json.loads((tmp_path / "omv7" / "System.getInformation.json").read_text())["_source"]
    assert source.startswith("Recorded by `mcp-server-omv doctor --dump` from OMV 7.7.24-7 (Sandworm) on ")


async def test_dump_records_an_omv_error_as_an_error_fixture(fake_runner, tmp_path):
    fake_runner.fail(
        "NFS", "getSettings", 0, "RPC service 'NFS' not found.", trace="#0 /usr/share/openmediavault/secret.inc"
    )
    report = await run(fake_runner, dump_dir=tmp_path)
    assert report.ok
    path = tmp_path / "omv7" / "NFS.getSettings.error.json"
    assert not (tmp_path / "omv7" / "NFS.getSettings.json").exists()
    doc = json.loads(path.read_text())
    assert doc["response"] is None and doc["error"] == {
        "code": 0,
        "message": "RPC service 'NFS' not found.",
        "trace": "",
    }
    assert "secret.inc" not in path.read_text()


@pytest.mark.parametrize("fake_runner", [8], indirect=True)
async def test_dump_goes_under_omv8_for_omv8(fake_runner, tmp_path):
    await run(fake_runner, dump_dir=tmp_path)
    assert (tmp_path / "omv8" / "MdMgmt.enumerateDevices.error.json").exists()
    assert not (tmp_path / "omv7").exists()


async def test_dump_with_the_nas_down_writes_nothing(fake_runner, tmp_path):
    fake_runner.offline()
    report = await run(fake_runner, dump_dir=tmp_path)
    assert not report.ok and report.dumped == [] and not any(Path(tmp_path).iterdir())


async def test_dump_stops_if_the_connection_drops_part_way(fake_runner, tmp_path):
    fake_runner.script("Rsyncd", "getSettings", transport_error(Failure.TIMEOUT, timeout=60))
    fake_runner.script(
        "Rsyncd", "getSettings", transport_error(Failure.TIMEOUT, timeout=60)
    )  # detection, then the dump
    report = await run(fake_runner, dump_dir=tmp_path)
    assert not report.ok and report.checks[-1].step == "dump" and report.dumped == []


def test_every_dump_call_is_a_read_the_policy_allows():
    from omv_mcp import policy

    detail = [("Smart", method, {"devicefile": "/dev/sda"}) for method in doctor.DUMP_DISK_CALLS]
    for service, method, params in [*doctor.DUMP_CALLS, *detail]:
        assert policy.check(service, method, params, writes_enabled=False).kind == "read", (service, method)


def test_scrub_keeps_by_id_links_distinct_and_stable():
    # Two identical disks differ only in the serial inside the link name, so masking the serial must not merge them.
    first = "/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_drive-scsi0"
    second = "/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_drive-scsi1"
    out = doctor.scrub(
        {
            "data": [
                {"devicefile": first, "serialnumber": "drive-scsi0", "description": f"disk [{first}]"},
                {"devicefile": second, "serialnumber": "drive-scsi1", "partition": f"{second}-part1"},
            ]
        }
    )
    one, two = out["data"]
    assert one["devicefile"] == "/dev/disk/by-id/disk-1" and two["devicefile"] == "/dev/disk/by-id/disk-2"
    assert one["description"] == "disk [/dev/disk/by-id/disk-1]"
    assert two["partition"] == "/dev/disk/by-id/disk-2-part1"
    assert "QEMU_HARDDISK" not in json.dumps(out) and "drive-scsi" not in json.dumps(out)


async def test_dump_records_the_storage_and_share_reads(fake_runner, tmp_path):
    await run(fake_runner, dump_dir=tmp_path)
    files = {p.name for p in (tmp_path / "omv7").iterdir()}
    for name in (
        "FileSystemMgmt.enumerateFilesystems",
        "ShareMgmt.getList",
        "ShareMgmt.getCandidates",
        "SMB.getShareList",
        "NFS.getShareList",
        "Smart.getInformation",
        "Smart.getAttributes",
        "Smart.getSelfTestLogs",
    ):
        assert f"{name}.json" in files, name
    # every disk, not the probe's one row, and a sleeping disk is not spun up for it
    assert fake_runner.calls_to("Smart", "getList")[-1] == {"start": 0, "limit": 100, "nocheck": "standby"}
    assert len(load_fixture(tmp_path / "omv7" / "Smart.getList.json")["data"]) == 4


async def test_dump_reads_smart_detail_from_a_healthy_disk(fake_runner, tmp_path):
    fake_runner.answer(
        "Smart",
        "getList",
        {
            "total": 2,
            "data": [
                {"devicefile": "/dev/sda", "overallstatus": "BAD_STATUS"},
                {"devicefile": "/dev/sdb", "overallstatus": "GOOD"},
            ],
        },
    )
    await run(fake_runner, dump_dir=tmp_path)
    for method in ("getInformation", "getAttributes", "getSelfTestLogs"):
        assert fake_runner.calls_to("Smart", method) == [{"devicefile": "/dev/sdb"}]


def test_scrub_keeps_a_byte_count_of_twelve_digits():
    # A digit string of that length looks like a MAC without separators; under a size key it is a byte count.
    sizes = {"size": "137438953472", "available": "810000000000", "used": "805000000000", "blocks": "131524592123"}
    out = doctor.scrub(sizes | {"bare": "adapter 001122334455 up"})
    assert {key: out[key] for key in sizes} == sizes
    assert "001122334455" not in out["bare"]
