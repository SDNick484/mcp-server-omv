"""OmvClient: the one way tools call OMV.

``call`` asks the policy (``policy.check``), and only with the ``Permit`` it returns does it call the runner. The
runner itself accepts nothing but a ``Permit``, so this is the choke point section 4 of docs/plans/v1.md asks
for: a tool cannot reach the NAS without the policy deciding first. Tools get the client from
``app.get_client()``; they never build a runner.

What a tool module gets from the client, so none of them reinvents it:

- ``await client.call(service, method, params)``: one RPC, through the policy.
- ``await client.capabilities()``: what this NAS is, detected once and cached (``Capabilities``: ``omv_major``,
  ``plugins``, ``services``). Section 6 of docs/plans/v1.md. It is read again after the SSH connection fails (so a
  NAS that was rebooted or upgraded is looked at afresh) and when ``System.getInformation`` reports another version.
- ``await client.has_service("MdMgmt")``: whether one of the optional services (``OPTIONAL_SERVICES``) is present.
  Detection comes from the plugin list and a probe, never from the major version.
- ``await client.list_all(service, method, params)``: a list RPC (``{start, limit}`` in, ``{total, data}`` out),
  paged to the end, returning ``data``.

Every result ``call`` returns, for every origin, has passed through ``redact``: the value of any key that looks
like a secret is replaced with ``"[redacted]"``. That is defense in depth behind the policy's sensitive-read
denials, not a reason to allow a read.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from . import policy
from .config import Settings
from .errors import OmvDenied, OmvError, OmvRpcError, OmvTransportError
from .policy import Decision, Origin
from .runner import Failure, Runner, SshRunner, transport_error

log = logging.getLogger(__name__)

SUPPORTED_MAJORS = (7, 8)
NOT_FOUND = 404  # the code older readings of the OMV source expected for "not found"; still accepted (is_not_found)
LIST_PAGE = 100  # rows per request in ``list_all``
LIST_MAX = 10_000  # rows ``list_all`` will collect before it gives up and says so

# ASSUMPTION O-SECRET-KEYS: OMV names every secret field in an RPC result with one of these keys, or a key ending in
# one of SECRET_SUFFIXES. Matched ignoring case. "passwordauthentication" (an SSH setting) and "nullpasswords" (an SMB
# setting) are booleans, not secrets, and match neither.
SECRET_KEYS = frozenset(
    {"password", "passwd", "pass", "secret", "psk", "wpapsk", "bindpw", "privatekey", "token", "apikey"}
)
SECRET_SUFFIXES = ("password", "secret")
REDACTED = "[redacted]"

# ASSUMPTION O-404-MISSING: OMV answers a call to a service or method that does not exist with error code 0 (like
# every other error) and one of these two messages, so the message decides; a validation error is not "not found".
_NO_SERVICE = re.compile(r"RPC service '(?P<service>[^']*)' not found\.?")
_NO_METHOD = re.compile(r"The method '(?P<method>[^']*)' does not exist for the RPC service '(?P<service>[^']*)'\.?")

# ASSUMPTION O-VERSION-STRING: System.getInformation's ``version`` starts with the major, as in "7.7.24-7 (Sandworm)".
_VERSION = re.compile(r"\s*(\d+)\.\d+")
_MODULE = re.compile(r"[A-Za-z0-9._-]{1,64}", re.ASCII)  # a dirty module name as it may be returned


@dataclass(frozen=True)
class OptionalService:
    """A service v1 uses that a NAS may not have, and how to tell.

    ``plugin`` is the package that provides it, when one does: the plugin list then decides, with no call to the
    service. Otherwise (or when the plugin list could not be read) one harmless read, ``probe_method``, decides:
    OMV's "not found" (``is_not_found``) means absent. Every probe is a read the call policy allows.
    """

    name: str
    plugin: str | None
    probe_method: str
    probe_params: Mapping[str, Any] = field(default_factory=dict)


# One per line. ASSUMPTION O-PLUGIN-LIST: MdMgmt comes from openmediavault-md on both 7 and 8 (docs/plans/v1.md
# section 3); the others are in the core package, so they are probed.
OPTIONAL_SERVICES: tuple[OptionalService, ...] = (
    OptionalService("MdMgmt", "openmediavault-md", "enumerateDevices"),
    OptionalService("SMB", None, "getSettings"),
    OptionalService("NFS", None, "getSettings"),
    OptionalService("Rsyncd", None, "getSettings"),
    # ASSUMPTION O-SMART-NOCHECK: "nocheck" makes OMV 8.9.4 and later skip disks in standby or sleep, so the probe
    # does not spin them up (OMV reads every disk before it applies "limit"); older versions ignore the parameter.
    OptionalService("Smart", None, "getList", {"start": 0, "limit": 1, "nocheck": "standby"}),
    OptionalService("Apt", None, "enumerateUpgraded"),
    # ASSUMPTION O-DLNA-LIST: MiniDLNA comes from openmediavault-minidlna
    OptionalService("MiniDLNA", "openmediavault-minidlna", "getSettings"),
)
SERVICE_NAMES = tuple(spec.name for spec in OPTIONAL_SERVICES)


def is_not_found(exc: OmvRpcError) -> bool:
    """Whether OMV's error says the service, or the method on it, that this call named does not exist.

    OMV 8 answers every error with code 0, so the message decides: ``RPC service 'S' not found.`` or ``The method
    'M' does not exist for the RPC service 'S'.``, naming this call's own service (and method). A message about
    some other service, a validation error, or any other refusal is not "not found". Code 404 is accepted too.
    """
    if exc.code == NOT_FOUND:
        return True
    text = exc.omv_message.strip()
    if (match := _NO_SERVICE.fullmatch(text)) is not None:
        return match["service"].casefold() == exc.service.casefold()
    if (match := _NO_METHOD.fullmatch(text)) is not None:
        return (match["service"].casefold(), match["method"]) == (exc.service.casefold(), exc.method)
    return False


def is_secret_key(key: object) -> bool:
    """Whether a result key looks like it holds a secret (``SECRET_KEYS``, or ending in ``SECRET_SUFFIXES``)."""
    if not isinstance(key, str):
        return False
    folded = key.casefold()
    return folded in SECRET_KEYS or folded.endswith(SECRET_SUFFIXES)


def _is_empty(value: Any) -> bool:
    return value is None or (isinstance(value, (str, list, dict)) and not value)


_Node = dict[Any, Any] | list[Any]


def _empty_like(value: _Node) -> _Node:
    return {} if isinstance(value, dict) else []


def redact(value: Any) -> Any:
    """A copy of ``value`` with the value of every secret-looking key, at any depth, replaced by ``REDACTED``.

    An empty value (``""``, null, ``[]``, ``{}``) is kept, so "no password set" stays visible. Nothing else
    changes: the same keys in the same order, the same list lengths, the same scalars. Walked with a stack, not
    recursion, so a deeply nested answer cannot exhaust Python's stack.
    """
    if not isinstance(value, (dict, list)):
        return value
    root = _empty_like(value)
    stack: list[tuple[_Node, _Node]] = [(value, root)]
    while stack:
        source, target = stack.pop()
        if isinstance(source, dict) and isinstance(target, dict):
            for key, child in source.items():
                if is_secret_key(key) and not _is_empty(child):
                    target[key] = REDACTED
                elif isinstance(child, (dict, list)):
                    target[key] = shell = _empty_like(child)
                    stack.append((child, shell))
                else:
                    target[key] = child
        elif isinstance(source, list) and isinstance(target, list):
            for child in source:
                if isinstance(child, (dict, list)):
                    shell = _empty_like(child)
                    target.append(shell)
                    stack.append((child, shell))
                else:
                    target.append(child)
    return root


def parse_major(version: object) -> int | None:
    """The OMV major from ``System.getInformation``'s ``version`` (``7.7.24-7 (Sandworm)`` is 7), else None."""
    match = _VERSION.match(version) if isinstance(version, str) else None
    return int(match.group(1)) if match else None


