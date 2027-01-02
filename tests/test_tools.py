"""MCP tools, called through a real MCP client connected in-process.

This tests the contract the model actually sees: tools/list (names, titles, annotations, tiers, schemas) and
results. Every tool added later appends one line to TOOL_NAMES.
"""

from __future__ import annotations

import httpx2
import pytest
from mcp import Client

from omv_mcp import cli, remote, server
from omv_mcp.remote import tier_of

pytestmark = pytest.mark.anyio

# One name per line: each tool's task adds its own line and touches no other.
TOOL_NAMES = {
    "omv_get_status",
    "omv_list_services",
    "omv_list_updates",
    "omv_list_plugins",
    "omv_list_shared_folders",
    "omv_list_shares",
    "omv_list_disks",
    "omv_get_disk_health",
    "omv_list_filesystems",
    "omv_list_raid_arrays",
    "omv_start_job",
    "omv_get_job",
    "omv_stop_job",
    "omv_get_pending_changes",
    "omv_create_shared_folder",
    "omv_create_smb_share",
    "omv_create_nfs_share",
    "omv_create_smart_schedule",
    "omv_apply_changes",
    "omv_revert_changes",
    "omv_rpc",
    "omv_list_methods",
    "omv_list_users",
    "omv_list_groups",
    "omv_list_rsync_jobs",
    "omv_run_rsync_job",
    "omv_install_updates",
    "omv_get_dlna",
    "omv_create_dlna_share",
    "omv_set_dlna",
}

# This server has no power-off tier (the shared remote.py knows it, but nothing here powers a device off).
TIERS = {"read", "everyday", "costly"}


async def tools(c: Client) -> dict:
    return {t.name: t for t in (await c.list_tools()).tools}


async def test_tool_names():
    async with Client(server.mcp) as c:
        assert set(await tools(c)) == TOOL_NAMES


async def test_every_tool_follows_the_naming_rule():
    async with Client(server.mcp) as c:
        assert all(name.startswith("omv_") and name.islower() for name in await tools(c))


async def test_every_tool_has_title_description_and_annotations():
    # Without annotations a client must assume the worst. State them all.
    async with Client(server.mcp) as c:
        for t in (await tools(c)).values():
            assert t.title and t.description, t.name
            a = t.annotations
            assert a is not None and a.read_only_hint is not None and a.open_world_hint is False, t.name
            if not a.read_only_hint:
                assert a.destructive_hint is False and a.idempotent_hint is not None, t.name


async def test_every_tool_description_says_when_to_use_it():
    # Every tool's docstring has a "Use it when ..." sentence in the words a person would use. It checks every
    # registered tool, so a tool added later is held to it without a change here.
    async with Client(server.mcp) as c:
        for t in (await tools(c)).values():
            assert "Use it when" in (t.description or ""), t.name


async def test_every_tool_has_a_tier():
    # @tier(...) directly under @mcp.tool; the synced test_authorization.py checks the same through the shared helper.
    registered = {t.name: t for t in server.mcp._tool_manager.list_tools()}
    assert set(registered) == TOOL_NAMES
    for name, t in registered.items():
        spec = tier_of(t.fn)
        assert spec is not None, f"{name} has no @tier"
        # A function of the arguments (omv_rpc) is checked where it is defined; a literal must be one of ours.
        assert callable(spec.tier) or spec.tier in TIERS, f"{name}: {spec.tier!r}"


async def test_annotations_match_behavior():
    async with Client(server.mcp) as c:
        t = await tools(c)
    assert t["omv_get_status"].annotations.read_only_hint is True


async def test_status_has_an_output_schema():
    async with Client(server.mcp) as c:
        schema = (await tools(c))["omv_get_status"].output_schema
    assert set(schema["required"]) == {"configured", "writes_enabled", "dry_run", "problems"}


async def test_initialize_reports_the_package_version():
    from omv_mcp import __version__

    async with Client(server.mcp) as c:
        assert c.server_info.version == __version__


async def test_status_with_nothing_configured_still_answers():
    async with Client(server.mcp) as c:
        result = await c.call_tool("omv_get_status", {})
    assert not result.is_error
    status = result.structured_content
    assert status is not None
    assert status["configured"] is False and status["writes_enabled"] is False and status["dry_run"] is False
    assert status["problems"] == []
    assert "OMV_HOST" in status["hint"]


async def test_status_reports_what_is_enabled(fake_runner, monkeypatch):
    # fake_runner sets OMV_HOST=nas.example.com and answers the NAS calls, so nothing starts ssh.
    monkeypatch.setenv("OMV_ALLOW_WRITES", "1")
    monkeypatch.setenv("OMV_DRY_RUN", "1")
    async with Client(server.mcp) as c:
        status = (await c.call_tool("omv_get_status", {})).structured_content
    assert status is not None
    assert (status["configured"], status["writes_enabled"], status["dry_run"]) == (True, True, True)
    assert "hint" not in status
    assert "nas.example.com" not in str(status)  # the address stays out of what the model sees


async def test_status_reports_configuration_problems(monkeypatch):
    monkeypatch.setenv("OMV_TIMEOUT", "never")
    async with Client(server.mcp) as c:
        status = (await c.call_tool("omv_get_status", {})).structured_content
    assert status is not None
    assert len(status["problems"]) == 1 and "OMV_TIMEOUT" in status["problems"][0]


# --- /healthz under serve --http -----------------------------------------------
async def test_healthz_answers_ok():
    app = remote.build_app(server.mcp, remote.HttpConfig(), health_check=cli.check_health)
    async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://127.0.0.1") as http:
        resp = await http.get(remote.HEALTH_PATH)
    assert resp.status_code == 200
