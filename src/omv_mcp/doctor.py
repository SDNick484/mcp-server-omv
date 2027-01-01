"""`mcp-server-omv check` and `doctor`: first contact with a real NAS, one layer at a time.

First contact fails in a handful of ways, and "it does not work" does not say which. `doctor` checks each layer in
order and the first failure says what it means and what to try:

  1. config        the settings parse and a host is set (Settings.problems)
  2. connect       ssh, sudo, and omv-rpc work: System.noop (HARDWARE_VALIDATION.md step 1)
  3. version       System.getInformation answers and its version names a major (O-INFO-FIELDS, O-VERSION-STRING)
  4. plugins       Plugin.enumeratePlugins answers in the shape expected (O-PLUGIN-LIST)
  5. service ...   each optional service, present or absent, and whether the plugin list or a probe said so
                   (O-404-MISSING)
  6. enabled       whether writes and dry run are on

`doctor --dump DIR` also records what the NAS answered to every call in ``DUMP_CALLS`` as fixture files, scrubbed,
under ``DIR/omv<major>/``, in the format ``tests/fixtures`` uses: copy them there and the tests run against your
NAS's data. The scrubbing (``Scrubber``) is what makes the files safe to paste into an issue or commit to a public
repository; read them once before you do.

Every call goes through ``OmvClient.call`` and the call policy; nothing here talks to the runner.
"""

from __future__ import annotations

import ipaddress
import json
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .assumptions import ASSUMPTIONS, contradicted, doctor_lines, unverified
from .client import OPTIONAL_SERVICES, OmvClient
from .errors import OmvError, OmvRpcError, OmvTransportError
from .logsafe import redact, redact_secrets
from .registry import doctor_summary
from .runner import Failure, transport_error

# What `doctor --dump` records, one call per line; a task that needs a fixture from a real NAS adds its line here.
# (The capability probes follow, from client.OPTIONAL_SERVICES.) Every call is a read the policy allows.
DUMP_CALLS: tuple[tuple[str, str, Mapping[str, Any]], ...] = (
    ("System", "noop", {}),
    ("System", "getInformation", {}),
    ("Plugin", "enumeratePlugins", {}),
    ("DiskMgmt", "enumerateDevices", {}),
    ("Smart", "getScheduleList", {"start": 0, "limit": 100}),
    ("Smart", "getList", {"start": 0, "limit": 100, "nocheck": "standby"}),
    ("FileSystemMgmt", "enumerateFilesystems", {}),
    ("ShareMgmt", "getList", {"start": 0, "limit": 100}),
    ("ShareMgmt", "getCandidates", {}),
    ("SMB", "getShareList", {"start": 0, "limit": 100}),
    ("NFS", "getShareList", {"start": 0, "limit": 100}),
    *((spec.name, spec.probe_method, spec.probe_params) for spec in OPTIONAL_SERVICES),
)

# Read for one disk, chosen from Smart.getList's answer (see _smart_disk): one fixture file per method.
DUMP_DISK_CALLS = ("getInformation", "getAttributes", "getSelfTestLogs")

_STEP1 = "Run the first-contact ssh command from HARDWARE_VALIDATION.md step 1 by hand to see which layer fails."


# --- scrubbing ---------------------------------------------------------------------------------
# Keys whose value is dropped whole, matched on the key lower-cased with "_" and "-" removed.
_SECRET_KEYS = (
    "serial",
    "wwn",
    "wwid",
    "password",
    "passwd",
    "secret",
    "token",
    "apikey",
    "privatekey",
    "pubkey",
    "publickey",
    "sshkey",
    "authorizedkey",
    "email",
)
_HOSTNAME_KEYS = ("hostname", "fqdn", "domainname")
# Byte and block counts OMV sends as digit strings: twelve digits of one is not a MAC without separators.
_COUNT_KEYS = ("size", "available", "used", "blocks")

