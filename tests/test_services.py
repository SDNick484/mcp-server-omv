"""omv_list_services and omv_list_updates, for OMV 7 and 8.

Every NAS answer comes from the FakeRunner (tests/fixtures/omv7 and omv8, or a scripted answer): nothing contacts a
NAS. The settings objects hold free text and may hold secrets, so the tests plant both in an answer and check they
never reach the result.
"""

from __future__ import annotations

import json

import pytest
from mcp import Client

from omv_mcp import server
from omv_mcp.runner import Failure
from omv_mcp.toolsets import services
from omv_mcp.toolsets.services import SETTINGS, SettingsSource, pick_settings
from tests.conftest import FIXTURES, load_fixture

pytestmark = pytest.mark.anyio

BOTH = pytest.mark.parametrize("fake_runner", [7, 8], indirect=True)


async def call(tool: str, **arguments):
    async with Client(server.mcp) as c:
        return await c.call_tool(tool, arguments)


async def ok(tool: str, **arguments) -> dict:
    result = await call(tool, **arguments)
    assert not result.is_error, result
    assert result.structured_content is not None
    return result.structured_content


def by_name(answer: dict) -> dict:
    return {s["name"]: s for s in answer["services"]}


def fixture(major: int, name: str):
    return load_fixture(FIXTURES / f"omv{major}" / f"{name}.json")


# --- omv_list_services ----------------------------------------------------------------------------
@BOTH
async def test_services_report_enabled_and_running(fake_runner):
    answer = await ok("omv_list_services")
    services = by_name(answer)
    assert answer["count"] == len(answer["services"]) == 7
    for name in ("ssh", "samba", "nfs"):
        assert services[name]["enabled"] is True and services[name]["running"] is True
    assert services["rsyncd"] == {"name": "rsyncd", "title": "Rsync", "enabled": False, "running": False}
    assert services["samba"]["title"] == "SMB/CIFS" and "smb" not in services  # OMV 8.2.7 names SMB samba
    assert "ntp" in services  # whatever else the NAS reports
    assert all("settings" not in s for s in answer["services"])  # settings only when one service is asked for
    assert fake_runner.calls == [("Services", "getStatus", {"start": 0, "limit": None})]


@BOTH
async def test_services_are_sorted_by_name(fake_runner):
    names = [s["name"] for s in (await ok("omv_list_services"))["services"]]
    assert names == sorted(names)


async def test_enabled_but_not_running_is_reported_as_it_is(fake_runner):
    fake_runner.answer(
        "Services", "getStatus", {"total": 1, "data": [{"name": "smb", "title": "SMB", "enabled": True, "running": 0}]}
    )
    assert by_name(await ok("omv_list_services"))["smb"]["running"] is False


async def test_a_bare_list_and_odd_rows_are_read_defensively(fake_runner):
    fake_runner.answer(
        "Services",
        "getStatus",
        [{"name": "ssh", "enabled": 1}, {"title": "no name"}, "text", {"name": "x", "enabled": "yes"}],
    )
    answer = await ok("omv_list_services")
    assert answer["services"] == [{"name": "ssh", "enabled": True}, {"name": "x"}]


async def test_services_that_is_not_a_list_is_an_error(fake_runner):
    fake_runner.answer("Services", "getStatus", {"unexpected": True})
    result = await call("omv_list_services")
    assert result.is_error and "not a list of services" in result.content[0].text


@BOTH
@pytest.mark.parametrize(
    ("name", "service", "method", "expected"),
    [
        ("ssh", "SSH", "get", {"enable": True, "port": 22, "permitrootlogin": False, "passwordauthentication": False}),
        ("samba", "SMB", "getSettings", {"enable": True, "workgroup": "WORKGROUP", "loglevel": "0", "aio": True}),
        ("nfs", "NFS", "getSettings", {"enable": True, "numproc": 8}),
        ("rsyncd", "Rsyncd", "getSettings", {"enable": False, "port": 873}),
    ],
)
async def test_one_service_shows_its_settings(fake_runner, name, service, method, expected):
    answer = await ok("omv_list_services", name=name)
    assert answer["count"] == 1
    (entry,) = answer["services"]
    assert entry["name"] == name
    assert expected.items() <= entry["settings"].items()
    assert entry["extra_options_set"] is False
    assert fake_runner.calls_to(service, method)[-1] == {}  # no parameters (capability probes may add one more)


