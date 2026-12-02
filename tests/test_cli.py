"""The command line: --version, `call`, and `serve --http`'s arguments."""

from __future__ import annotations

import argparse
import json
import os

import pytest

from omv_mcp import __version__, cli, remote

pytestmark = pytest.mark.anyio


def test_version_flag(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"mcp-server-omv {__version__}"


def test_http_defaults_are_this_servers_port_and_path():
    args = cli.build_parser().parse_args(["serve", "--http"])
    cfg = remote.http_config(args, env={})
    assert (cfg.port, cfg.path) == (8710, "/omv/mcp")


def test_the_http_flags_are_the_shared_ones():
    args = cli.build_parser().parse_args(["serve", "--http", "--port", "9000", "--path", "/x/mcp"])
    cfg = remote.http_config(args, env={})
    assert (cfg.port, cfg.path) == (9000, "/x/mcp")


async def test_health_check_is_true_for_now():
    assert await cli.check_health() is True


async def test_call_tools_lists_the_tools(capsys):
    assert await cli._cmd_call(argparse.Namespace(tool="tools", args=[])) == 0
    assert "omv_get_status" in capsys.readouterr().out


async def test_call_runs_a_tool_by_full_or_short_name(capsys):
    for name in ("omv_get_status", "get_status"):
        assert await cli._cmd_call(argparse.Namespace(tool=name, args=[])) == 0
        body = json.loads(capsys.readouterr().out)
        assert body["configured"] is False and body["writes_enabled"] is False


async def test_call_rejects_an_argument_without_an_equals_sign(capsys):
    assert await cli._cmd_call(argparse.Namespace(tool="omv_get_status", args=["oops"])) == 2
    assert "key=value" in capsys.readouterr().err


async def test_call_reports_an_unknown_tool(capsys):
    assert await cli._cmd_call(argparse.Namespace(tool="omv_no_such_tool", args=[])) == 1
    assert capsys.readouterr().err.strip()


def test_dry_run_flag_sets_the_environment(monkeypatch):
    monkeypatch.setenv("OMV_DRY_RUN", "0")  # monkeypatch restores it; main() overwrites it
    monkeypatch.setattr(cli, "_cmd_call", lambda args: _done())
    with pytest.raises(SystemExit):
        cli.main(["call", "--dry-run", "tools"])
    assert os.environ["OMV_DRY_RUN"] == "1"


async def _done() -> int:
    return 0
