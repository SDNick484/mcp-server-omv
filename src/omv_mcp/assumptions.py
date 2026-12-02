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
        note=("The checklist step needs one upgradable package to see the entry fields; with none, it is unconfirmed."),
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
        note=("The checklist step needs the NFS plugin and one export; without them it confirms only the absent case."),
    ),
    Assumption(
        "O-DISK-FIELDS",
        "`DiskMgmt.enumerateDevices` (no params) answers with a list (or the same under `data`) of the NAS's disks, "
        "each an object with `devicefile` (such as `/dev/sda`), `canonicaldevicefile`, `devicename`, `vendor`, "
        "`model`, `serialnumber`, `size` (bytes, as a number or a digit string), `israid`, `isroot`, and "
        "`isreadonly`. omv_list_disks and omv_get_disk_health read each defensively and leave out what is missing.",
        "openmediavault source, rpc/diskmgmt.inc (7.x at 7.7.24 and master at 8.8.1), as read for docs/plans/v1.md "
        "section 3; the field names are from memory of the web interface's disk page, not checked",
        "low",
    ),
    Assumption(
        "O-SMART-FIELDS",
        "`Smart.getList` rows carry `devicefile`, `canonicaldevicefile`, `devicemodel`, `serialnumber`, "
        "`temperature` (degrees Celsius), `overallstatus` (`GOOD` when healthy), and `monitor` (bool). With "
        "`{devicefile}`, `Smart.getInformation` answers with an object of identity fields or with text, "
        "`Smart.getAttributes` with rows of `id`, `attrname`, `value`, `worst`, `treshold` (OMV's spelling), "
        "`whenfailed` (`-` when fine), and `rawvalue`, and `Smart.getSelfTestLogs` with rows of `num`, "
        "`description`, `status` (`Completed without error` when it passed), `remaining`, `lifetime`, and "
        "`lbaoffirsterror`. omv_get_disk_health reads each defensively and notes a part that cannot be read.",
        "openmediavault source, rpc/smart.inc (7.x and master), as read for docs/plans/v1.md section 3, which "
        "names the methods and their `{devicefile}` parameter; the field names and the shape of getInformation "
        "are not checked",
        "low",
    ),
    Assumption(
        "O-FS-FIELDS",
        "`FileSystemMgmt.enumerateFilesystems` (no params) answers with a list of filesystems, each with `devicefile`, "
        "`parentdevicefile` (the disk), `uuid`, `label`, `type`, `mounted` (bool), `mountpoint`, `size`, `used`, and "
        "`available` (bytes, as numbers or digit strings; `-1` or absent when not mounted), `percentage`, and "
        "`propreadonly`. An external drive's filesystem is in this list with its usage.",
        "openmediavault source, rpc/filesystemmgmt.inc (7.x at 7.7.24 and master at 8.8.1), as read for "
        "docs/plans/v1.md section 3, which lists the fields; the value types and the unmounted case are not checked",
        "medium",
    ),
    Assumption(
        "O-MD-PLUGIN",
        "`MdMgmt.enumerateDevices` (no params), from `openmediavault-md`, answers with a list of the RAID arrays, "
        "each with `devicefile` (such as `/dev/md0`), `name`, `level`, `size` (bytes), `state` (such as `clean` or "
        "`active, degraded`), and `devices` (the member device files, or objects with `devicefile` and `state`). "
        "The service is absent, and omv_list_raid_arrays says so without calling it, exactly when the plugin is "
        "not installed.",
        "openmediavault-md source, rpc/mdmgmt.inc (7.x and master), as read for docs/plans/v1.md section 3; the "
        "field names, and whether `devices` holds names or objects, are not checked",
        "medium",
        note=(
            "The checklist step confirms the array fields only with the md plugin and an array; without it, "
            "only the 404 and the absent case."
        ),
    ),
    Assumption(
        "O-BG-FILENAME",
        "A background RPC (Apt.update, Smart.executeScheduledTest, Config.applyChangesBg) answers at once with a bare "
        "JSON string, the path of the job's status file, and that path matches `/tmp/bgstatus` followed by letters "
        "and digits. Any other answer is refused and never followed or shown.",
        "openmediavault source, the background process helper in the RPC service base class (7.x and master), as "
        "read for docs/plans/v1.md section 3; the exact suffix alphabet comes from PHP's tempnam and is not checked",
        "medium",
    ),
    Assumption(
        "O-EXEC-OUTPUT",
        "`Exec.getOutput {filename, pos}` returns `{filename, pos, output, running}`: `output` is what the job printed "
        "from byte `pos` on, `pos` is the new position, and `running` is false once the job has ended. A job that "
        "ended with an error makes `getOutput` fail with an RPC error whose message carries the job's error, instead "
        "of returning `running: false`.",
        "openmediavault source, rpc/exec.inc getOutput (7.x and master), as read for docs/plans/v1.md section 3",
        "medium",
    ),
    Assumption(
        "O-EXEC-DELETES",
        "`Exec.getOutput` (and `Exec.isRunning`) delete the status file in the same call that first reports the job "
        "has ended, so one reader must take everything: this server polls only `getOutput`, never `isRunning`, and "
        "keeps the output it has read.",
        "openmediavault source, rpc/exec.inc (7.x and master), as read for docs/plans/v1.md section 3",
        "medium",
    ),
    Assumption(
        "O-EXEC-STOP",
        "`Exec.stop {filename}` sends the running job SIGTERM and returns nothing, and a stopped job's status file can "
        "still be read once with `Exec.getOutput` for the rest of its output (that read may fail; it is best effort).",
        "openmediavault source, rpc/exec.inc stop (7.x and master), as read for docs/plans/v1.md section 3; what a "
        "read after stop returns is our guess",
        "low",
        note=(
            "The checklist step stops a job by hand and through omv_stop_job; record what the read after the stop "
            "returned either way, since that part is our guess."
        ),
    ),
    Assumption(
        "O-APT-UPDATE",
        "`Apt.update` (no params) refreshes the package index (`apt-get update`) as a background job and changes no "
        "configuration, so it is safe with writes off. It refuses with an RPC error while the `apt` module has "
        "unapplied changes.",
        "openmediavault source, rpc/apt.inc update (7.x and master), as read for docs/plans/v1.md section 3",
        "medium",
    ),
    Assumption(
        "O-SMART-EXECUTE",
        "`Smart.getScheduleList {start, limit}` returns `{total, data}` with one row per scheduled self-test, each "
        "with a `uuid`, the disk's `devicefile` (a `/dev/...` path whose last part names the disk), and `type` `S`, "
        "`L`, `C`, or `O` (short, long, conveyance, offline). `Smart.executeScheduledTest {uuid}` runs that test now "
        "as a background job, whether or not its schedule is enabled. There is no call that runs a test without a "
        "schedule.",
        "openmediavault source, rpc/smart.inc getScheduleList and executeScheduledTest (7.x and master), as read for "
        "docs/plans/v1.md section 3; the field names and the type letters are not checked",
        "medium",
        note=("The checklist step needs a scheduled SMART self-test on the NAS; without one it cannot confirm this."),
    ),
    Assumption(
        "O-SECRET-KEYS",
        "OMV names every secret field in an RPC result `password`, `passwd`, `pass`, `secret`, `psk`, `wpapsk`, "
        "`bindpw`, `privatekey`, `token`, or `apikey`, or with a key ending in `password` or `secret`, so the "
        "client's redactor catches it. The reads the policy denies as sensitive for that reason (`LogFile.getList`, "
        "`Rsync.get` and `getList`, `Rsyncd.getModule` and `getModuleList`, `Network.getWirelessIface`, "
        "`enumerateConfiguredDevices`, and `getInterfaceList`) do return secrets or log lines.",
        "memory of the OMV source and its plugins (issue #27), not re-read; denying those reads is safe whether or "
        "not they return secrets, but a secret under another key name would pass the redactor",
        "low",
        note=(
            "The checklist step reads the key names by hand and needs an rsync job, an rsync server module with a "
            "user, or a wireless interface on the NAS; with none of them this stays unconfirmed."
        ),
    ),
    Assumption(
        "O-SHARE-SET",
        "`ShareMgmt.set {uuid, name, reldirpath, comment, mntentref, mode}` creates a shared folder when `uuid` is "
        "`fa4b1c66-ef79-11e5-87a0-0002b3a176b4` (OMV's uuid for a new object); `mntentref` is the `uuid` of a "
        "`ShareMgmt.getCandidates` entry, `reldirpath` is relative to that filesystem's mount point, and `mode` is "
        "one of `700`, `750`, `755`, `770`, `775` (the web interface's default), or `777`. OMV creates the directory "
        "on disk during the call, before any apply. It refuses a name that is already taken.",
        "openmediavault source, rpc/sharemgmt.inc set and the shared folder form (7.x at 7.7.24 and master at "
        "8.8.1), as read for docs/plans/v1.md section 3; the list of modes is from the web interface's form",
        "medium",
    ),
    Assumption(
        "O-SMB-SET-DEFAULTS",
        "`SMB.setShare` requires every field in this server's SMB defaults table (README, 'SMB share defaults') "
        "plus `uuid`, `sharedfolderref`, `comment`, `guest`, `readonly`, and `browseable`, and accepts a new share "
        "with the new-object uuid. Each fixed value means what the table says (for example `inheritacls` true makes "
        "new files inherit the folder's ACLs) and none of them opens the share wider than the tool's arguments do. "
        "An empty `extraoptions` adds nothing to the share's section of smb.conf.",
        "openmediavault source, rpc/smb.inc setShare and its schema (7.x and master), as read for docs/plans/v1.md "
        "section 3; the meaning of each default is from the web interface's share form, not checked",
        "medium",
    ),
    Assumption(
        "O-NFS-SET",
        "`NFS.setShare {uuid, sharedfolderref, mntentref, client, options, extraoptions, comment}` with the new-object "
        "uuid as both `uuid` and `mntentref` creates an NFS share: OMV makes the bind mount under its export "
        "directory itself and fills `mntentref` in. `options` is written into /etc/exports as given (a "
        "comma-separated list such as `subtree_check,insecure,ro`), and `client` takes one host name, address, or "
        "CIDR network.",
        "openmediavault source, rpc/nfs.inc setShare (7.x and master), as read for docs/plans/v1.md section 3; that "
        "a new share's mntentref is the new-object uuid is read from the web interface's form, not checked",
        "low",
        note=(
            "The checklist step needs the NFS plugin; without it the NFS line of its script is refused and this stays "
            "unconfirmed."
        ),
    ),
    Assumption(
        "O-DIRTY-MODULES",
        "`System.getInformation`'s `configDirty` is true while configuration changes are staged and not applied, "
        "and `dirtyModules` lists the modules they touch (short names such as `samba`, `nfs`, or `sharedfolders`); "
        "both are cleared by an apply or a revert. There is no `Config.getDirty`, and `Config.isDirty` is not used "
        "(the policy refuses every `Config` read).",
        "openmediavault source, rpc/system.inc getInformation and the dirty-modules file the engine keeps (7.x and "
        "master), as read for docs/plans/v1.md section 3",
        "medium",
    ),
    Assumption(
        "O-APPLY",
        "`Config.applyChangesBg {modules: [], force: false}` applies every dirty module as a background job and "
        "answers with its status file; the job ends `running: false` when the apply worked and fails through "
        "`Exec.getOutput` with an RPC error carrying OMV's message when a module failed to apply, in which case the "
        "modules that were not applied stay dirty. A successful apply clears `dirtyModules`.",
        "openmediavault source, rpc/config.inc applyChanges and applyChangesBg (7.x and master), as read for "
        "docs/plans/v1.md section 3; what stays dirty after a failure is not checked",
        "medium",
    ),
    Assumption(
        "O-REVERT",
        "`Config.revertChanges {}` (no filename) restores the configuration as it was at the last apply and clears "
        "the dirty modules, synchronously. It does not remove directories a shared folder creation already made on "
        "disk.",
        "openmediavault source, rpc/config.inc revertChanges (7.x and master), as read for docs/plans/v1.md section 3; "
        "that the filename may be left out, and what happens to created directories, are not checked",
        "medium",
    ),
    Assumption(
        "O-SET-MARKS-DIRTY",
        "`ShareMgmt.set`, `SMB.setShare`, and `NFS.setShare` only stage: each writes the configuration database and "
        "marks its modules dirty, and none of them rewrites a service's configuration or restarts it until the "
        "changes are applied.",
        "openmediavault source, the RPC set methods and the module dirty marks (7.x and master), as read for "
        "docs/plans/v1.md section 5; that no set call applies by itself is not checked",
        "medium",
    ),
    Assumption(
        "O-CATALOG",
        "The method catalog in catalog.py (served by omv_list_methods) names methods that exist under those exact "
        "names on OMV 7 and 8, with EnvVars, System.getCpuGovernors, and MdMgmt.setSyncAction on 8 only. It is "
        "hand-compiled from the OMV source listing in docs/plans/v1.md; it is not a live listing. Lines marked "
        "`memory` were added from memory of the same source and are the least certain. The catalog never decides "
        "what omv_rpc may call; the call policy does.",
        "hand-compiled from the OMV source listing in docs/plans/v1.md sections 3 and 4 (openmediavault 7.x at "
        "7.7.24 and master at 8.8.1), plus methods of the same services from memory of that source; not a live "
        "listing and not generated from a NAS",
        "low",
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
