"""Every OpenMediaVault behavior this server relies on that has not been checked on a real NAS.

Why a registry instead of comments: a comment saying "unverified" is easy to miss and never goes away.
Here each assumption has an id (``O-...``) that:
  - code cites next to where it depends on it (``# ASSUMPTION O-RPC-CLI``),
  - a test cites to document it,
  - README's verification table lists with its confidence and status,
  - HARDWARE_VALIDATION.md cites in the step that confirms it.

tests/test_assumptions.py fails if the three drift apart. "Verified in the OMV source" is not "verified on
hardware": confidence says how sure the claim is from its source, status says whether a real NAS has
confirmed it.

To record a hardware result, change ``status`` to "hardware-verified" (or "hardware-contradicted", with what
you saw in ``note``) and commit it.

Each task adds its ``Assumption(...)`` entries at the end of the tuple, one entry after another, without
touching anyone else's. Only the list is about OMV. The record (``Assumption``), its statuses, and the queries
come from the shared ``registry.py``.

Confidence is about the *claim*, judged from its source:
  high   - read directly in the OMV code that implements it
  medium - read in source, but depends on settings, timing, or versions we cannot see
  low    - our own guess
"""

from __future__ import annotations

from collections.abc import Iterable

from .registry import Assumption, by_id, doctor_lines
from .registry import contradicted as _contradicted
from .registry import unverified as _unverified

__all__ = ["ASSUMPTIONS", "BY_ID", "Assumption", "contradicted", "doctor_lines", "unverified"]