def dirty_modules(value: object) -> list[str] | None:
    """The module names in System.getInformation's ``dirtyModules``, or None when it is neither shape.

    ASSUMPTION O-INFO-FIELDS, O-DIRTY-MODULES: OMV 8.2.7 sends ``[]`` when nothing is pending and an object of module
    name to description (some descriptions empty) when something is; a list of names is read too. Only the names
    are kept, in OMV's order, and only those that look like a module name; a description is never read.
    """
    if isinstance(value, dict):
        names: list[object] = list(value)
    elif isinstance(value, list):
        names = value
    else:
        return None
    return [name for name in names if isinstance(name, str) and _MODULE.fullmatch(name)]


@dataclass(frozen=True)
class Capabilities:
    """What this NAS is and has. Built from the plugin list and probes, not from the major version."""

    version: str  # System.getInformation's version string, as OMV sent it
    omv_major: int | None  # None when the version string could not be read
    plugins: frozenset[str]  # installed plugin packages, from Plugin.enumeratePlugins
    services: Mapping[str, bool]  # each of OPTIONAL_SERVICES: present or absent
    plugins_known: bool = True  # false when the plugin list could not be read; plugin services were then probed
    sources: Mapping[str, str] = field(default_factory=dict)  # per service: "plugin" or "probe", how it was decided

    @property
    def supported(self) -> bool:
        """OMV 7 or 8. On any other major reads still work, but nothing here was written for it."""
        return self.omv_major in SUPPORTED_MAJORS

    def has(self, service: str) -> bool:
        if service not in self.services:
            raise ValueError(f"{service} is not one of the optional services: {', '.join(self.services)}")
        return self.services[service]


