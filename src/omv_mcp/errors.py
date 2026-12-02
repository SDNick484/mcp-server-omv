"""The one error type tools raise."""

from __future__ import annotations

from mcp.server.mcpserver.exceptions import ToolError


class OmvError(ToolError):
    """Something the model or the person can act on, in one sentence (what to set, check, or ask for)."""
