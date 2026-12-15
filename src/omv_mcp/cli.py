"""Entry point: ``mcp-server-omv [serve|call] [--version]``.

serve   speak MCP: stdio by default (the client launches it), or --http for a long-lived service behind
        Cloudflare Access (remote.py). --dry-run makes write tools report what they would send.
call    call one tool exactly as the model would (through an in-process MCP client, so arguments are
        validated the same way) and print the result: ``call omv_get_status``, ``call tools``.

check   first contact in one line: can this server run omv-rpc on the NAS, and what is it (doctor.py)
doctor  check config, connection, version, plugins, and services layer by layer and say what failed;
        ``--dump DIR`` records scrubbed fixtures from the NAS (doctor.py)
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

import anyio

from . import __version__, remote
from .errors import OmvError
from .logsafe import setup_logging

if TYPE_CHECKING:
    from .client import OmvClient

log = logging.getLogger(__name__)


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


# --- check and doctor ---------------------------------------------------------------------
def _client() -> OmvClient:
    from . import app
    from .client import OmvClient
    from .config import load_settings

    settings = load_settings()
    return OmvClient(settings, app.make_runner(settings))  # make_runner is what tests swap for a FakeRunner


async def _cmd_check(args: argparse.Namespace) -> int:
    from .doctor import run_check

    client = _client()
    ok, line = await run_check(client)
    print(("OK   " if ok else "FAIL ") + line, file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 1


async def _cmd_doctor(args: argparse.Namespace) -> int:
    from .doctor import render, run_doctor, to_json

    client = _client()
    report = await run_doctor(client, dump_dir=Path(args.dump) if args.dump else None)
    print(to_json(report) if args.json else render(report, verbose=bool(args.verbose)))
    return 0 if report.ok else 1


# --- serve --http ---------------------------------------------------------------------------
HEALTH_PROBE_INTERVAL = 30.0  # seconds: at most one System.noop from /healthz this often while the NAS is away

# The clock the probe interval is measured on; tests swap it instead of sleeping.
_monotonic: Callable[[], float] = time.monotonic


@dataclass
class _HealthProbe:
    """The one /healthz probe for one client: a lock so only one ``System.noop`` is in flight, and when the
    last one finished. Built inside the running event loop, and again for a new client (a new server run)."""

    client: OmvClient
    lock: anyio.Lock = field(default_factory=anyio.Lock)
    finished: float | None = None
    healthy: bool = False


_probe: _HealthProbe | None = None


async def check_health() -> bool:
    """/healthz for `serve --http`: healthy unless the NAS is known to be unreachable.

    "Known" means the last call failed in SSH, sudo, or a timeout (``OmvClient.reachable`` is False). Then one
    ``System.noop`` is tried, so a NAS that came back is noticed without waiting for a tool call. With no client
    yet (nothing has called the NAS) or no NAS configured, the process being up is health enough. It never calls the
    NAS otherwise, so a monitor can poll it often.

    The probe is single-flight and rate limited: /healthz is answered before the Access check, and every NAS call
    waits on the runner's one lock, so a burst of requests must not queue a ``System.noop`` each in front of the
    tool calls. Concurrent requests share one probe, and its answer stands for ``HEALTH_PROBE_INTERVAL`` seconds
    after it finished; a probe that raised or was cancelled counts as unhealthy for that long too.

    It returns a bare bool on purpose: /healthz is answered before the Cloudflare Access check, so anything
    in its body (a host name, say) would be public.
    """
    global _probe
    from . import app

    client = app.current_client()
    if client is None or client.reachable is not False:
        return True
    if _probe is None or _probe.client is not client:
        _probe = _HealthProbe(client)
    probe = _probe
    async with probe.lock:  # a request that arrives while a probe runs waits here for its answer
        if probe.finished is not None and _monotonic() - probe.finished < HEALTH_PROBE_INTERVAL:
            # A waiter gets the answer of the probe it waited for; a later request while the interval runs
            # gets False once a tool call has failed again since.
            return probe.healthy and client.reachable is not False
        probe.healthy = False
        try:
            await client.call("System", "noop")
            probe.healthy = True
        except Exception as exc:  # any failure is unhealthy; the next probe waits out the interval all the same
            if not isinstance(exc, OmvError):
                log.warning("health probe failed: %s", type(exc).__name__)
        finally:
            probe.finished = _monotonic()
        return probe.healthy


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
    remote.add_http_arguments(serve, default_port=8710, default_path="/omv/mcp")
    call = sub.add_parser("call", parents=[common], help="Call one tool as the model would and print the result")
    call.add_argument("tool", help="tool name, or 'tools' to list them")
    call.add_argument("args", nargs="*", metavar="key=value", help="tool arguments (values are JSON if they parse)")
    call.add_argument("--dry-run", action="store_true", help="write tools send nothing")
    sub.add_parser("check", parents=[common], help="First contact in one line: reach the NAS and say what it is")
    doctor = sub.add_parser("doctor", parents=[common], help="Check each layer to the NAS and say what failed")
    doctor.add_argument("--json", action="store_true", help="print the report as JSON")
    doctor.add_argument(
        "--dump",
        metavar="DIR",
        help="also record the NAS's answers as scrubbed fixture files under DIR/omv<major>/ (read them before sharing)",
    )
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

    if args.cmd in ("check", "doctor"):
        _setup_logging(args, default=logging.WARNING)
        run = _cmd_check if args.cmd == "check" else _cmd_doctor
        with contextlib.suppress(KeyboardInterrupt):
            sys.exit(asyncio.run(run(args)))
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