async def test_name_is_matched_without_regard_to_case_or_spaces(fake_runner):
    answer = await ok("omv_list_services", name="  SAMBA ")
    assert answer["services"][0]["name"] == "samba" and "settings" in answer["services"][0]


@BOTH
@pytest.mark.parametrize("asked", ["smb", "SMB", " Smb "])
async def test_smb_finds_samba_and_its_settings(fake_runner, asked):
    # OMV 8.2.7 reports SMB as samba (hardware run 1, O-SERVICES-STATUS); smb is what people and the RPC call it.
    answer = await ok("omv_list_services", name=asked)
    (entry,) = answer["services"]
    assert entry["name"] == "samba" and entry["settings"]["workgroup"] == "WORKGROUP"
    assert "notes" not in answer
    assert fake_runner.calls_to("SMB", "getSettings")[-1] == {}


@pytest.mark.parametrize("asked", ["smb", "samba"])
async def test_a_nas_that_names_it_smb_is_found_by_either_name(fake_runner, asked):
    rows = [{"name": "smb", "title": "SMB/CIFS", "enabled": True, "running": True}]
    fake_runner.answer("Services", "getStatus", {"total": 1, "data": rows})
    (entry,) = (await ok("omv_list_services", name=asked))["services"]
    assert entry["name"] == "smb" and entry["settings"]["workgroup"] == "WORKGROUP"


async def test_a_capitalised_service_name_is_kept_and_found_ignoring_case(fake_runner):
    # Not every name is lower case: one plugin's service was capitalised on OMV 8.2.7. Made-up names here.
    rows = [{"name": "Exampled", "title": "Example", "enabled": True, "running": False}, {"name": "ssh"}]
    fake_runner.answer("Services", "getStatus", {"total": 2, "data": rows})
    assert [s["name"] for s in (await ok("omv_list_services"))["services"]] == ["Exampled", "ssh"]
    answer = await ok("omv_list_services", name="exampled")
    assert answer["services"][0]["name"] == "Exampled" and "settings" not in answer["services"][0]
    assert "Exampled" in answer["notes"][0]


def test_every_settings_name_and_alias_is_folded_and_the_aliases_lead_somewhere():
    assert all(key == key.casefold() for key in services.SETTINGS)
    assert all(key == key.casefold() and target in services.SETTINGS for key, target in services.ALIASES.items())
    assert not set(services.ALIASES) & set(services.SETTINGS)
    assert set(services.HAS_SETTINGS) == set(services.SETTINGS)


async def test_an_unknown_service_name_lists_the_known_ones(fake_runner):
    result = await call("omv_list_services", name="plex")
    assert result.is_error
    text = result.content[0].text
    assert "plex" in text and "samba" in text and "rsyncd" in text


async def test_a_service_without_a_settings_source_says_so(fake_runner):
    answer = await ok("omv_list_services", name="ntp")
    (entry,) = answer["services"]
    assert "settings" not in entry and entry["running"] is True
    assert "ntp" in answer["notes"][0] and "ssh, samba, nfs, rsyncd" in answer["notes"][0]
    assert [c for c in fake_runner.calls if c[0] != "Services"] == []


async def test_settings_never_include_free_text_or_secrets(fake_runner):
    fake_runner.answer(
        "SMB",
        "getSettings",
        {
            "enable": True,
            "workgroup": "WORKGROUP",
            "serverstring": "free text that could say anything",
            "winsserver": "wins.example.com",
            "extraoptions": "wide links = yes\nsome secret = hunter2",
            "password": "hunter2",
            "adminpassword": "hunter2",
            "nested": {"enable": True},
            "loglevel": "x" * 500,
            "aio": ["not", "a", "scalar"],
        },
    )
    answer = await ok("omv_list_services", name="smb")
    (entry,) = answer["services"]
    assert entry["settings"] == {"enable": True, "workgroup": "WORKGROUP"}
    assert entry["extra_options_set"] is True
    text = json.dumps(answer)
    for leaked in ("hunter2", "wide links", "wins.example.com", "free text", "nested", "xxxx"):
        assert leaked not in text


