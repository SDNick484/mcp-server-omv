"""The MCP server object, shared by every tool module.

Tool modules (``toolsets/*.py``) import ``mcp`` from here and decorate their functions with it; ``server.py``
imports the tool modules, one per line, so each module registers its tools. Keeping ``mcp`` here, not in
``server.py``, is what lets tool modules be written in parallel: none of them imports ``server``.

The lifespan loads the settings once at startup. Nothing here talks to the NAS: stdio startup never blocks
on SSH (a client is built, and the NAS first contacted, by the first tool that needs it).

Task 2 adds ``get_client()`` here (``OmvClient`` and its runner come with ``client.py``); until then
``get_settings()`` is what a tool needs.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from mcp.server import MCPServer

from . import __version__
from .config import Settings, load_settings
from .remote import request_state_security

log = logging.getLogger(__name__)

_settings: Settings | None = None


def get_settings() -> Settings:
    """The settings loaded when the server started. Only valid while the server is running."""
    assert _settings is not None, "server lifespan has not started"
    return _settings


@asynccontextmanager
async def lifespan(_server: MCPServer) -> AsyncIterator[None]:
    """Load the settings at startup, and say what is wrong with them (stderr only)."""
    global _settings
    _settings = load_settings()
    for problem in _settings.problems:
        log.warning("config: %s", problem)
    try:
        yield
    finally:
        _settings = None


mcp = MCPServer(
    "omv",
    version=__version__,  # serverInfo.version in initialize, so a bug report says which build answered
    instructions=(
        "Manages an OpenMediaVault NAS over SSH. Call omv_get_status first: it says whether a NAS is configured, "
        "whether writes are enabled, and what is wrong with the configuration."
    ),
    lifespan=lifespan,
    request_state_security=request_state_security(),
)
