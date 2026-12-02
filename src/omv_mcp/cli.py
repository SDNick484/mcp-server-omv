"""Entry point: ``mcp-server-omv [serve|call] [--version]``.

serve   speak MCP: stdio by default (the client launches it), or --http for a long-lived service behind
        Cloudflare Access (remote.py). --dry-run makes write tools report what they would send.
call    call one tool exactly as the model would (through an in-process MCP client, so arguments are
        validated the same way) and print the result: ``call omv_get_status``, ``call tools``.

Tasks 3 and 10 add ``check`` and ``doctor``.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import os
import sys

from . import __version__, remote
from .logsafe import setup_logging


def _setup_logging(args: argparse.Namespace, default: int = logging.INFO) -> None:
    level = logging.DEBUG if getattr(args, "verbose", 0) else default
    unredacted = getattr(args, "no_redact", False) or os.environ.get("OMV_LOG_UNREDACTED") in ("1", "true")
    setup_logging(level, redacted=not unredacted)


# --- call ---------------------------------------------------------------------------------
async def _cmd_call(args: argparse.Namespace) -> int:
    from mcp import Client

    from .server import mcp

    tool_args: dict[str, object] = {}
    for pair in args.args:
        key, sep, raw = pair.partition("=")
        if not sep:
            print(f"arguments are key=value, got {pair!r}", file=sys.stderr)
            return 2
        try:
            tool_args[key] = json.loads(raw)  # limit=3 -> 3, comment=null -> None
        except json.JSONDecodeError:
            tool_args[key] = raw  # name=Media -> a string
    async with Client(mcp) as c:
        names = {t.name for t in (await c.list_tools()).tools}
        if args.tool == "tools":
            for t in (await c.list_tools()).tools:
                print(f"{t.name:<28} {(t.description or '').splitlines()[0]}")
            return 0
        tool_name = args.tool if args.tool in names or f"omv_{args.tool}" not in names else f"omv_{args.tool}"
        result = await c.call_tool(tool_name, tool_args)
    if result.is_error:
        print(" ".join(getattr(part, "text", "") for part in result.content) or "error", file=sys.stderr)
        return 1
    body = result.structured_content
    if isinstance(body, dict) and set(body) == {"result"}:
        body = body["result"]
    print(json.dumps(body, indent=2))
    return 0


# --- serve --http ---------------------------------------------------------------------------
async def check_health() -> bool:
    """/healthz for `serve --http`. Healthy while the process is up; Task 3 makes it depend on the NAS.

    It returns a bare bool on purpose: /healthz is answered before the Cloudflare Access check, so anything
    in its body (a host name, say) would be public.
    """
    return True


# --- main ---------------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mcp-server-omv", description="MCP server for OpenMediaVault")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-v", "--verbose", action="count", default=0, help="debug logging")
    common.add_argument(
        "--no-redact",
        action="store_true",
        help="don't mask addresses in logs; secrets stay masked (OMV_LOG_UNREDACTED=1)",
    )
    sub = parser.add_subparsers(dest="cmd")
    serve = sub.add_parser("serve", parents=[common], help="Run the MCP server (stdio by default, or --http)")
    serve.add_argument(
        "--dry-run",
        action="store_true",
        help="write tools report what they would send and send nothing (OMV_DRY_RUN=1)",
    )
    remote.add_http_arguments(serve, default_port=8719, default_path="/omv/mcp")
    call = sub.add_parser("call", parents=[common], help="Call one tool as the model would and print the result")
    call.add_argument("tool", help="tool name, or 'tools' to list them")
    call.add_argument("args", nargs="*", metavar="key=value", help="tool arguments (values are JSON if they parse)")
    call.add_argument("--dry-run", action="store_true", help="write tools send nothing")
    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)

    if getattr(args, "dry_run", False):
        os.environ["OMV_DRY_RUN"] = "1"  # read by load_settings in the server's lifespan

    if args.cmd == "call":
        _setup_logging(args, default=logging.WARNING)
        with contextlib.suppress(KeyboardInterrupt):
            sys.exit(asyncio.run(_cmd_call(args)))
        sys.exit(130)

    _setup_logging(args)
    # Imported here so `--version` and `call` argument errors don't pay for the MCP server's imports.
    from .server import mcp

    if getattr(args, "http", False):
        try:
            remote.serve_http(mcp, remote.http_config(args), health_check=check_health)
        except remote.ConfigError as exc:
            parser.exit(2, f"mcp-server-omv: {exc}\n")
    else:
        mcp.run()  # stdio: JSON-RPC over stdin/stdout