async def test_ssh_settings_leave_out_extra_options_and_keys(fake_runner):
    fake_runner.answer(
        "SSH",
        "get",
        {
            "enable": True,
            "port": 2222,
            "permitrootlogin": True,
            "extraoptions": "AllowUsers admin",
            "authorizedkeys": "ssh-ed25519 AAAA... user@example.com",
            "hostkey": "secret",
        },
    )
    (entry,) = (await ok("omv_list_services", name="ssh"))["services"]
    assert entry["settings"] == {"enable": True, "port": 2222, "permitrootlogin": True}
    assert entry["extra_options_set"] is True
    assert "AllowUsers" not in json.dumps(entry) and "AAAA" not in json.dumps(entry)


def test_pick_settings_keeps_only_listed_short_scalars():
    source = SettingsSource("X", "get", None, ("a", "b", "c", "d"))
    raw = {"a": 1, "b": "ok", "c": None, "d": {"x": 1}, "e": "unlisted"}
    assert pick_settings(source, raw) == {"a": 1, "b": "ok"}


def test_no_allow_list_names_free_text_or_a_secret():
    forbidden = {"extraoptions", "serverstring", "winsserver", "hostsallow", "hostsdeny", "authorizedkeys", "hostkey"}
    for source in SETTINGS.values():
        assert source.keys, source
        assert not forbidden & set(source.keys), source
        assert not [k for k in source.keys if k in ("password", "secret", "key", "token")], source


async def test_settings_of_a_service_the_nas_lacks_are_not_asked_for(fake_runner):
    fake_runner.fail("NFS", "getSettings", 0, "RPC service 'NFS' not found.")
    answer = await ok("omv_list_services", name="nfs")
    (entry,) = answer["services"]
    assert "settings" not in entry and "no NFS service" in answer["notes"][0]
    assert fake_runner.calls_to("NFS", "getSettings") == [{}]  # the capability probe, and no second ask


async def test_a_settings_error_keeps_the_service_row(fake_runner):
    fake_runner.fail("SSH", "get", 5000, "Could not read the settings.")
    answer = await ok("omv_list_services", name="ssh")
    (entry,) = answer["services"]
    assert entry["running"] is True and "settings" not in entry
    assert "could not be read" in answer["notes"][0]


async def test_settings_that_are_not_an_object_say_so(fake_runner):
    fake_runner.answer("SSH", "get", "text")
    answer = await ok("omv_list_services", name="ssh")
    assert "not an object" in answer["notes"][0]


async def test_services_when_the_nas_is_unreachable_is_an_error_naming_the_cause(fake_runner):
    fake_runner.offline(Failure.UNREACHABLE)
    result = await call("omv_list_services")
    assert result.is_error and result.content[0].text


async def test_services_with_no_host_says_what_to_set():
    result = await call("omv_list_services")
    assert result.is_error and "OMV_HOST" in result.content[0].text


# --- omv_list_updates -----------------------------------------------------------------------------
async def test_updates_list_the_upgradable_packages_and_the_count(fake_runner):
    answer = await ok("omv_list_updates")
    assert answer["count"] == 3 and answer["truncated"] is False
    assert [p["name"] for p in answer["packages"]] == ["libssl3", "linux-image-amd64", "openssl"]
    assert answer["packages"][0] == {
        "name": "libssl3",
        "candidate_version": "3.0.17-1~deb12u2",
        "installed_version": "3.0.15-1~deb12u1",  # OMV's oldversion
    }


