"""Value checks shared by the curated write tools (``toolsets/shares.py``) and the call policy's screen of ``omv_rpc``
writes (``policy.py``, rule 8), so both apply one rule and neither keeps a copy.

Each check raises ``OmvError`` with one sentence that names the field it was given, so the curated tools name their
argument (``relative_path``) and the policy names OMV's field (``reldirpath``). The policy turns the error into a
refusal; nothing here talks to the NAS.
"""

from __future__ import annotations

import ipaddress
import re
from typing import Any

from .errors import OmvError

__all__ = [
    "NEW_UUID",
    "NFS_OPTIONS",
    "PATH_MAX",
    "UUID",
    "control_text",
    "nfs_client",
    "nfs_options",
    "relative_path",
    "smb_hosts",
]

NEW_UUID = "fa4b1c66-ef79-11e5-87a0-0002b3a176b4"  # ASSUMPTION O-SHARE-SET: the uuid OMV reads as "a new object"
UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", re.ASCII)
PATH_MAX = 255

_PATH_PART = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,127}", re.ASCII)
_HOST_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
_HOSTNAME = re.compile(rf"(?=.{{1,253}}$){_HOST_LABEL}(?:\.{_HOST_LABEL})*", re.ASCII)
_IPISH = re.compile(r"[0-9a-fA-F:.]+(?:/[0-9]{1,3})?", re.ASCII)
_HOST_SEPARATORS = re.compile(r"[ ,]+")
_SMB_HOST_KEYWORDS = frozenset({"ALL", "EXCEPT", "LOCAL", "FAIL"})  # hosts_access(5) words Samba reads as operators
_MAX_DEPTH = 32  # as policy._MAX_DEPTH; deeper params are refused before this is asked


def relative_path(path: str, field: str = "relative_path") -> str:
    """A directory under a filesystem's mount point: relative, no ``..``, no empty component, and directory names of
    letters, digits, ``.``, ``-``, and ``_``. Returns it with one trailing ``/``."""
    if path.startswith("/"):
        raise OmvError(f"{field} must be relative to the filesystem: it cannot start with '/'.")
    parts = path.rstrip("/").split("/")
    if ".." in parts:
        raise OmvError(f"{field} cannot contain '..': it must stay inside the filesystem.")
    if len(path) > PATH_MAX or not all(_PATH_PART.fullmatch(part) for part in parts):
        raise OmvError(
            f"{field} must be directory names of letters, digits, '.', '-', and '_' separated by '/', such as "
            "media/ or video/films/."
        )
    return "/".join(parts) + "/"


def nfs_client(client: str, allow_any: bool) -> str:
    """One host name, one address, or one network in CIDR form; ``*`` only with ``allow_any``. Returns it
    normalized (a lower-case host name, a network as its first address and prefix)."""
    if client == "*":
        if not allow_any:
            raise OmvError("client '*' lets any host mount the share; pass allow_any_client=true if that is intended.")
        return client
    if _IPISH.fullmatch(client) and any(ch in client for ch in ".:"):
        try:
            if "/" in client:
                network = ipaddress.ip_network(client, strict=True)
                if network.prefixlen == network.max_prefixlen:
                    return str(network.network_address)
                return str(network)
            return str(ipaddress.ip_address(client))
        except ValueError:
            if not _HOSTNAME.fullmatch(client):
                raise OmvError(
                    "client is not a valid address or network: a network must be written as its first address and "
                    "prefix, such as 192.0.2.0/24."
                ) from None
    if _HOSTNAME.fullmatch(client) and not client.replace(".", "").isdigit():
        return client.lower()
    raise OmvError(
        "client must be one host name, one address, or one network in CIDR form (such as 192.0.2.0/24), with no "
        "spaces, options, or wildcards."
    )


def nfs_options(read_only: bool, insecure: bool) -> str:
    """NFS.setShare's ``options``: ro or rw, then insecure only when asked. Nothing else."""
    # ASSUMPTION O-NFS-SET: OMV writes ``options`` into /etc/exports as given, comma-separated, before extraoptions.
    # insecure stays here, not in extraoptions: OMV's exports template also turns its NFSv4 pseudo-root insecure for
    # a client whose share has insecure in extraoptions, which is wider than this tool's arguments.
    return ",".join(["ro" if read_only else "rw", *(["insecure"] if insecure else [])])


# Every ``options`` value omv_create_nfs_share can send: the curated vocabulary, which omv_rpc is held to as well.
NFS_OPTIONS = frozenset(nfs_options(read_only, insecure) for read_only in (True, False) for insecure in (True, False))


def smb_hosts(value: str, field: str) -> str:
    """Samba's ``hosts allow`` or ``hosts deny``: empty, or host names, addresses, and CIDR networks (each one as
    ``nfs_client`` accepts it, never ``*``) separated by spaces or commas. Samba's other forms (``EXCEPT``, ``ALL``,
    a partial address, a netmask) are refused rather than parsed."""
    words = [word for word in _HOST_SEPARATORS.split(value) if word]
    try:
        for word in words:
            if word.upper() in _SMB_HOST_KEYWORDS:
                raise OmvError(word)
            nfs_client(word, allow_any=False)
    except OmvError:
        raise OmvError(
            f"{field} must be empty, or host names, addresses, or networks in CIDR form (such as 192.0.2.0/24) "
            "separated by spaces or commas."
        ) from None
    return value


def control_text(value: Any, depth: int = 0) -> bool:
    """Whether any string in ``value``, a key or a value at any depth, holds a control character: below U+0020, or
    U+007F. Params nested deeper than the policy walks count as holding one."""
    if depth > _MAX_DEPTH:
        return True
    if isinstance(value, str):
        return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value)
    if isinstance(value, dict):
        return any(control_text(key, depth + 1) or control_text(child, depth + 1) for key, child in value.items())
    if isinstance(value, list):
        return any(control_text(child, depth + 1) for child in value)
    return False
