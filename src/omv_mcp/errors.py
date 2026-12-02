"""The error types tools raise.

Every one is an ``OmvError``, so a tool that only cares that a call failed catches that. The subclasses let a
caller tell the three ways a call fails apart (the status tool reports an unreachable NAS differently from an
RPC error, and a probe treats OMV's "not found" answer as "absent"):

- ``OmvDenied``: the call policy refused it, before anything was sent (``policy.py``).
- ``OmvTransportError``: SSH, sudo, or ``omv-rpc`` itself failed, or the call timed out (``runner.py``).
- ``OmvRpcError``: ``omv-rpc`` ran and OMV answered with an error (``code`` is OMV's error code).
"""

from __future__ import annotations

from mcp.server.mcpserver.exceptions import ToolError


class OmvError(ToolError):
    """Something the model or the person can act on, in one sentence (what to set, check, or ask for)."""


class OmvDenied(OmvError):
    """The call policy refused the call; nothing was sent to the NAS."""

    def __init__(self, message: str, *, group: str | None = None) -> None:
        super().__init__(message)
        self.group = group  # the deny group (policy.GROUPS) when the deny list refused it, else None


class OmvTransportError(OmvError):
    """The call did not get an answer from OMV: SSH, sudo, or omv-rpc failed, or it timed out."""

    def __init__(self, message: str, *, kind: str) -> None:
        super().__init__(message)
        self.kind = kind  # a runner.Failure value, such as "timeout" or "auth"


class OmvRpcError(OmvError):
    """omv-rpc ran and OMV returned an error. The message is OMV's, without its trace.

    ``omv_message`` is OMV's own message (its first line), without the sentence this server puts around it. OMV 8
    answers every error with ``code`` 0, so the message is what tells a missing service from a refusal
    (``client.is_not_found``).
    """

    def __init__(self, message: str, *, code: int, service: str, method: str, omv_message: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.service = service
        self.method = method
        self.omv_message = omv_message
