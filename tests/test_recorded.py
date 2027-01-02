"""The tools against what a real NAS answered: tests/fixtures/omv8-recorded (OMV 8.8.1, issue #42).

The hand-built omv7/ and omv8/ fixtures cover paths that NAS does not have (a healthy SMART disk, a sleeping disk, a
labelled filesystem, an external drive). These files hold the shapes it does send: by-id device files, ``model`` not
``devicemodel``, numbers as strings, ``used`` as a human string, and unlabelled filesystems.
"""

from __future__ import annotations

import pytest
from mcp import Client

from omv_mcp import server
from tests.conftest import FIXTURES, load_fixture

pytestmark = pytest.mark.anyio

RECORDED = FIXTURES / "omv8-recorded"
DISKS = ["/dev/disk/by-id/disk-1", "/dev/disk/by-id/disk-2", "/dev/disk/by-id/disk-3"]


@pytest.fixture
def recorded(fake_runner):
    for path in sorted(RECORDED.glob("*.json")):
        service, method = path.stem.split(".")
        fake_runner.answer(service, method, load_fixture(path))
    # Both came back empty for the NAS's virtual disks, so they were not committed as files.
    fake_runner.answer("Smart", "getAttributes", [])
    fake_runner.answer("Smart", "getSelfTestLogs", [])
    return fake_runner


BOTH_RECORDED = pytest.mark.parametrize("fake_runner", [8], indirect=True)


async def call(tool: str, args: dict | None = None) -> dict:
    async with Client(server.mcp) as c:
        result = await c.call_tool(tool, args or {})
    assert not result.is_error, result
    assert result.structured_content is not None
    return result.structured_content


@BOTH_RECORDED
async def test_disks_are_named_by_id_joined_to_smart_and_marked_unavailable(recorded):
    out = await call("omv_list_disks")
    assert [d["device"] for d in out["disks"]] == DISKS
    for disk in out["disks"]:
        assert disk["model"] == "QEMU HARDDISK" and disk["smart_unavailable"] is True
        assert disk["smart_status"] == "BAD_STATUS" and disk["smart_monitored"] is False
    assert [d["size"]["bytes"] for d in out["disks"]] == [68719476736, 137438953472, 1000204886016]
    assert [d["system_disk"] for d in out["disks"]] == [True, False, False]


@BOTH_RECORDED
async def test_disk_health_takes_the_canonical_name_and_asks_with_the_by_id_one(recorded):
    out = await call("omv_get_disk_health", {"device": "/dev/sda"})
    assert out["device"] == DISKS[0] and out["smart_unavailable"] is True and out["concerns"] == []
    assert recorded.calls_to("Smart", "getInformation") == [{"devicefile": DISKS[0]}]


@BOTH_RECORDED
async def test_filesystems_take_usage_from_percentage_since_used_is_a_human_string(recorded):
    out = await call("omv_list_filesystems")
    by_mount = {fs.get("mount_point"): fs for fs in out["filesystems"]}
    assert len(out["filesystems"]) == 5
    root = by_mount["/"]
    assert root["percent_used"] == 11 and "used" not in root and "label" not in root
    assert root["size"]["bytes"] == 64215552000 and root["available"]["bytes"] == 54454530048
    assert root["disk"] == "/dev/sda" and root["disk_model"] == "QEMU HARDDISK"
    swap = next(fs for fs in out["filesystems"] if fs["type"] == "swap")
    assert swap["mounted"] is False and "size" not in swap and "percent_used" not in swap


@BOTH_RECORDED
async def test_shared_folders_join_an_unlabelled_filesystem_and_their_shares(recorded):
    out = await call("omv_list_shared_folders")
    folders = {f["name"]: f for f in out["folders"]}
    assert len(folders) == 7
    assert folders["media"]["filesystem"]["device"] == "/dev/sdb1"
    assert folders["media"]["smb_shares"] == [{"enabled": True}]
    assert [n["client"] for n in folders["media"]["nfs_shares"]] == ["198.51.100.10"]
    assert folders["appdata"]["path"] == "/appdata/"


@BOTH_RECORDED
async def test_shares_show_the_guest_setting_and_the_nfs_options(recorded):
    out = await call("omv_list_shares")
    assert {s["shared_folder"]: s["guest"] for s in out["smb"]["shares"]} == {
        "media": "allow",
        "photos": "no",
        "roms": "no",
    }
    nfs = {s["shared_folder"]: s for s in out["nfs"]["shares"]}
    assert set(nfs) == {"roms", "backups", "documents", "media"}
    assert nfs["roms"]["client"] == "192.0.2.0/24" and "insecure" in nfs["roms"]["export_options"]


@BOTH_RECORDED
async def test_a_write_finds_an_unlabelled_filesystem_by_its_device_file(recorded, monkeypatch):
    monkeypatch.setenv("OMV_ALLOW_WRITES", "1")
    monkeypatch.setenv("OMV_DRY_RUN", "1")
    await call("omv_create_shared_folder", {"name": "scratch", "filesystem": "/dev/sdc1"})
    assert recorded.calls_to("ShareMgmt", "set") == []
