"""The DLNA tools: omv_get_dlna, omv_create_dlna_share, and omv_set_dlna, on ``DlnaNas`` (OMV 7 and 8 fixtures,
hand-built). Nothing contacts a NAS."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from mcp import Client

from omv_mcp import app, jobs, server
from omv_mcp.policy import Permit
from omv_mcp.toolsets import dlna
from tests.conftest import FIXTURES, load_fixture
from tests.test_shares_write import NEW, StagingNas, call, refused, staged_lines

pytestmark = pytest.mark.anyio

MEDIA = "a1000000-0000-4000-8000-000000000001"
SCRATCH = "a1000000-0000-4000-8000-000000000004"
PLUGIN = "openmediavault-minidlna"
SET_TOOLS = (("omv_create_dlna_share", {"shared_folder": "scratch"}), ("omv_set_dlna", {"enabled": False}))
MAJORS = pytest.mark.parametrize("nas", [7, 8], indirect=True)


class DlnaNas(StagingNas):
    """StagingNas plus MiniDLNA: its shares, settings, and running state, and ``minidlna`` dirtied by a set."""

    MARKS = StagingNas.MARKS | {("MiniDLNA", "setShare"): "minidlna"}
    LISTS = StagingNas.LISTS | {("MiniDLNA", "setShare"): "MiniDLNA.getShareList"}

    def __init__(self, major: int = 7) -> None:
        super().__init__(major)
        base = FIXTURES / f"omv{major}"
        self.settings: dict[str, Any] = load_fixture(base / "MiniDLNA.getSettings.json")
        self.services: dict[str, Any] = load_fixture(base / "Services.getStatus.json")
        self.plugins: Any = load_fixture(base / "Plugin.enumeratePlugins.json")
        self.answer("Services", "getStatus", self.services)
        self.answer("MiniDLNA", "getSettings", self.settings)

    def state(self, enabled: bool, running: bool) -> None:
        self.settings["enable"] = enabled
        next(r for r in self.services["data"] if r["name"] == "minidlna").update(enabled=enabled, running=running)

    def without_plugin(self) -> None:
        rows = self.plugins["data"] if isinstance(self.plugins, dict) else self.plugins
        next(r for r in rows if r["name"] == PLUGIN)["installed"] = False
        self.answer("Plugin", "enumeratePlugins", self.plugins)

    def shares(self, *rows: tuple[str, str]) -> None:
        self.rows["MiniDLNA.getShareList"] = [
            {"uuid": f"d4{n}", "sharedfolderref": ref, "mtype": mtype} for n, (ref, mtype) in enumerate(rows)
        ]

    async def run(self, permit: Permit) -> Any:
        if (permit.service, permit.method) == ("MiniDLNA", "setShare"):
            self.answer("MiniDLNA", "setShare", permit.params)
        if (permit.service, permit.method) == ("MiniDLNA", "setSettings"):
            self.calls.append((permit.service, permit.method, permit.params))
            self.dirty.append("minidlna")
            return dict(permit.params)
        return await super().run(permit)

    def dlna_writes(self) -> list[tuple[str, dict[str, Any]]]:
        return [(m, p) for s, m, p in self.calls if s == "MiniDLNA" and not m.startswith("get")]


@pytest.fixture
def nas(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Iterator[DlnaNas]:
    fake = DlnaNas(getattr(request, "param", 7))
    monkeypatch.setenv("OMV_HOST", "nas.example.com")
    monkeypatch.setattr(app, "make_runner", lambda _settings: fake)
    monkeypatch.setattr(jobs, "POLL_INTERVAL", 0.001)
    yield fake
    assert not fake.missing, f"DlnaNas had no answer for: {fake.missing}"


@pytest.fixture
def writes_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OMV_ALLOW_WRITES", "1")


# --- omv_get_dlna ----------------------------------------------------------------------------------
@MAJORS
async def test_get_reports_state_and_folders(nas):
    async with Client(server.mcp) as c:
        result = await call(c, "omv_get_dlna")
    assert result == {
        "available": True,
        "enabled": True,
        "running": True,
        "server_name": "nas",
        "port": 8200,
        "network_interface": "",
        "extra_options_set": False,
        "folders": [{"shared_folder": "media", "content": "video"}],
    }


@pytest.mark.parametrize(("mtype", "content"), [("A", "audio"), ("P", "images"), ("V", "video"), ("", "all")])
async def test_get_names_each_content_type(nas, mtype, content):
    nas.shares((SCRATCH, mtype))
    async with Client(server.mcp) as c:
        result = await call(c, "omv_get_dlna")
    assert result["folders"] == [{"shared_folder": "scratch", "content": content}]


async def test_get_leaves_out_an_unknown_content_type(nas):
    nas.shares((SCRATCH, "Z"))
    async with Client(server.mcp) as c:
        result = await call(c, "omv_get_dlna")
    assert result["folders"] == [{"shared_folder": "scratch"}]


async def test_get_without_the_plugin_makes_no_minidlna_call(nas):
    nas.without_plugin()
    async with Client(server.mcp) as c:
        result = await call(c, "omv_get_dlna")
    assert result["available"] is False and result["folders"] == []
    assert not [call for call in nas.calls if call[0] == "MiniDLNA"]


async def test_get_enabled_but_stopped_says_how_to_start_it(nas):
    nas.state(enabled=True, running=False)
    async with Client(server.mcp) as c:
        result = await call(c, "omv_get_dlna")
    assert result["running"] is False and result["notes"] == [dlna.NOT_RUNNING]
    assert "omv_set_dlna enabled=true" in dlna.NOT_RUNNING and "journalctl -u minidlna" in dlna.NOT_RUNNING


async def test_extra_options_text_is_never_returned(nas):
    nas.state(enabled=True, running=False)
    nas.settings["extraoptions"] = "user=somebody-secret"
    async with Client(server.mcp) as c:
        result = await call(c, "omv_get_dlna")
        service = await call(c, "omv_list_services", name="dlna")
    assert result["extra_options_set"] is True and result["notes"] == [dlna.NOT_RUNNING_EXTRA]
    assert service["services"][0]["name"] == "minidlna" and service["services"][0]["settings"]["port"] == 8200
    assert service["services"][0]["extra_options_set"] is True
    assert "somebody-secret" not in str(result) + str(service)


# --- writes off, dry run, no plugin ----------------------------------------------------------------
@pytest.mark.parametrize(("tool", "args"), SET_TOOLS)
async def test_writes_off_refuses_and_sends_nothing(nas, tool, args):
    async with Client(server.mcp) as c:
        assert "OMV_ALLOW_WRITES=1" in await refused(c, tool, **args)
    assert nas.calls == []


@pytest.mark.parametrize(("tool", "args"), SET_TOOLS)
async def test_dry_run_sends_no_write(nas, writes_on, monkeypatch, tool, args):
    monkeypatch.setenv("OMV_DRY_RUN", "1")
    async with Client(server.mcp) as c:
        result = await call(c, tool, **args)
        assert await staged_lines(c) == []
    assert result["outcome"] == "dry_run" and result["pending"] == []
    assert nas.dlna_writes() == []


@pytest.mark.parametrize(("tool", "args"), SET_TOOLS)
async def test_a_write_without_the_plugin_is_refused(nas, writes_on, tool, args):
    nas.without_plugin()
    async with Client(server.mcp) as c:
        assert PLUGIN in await refused(c, tool, **args)
    assert not [call for call in nas.calls if call[0] == "MiniDLNA"]


# --- omv_create_dlna_share -------------------------------------------------------------------------
@MAJORS
@pytest.mark.parametrize(("content", "mtype"), [("audio", "A"), ("images", "P"), ("video", "V"), ("all", "")])
async def test_create_stages_one_share(nas, writes_on, content, mtype):
    async with Client(server.mcp) as c:
        result = await call(c, "omv_create_dlna_share", shared_folder="scratch", content=content)
        lines = await staged_lines(c)
    assert nas.dlna_writes() == [("setShare", {"uuid": NEW, "sharedfolderref": SCRATCH, "mtype": mtype})]
    assert result["outcome"] == "staged" and result["pending"] == ["minidlna"]
    assert dlna.NO_LOGIN in result["detail"] and "disabled" not in result["detail"]
    assert lines == [f'omv_create_dlna_share shared_folder="scratch" content="{content}"']
    assert not nas.calls_to("Config", "applyChangesBg")


async def test_create_on_a_disabled_service_says_so(nas, writes_on):
    nas.state(enabled=False, running=False)
    async with Client(server.mcp) as c:
        result = await call(c, "omv_create_dlna_share", shared_folder="scratch")
    assert result["outcome"] == "staged" and "disabled" in result["detail"] and dlna.NO_LOGIN in result["detail"]


async def test_create_the_same_share_again_is_unchanged(nas, writes_on):
    async with Client(server.mcp) as c:
        result = await call(c, "omv_create_dlna_share", shared_folder="media", content="video")
    assert result["outcome"] == "unchanged" and dlna.NO_LOGIN in result["detail"]
    assert nas.dlna_writes() == []


async def test_create_with_other_content_is_refused_naming_the_current_one(nas, writes_on):
    async with Client(server.mcp) as c:
        text = await refused(c, "omv_create_dlna_share", shared_folder="media", content="audio")
    assert "content video" in text and nas.dlna_writes() == []
    assert nas.rows["ShareMgmt.getList"][0]["uuid"] == MEDIA


async def test_create_on_a_folder_that_does_not_exist_is_refused(nas, writes_on):
    async with Client(server.mcp) as c:
        text = await refused(c, "omv_create_dlna_share", shared_folder="nothing-here")
    assert "no shared folder" in text and nas.dlna_writes() == []


# --- omv_set_dlna ----------------------------------------------------------------------------------
@pytest.mark.parametrize(("enabled", "running"), [(True, True), (False, False)])
async def test_set_to_the_state_it_is_in_is_unchanged(nas, writes_on, enabled, running):
    nas.state(enabled=enabled, running=running)
    async with Client(server.mcp) as c:
        result = await call(c, "omv_set_dlna", enabled=enabled)
    assert result["outcome"] == "unchanged" and nas.dlna_writes() == []


@MAJORS
@pytest.mark.parametrize(
    ("before", "running", "enabled"), [(False, False, True), (True, True, False), (True, False, True)]
)
async def test_set_changes_only_enable(nas, writes_on, before, running, enabled):
    nas.state(enabled=before, running=running)
    read = {key: nas.settings[key] for key in dlna.SETTING_KEYS}
    async with Client(server.mcp) as c:
        result = await call(c, "omv_set_dlna", enabled=enabled)
        lines = await staged_lines(c)
    assert nas.dlna_writes() == [("setSettings", read | {"enable": enabled})]
    assert result["outcome"] == "staged" and result["pending"] == ["minidlna"]
    assert (dlna.NO_LOGIN in result["detail"]) is enabled
    assert ("already is configured" in result["detail"]) is (before is enabled)
    assert lines == [f"omv_set_dlna enabled={str(enabled).lower()}"]


async def test_set_with_extra_options_is_refused(nas, writes_on):
    nas.state(enabled=False, running=False)
    nas.settings["extraoptions"] = "user=somebody-secret"
    async with Client(server.mcp) as c:
        text = await refused(c, "omv_set_dlna", enabled=True)
    assert "web interface" in text and "somebody-secret" not in text
    assert nas.dlna_writes() == []


async def test_set_with_a_missing_setting_is_refused(nas, writes_on):
    nas.state(enabled=False, running=False)
    del nas.settings["tivo"]
    async with Client(server.mcp) as c:
        assert "lack a field" in await refused(c, "omv_set_dlna", enabled=True)
    assert nas.dlna_writes() == []


# --- omv_list_shared_folders, and omv_rpc ----------------------------------------------------------
async def folders(c: Client) -> tuple[dict[str, Any], list[str]]:
    result = await call(c, "omv_list_shared_folders")
    return {f["name"]: f["dlna_shares"] for f in result["folders"]}, result["notes"]


async def test_shared_folders_show_their_dlna_shares(nas):
    async with Client(server.mcp) as c:
        by_name, notes = await folders(c)
    assert by_name["media"] == [{"content": "video"}] and by_name["scratch"] == [] and notes == []


async def test_shared_folders_answer_without_the_plugin(nas):
    nas.without_plugin()
    async with Client(server.mcp) as c:
        by_name, notes = await folders(c)
    assert by_name["media"] == [] and notes == []
    assert not [call for call in nas.calls if call[0] == "MiniDLNA"]


@pytest.mark.parametrize("answer", ["error", "shape"])
async def test_shared_folders_answer_when_the_dlna_read_fails(nas, answer):
    del nas.rows["MiniDLNA.getShareList"]
    if answer == "error":
        nas.fail("MiniDLNA", "getShareList", 0, "Something inside the service failed.")
    else:
        nas.answer("MiniDLNA", "getShareList", "odd")
    async with Client(server.mcp) as c:
        by_name, notes = await folders(c)
    assert by_name["media"] == [] and len(notes) == 1 and "not known" in notes[0]


@pytest.mark.parametrize(
    "method", ["getSettings", "setSettings", "getShareList", "getShare", "setShare", "deleteShare", "doRescan"]
)
async def test_omv_rpc_still_refuses_every_minidlna_method(nas, writes_on, method):
    async with Client(server.mcp) as c:
        await refused(c, "omv_rpc", service="MiniDLNA", method=method)
    assert not [call for call in nas.calls if call[0] == "MiniDLNA"]