_SSH_KEY = re.compile(
    r"\b(?:ssh-(?:rsa|ed25519|dss)|ecdsa-sha2-nistp\d+|sk-ssh-ed25519@openssh\.com|sk-ecdsa-sha2-nistp256@openssh\.com)"
    r"[ \t]+[A-Za-z0-9+/=]{16,}(?:[ \t]+[^\s\"']+)?"
)
_BARE_KEY_BLOB = re.compile(r"AAAA[A-Za-z0-9+/]{40,}={0,3}")  # an SSH key's base64 body without its prefix
_BY_ID = re.compile(r"/dev/disk/by-id/[^\s\"',;()\[\]<>]+")  # the link names embed the serial number
_PARTITION = re.compile(r"-part\d+$")
_WWN = re.compile(r"\b(?:wwn|naa|eui)[-.](?:0x)?[0-9A-Fa-f]{12,}\b")
_SERIAL_LINE = re.compile(
    r"(?im)\b(serial number|serial no\.?|unit serial number|lu wwn device id|wwn)([ \t]*[:=][ \t]*)[^\n]+"
)
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}")
_MAC = re.compile(r"(?<![0-9A-Fa-f:-])(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f:-])")
_BARE_MAC = re.compile(r"(?<![0-9A-Za-z-])[0-9A-Fa-f]{12}(?![0-9A-Za-z-])")
_IPV6 = re.compile(r"(?:(?<![\w:.])|(?<=\w:))(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?![\w:]|\.\d)")
_IPV4 = re.compile(r"(?<![\d.])(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?!\d|\.\d)")


def _is_secret_key(key: str) -> bool:
    flat = key.lower().replace("_", "").replace("-", "")
    return any(word in flat for word in _SECRET_KEYS)


