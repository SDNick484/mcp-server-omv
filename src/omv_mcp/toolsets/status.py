"""omv_get_status: what is configured and what is enabled.

Task 3 extends this with the NAS's version, capabilities, and health. Until then it makes no NAS call, so it
answers with nothing configured, which is also what the stdio smoke test relies on.
"""

from __future__ import annotations

from typing import NotRequired

from typing_extensions import TypedDict

from ..app import get_settings, mcp
from ..remote import tier
from ..tools import READ_ONLY

NOT_CONFIGURED = (
    "No NAS is configured. Set OMV_HOST to its address (and OMV_SSH_USER and OMV_SSH_KEY for the account "
    "created for this server), then restart. The README has the NAS-side setup."
)


class Status(TypedDict):
    configured: bool  # false: OMV_HOST is not set (or was invalid); every NAS tool says what to set
    writes_enabled: bool  # OMV_ALLOW_WRITES; off by default
    dry_run: bool  # true: write tools report what they would send and send nothing
    problems: list[str]  # what is wrong with the configuration, one sentence each
    hint: NotRequired[str]  # only when nothing is configured: what to do


@mcp.tool(title="Get server status", annotations=READ_ONLY)
@tier("read")
async def omv_get_status() -> Status:
    """Start here. Says whether a NAS is configured, whether writes are enabled, and what is wrong with the setup.

    writes_enabled false means every write tool refuses until the person sets OMV_ALLOW_WRITES=1.
    dry_run true means write tools report what they would send instead of sending it. problems lists
    configuration mistakes, each with what to fix; the server still runs with them.
    """
    s = get_settings()
    status: Status = {
        "configured": s.configured,
        "writes_enabled": s.allow_writes,
        "dry_run": s.dry_run,
        "problems": list(s.problems),
    }
    if not s.configured:
        status["hint"] = NOT_CONFIGURED
    return status
