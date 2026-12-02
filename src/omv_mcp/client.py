"""OmvClient: the one way tools call OMV.

``call`` asks the policy (``policy.check``), and only with the ``Permit`` it returns does it call the runner. The
runner itself accepts nothing but a ``Permit``, so this is the choke point section 4 of docs/plans/v1.md asks
for: a tool cannot reach the NAS without the policy deciding first. Tools get the client from
``app.get_client()``; they never build a runner.

Task 3 adds version and capability detection here. For now ``call`` is all there is.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from . import policy
from .config import Settings
from .errors import OmvDenied
from .policy import Decision, Origin
from .runner import Failure, Runner, SshRunner, transport_error


class OmvClient:
    """Typed calls to one NAS, through the policy and then the runner."""

    __slots__ = ("_runner", "_settings")

    def __init__(self, settings: Settings, runner: Runner | None = None) -> None:
        self._settings = settings
        self._runner: Runner = runner if runner is not None else SshRunner(settings)

    @property
    def settings(self) -> Settings:
        return self._settings

    def decide(
        self, service: str, method: str, params: Mapping[str, Any] | None = None, *, origin: Origin = Origin.TOOL
    ) -> Decision:
        """What the policy would decide for this call with the current settings, without sending anything.

        For a dry run, or for a tier that depends on the arguments (``omv_rpc``).
        """
        return policy.check(service, method, params, self._settings.allow_writes, origin=origin)

    async def call(
        self, service: str, method: str, params: Mapping[str, Any] | None = None, *, origin: Origin = Origin.TOOL
    ) -> Any:
        """Call ``service.method`` on the NAS and return OMV's decoded result.

        ``origin`` says which part of the server is calling: ``Origin.RPC`` for ``omv_rpc``, ``Origin.JOBS`` and
        ``Origin.CHANGES`` for the job and change tools, otherwise the default. It is never taken from the model.

        Raises ``OmvDenied`` when the policy refuses (nothing is sent), ``OmvTransportError`` when SSH, sudo, or
        omv-rpc fails, and ``OmvRpcError`` when OMV answers with an error.
        """
        decision = self.decide(service, method, params, origin=origin)
        if decision.permit is None:
            raise OmvDenied(decision.reason, group=decision.group)
        if not self._settings.configured:
            raise transport_error(Failure.NOT_CONFIGURED)
        return await self._runner.run(decision.permit)