class Scrubber:
    """Makes NAS output safe to share: no address, key, serial number, or e-mail address survives.

    - Every IPv4 and IPv6 address, and every MAC address, becomes a placeholder from the documentation ranges
      (192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24, 2001:db8::/32, 00:00:5e:00:53:xx), the same one for the same
      original wherever it appears (use one Scrubber for every file of a dump, so relations stay visible).
      Loopback, ``0.0.0.0``, and netmasks are not identifying and stay.
    - Serial numbers and WWNs: every value under a key that names one, every ``/dev/disk/by-id/`` link (each
      becomes ``.../by-id/disk-<N>``, so two disks stay two), ``wwn-`` and ``naa.`` identifiers, and
      ``Serial Number:`` lines in text, plus every other place a serial that was seen under a key appears (call
      ``learn`` on all the data first).
    - E-mail addresses become ``user<N>@example.com``; SSH public keys, private keys, tokens, passwords, and
      anything the shared log redaction treats as a secret are masked. The host name becomes ``nas``.
    - UUIDs are kept: a filesystem UUID is not secret and the fixtures need them to join the lists.
    """

    def __init__(self) -> None:
        self._ips: dict[str, str] = {}
        self._macs: dict[str, str] = {}
        self._emails: dict[str, str] = {}
        self._serials: set[str] = set()
        self._hosts: dict[str, str] = {}
        self._links: dict[str, str] = {}

    # --- pass 1: learn what must be removed everywhere ---------------------------------------
    def learn(self, value: Any) -> None:
        """Note every serial number and host name in ``value`` so ``scrub`` can remove them wherever they appear."""
        if isinstance(value, dict):
            for key, child in value.items():
                flat = str(key).lower().replace("_", "").replace("-", "")
                if isinstance(child, str) and len(child.strip()) >= 4:
                    if "serial" in flat or "wwn" in flat or "wwid" in flat:
                        self._serials.add(child.strip())
                    elif flat in _HOSTNAME_KEYS:
                        host = child.strip()
                        self._hosts[host] = "nas.example.com" if "." in host else "nas"
                        self._hosts.setdefault(host.split(".")[0], "nas")
                else:
                    self.learn(child)
        elif isinstance(value, list):
            for child in value:
                self.learn(child)

    # --- pass 2 ----------------------------------------------------------------------------------
    def scrub(self, value: Any) -> Any:
        """A copy of ``value`` (decoded JSON) with everything above removed."""
        if isinstance(value, dict):
            out: dict[str, Any] = {}
            for key, child in value.items():
                name = self.text(str(key))
                if _is_secret_key(str(key)):
                    out[name] = "<redacted>"
                elif str(key) in _COUNT_KEYS and isinstance(child, str) and child.isdigit():
                    out[name] = child
                else:
                    out[name] = self.scrub(child)
            return out
        if isinstance(value, list):
            return [self.scrub(child) for child in value]
        if isinstance(value, str):
            return self.text(value)
        return value

    def text(self, text: str) -> str:
        """One string, scrubbed."""
        # Before the serials: identical disks differ only by the serial in the link name.
        text = _BY_ID.sub(lambda m: self._link(m.group(0)), text)
        for serial in sorted(self._serials, key=len, reverse=True):
            text = text.replace(serial, "<serial>")
        for host, replacement in sorted(self._hosts.items(), key=lambda kv: len(kv[0]), reverse=True):
            text = re.sub(rf"(?<![A-Za-z0-9-]){re.escape(host)}(?![A-Za-z0-9-])", replacement, text, flags=re.I)
        text = redact_secrets(text)  # PEM blocks, tokens, passwords, JWTs, URL credentials
        text = _SSH_KEY.sub("<ssh-public-key>", text)
        text = _BARE_KEY_BLOB.sub("<ssh-public-key>", text)
        text = _WWN.sub("<wwn>", text)
        text = _SERIAL_LINE.sub(r"\1\2<redacted>", text)
        text = _EMAIL.sub(lambda m: self._email(m.group(0)), text)
        text = _MAC.sub(lambda m: self._mac(m.group(0)), text)
        text = _IPV6.sub(lambda m: self._ipv6(m.group(0)), text)
        text = _IPV4.sub(lambda m: self._ipv4(m.group(0)), text)
        return _BARE_MAC.sub(lambda m: "xxxxxxxx" + m.group(0)[-4:], text)

    def _link(self, link: str) -> str:
        part = _PARTITION.search(link)
        suffix = part.group(0) if part else ""
        disk = link.removesuffix(suffix)
        return self._links.setdefault(disk, f"/dev/disk/by-id/disk-{len(self._links) + 1}") + suffix

    def _email(self, address: str) -> str:
        return self._emails.setdefault(address.lower(), f"user{len(self._emails) + 1}@example.com")

    def _mac(self, address: str) -> str:
        key = address.lower().replace("-", ":")
        return self._macs.setdefault(key, f"00:00:5e:00:53:{len(self._macs) + 1:02x}")

    def _ipv4(self, address: str) -> str:
        try:
            ip = ipaddress.IPv4Address(address)
        except ValueError:  # a number with four parts that is not an address (octet above 255)
            return address
        if ip.is_loopback or ip.is_unspecified or _is_netmask(address):
            return address
        if address not in self._ips:
            n = sum(1 for v in self._ips.values() if "." in v)
            net = ("192.0.2", "198.51.100", "203.0.113")[(n // 254) % 3]
            self._ips[address] = f"{net}.{n % 254 + 1}"
        return self._ips[address]

    def _ipv6(self, address: str) -> str:
        try:
            ip = ipaddress.IPv6Address(address)
        except ValueError:  # a look-alike, such as a time of day
            return address
        if ip.is_loopback or ip.is_unspecified:
            return address
        key = ip.compressed
        if key not in self._ips:
            n = sum(1 for v in self._ips.values() if ":" in v)
            self._ips[key] = f"2001:db8::{n + 1:x}"
        return self._ips[key]


def _is_netmask(address: str) -> bool:
    try:
        ipaddress.IPv4Network(f"0.0.0.0/{address}")
    except ValueError:
        return False
    return True


def scrub(value: Any) -> Any:
    """``value`` made safe to share, on its own (one document). A dump uses one ``Scrubber`` for all its files."""
    scrubber = Scrubber()
    scrubber.learn(value)
    return scrubber.scrub(value)


# --- the report ------------------------------------------------------------------------------------
@dataclass
class Check:
    step: str
    ok: bool
    detail: str
    hint: str = ""


@dataclass
class Report:
    checks: list[Check] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    unverified_assumptions: list[str] = field(default_factory=list)
    contradicted_assumptions: list[str] = field(default_factory=list)
    dumped: list[str] = field(default_factory=list)  # files `--dump` wrote

    @property
    def ok(self) -> bool:
        return bool(self.checks) and all(c.ok for c in self.checks)


def _service_detail(name: str, present: bool, source: str) -> str:
    if source == "plugin":
        how = "the plugin list says so"
    else:
        how = "a probe call " + ("answered" if present else "was told it does not exist")
    return f"{name} {'present' if present else 'absent'} ({how})"


async def run_doctor(client: OmvClient, *, dump_dir: Path | None = None) -> Report:
    """Check every layer, stopping at the first one that makes the rest meaningless."""
    settings = client.settings
    report = Report(
        unverified_assumptions=[f"{a.id} ({a.confidence})" for a in unverified()],
        contradicted_assumptions=[f"{a.id}: {a.note}" for a in contradicted()],
    )
    checks = report.checks

    if settings.problems:
        checks.append(
            Check("config", False, " ".join(settings.problems), "Fix the settings named above and run again.")
        )
    elif not settings.configured:
        checks.append(Check("config", False, str(transport_error(Failure.NOT_CONFIGURED))))
    else:
        checks.append(Check("config", True, "settings are valid and a host is set"))
    if not settings.configured:
        return report

    try:
        await client.call("System", "noop")
        checks.append(Check("connect", True, "ssh, sudo, and omv-rpc work"))
    except OmvError as exc:
        checks.append(Check("connect", False, str(exc), _STEP1))
        return report

    info: dict[str, Any] = {}
    try:
        result = await client.call("System", "getInformation")
        info = result if isinstance(result, dict) else {}
    except OmvError as exc:
        checks.append(Check("version", False, str(exc), _STEP1))
        return report
    version = info.get("version")
    if not isinstance(version, str) or not version:
        checks.append(
            Check("version", False, "System.getInformation has no version string", "O-INFO-FIELDS is contradicted.")
        )
        return report

    try:
        caps = await client.capabilities(info=info, refresh=True)
    except OmvError as exc:
        checks.append(Check("version", True, f"OMV {version}"))
        checks.append(Check("capabilities", False, str(exc), _STEP1))
    else:
        if caps.omv_major is None:
            checks.append(
                Check("version", False, f"OMV {version}: no major version in it", "O-VERSION-STRING is contradicted.")
            )
        else:
            checks.append(Check("version", True, f"OMV {version}, major {caps.omv_major}"))
        if not caps.supported:
            report.warnings.append(
                f"OMV {caps.omv_major if caps.omv_major is not None else '?'} is not 7 or 8: reads may work, but "
                "this server was not written for it."
            )
        checks.append(
            Check(
                "plugins",
                caps.plugins_known,
                f"{len(caps.plugins)} installed: {', '.join(sorted(caps.plugins)) or 'none'}"
                if caps.plugins_known
                else "the plugin list could not be read; plugin services were probed instead",
                "" if caps.plugins_known else "Plugin.enumeratePlugins is not as O-PLUGIN-LIST expects.",
            )
        )
        for name, present in caps.services.items():
            checks.append(Check(f"service {name}", True, _service_detail(name, present, caps.sources.get(name, ""))))

    checks.append(
        Check(
            "enabled",
            True,
            f"writes {'ON' if settings.allow_writes else 'off'} (OMV_ALLOW_WRITES), "
            f"dry run {'ON' if settings.dry_run else 'off'} (OMV_DRY_RUN)",
        )
    )

    if dump_dir is not None:
        try:
            report.dumped = await dump(client, dump_dir, version, report.warnings)
        except OmvTransportError as exc:
            checks.append(Check("dump", False, str(exc), _STEP1))
    return report


# --- the dump --------------------------------------------------------------------------------------


async def dump(client: OmvClient, directory: Path, version: str, warnings: list[str]) -> list[str]:
    """Call everything in ``DUMP_CALLS`` and write each answer, scrubbed, as a fixture file under
    ``directory/omv<major>/``. An OMV error is recorded too, as ``<Service>.<method>.error.json``: the "not found"
    answer for a plugin that is not installed is exactly what a test needs. Returns the paths written."""
    from .client import parse_major

    major = parse_major(version)
    out_dir = directory / (f"omv{major}" if major is not None else "omv-unknown")
    recorded: list[tuple[str, str, bool, Any]] = []  # service, method, is_error, document
    pending = [(service, method, params) for service, method, params in DUMP_CALLS]
    seen: set[tuple[str, str]] = set()
    while pending:
        service, method, params = pending.pop(0)
        # A probe of a method already listed with fuller params would overwrite its file with less.
        if (service, method) in seen:
            continue
        seen.add((service, method))
        try:
            result = await client.call(service, method, params)
        except OmvRpcError as exc:
            error = {"code": exc.code, "message": exc.omv_message or str(exc), "trace": ""}
            recorded.append((service, method, True, {"response": None, "error": error}))
        except OmvTransportError:
            raise
        except OmvError as exc:
            warnings.append(f"{service}.{method} was not recorded: {exc}")
        else:
            recorded.append((service, method, False, result))
            if (service, method) == ("Smart", "getList") and (disk := _smart_disk(result)) is not None:
                pending += [("Smart", detail, {"devicefile": disk}) for detail in DUMP_DISK_CALLS]

    scrubber = Scrubber()  # one for the whole dump: the same address gets the same placeholder in every file
    for *_, document in recorded:
        scrubber.learn(document)
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    source = (
        f"Recorded by `mcp-server-omv doctor --dump` from OMV {scrubber.text(version)} on "
        f"{datetime.now(UTC).date().isoformat()}; addresses, serial numbers, keys, and e-mail addresses scrubbed."
    )
    for service, method, is_error, document in recorded:
        body = scrubber.scrub(document)
        # The fixture format (tests/fixtures/README.md): an object result sits beside _source, anything else is _result.
        doc = {"_source": source, **body} if isinstance(body, dict) else {"_source": source, "_result": body}
        path = out_dir / f"{service}.{method}{'.error' if is_error else ''}.json"
        path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        written.append(str(path))
    return written


def _smart_disk(result: Any) -> str | None:
    """The device file to read SMART detail from: a healthy disk's if there is one, else the first listed."""
    data = result.get("data") if isinstance(result, dict) else None
    rows = [row for row in data if isinstance(row, dict) and row.get("devicefile")] if isinstance(data, list) else []
    for row in sorted(rows, key=lambda row: row.get("overallstatus") != "GOOD"):
        return str(row["devicefile"])
    return None


# --- check: one line ---------------------------------------------------------------------------
async def run_check(client: OmvClient) -> tuple[bool, str]:
    """First contact in one line: can this server run omv-rpc on the NAS, and what is the NAS?"""
    if not client.settings.configured:
        return False, str(transport_error(Failure.NOT_CONFIGURED))
    try:
        caps = await client.capabilities(refresh=True)
    except OmvError as exc:
        return False, f"{exc} Run `mcp-server-omv doctor` to check each layer."
    present = [name for name, here in caps.services.items() if here]
    absent = [name for name, here in caps.services.items() if not here]
    line = f"OMV {caps.version or 'of an unreadable version'}"
    if caps.omv_major is not None:
        line += f" (major {caps.omv_major})"
    line += f"; services present: {', '.join(present) or 'none'}"
    if absent:
        line += f"; absent: {', '.join(absent)}"
    if not caps.supported:
        line += ". This major is not 7 or 8; reads may work, but it is untested"
    return True, line


# --- output ---------------------------------------------------------------------------------------
def render(report: Report, verbose: bool = False) -> str:
    lines: list[str] = []
    for c in report.checks:
        lines.append(f"{'OK  ' if c.ok else 'FAIL'} {c.step:<16} {c.detail}")
        if c.hint:
            lines.append(f"     -> {c.hint}")
    lines += [f"WARN {w}" for w in report.warnings]
    lines += [f"dumped {path}" for path in report.dumped]
    lines += doctor_lines(report.unverified_assumptions, report.contradicted_assumptions, verbose)
    lines.append("All checks passed." if report.ok else "Some checks failed; see the -> hints above.")
    return redact("\n".join(lines))


def to_json(report: Report) -> str:
    doc = asdict(report)
    doc["ok"] = report.ok
    doc["assumptions"] = doctor_summary(ASSUMPTIONS)
    return redact(json.dumps(doc, indent=1))