class OmvClient:
    """Typed calls to one NAS, through the policy and then the runner."""

    __slots__ = ("_capabilities", "_detecting", "_reachable", "_runner", "_settings")

    def __init__(self, settings: Settings, runner: Runner | None = None) -> None:
        self._settings = settings
        self._runner: Runner = runner if runner is not None else SshRunner(settings)
        self._capabilities: Capabilities | None = None
        self._detecting = asyncio.Lock()
        self._reachable: bool | None = None

    @property
    def reachable(self) -> bool | None:
        """Whether the last call reached OMV: True (it answered, even with an error), False (SSH, sudo, or a timeout
        failed), None (no call yet). ``/healthz`` reads this."""
        return self._reachable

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

        The result has passed through ``redact``: a secret-looking key's value is ``"[redacted]"``.

        Raises ``OmvDenied`` when the policy refuses (nothing is sent), ``OmvTransportError`` when SSH, sudo, or
        omv-rpc fails, and ``OmvRpcError`` when OMV answers with an error.
        """
        decision = self.decide(service, method, params, origin=origin)
        if decision.permit is None:
            raise OmvDenied(decision.reason, group=decision.group)
        if not self._settings.configured:
            raise transport_error(Failure.NOT_CONFIGURED)
        try:
            result = await self._runner.run(decision.permit)
        except OmvTransportError:
            # The connection failed: whatever was learned about the NAS may be stale by the time it is back.
            self._reachable = False
            self._capabilities = None
            raise
        except OmvRpcError:
            self._reachable = True  # OMV answered, with an error
            raise
        self._reachable = True
        return redact(result)

    # --- capabilities (docs/plans/v1.md section 6) ---------------------------------------------
    async def capabilities(self, *, info: Mapping[str, Any] | None = None, refresh: bool = False) -> Capabilities:
        """What this NAS is, detected on first use and cached.

        ``info`` is a ``System.getInformation`` result the caller has just fetched (the status tool): it saves a
        second call, and when its version differs from the cached one the capabilities are detected again.
        ``refresh`` forces detection. Raises what ``call`` raises when the NAS cannot be asked; nothing is cached
        then.
        """
        async with self._detecting:
            cached = self._capabilities
            if cached is not None and not refresh and (info is None or info.get("version") == cached.version):
                return cached
            if info is None:
                info = await self._system_information()
            found = await self._detect(info)
            self._capabilities = found
            return found

    async def has_service(self, service: str) -> bool:
        """Whether an optional service (``OPTIONAL_SERVICES``) is present on this NAS. ValueError for any other."""
        if service not in SERVICE_NAMES:
            raise ValueError(f"{service} is not one of the optional services: {', '.join(SERVICE_NAMES)}")
        return (await self.capabilities()).has(service)

    async def _system_information(self) -> Mapping[str, Any]:
        info = await self.call("System", "getInformation")
        if not isinstance(info, dict):
            raise OmvError("OMV answered System.getInformation with something that is not an object.")
        return info

    async def _detect(self, info: Mapping[str, Any]) -> Capabilities:
        raw = info.get("version")
        version = raw if isinstance(raw, str) else ""
        major = parse_major(version)
        plugins, known = await self._installed_plugins()
        services: dict[str, bool] = {}
        sources: dict[str, str] = {}
        for spec in OPTIONAL_SERVICES:
            if spec.plugin is not None and known:
                services[spec.name] = spec.plugin in plugins
                sources[spec.name] = "plugin"
            else:
                services[spec.name] = await self._probe(spec)
                sources[spec.name] = "probe"
        return Capabilities(version, major, plugins, services, known, sources)

    async def _installed_plugins(self) -> tuple[frozenset[str], bool]:
        """Installed plugin package names, and whether the list could be read (the shape is an assumption)."""
        try:
            result = await self.call("Plugin", "enumeratePlugins")
        except OmvRpcError as exc:  # OMV answered but not usefully: fall back to probing
            log.warning("Plugin.enumeratePlugins failed (error %d); probing plugin services instead", exc.code)
            return frozenset(), False
        # ASSUMPTION O-PLUGIN-LIST: a list of {name, installed, ...} (or the same under "data")
        rows = result.get("data") if isinstance(result, dict) else result
        if not isinstance(rows, list):
            return frozenset(), False
        entries = [row for row in rows if isinstance(row, dict) and isinstance(row.get("name"), str)]
        if rows and not any("installed" in row for row in entries):
            return frozenset(), False  # not the shape we expect: say unknown, not "nothing installed"
        return frozenset(row["name"] for row in entries if row.get("installed") in (True, 1)), True

    async def _probe(self, spec: OptionalService) -> bool:
        """One harmless read of the service. OMV's "not found" means it is not there; any other answer, an error
        included, means it is."""
        try:
            await self.call(spec.name, spec.probe_method, spec.probe_params)
        except OmvRpcError as exc:
            return not is_not_found(exc)  # ASSUMPTION O-404-MISSING
        return True

    # --- list RPCs -------------------------------------------------------------------------------
    async def list_all(
        self,
        service: str,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        page_size: int = LIST_PAGE,
        max_items: int = LIST_MAX,
        origin: Origin = Origin.TOOL,
    ) -> list[Any]:
        """Every row of a list RPC. OMV list methods take ``{start, limit}`` and return ``{total, data}``; this
        asks a page at a time and returns the ``data`` rows together. ``params`` carries anything else the method
        takes (``sortfield``, ``list`` filters); it must not set ``start`` or ``limit``.

        Raises ``OmvError`` when an answer is not that shape or there are more than ``max_items`` rows.
        """
        if params and ("start" in params or "limit" in params):
            raise ValueError("list_all sets start and limit itself")
        rows: list[Any] = []
        while True:
            page = {**(params or {}), "start": len(rows), "limit": page_size}
            result = await self.call(service, method, page, origin=origin)
            data = result.get("data") if isinstance(result, dict) else None
            if not isinstance(data, list):
                raise OmvError(f"OMV answered {service}.{method} with something that is not a list of rows.")
            rows.extend(data)
            if len(rows) > max_items:
                raise OmvError(
                    f"{service}.{method} has more than {max_items} rows; this server will not list them all."
                )
            total = result.get("total")
            if len(data) < page_size or (isinstance(total, int) and len(rows) >= total):
                return rows