async def test_updates_report_the_installed_version_from_installedversion_when_there_is_no_oldversion(fake_runner):
    fake_runner.answer(
        "Apt",
        "enumerateUpgraded",
        [{"name": "openssl", "version": "3.0.17-1", "installedversion": "3.0.15-1"}, {"name": "curl", "version": "8"}],
    )
    answer = await ok("omv_list_updates")
    assert answer["packages"] == [
        {"name": "curl", "candidate_version": "8"},
        {"name": "openssl", "candidate_version": "3.0.17-1", "installed_version": "3.0.15-1"},
    ]


async def test_updates_prefer_oldversion_over_installedversion_and_skip_an_empty_one(fake_runner):
    fake_runner.answer(
        "Apt",
        "enumerateUpgraded",
        [
            {"name": "a", "version": "2", "oldversion": "1", "installedversion": "0"},
            {"name": "b", "version": "2", "oldversion": "", "installedversion": "1"},
            {"name": "c", "version": "2", "oldversion": 7},
        ],
    )
    answer = await ok("omv_list_updates")
    assert answer["packages"] == [
        {"name": "a", "candidate_version": "2", "installed_version": "1"},
        {"name": "b", "candidate_version": "2", "installed_version": "1"},
        {"name": "c", "candidate_version": "2"},
    ]


@pytest.mark.parametrize("fake_runner", [8], indirect=True)
async def test_updates_with_nothing_upgradable_on_omv8(fake_runner):
    answer = await ok("omv_list_updates")
    assert answer["count"] == 0 and answer["packages"] == [] and answer["truncated"] is False
    assert "omv_start_job" in answer["hint"]


async def test_updates_hint_names_the_refresh_job_and_says_nothing_is_installed(fake_runner):
    hint = (await ok("omv_list_updates"))["hint"]
    assert "omv_start_job" in hint and "refresh_updates" in hint and "last package index refresh" in hint


async def test_updates_limit_cuts_the_list_and_says_so(fake_runner):
    answer = await ok("omv_list_updates", limit=2)
    assert answer["count"] == 3 and len(answer["packages"]) == 2 and answer["truncated"] is True


async def test_updates_limit_is_bounded(fake_runner):
    assert (await call("omv_list_updates", limit=0)).is_error
    assert (await call("omv_list_updates", limit=501)).is_error


async def test_updates_accept_a_list_under_data_and_skip_unnamed_entries(fake_runner):
    fake_runner.answer("Apt", "enumerateUpgraded", {"data": [{"name": "a", "version": "1"}, {"version": "2"}, 5]})
    answer = await ok("omv_list_updates")
    assert answer["count"] == 1 and "2 entries" in answer["notes"][0]


async def test_updates_that_are_not_a_list_are_an_error(fake_runner):
    fake_runner.answer("Apt", "enumerateUpgraded", {"unexpected": True})
    result = await call("omv_list_updates")
    assert result.is_error and "not a list of packages" in result.content[0].text


async def test_updates_without_apt_are_refused_in_one_sentence(fake_runner):
    fake_runner.fail("Apt", "enumerateUpgraded", 0, "RPC service 'Apt' not found.")
    result = await call("omv_list_updates")
    assert result.is_error and "no package service" in result.content[0].text


async def test_updates_never_refresh_or_install(fake_runner, monkeypatch):
    # Even with writes on, the only calls are reads: the list, and the capability detection around it.
    monkeypatch.setenv("OMV_ALLOW_WRITES", "1")
    await ok("omv_list_updates")
    methods = {(s, m) for s, m, _ in fake_runner.calls}
    assert ("Apt", "enumerateUpgraded") in methods
    assert not {m for s, m in methods if s == "Apt"} - {"enumerateUpgraded"}
    assert not {m for _, m in methods if m.startswith(("update", "install", "upgrade", "set"))}


async def test_neither_tool_calls_anything_but_reads_with_writes_on(fake_runner, monkeypatch):
    monkeypatch.setenv("OMV_ALLOW_WRITES", "1")
    await ok("omv_list_services", name="smb")
    await ok("omv_list_updates")
    for _service, method, _params in fake_runner.calls:
        assert method.startswith(("get", "enumerate", "list")) or method == "noop", method