ASSUMPTIONS: tuple[Assumption, ...] = (
    # Append new Assumption(...) entries below this line, in the order of the plan's tasks.
    Assumption(
        "O-RPC-CLI",
        "`/usr/sbin/omv-rpc -u admin <service> <method> <json params>` makes one RPC call in the admin context. On "
        "success it exits 0 and prints only the JSON result on stdout (`null` for a method that returns nothing, "
        "such as System.noop); on an RPC error it exits 1 and prints the error on stderr.",
        "openmediavault source, usr/sbin/omv-rpc (7.x at 7.7.24 and master at 8.8.1), as read for docs/plans/v1.md "
        "section 2",
        "medium",
    ),
    Assumption(
        "O-RPC-ERROR",
        'The error omv-rpc prints on stderr is one JSON object, {"response":null,"error":{"code":N,"message":"...",'
        '"trace":"..."}}, with an integer code, a message a person can read, and the PHP trace in its own field.',
        "openmediavault source, omv-rpc's error handler and the RPC exception serialization (7.x and master); "
        "docs/plans/v1.md section 3 notes it is unverified that the exact text reaches stderr",
        "medium",
    ),
    Assumption(
        "O-SUDO",
        "A non-root account with a NOPASSWD sudoers entry for `/usr/sbin/omv-rpc` can run `sudo -n /usr/sbin/omv-rpc "
        "...` over a non-interactive SSH session with no TTY. Without that entry, `sudo -n` exits 1 with a line "
        "starting `sudo: ` on stderr instead of prompting.",
        "sudo(8) and sudoers(5) for -n; the account setup in docs/plans/v1.md section 4. Depends on the NAS's sudoers "
        "defaults (requiretty, secure_path), which this server cannot see",
        "medium",
    ),
    Assumption(
        "O-INFO-FIELDS",
        "`System.getInformation` (no params, admin context) returns an object with `hostname`, `version`, `uptime` "
        "(seconds), `loadAverage` (an object with `1min`, `5min`, and `15min`), `memTotal`, `memFree`, `memUsed`, and "
        "`memAvailable` (bytes), `configDirty` (bool), `dirtyModules` (list of module names), `rebootRequired` "
        "(bool), and `availablePkgUpdates` (a count). omv_get_status reads each defensively and leaves out what is "
        "missing or the wrong type.",
        "openmediavault source, rpc/system.inc getInformation (7.x at 7.7.24 and master at 8.8.1), as read for "
        "docs/plans/v1.md section 3; the value types and the loadAverage layout are from memory of the web interface's "
        "dashboard, not checked",
        "medium",
    ),
    Assumption(
        "O-VERSION-STRING",
        "`System.getInformation`'s `version` starts with the major and a dot, as in `7.7.24-7 (Sandworm)` or "
        "`8.8.1-1 (Synchrony)`, so the major is the digits before the first dot. A version that does not parse is "
        "reported as unsupported, and reads still work.",
        "openmediavault source, the version the web interface shows, as read for docs/plans/v1.md section 3",
        "medium",
    ),
    Assumption(
        "O-PLUGIN-LIST",
        "`Plugin.enumeratePlugins` (no params) returns a list of plugin packages (or the same list under `data`), "
        "each with a `name` (such as `openmediavault-md`) and an `installed` flag that is true when it is installed. "
        "MdMgmt is provided by `openmediavault-md` on both OMV 7 and 8, so that plugin being absent means the service "
        "is absent. A list in another shape is read as unknown, and the plugin services are probed instead.",
        "openmediavault source, rpc/plugin.inc (7.x and master) and the plugin packaging, as read for "
        "docs/plans/v1.md sections 3 and 6; the field names are not checked",
        "medium",
    ),
    Assumption(
        "O-404-MISSING",
        "A call to a service or method that does not exist makes omv-rpc exit 1 with an error whose `code` is 404, "
        "and any other answer from a service (a result, or an error with another code) means the service is there. "
        "The optional-service probes (SMB.getSettings, NFS.getSettings, Rsyncd.getSettings, Smart.getList, "
        "Apt.enumerateUpgraded, MdMgmt.enumerateDevices) name methods that exist on the service when it is present.",
        "openmediavault source, the RPC dispatcher's 'RPC service not found' and 'method not found' exceptions "
        "(7.x and master); docs/plans/v1.md section 3 notes it is unverified that the exact text reaches stderr",
        "medium",
    ),
    Assumption(
        "O-SERVICES-STATUS",
        "`Services.getStatus` answers a list of services (an object with `total` and `data`, or a bare list), each "
        "with a `name` (lower case, such as `smb`), a `title`, and boolean `enabled` and `running`; it accepts "
        "`{start: 0, limit: null}`. The settings calls `SSH.get`, `SMB.getSettings`, `NFS.getSettings`, and "
        "`Rsyncd.getSettings` return objects whose keys include the ones omv_list_services shows (`enable`, `port`, "
        "`permitrootlogin`, `passwordauthentication`, and the rest of its per-service allow-list); a key that is "
        "missing is left out, and no other key is ever returned.",
        "openmediavault source, rpc/services.inc and the services' RPC classes (7.x at 7.7.24 and master at 8.8.1), "
        "as read for docs/plans/v1.md section 3, which marks the element fields unverified",
        "medium",
    ),
    Assumption(
        "O-APT-LIST",
        "`Apt.enumerateUpgraded` (no params) answers the upgradable packages as a list (or an object with the list "
        "under `data`), each with a `name` and a `version` (the version an upgrade installs), and perhaps an "
        "`installedversion`. The list is as of the last package index refresh, and omv_list_updates leaves out a "
        "version that is missing.",
        "openmediavault source, rpc/apt.inc (7.x at 7.7.24 and master at 8.8.1), as read for docs/plans/v1.md "
        "section 3, which marks the element fields unverified",
        "low",
    ),
    Assumption(
        "O-SHARE-FIELDS",
        "`ShareMgmt.getList` (paged, `{total, data}`) returns one object per shared folder with `uuid`, `name`, "
        "`reldirpath`, `comment`, `mntentref`, and the fields the list call adds: `device` (the device file), "
        "`absdirpath`, and `_used` (a boolean). `ShareMgmt.getCandidates` (no params) returns the mounted filesystems "
        "a folder can be created on as `[{uuid, description}]`, where `uuid` is the `mntentref` and the description "
        "starts with the filesystem's label and names its device file after it, as `label [/dev/sdb1, ...]`.",
        "openmediavault source, rpc/sharemgmt.inc (7.x at 7.7.24 and master at 8.8.1), as read for docs/plans/v1.md "
        "section 3; the added list fields and the description's wording are read from the web interface's columns, "
        "not checked against a running NAS",
        "medium",
    ),
    Assumption(
        "O-SMB-LIST",
        "`SMB.getShareList` (paged, `{total, data}`) returns one object per SMB share with `uuid`, `enable`, "
        "`sharedfolderref` (a shared folder's uuid), `sharedfoldername`, `comment`, `guest` (`no`, `allow`, or "
        "`only`), `readonly`, `browseable`, `recyclebin`, `hostsallow`, and `hostsdeny`, with booleans as JSON "
        "booleans. `SMB.getSettings` has a boolean `enable` that says whether the SMB service is switched on.",
        "openmediavault source, rpc/smb.inc and the SMB share model (7.x and master); field names as in "
        "`SMB.setShare` (docs/plans/v1.md section 3), `sharedfoldername` from the list columns, not checked",
        "medium",
    ),
    Assumption(
        "O-NFS-LIST",
        "`NFS.getShareList` (paged, `{total, data}`) returns one object per NFS share with `uuid`, "
        "`sharedfolderref` (a shared folder's uuid), `sharedfoldername`, `mntentref`, `client`, `options`, "
        "`extraoptions`, and `comment`. `NFS.getSettings` has a boolean `enable` that says whether the NFS service "
        "is switched on. A shared folder may have several NFS shares, one per client.",
        "openmediavault source, rpc/nfs.inc and the NFS share model (7.x and master); field names as in "
        "`NFS.setShare` (docs/plans/v1.md section 3), `sharedfoldername` from the list columns, not checked",
        "medium",
    ),
)

# by_id, not a dict comprehension: a repeated id fails at import instead of silently dropping an entry.
BY_ID = by_id(ASSUMPTIONS)


# The shared queries take the list as an argument (they serve every sibling); these default it to ours.
def unverified(assumptions: Iterable[Assumption] = ASSUMPTIONS) -> list[Assumption]:
    """Still ``simulator-only``. A contradicted assumption was checked, so it isn't counted here."""
    return _unverified(assumptions)


def contradicted(assumptions: Iterable[Assumption] = ASSUMPTIONS) -> list[Assumption]:
    """Seen wrong on hardware (``hardware-contradicted``); the code was changed to stop relying on them."""
    return _contradicted(assumptions)
