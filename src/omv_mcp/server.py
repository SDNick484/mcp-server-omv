"""The server: ``mcp`` (from app.py) with every tool module registered.

One import line per tool module below, written ``import omv_mcp.toolsets.<area>``. A new tool module adds one
line and touches nothing else here. It is a plain ``import`` and not ``from .tools import <area>`` because
ruff's isort rule merges the ``from`` form into one line, which parallel branches would all edit and conflict
on; a plain import is never merged. Each carries ``noqa: F401`` since importing registers the tools.
``trim_tools`` runs last, once every tool is registered.

``mcp`` is exported at module level on purpose: the shared authorization test and the shared routing eval
import ``omv_mcp.server.mcp``.
"""

from __future__ import annotations

import omv_mcp.toolsets.accounts  # noqa: F401
import omv_mcp.toolsets.changes  # noqa: F401
import omv_mcp.toolsets.dlna  # noqa: F401
import omv_mcp.toolsets.jobs  # noqa: F401
import omv_mcp.toolsets.plugins  # noqa: F401
import omv_mcp.toolsets.rpc  # noqa: F401
import omv_mcp.toolsets.rsync  # noqa: F401
import omv_mcp.toolsets.services  # noqa: F401
import omv_mcp.toolsets.shares  # noqa: F401
import omv_mcp.toolsets.smart  # noqa: F401
import omv_mcp.toolsets.status  # noqa: F401
import omv_mcp.toolsets.storage  # noqa: F401
import omv_mcp.toolsets.updates  # noqa: F401

from .app import mcp
from .tools import trim_tools

__all__ = ["mcp"]

trim_tools(mcp)
