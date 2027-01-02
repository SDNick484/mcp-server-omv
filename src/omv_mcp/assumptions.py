"""Every OpenMediaVault behavior this server relies on, and whether a real NAS has confirmed it.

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

Hardware run 1, which every note below cites as "Hardware run 1": 2026-12-01 and 2026-12-02, one OpenMediaVault
NAS running as a virtual machine with QEMU virtual disks (so no SMART data) and without the md plugin. Steps 1 to
9 of HARDWARE_VALIDATION.md ran on OMV 8.2.7-1. Its owner upgraded it to 8.8.1-1 before steps 10 and 11, and the
method listing of step 6 and the job checks of step 8 were run again on 8.8.1-1, which each note says. The server
under test was commit 5837bd0, two merges behind main; the later changes (the default port, one error sentence)
touch nothing observed. Everything was driven from an Alpine app host as the service account (ssh and sudo to
omv-rpc) with this repository's command line, the server in process, and scripts that print field shapes and
never values; writes were on only inline for step 7. A person compared the web UI only where a note says so.
Nothing was recorded as a fixture (HARDWARE_VALIDATION.md, "Replacing the hand-built fixtures", says why).

A ``hardware-contradicted`` entry says what the NAS did and names the issue that changes the code. The run did
not change code (the fixes are those issues), so the code still relies on those claims until they land.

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
        "such as Exec.stop; System.noop answers a JSON string); on an RPC error it exits 1 and prints the error on "
        "stderr.",
        "openmediavault source, usr/sbin/omv-rpc (7.x at 7.7.24 and master at 8.8.1), as read for docs/plans/v1.md "
        "section 2",
        "medium",
        status="hardware-verified",
        note=(
            "Hardware run 1, steps 1 and 8. Corrected: the claim named System.noop as the method that prints "
            "null. On this NAS System.noop prints a JSON string (a quote), and Exec.stop printed null, so the "
            "null clause holds with that example. Exit 0 with only the JSON result on stdout, and exit 1 with "
            "the error JSON on stderr, were seen by hand over ssh as the service account and through the "
            "server's runner. The System.noop fixture now holds a string; the stub still answers null for a "
            "method that returns nothing. Not seen: another OMV major."
        ),
    ),
    Assumption(
        "O-RPC-ERROR",
        'The error omv-rpc prints on stderr is one JSON object, {"response":null,"error":{"code":N,"message":"...",'
        '"trace":"..."}}, with an integer code, a message a person can read, and the PHP trace in its own field.',
        "openmediavault source, omv-rpc's error handler and the RPC exception serialization (7.x and master); "
        "docs/plans/v1.md section 3 notes it is unverified that the exact text reaches stderr",
        "medium",
        status="hardware-verified",
        note=(
            "Hardware run 1, steps 1, 2, 5, 7, and 8. Every error seen (an unknown service, an unknown "
            "method, a validation refusal from NFS.setShare, a failed job read through Exec.getOutput) was "
            "one JSON object on stderr with response null and an error holding code, message, and trace, the "
            "trace in its own field (about 600 characters). The code was an integer, but always 0 whatever "
            "the error (see O-404-MISSING)."
        ),
    ),
    Assumption(
        "O-SUDO",
        "A non-root account with a NOPASSWD sudoers entry for `/usr/sbin/omv-rpc` can run `sudo -n /usr/sbin/omv-rpc "
        "...` over a non-interactive SSH session with no TTY. Without that entry, `sudo -n` exits 1 with a line "
        "starting `sudo: ` on stderr instead of prompting.",
        "sudo(8) and sudoers(5) for -n; the account setup in docs/plans/v1.md section 4. Depends on the NAS's sudoers "
        "defaults (requiretty, secure_path), which this server cannot see",
        "medium",
        status="hardware-verified",
        note=(
            "Hardware run 1, step 1. As the service account, over a non-interactive ssh session with no TTY, "
            "`sudo -n /usr/sbin/omv-rpc` ran every call of the run, and `sudo -n /bin/true` (a command with "
            "no sudoers entry) exited 1 with `sudo: a password is required` and did not prompt. The refused "
            "command was /bin/true, not omv-rpc with its entry removed. Not seen: a NAS whose sudoers sets "
            "requiretty."
        ),
    ),
    Assumption(
        "O-INFO-FIELDS",
        "`System.getInformation` (no params, admin context) returns an object with `hostname`, `version`, `uptime` "
        "(seconds, a float on 8.2.7), `loadAverage` (an object with `1min`, `5min`, and `15min`), `memTotal`, "
        "`memFree`, `memUsed`, and `memAvailable` (bytes, digit strings on 8.2.7), `configDirty` (bool), "
        "`dirtyModules` (`[]` when nothing is pending, and an object mapping each dirty module's name to a "
        "description, some empty, when something is), `rebootRequired` (bool), and `availablePkgUpdates` (a count). "
        "omv_get_status reads each defensively and leaves out what is missing or the wrong type.",
        "openmediavault source, rpc/system.inc getInformation (7.x at 7.7.24 and master at 8.8.1), as read for "
        "docs/plans/v1.md section 3, which led to the first claim (`dirtyModules` a list of names); the value types "
        "and the `dirtyModules` shape corrected to what hardware run 1 saw",
        "medium",
        status="hardware-verified",
        note=(
            "Hardware run 1, steps 2, 6, and 7, on 8.2.7. Corrected: the claim said `dirtyModules` is a list of "
            "names. Every claimed field was present; the memory fields are digit strings and `uptime` is a "
            "float, which the tool reads defensively. `dirtyModules` was [] when nothing was pending and an "
            "object of module name to description (some empty) when something was: `avahi` and `samba` after "
            "a change in the web UI (step 6), and `avahi`, `samba`, `sharedfolders`, and `systemd` after this "
            "server staged a shared folder and an SMB share (step 7.5). Issue #37 then changed the code to fit: "
            "client.dirty_modules reads the names from a list or from the object's keys (never a description), "
            "for changes.py, status.py, and rpc.py, and the omv8 fixture is dirty in that shape. That code has "
            "not been re-run on a NAS (HARDWARE_VALIDATION.md steps 2 and 7). Not seen: OMV 7."
        ),
    ),
    Assumption(
        "O-VERSION-STRING",
        "`System.getInformation`'s `version` starts with the major and a dot, as in `7.7.24-7 (Sandworm)` or "
        "`8.8.1-1 (Synchrony)`, so the major is the digits before the first dot. A version that does not parse is "
        "reported as unsupported, and reads still work.",
        "openmediavault source, the version the web interface shows, as read for docs/plans/v1.md section 3",
        "medium",
        status="hardware-verified",
        note=(
            "Hardware run 1, steps 2, 10, and 11. Seen `8.2.7-1 (Synchrony)` and, after the owner upgraded "
            "the NAS, `8.8.1-1 (Synchrony)`; check, doctor, omv_get_status, and a remote client all parsed "
            "major 8. Not seen: an OMV 7 NAS, so the 7.x form in the claim is an example that was not seen."
        ),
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
        status="simulator-only",
        note=(
            "Partial. Hardware run 1, step 2: a bare list of rows with `name` and a boolean `installed`; the "
            'md plugin is listed with installed false and MdMgmt is absent, so "plugin absent means service '
            'absent" holds. Not seen: the plugin installed and providing MdMgmt, and a list in another shape. '
            "Needs a NAS with openmediavault-md."
        ),
    ),
    Assumption(
        "O-404-MISSING",
        "A call to a service or method that does not exist makes omv-rpc exit 1 with an error whose `code` is 0, as "
        "for every other OMV error, and whose message is `RPC service '<service>' not found.` or `The method "
        "'<method>' does not exist for the RPC service '<service>'.`, so only the message tells \"not found\" from a "
        "refusal. Any other answer from a service (a result, or any other error) means the service is there. The "
        "optional-service probes (SMB.getSettings, NFS.getSettings, Rsyncd.getSettings, Smart.getList, "
        "Apt.enumerateUpgraded, MdMgmt.enumerateDevices, "
        "MiniDLNA.getSettings) name methods that exist on the service when it is present.",
        "openmediavault source, the RPC dispatcher's 'RPC service not found' and 'method not found' exceptions "
        "(7.x and master), which led to the first claim (code 404); corrected to what hardware run 1 saw",
        "medium",
        status="hardware-verified",
        note=(
            "Hardware run 1, steps 1, 2, and 5, on 8.2.7. Corrected: the claim said the code was 404. A missing "
            "service, a missing method, and the MdMgmt probe on a NAS without the md plugin each exited 1 with "
            "the error JSON, code 0, and the two messages above (`RPC service 'NoSuchService' not found.`, "
            "`The method 'noSuchMethod' does not exist for the RPC service 'System'.`); OMV's validation errors "
            "and a failed job's error were code 0 too, with other messages. The SMB, NFS, Rsyncd, Smart, and Apt "
            "probes answered, so those methods exist. Issue #36 then changed the code to fit: client.py's "
            "is_not_found decides from the message (naming the call's own service and method, ignoring case in "
            "the service name) and still accepts 404, and the probe, the RAID tool, the MdMgmt error fixture, "
            "and the tests use it. That code has not been re-run on a NAS (HARDWARE_VALIDATION.md step 2). "
            "Not seen: OMV 7, and these messages on 8.8.1."
        ),
    ),
    Assumption(
        "O-SERVICES-STATUS",
        "`Services.getStatus` answers a list of services (an object with `total` and `data`, or a bare list), each "
        "with a `name` (OMV's own, not always lower case; SMB is `samba`), a `title`, and boolean `enabled` and "
        "`running`; it accepts `{start: 0, limit: null}`. The settings calls `SSH.get`, `SMB.getSettings`, "
        "`NFS.getSettings`, and "
        "`Rsyncd.getSettings` return objects whose keys include the ones omv_list_services shows (`enable`, `port`, "
        "`permitrootlogin`, `passwordauthentication`, and the rest of its per-service allow-list); a key that is "
        "missing is left out, and no other key is ever returned.",
        "openmediavault source, rpc/services.inc and the services' RPC classes (7.x at 7.7.24 and master at 8.8.1), "
        "as read for docs/plans/v1.md section 3, which marks the element fields unverified and led to the first "
        "claim (lower-case names, SMB as `smb`); corrected to what hardware run 1 saw",
        "medium",
        status="hardware-verified",
        note=(
            "Hardware run 1, step 5, on 8.2.7. Corrected: the claim said the names are lower case and SMB is "
            "`smb`. `Services.getStatus {start: 0, limit: null}` is accepted and answers {total, data} with "
            "`name`, `title`, and boolean `enabled` and `running`; SMB is named `samba`, and the names are not "
            "all lower case (a plugin's service was capitalised). The settings calls SSH.get, "
            "SMB.getSettings, NFS.getSettings, and Rsyncd.getSettings returned the expected keys. Issue #39 "
            "then changed the code to fit: services.py keys SMB's settings on `samba`, takes `smb` (and "
            "`rsync`) as another name for the same service through ALIASES, and still matches ignoring case; "
            "the Services.getStatus fixtures name SMB `samba`. That code has not been re-run on a NAS "
            "(HARDWARE_VALIDATION.md step 5; name=samba was not tried in run 1). Not seen: OMV 7's names."
        ),
    ),
    Assumption(
        "O-APT-LIST",
        "`Apt.enumerateUpgraded` (no params) answers the upgradable packages as a list (or an object with the list "
        "under `data`), each with a `name` and a `version` (the version an upgrade installs), and the installed "
        "version as `oldversion` (or, as the source names it, `installedversion`). The list is as of the last "
        "package index refresh, and omv_list_updates leaves out a version that is missing.",
        "openmediavault source, rpc/apt.inc (7.x at 7.7.24 and master at 8.8.1), as read for docs/plans/v1.md "
        "section 3, which marks the element fields unverified",
        "low",
        status="simulator-only",
        note=(
            "Partial. Hardware run 1, steps 5 and 8. On 8.2.7 a bare list of 155 rows, each with `name` and "
            "`version` (the upgrade target) and no `installedversion`: the installed version arrives as "
            "`oldversion` (for `openmediavault` it matched the NAS's own version string). omv_list_updates now "
            "reads `oldversion`, then `installedversion`, to fill installed_version (issue #43); that code has not "
            "been re-run on a NAS (HARDWARE_VALIDATION.md step 5). The raw list, "
            "omv_list_updates, and omv_get_status agreed on the count. After the step 8 refresh on 8.8.1 the "
            'list stayed at 8 rows, so "as of the last package index refresh" was not seen to change '
            "anything. Needs a refresh that changes the list."
        ),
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
        status="simulator-only",
        note=(
            "Partial. Hardware run 1, step 4. `ShareMgmt.getList` ({total, data}, 5 folders) has every "
            "claimed field with the right types, `device` is the short device name, and each getCandidates "
            "`uuid` equals the `mntentref` of its folders. But getCandidates describes an unlabelled "
            "filesystem starting with its device file (`/dev/sdb1 [EXT4, ...]`), not a label, and every "
            "filesystem here is unlabelled, so the labelled form was not seen; the tool shows the device file "
            "as the label. The list rows also have no `mode` (issue #44); omv_create_shared_folder no longer "
            "compares it. Fixtures recorded since: issue #42."
            " Recorded 2027-01-01 on OMV 8.8.1: 7 folders with every claimed field, and 3 unlabelled candidates "
            "described by device file."
        ),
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
        status="hardware-verified",
        note=(
            "Hardware run 1, steps 4, 5, and 7. `SMB.getShareList` ({total, data}, 3 shares) has every "
            "claimed field with booleans as JSON booleans, and `guest` was `allow` on two shares and `no` on "
            "one (`only` not seen). `SMB.getSettings` has a boolean `enable`, true, and Services.getStatus "
            "(`samba` enabled) agreed; the tool's own listing matched. The list was not compared with the web "
            "UI by a person. Not seen: SMB switched off (the checklist's optional toggle was skipped because "
            "the NAS is in use)."
        ),
    ),
    Assumption(
        "O-NFS-LIST",
        "`NFS.getShareList` (paged, `{total, data}`) returns one object per NFS share with `uuid`, "
        "`sharedfolderref` (a shared folder's uuid), `sharedfoldername`, `mntentref`, `client`, `options`, "
        "`extraoptions`, and `comment`; `options` and `extraoptions` are comma-separated option words, each with an "
        "optional `=value`, and the two together are what the share exports (the list tools show only the known "
        "words in them). `NFS.getSettings` has a boolean `enable` that says whether the NFS service "
        "is switched on. A shared folder may have several NFS shares, one per client.",
        "openmediavault source, rpc/nfs.inc and the NFS share model (7.x and master); field names as in "
        "`NFS.setShare` (docs/plans/v1.md section 3), `sharedfoldername` from the list columns, not checked",
        "medium",
        status="simulator-only",
        note=(
            "Partial. Hardware run 1, step 4. `NFS.getShareList` ({total, data}, 1 export) has every claimed "
            "field, and `NFS.getSettings` has a boolean `enable`, true, which Services.getStatus (`nfs` "
            "enabled) agreed with. Not seen: several exports on one folder (the claim's last sentence) and "
            "NFS switched off. Needs a second export on a folder, which changes the owner's NAS."
            " Recorded 2027-01-01 on OMV 8.8.1: 4 exports with every claimed field, each on a folder of its own, "
            "so several on one folder is still unseen."
        ),
    ),
    Assumption(
        "O-DISK-FIELDS",
        "`DiskMgmt.enumerateDevices` (no params) answers with a list (or the same under `data`) of the NAS's disks, "
        "each an object with `devicefile` (a `/dev/disk/by-id/` path), `canonicaldevicefile` (`/dev/sda`), "
        "`devicename`, `vendor`, "
        "`model`, `serialnumber`, `size` (bytes, as a number or a digit string), `israid`, `isroot`, and "
        "`isreadonly`. omv_list_disks and omv_get_disk_health read each defensively and leave out what is missing.",
        "openmediavault source, rpc/diskmgmt.inc (7.x at 7.7.24 and master at 8.8.1), as read for docs/plans/v1.md "
        "section 3; the field names are from memory of the web interface's disk page, not checked",
        "low",
        status="simulator-only",
        note=(
            "Partial. Hardware run 1, step 3. A bare list of 3 disks with every claimed field and the right "
            "types (`size` a digit string of bytes, `isroot` true only on the system disk). But `devicefile` "
            "is a /dev/disk/by-id/ path and `/dev/sda` is `canonicaldevicefile`, so the claim's example is "
            "wrong and the hand-built fixtures (devicefile /dev/sda) disagree with the NAS; the code accepts "
            "both fields. Not seen: a RAID member or an external drive. The storage fixtures recorded since: "
            "issue #42."
            " Recorded 2027-01-01 on OMV 8.8.1 (tests/fixtures/omv8-recorded, three virtual disks): every claimed "
            "field again."
        ),
    ),
    Assumption(
        "O-SMART-FIELDS",
        "`Smart.getList` rows carry `devicefile`, `canonicaldevicefile`, `model`, `serialnumber`, "
        "`temperature` (degrees Celsius, as a string), `overallstatus` (`GOOD` when healthy), and `monitor` "
        "(bool). With "
        "`{devicefile}`, `Smart.getInformation` answers with an object of identity fields or with text, "
        "`Smart.getAttributes` with rows of `id`, `attrname`, `value`, `worst`, `treshold` (OMV's spelling), "
        "`whenfailed` (`-` when fine), and `rawvalue`, and `Smart.getSelfTestLogs` with rows of `num`, "
        "`description`, `status` (`Completed without error` when it passed), `remaining`, `lifetime`, and "
        "`lbaoffirsterror`. omv_get_disk_health reads each defensively and notes a part that cannot be read. A disk "
        "SMART cannot read is recognized from fields only: `smartsupportis` (or a `SMART support is:` line in "
        "text) starting with `Unavailable`, or, when it says nothing, no attributes with `monitor` false and a "
        "non-GOOD `overallstatus`; the tools then say SMART is not available and do not present that status as a "
        "verdict. In `Smart.getList` a row with a non-GOOD status, `monitor` false, and no temperature is read the "
        "same way.",
        "openmediavault source, rpc/smart.inc (7.x and master), as read for docs/plans/v1.md section 3, which "
        "names the methods and their `{devicefile}` parameter; the field names and the shape of getInformation "
        "are not checked",
        "low",
        status="simulator-only",
        note=(
            "Partial, and it cannot be finished on virtual disks. Hardware run 1, step 3, on QEMU disks with "
            "no SMART data. `Smart.getList` rows have `model`, not `devicemodel`, a string `temperature` "
            '("0"), `overallstatus` BAD_STATUS on all three, and `monitor` false. `Smart.getInformation` '
            "answers an object (`smartsupportis` says SMART is unavailable) and accepts both the by-id path "
            "and the form getList returns; getAttributes and getSelfTestLogs answer empty lists, so their row "
            "fields were not seen, and `GOOD` was never seen. That OMV maps no SMART data to BAD_STATUS is the "
            "likely cause and was not checked with `smartctl -H`. Since the run, omv_get_disk_health and "
            "omv_list_disks say SMART is not available for such a disk instead of reporting a failing one "
            "(issue #41); that has not been re-run on a NAS, and the wording of `smartsupportis` for a disk "
            "that does have SMART was never seen."
            " Recorded 2027-01-01 on OMV 8.8.1: the same row and information shapes; attributes and self-tests "
            "were empty lists again."
        ),
    ),
    Assumption(
        "O-FS-FIELDS",
        "`FileSystemMgmt.enumerateFilesystems` (no params) answers with a list of filesystems, each with `devicefile`, "
        "`parentdevicefile` (the disk), `uuid`, `label`, `type`, `mounted` (bool), `mountpoint`, `size` and "
        "`available` (bytes, as numbers or digit strings), `used` (a human string such as `49.81 GiB`, which the "
        "tool leaves out; all three are `-1` or absent when not mounted), `percentage`, and "
        "`propreadonly`. An external drive's filesystem is in this list with its usage.",
        "openmediavault source, rpc/filesystemmgmt.inc (7.x at 7.7.24 and master at 8.8.1), as read for "
        "docs/plans/v1.md section 3, which lists the fields; the value types and the unmounted case are not checked",
        "medium",
        status="simulator-only",
        note=(
            "Partial. Hardware run 1, step 3. 5 rows with `devicefile` (by-uuid paths), `label` (empty on "
            "every row), `size` and `available` as digit strings of bytes, and unmounted swap with -1 strings "
            "and mounted false. But `used` is a human string such as `49.95 GiB`, not bytes, so the tool "
            "drops it silently; the claim is wrong for `used` and the fixtures use a number (issue #42). Not "
            "seen: an external drive's filesystem. Not compared with the web UI's File Systems page by a "
            "person."
            " Recorded 2027-01-01 on OMV 8.8.1: the same shapes, `used` a human string on every mounted row. The "
            "claim and the code's replay now say so."
        ),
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
        status="simulator-only",
        note=(
            "Partial. Hardware run 1, steps 2 and 3: the md plugin is not installed on this NAS, MdMgmt is "
            "reported absent, and omv_list_raid_arrays answers available false with a reason, without calling "
            "the service. The array fields cannot be checked here. The absent-service error carries code 0, "
            "not 404 (O-404-MISSING)."
        ),
    ),
    Assumption(
        "O-BG-FILENAME",
        "A background RPC (Apt.update, Config.applyChangesBg) answers at once with a bare "
        "JSON string, the path of the job's status file, and that path matches `/tmp/bgstatus` followed by letters "
        "and digits. Any other answer is refused and never followed or shown.",
        "openmediavault source, the background process helper in the RPC service base class (7.x and master), as "
        "read for docs/plans/v1.md section 3; the exact suffix alphabet comes from PHP's tempnam and is not checked",
        "medium",
        status="hardware-verified",
        note=(
            "Hardware run 1, steps 7 and 8. Corrected: Smart.executeScheduledTest was dropped from the "
            "claim's examples, because the NAS has no scheduled self-test; its answer is now part of "
            "O-SMART-EXECUTE. Apt.update (several times by hand, and through the server) and "
            "Config.applyChangesBg (the apply in step 7.5) answered at once with a JSON string, printed by "
            "the CLI with escaped slashes, whose value is /tmp/bgstatus followed by letters and digits; no "
            'tool answer ever showed the path. "Any other answer is refused" is the server\'s behavior and was '
            "not exercised."
        ),
    ),
    Assumption(
        "O-EXEC-OUTPUT",
        "`Exec.getOutput {filename, pos}` returns `{filename, pos, output, running}`: `output` is what the job printed "
        "from byte `pos` on, `pos` is the new position, and `running` is false once the job has ended. A job that "
        "ended with an error makes `getOutput` fail with an RPC error whose message carries the job's error, instead "
        "of returning `running: false`.",
        "openmediavault source, rpc/exec.inc getOutput (7.x and master), as read for docs/plans/v1.md section 3",
        "medium",
        status="simulator-only",
        note=(
            "Partial. Hardware run 1, step 8. On 8.2.7 a failed job (`apt-get update` exit 100) made "
            "getOutput fail with an RPC error, code 0, carrying the command, the exit code, and the output. "
            "On 8.8.1 a successful job answered `running: true` with pos 0 and no output at once, then "
            "`running: false` with pos 976 equal to the 976 characters of output (16 lines). The answer also "
            "has a `pendingOutput` key that the claim does not list. Not seen: a read with `pos` above 0 (the "
            'job ended within 30 s by hand and 4 s through the server), so "from byte pos on" is unconfirmed.'
        ),
    ),
    Assumption(
        "O-EXEC-DELETES",
        "`Exec.getOutput` deletes the status file in the same call that first reports the job has ended, so one "
        "reader must take everything: this server polls only `getOutput` (never `Exec.isRunning`) and keeps the "
        "output it has read.",
        "openmediavault source, rpc/exec.inc (7.x and master), as read for docs/plans/v1.md section 3",
        "medium",
        status="hardware-verified",
        note=(
            "Hardware run 1, step 8. Corrected: the claim also named Exec.isRunning, which was not called and "
            "which this server never calls, so that clause was dropped. On 8.8.1, by hand as the service "
            "account, the read that reported `running: false` returned all the output, and the next read of "
            "the same path failed with an RPC error (`Failed to open file ... mode=r`, code 0); the server's "
            "follower kept all 16 lines. For a failed job (8.2.7) a second read repeated the error, so the "
            "file is not deleted by an error read."
        ),
    ),
    Assumption(
        "O-EXEC-STOP",
        "`Exec.stop {filename}` sends the running job SIGTERM and returns nothing, and a stopped job's status file can "
        "still be read once with `Exec.getOutput` for the rest of its output (that read may fail; it is best effort).",
        "openmediavault source, rpc/exec.inc stop (7.x and master), as read for docs/plans/v1.md section 3; what a "
        "read after stop returns is our guess",
        "low",
        status="simulator-only",
        note=(
            "Partial. Hardware run 1, step 8. By hand, `Exec.stop` exited 0 and printed null; the getOutput "
            "read right after it failed with an RPC error (the file was gone, which the claim allows); no "
            "apt-get process was left 10 s later. On 8.2.7 omv_stop_job through the server ended a job "
            "`stopped` within the second it started, saying it sent SIGTERM, with no output lines. Not "
            "established: that SIGTERM ended a running job, because an apt-get update ends by itself within 2 "
            "to 4 s, so each stop may have come after the job ended. Needs a longer job to stop."
        ),
    ),
    Assumption(
        "O-APT-UPDATE",
        "`Apt.update` (no params) refreshes the package index (`apt-get update`) as a background job and changes no "
        "configuration, so it is safe with writes off. It refuses with an RPC error while the `apt` module has "
        "unapplied changes.",
        "openmediavault source, rpc/apt.inc update (7.x and master), as read for docs/plans/v1.md section 3",
        "medium",
        status="simulator-only",
        note=(
            "Partial. Hardware run 1, step 8. On 8.8.1 `Apt.update` with no params ran `apt-get update` as a "
            "background job, and omv_start_job refresh_updates ran it to `succeeded` in 4 s with writes off "
            "(16 lines kept). On 8.2.7 the same job failed with apt-get exit 100, a repository problem on the "
            "NAS and not the server, and once apt's lock refused the call while an earlier refresh was still "
            "running. Not seen: that it leaves no configuration pending (the NAS already had a change of its "
            "owner pending), and the refusal while the `apt` module has unapplied changes."
        ),
    ),
    Assumption(
        "O-SMART-EXECUTE",
        "`Smart.getScheduleList {start, limit}` returns `{total, data}` with one row per scheduled self-test, each "
        "with a `uuid`, the disk's `devicefile` (a `/dev/...` path whose last part names the disk), and `type` `S`, "
        "`L`, `C`, or `O` (short, long, conveyance, offline). `Smart.executeScheduledTest {uuid}` runs that test now "
        "as a background job, whether or not its schedule is enabled, and answers at once with the job's "
        "bare /tmp/bgstatus status-file path (O-BG-FILENAME). There is no call that runs a test without a "
        "schedule.",
        "openmediavault source, rpc/smart.inc getScheduleList and executeScheduledTest (7.x and master), as read for "
        "docs/plans/v1.md section 3; the field names and the type letters are not checked",
        "medium",
        status="simulator-only",
        note=(
            "Not run. Hardware run 1, step 8: the NAS has no scheduled SMART self-test and its disks have no "
            "SMART data. Smart.getScheduleList was called and answered with no rows, so its row fields were "
            "not seen, and Smart.executeScheduledTest was not tried; omv_start_job smart_test refused with "
            "writes off (naming OMV_ALLOW_WRITES=1) and, with writes on and no target, refused and said there "
            "were no scheduled tests. The claim now also carries what O-BG-FILENAME dropped: "
            "executeScheduledTest answers with a bare /tmp/bgstatus path. Needs a scheduled test on a disk "
            "that has SMART."
        ),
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
        status="simulator-only",
        note=(
            "Partial. Hardware run 1, step 1: Rsync and Rsyncd had no rows, and the network configuration "
            "list had one row with the key `wpapsk`, which the redactor lists; whether it held a secret was "
            "not looked at. No secret-bearing row of another kind existed to check key names against. Needs "
            "an rsync job, a module with a user, or a wireless interface."
        ),
    ),
    Assumption(
        "O-SHARE-SET",
        "`ShareMgmt.set {uuid, name, reldirpath, comment, mntentref, mode}` creates a shared folder when `uuid` is "
        "`fa4b1c66-ef79-11e5-87a0-0002b3a176b4` (OMV's uuid for a new object); `mntentref` is the `uuid` of a "
        "`ShareMgmt.getCandidates` entry, `reldirpath` is relative to that filesystem's mount point, and `mode` is "
        "one of `700`, `750`, `755`, `770`, `775` (the web interface's default), or `777`. OMV creates the directory "
        "on disk during the call, before any apply. It refuses a name that is already taken. A folder's `mode` is not "
        "readable afterwards (`ShareMgmt.getList` has no `mode`), so `omv_create_shared_folder` answers `unchanged` "
        "for an existing folder with the same name, path, comment, and filesystem, and says the mode was not "
        "compared.",
        "openmediavault source, rpc/sharemgmt.inc set and the shared folder form (7.x at 7.7.24 and master at "
        "8.8.1), as read for docs/plans/v1.md section 3; the list of modes is from the web interface's form",
        "medium",
        status="simulator-only",
        note=(
            "Partial. Hardware run 1, steps 7.4 and 7.5. `ShareMgmt.set` with the new-object uuid, a "
            "getCandidates uuid as `mntentref`, a relative path, and mode 775 created a shared folder, and "
            "the directory on disk during the call, before any apply (mode 2775, root:users, seen on the NAS "
            "by the owner). Not seen: other modes, and OMV itself refusing a taken name (the server's own "
            "check answered first, see issue #44). The server no longer compares the mode for `unchanged` "
            "(#44); that waits for a re-run of step 7.5."
        ),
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
        status="simulator-only",
        note=(
            "Partial. Hardware run 1, step 7.5. `SMB.setShare` accepted a new share with the new-object uuid "
            "and the README's defaults, and after the apply the share's row matched the defaults table field "
            "for field, with guest `no` as asked. Not checked: what each default does (such as inheritacls), "
            "whether an empty extraoptions adds nothing to smb.conf (smb.conf was not read), that the share "
            "is closed to guests (only its row and a share listing were seen), and the web UI's share form."
        ),
    ),
    Assumption(
        "O-NFS-SET",
        "`NFS.setShare {uuid, sharedfolderref, mntentref, client, options, extraoptions, comment}` with the new-object "
        "uuid as both `uuid` and `mntentref` creates an NFS share: OMV makes the bind mount under its export "
        "directory itself and fills `mntentref` in. `extraoptions` must be a non-empty comma-separated list of option "
        "words, each with an optional `=value` (an empty value is refused). OMV writes the share into /etc/exports "
        "as `<client>(fsid=<uuid>,<options>,<extraoptions>)`, both fields as given (so a listed share's option words "
        "are those of both fields together), and also turns its NFSv4 "
        "pseudo-root `insecure` for a client whose share has `insecure` in `extraoptions`. `client` takes one host "
        "name, address, or CIDR network.",
        "openmediavault source (7.x at 7.7.24 and master at 8.8.1): rpc/nfs.inc setShare, as read for "
        "docs/plans/v1.md section 3; for issue #38, the `extraoptions` pattern in "
        "datamodels/conf.service.nfs.share.json, the exports template srv/salt/omv/deploy/nfs/files/etc-exports.j2, "
        "and the web form (nfs-share-form-page.component.ts: `options` ro or rw, `extraoptions` "
        "subtree_check,insecure by default); that a new share's mntentref is the new-object uuid is read from that "
        "form, not checked",
        "low",
        status="simulator-only",
        note=(
            "Partial. Hardware run 1, step 7.5, on 8.2.7. `NFS.setShare` with `extraoptions` empty was refused "
            "with `extraoptions: The value '' doesn't match the pattern "
            "'^(([a-zA-Z_]+)(=([\\w@:\\/]+))?[,])*([a-zA-Z_]+)(=([\\w@:\\/]+))?$'` (code 0), which the claim "
            "now says; the tool always sent an empty value then. Issue #38 changed it: `options` is ro or rw "
            "(then insecure only when asked) and `extraoptions` is the subtree choice, `subtree_check` or "
            "`no_subtree_check` (exports(5)'s default since nfs-utils 1.1.0), which policy.EXTRAOPTIONS allows "
            'for this one call; the README\'s "NFS share options" says why. Nothing NFS was staged in run 1, so '
            "the rest of the claim (the bind mount, both fields as given, the exports line, the pseudo-root, "
            "the `client` forms) was not seen, and the new values have not been sent to a NAS: the owner "
            "re-runs the NFS lines of HARDWARE_VALIDATION.md step 7 on 8.8.1 and 8.2.7. Not retried on 8.8.1."
        ),
    ),
    Assumption(
        "O-DIRTY-MODULES",
        "`System.getInformation`'s `configDirty` is true while configuration changes are staged and not applied, "
        "and `dirtyModules` names the modules they touch (short names such as `samba`, `nfs`, or `sharedfolders`, "
        "as the keys of an object on OMV 8; OMV may add others, such as `avahi` and `systemd`); both are cleared by "
        "an apply or a revert. There is no `Config.getDirty`, and `Config.isDirty` is not used "
        "(the policy refuses every `Config` read).",
        "openmediavault source, rpc/system.inc getInformation and the dirty-modules file the engine keeps (7.x and "
        "master), as read for docs/plans/v1.md section 3",
        "medium",
        status="simulator-only",
        note=(
            "Partial. Hardware run 1, steps 6 and 7. `configDirty` was false on a clean NAS, true after "
            "staging (the share was not on the network until the apply), and false again after an apply and "
            "after a revert, with `dirtyModules` [] after the apply. While dirty it is an object of short "
            "module names, not a list: the staged folder and share showed `sharedfolders` and `samba`, with "
            "`avahi` and `systemd` added by OMV, and a change the owner made in the web UI showed `avahi` and "
            "`samba` at step 6. That shape was O-INFO-FIELDS's contradiction; issue #37 made the code read it "
            "(client.dirty_modules), and the claim now says so. Not seen: the tools naming the modules on a NAS "
            "with that code (a re-run of step 7), `nfs` as a dirty module (the NFS share was refused, #38), "
            "and `dirtyModules` read by hand after a revert."
        ),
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
        status="simulator-only",
        note=(
            "Partial. Hardware run 1, step 7.5. `Config.applyChangesBg {modules: [], force: false}`, through "
            "omv_apply_changes with writes on inline, answered with a job that ended `succeeded` with OMV's "
            "output a JSON list of the applied modules; afterwards `configDirty` was false and `dirtyModules` "
            "[], and the share was on the network only after it. Not seen: the failure path (a module failing "
            "and the others staying dirty), which cannot be tested without breaking a module."
        ),
    ),
    Assumption(
        "O-REVERT",
        "`Config.revertChanges {}` (no filename) restores the configuration as it was at the last apply and clears "
        "the dirty modules, synchronously. It does not remove directories a shared folder creation already made on "
        "disk.",
        "openmediavault source, rpc/config.inc revertChanges (7.x and master), as read for docs/plans/v1.md section 3; "
        "that the filename may be left out, and what happens to created directories, are not checked",
        "medium",
        status="hardware-verified",
        note=(
            "Hardware run 1, step 7.4. `Config.revertChanges {}` with no filename, called by "
            "omv_revert_changes, returned at once, dropped both staged lines, and left nothing pending (the "
            "owner confirmed in the web UI that no folder, share, or banner remained); the scratch directory "
            "stayed on the NAS (mode 2775, root:users, seen by the owner)."
        ),
    ),
    Assumption(
        "O-SET-MARKS-DIRTY",
        "`ShareMgmt.set`, `SMB.setShare`, and `NFS.setShare` only stage: each writes the configuration database and "
        "marks its modules dirty, and none of them rewrites a service's configuration or restarts it until the "
        "changes are applied.",
        "openmediavault source, the RPC set methods and the module dirty marks (7.x and master), as read for "
        "docs/plans/v1.md section 5; that no set call applies by itself is not checked",
        "medium",
        status="simulator-only",
        note=(
            "Partial. Hardware run 1, steps 7.4 and 7.5. ShareMgmt.set and SMB.setShare each left the "
            "configuration dirty and changed nothing a client could see until the apply (smbclient did not "
            "list the share while it was only staged, and did after the apply). NFS.setShare was refused, so "
            "its third of the claim was not seen."
        ),
    ),
    Assumption(
        "O-CATALOG",
        "The method catalog in catalog.py (served by omv_list_methods) names methods that exist under those exact "
        "names on OMV 7 and 8, with EnvVars, System.getCpuGovernors, MdMgmt.setSyncAction, and a few others on 8 "
        "only (EnvVars from 8.2.8 on: the catalog has no minor versions). It lists every method the OMV source "
        "registers for the core services, the md plugin, and EnvVars, plus the seven methods of "
        "the MiniDLNA plugin, and none for other plugins; it is not a live "
        "listing. The catalog never decides what omv_rpc may call; the call policy does.",
        "read from the OMV source, not from a NAS: every registerMethod() call in the RPC service classes (rpc/*.inc "
        "of deb/openmediavault, and deb/openmediavault-md) in openmediavault 7.x at 7.7.24 (commit fa3125f) and "
        "master at 8.9.5 (commit 2bdfecb), for issue #86; before that it was hand-compiled from the listing in "
        "docs/plans/v1.md and from memory. Only the method names were taken. Not a live listing and not generated "
        "from a NAS; the lines hardware run 1 found missing were checked again in the source for issue #40",
        "low",
        status="simulator-only",
        note=(
            "Partial. Hardware run 1, step 6. Compared on 8.2.7 (323 methods registered; 22 catalog methods not "
            "among them) and again on 8.8.1 (343 registered; 18 not): MdMgmt (10 methods; the plugin is not "
            "installed, so expected) and 8 methods of services the NAS has: Apt.getSettings, Apt.setSettings, "
            "EmailNotification.get, EmailNotification.set, EmailNotification.sendTestEmail, "
            "FileSystemMgmt.mount, FileSystemMgmt.umount, and FsTab.getList. EnvVars (4 methods) was absent "
            "on 8.2.7 and present on 8.8.1. Issue #40 then read those 8 in the source: Apt.getSettings, "
            "Apt.setSettings, FileSystemMgmt.mount, FileSystemMgmt.umount, and FsTab.getList are registered "
            "neither on 7.x nor at 8.8.1 (Apt has get/setSoftwareSettings and get/setUpdatesSettings, "
            "FileSystemMgmt umountByFsName and umountByDir) and were removed. EmailNotification.get, set, and "
            "sendTestEmail are registered under those names, by a second class in notification.inc; the step's "
            "listing script took one service name per file, failed on that file (sed: unterminated s "
            "command), and so left out Notification and EmailNotification, which is why they looked missing. "
            "The script now reads every class, and those three lines stay. EnvVars came in 8.2.8 "
            "(openmediavault's changelog), which is why 8.2.7 lacked it. Every other catalog line of a service "
            "the NAS has was registered on 8.8.1. Not seen: the EmailNotification lines and the MdMgmt lines on "
            "a NAS, the corrected catalog compared again (HARDWARE_VALIDATION.md step 6), and OMV 7. Issue #86 then "
            "read the source again, in full, at 7.7.24 and 8.9.5: every earlier line is registered on the major it "
            "is listed for (none was removed or moved), 83 lines (78 on OMV 7) and four services (Notification, "
            "PerfStats, Rrd, and Syslog) were added, and no line has the `memory` flag now. Still not seen on a NAS: "
            "whether each added method exists and behaves as named on a running OMV 7.7 or 8.9. On 2026-12-22 nine of "
            "the added read methods answered on 8.8.1 (step 6 names them); the listing was not compared again."
        ),
    ),
    Assumption(
        "O-PLUGIN-FIELDS",
        "Each row of `Plugin.enumeratePlugins` has a `name` (the package) and an `installed` flag (both seen on 8.2.7, "
        "see O-PLUGIN-LIST), and may have `version` (taken as the version in the repository), the installed version "
        "as `oldversion` (as in `Apt.enumerateUpgraded`) or `installedversion`, a one-line `shortdescription`, and "
        "`repository` or `section`. omv_list_plugins reads only those, leaves out any that is missing or not text, "
        "and reports `upgrade_available` only for an installed plugin whose two versions are both known and differ. "
        "What `version` means for an installed plugin (the repository's or the installed one) is not known.",
        "openmediavault source, rpc/plugin.inc (7.x and master), as remembered; the field names other than `name` "
        "and `installed` are not checked, and `oldversion` is a guess that follows Apt's rows",
        "low",
        status="simulator-only",
        note=(
            "Not run. Hardware run 1, step 2, recorded only `name` and a boolean `installed` on each row (see "
            "O-PLUGIN-LIST). HARDWARE_VALIDATION.md step 12 records the other fields on a NAS with at least one "
            "installed plugin, ideally one with an upgrade waiting."
        ),
    ),
    Assumption(
        "O-USER-LIST",
        "`UserMgmt.getUserList` and `UserMgmt.getGroupList` take `{start, limit}` and answer `{total, data}` with "
        "exactly the non-system users and groups (ids inside the range login.defs gives normal accounts), the ones "
        "the web interface's Users and Groups pages show; root and the daemons' accounts are not among them. "
        "`UserMgmt.enumerateAllGroups` answers a bare list of every group, system ones included, each with `name` "
        "and `gid`.",
        "openmediavault source, rpc/usermgmt.inc getUserList, getGroupList, and enumerateAllGroups (7.x at 7.7.24 and "
        "master at 8.8.1), read for issue #14; the system boundary depends on the NAS's login.defs",
        "medium",
        status="simulator-only",
    ),
    Assumption(
        "O-USER-FIELDS",
        "Each row of `UserMgmt.getUserList` has `name`, `uid`, `gid` (the primary group), `comment`, `dir`, `shell`, "
        "`groups` (group names, the primary group included), and `system`, plus from OMV's database `email`, "
        "`disallowusermod`, and `sshpubkeys`, a list of public key strings that is empty when the user has none. "
        "No row carries a password or a password hash.",
        "openmediavault source, rpc/usermgmt.inc getUserList and system/user.inc getAssoc (7.x at 7.7.24 and master "
        "at 8.8.1), read for issue #14",
        "medium",
        status="simulator-only",
    ),
    Assumption(
        "O-GROUP-FIELDS",
        "Each row of `UserMgmt.getGroupList` has `name`, `gid`, `members` (user names), and `system`, and `comment` "
        "when OMV's database holds the group (a group made outside OMV may have none).",
        "openmediavault source, rpc/usermgmt.inc getGroupList and system/group.inc getAssoc (7.x at 7.7.24 and master "
        "at 8.8.1), read for issue #14",
        "medium",
        status="simulator-only",
    ),
    Assumption(
        "O-SSH-GROUP",
        "OMV's SSH server admits only root and the members of the group `_ssh` (`AllowGroups root _ssh` in the "
        "sshd_config OMV writes), so a user may log in over SSH exactly when in `_ssh` and the SSH service is on.",
        "openmediavault source, srv/salt/omv/deploy/ssh/files/sshd_config.j2 (7.x at 7.7.24 and master at 8.8.1), "
        "read for issue #14; OMV_SSHD_ALLOWGROUPS can change the list on a NAS",
        "medium",
        status="simulator-only",
    ),
    Assumption(
        "O-SMART-SCHEDULE-SET",
        "`Smart.setScheduledTest {uuid, enable, devicefile, type, hour, dayofmonth, month, dayofweek, comment}` with "
        "the new-object uuid (`fa4b1c66-ef79-11e5-87a0-0002b3a176b4`) creates a SMART self-test schedule, staged "
        "like any OMV change (it marks the `smart` module dirty and applies nothing). `type` is `S`, `L`, `C`, or "
        "`O` as `Smart.getScheduleList` returns it; `hour`, `dayofmonth`, `month`, and `dayofweek` are strings "
        "where `*` means every, and `enable` false keeps the schedule from firing by itself. `devicefile` is the "
        "`devicefile` of a `Smart.getList` row, and a schedule's `devicefile` in `Smart.getScheduleList` is one of "
        "the spellings OMV gives that disk. OMV does not refuse a second schedule of the same type on a disk "
        "(`omv_create_smart_schedule` refuses it itself).",
        "memory of the openmediavault source (rpc/smart.inc setScheduledTest and its rpc.smart.setscheduledtest "
        "schema, 7.x and master), not re-read for this task; the field names follow the rows of the hand-built "
        "`Smart.getScheduleList` fixtures (O-SMART-EXECUTE) and the cron-style time fields of OMV's scheduled-job "
        "forms",
        "low",
        status="simulator-only",
        note="",
    ),
    Assumption(
        "O-SMART-SCHEDULE-RUN",
        "`Smart.executeScheduledTest {uuid}` can run a schedule that `Smart.setScheduledTest` staged and "
        "`Config.applyChangesBg` has not applied yet, and whether or not that schedule is enabled, because OMV "
        "reads a scheduled test from its configuration database, which a set call writes at once; applying only "
        "writes the cron files from it. If it cannot, `omv_start_job` fails or does not find the test, and the "
        "fix is `omv_apply_changes` first (which `omv_create_smart_schedule`'s detail and docstring say).",
        "reasoning from the openmediavault source (a set call writes the configuration database and marks the "
        "module dirty; the apply deploys), not read in the execute method and not seen on a NAS",
        "low",
        status="simulator-only",
        note="",
    ),
    Assumption(
        "O-RSYNC-FIELDS",
        "`Rsync.getList {start, limit}` returns `{total, data}` with one row per rsync job: `uuid`, `enable`, "
        "`comment`, `type` (`local` or `remote`), `mode` (`push` or `pull`, for a remote job), `src` and `dest` "
        "objects of `{sharedfolderref, uri}`, the cron fields `minute`, `hour`, `dayofmonth`, `month`, and "
        "`dayofweek` (`*`, a number, or on OMV 8 a comma-separated list; `dayofweek` 1 to 7 is Monday to Sunday) "
        "with `everynminute`, `everynhour`, and `everyndayofmonth` meaning every N, the boolean `option...` fields "
        "for rsync's check boxes, `extraoptions`, `password`, and the SSH fields; and getList adds `srcname` and "
        "`destname`, the shared folder's name for a folder end. A remote address is "
        "`rsync://[user@]host[:port]/module[/path]`, `[user@]host::module[/path]`, or `[user@]host:path`.",
        "openmediavault source, the data model conf.service.rsync.job and rpc/rsync.inc getList (7.x and master), read "
        "for issue #15; the address forms are rsync's own (rsync(1)), and how the cron fields become the cron line is "
        "not checked",
        "medium",
        status="simulator-only",
    ),
    Assumption(
        "O-RSYNC-EXECUTE",
        "`Rsync.execute {uuid}` runs the job's script (`rsync-<uuid>` in OMV's cron scripts directory, written for "
        "every job, disabled ones included) as root in the background, and answers at once with the job's bare "
        "/tmp/bgstatus status-file path (O-BG-FILENAME). It refuses while the `rsync` module is dirty (unapplied "
        "changes), and a job that exits non-zero fails like any background job (O-EXEC-OUTPUT).",
        "openmediavault source, rpc/rsync.inc execute (7.x and master) and srv/salt/omv/deploy/rsync (master), read "
        "for issue #15; that the module is named `rsync` in dirtyModules is not checked",
        "medium",
        status="simulator-only",
    ),
    Assumption(
        "O-APT-UPGRADE",
        "`Apt.upgrade` takes no params and runs `apt-get dist-upgrade` for every upgradable package; "
        "`Apt.install {packages: [...]}` runs `apt-get install` for exactly the named packages, so a name that "
        "`Apt.enumerateUpgraded` lists is upgraded to its candidate version. Both run with `--yes`, "
        "`--auto-remove`, and dpkg's `--force-confold` as a background job and answer at once with the job's bare "
        "/tmp/bgstatus status-file path (O-BG-FILENAME); apt's lock makes either refuse at once while another apt "
        "run holds it. A failed run surfaces as an RPC error from `Exec.getOutput` (O-EXEC-OUTPUT).",
        "openmediavault source, rpc/apt.inc upgrade and install and datamodels/rpc.apt.json rpc.apt.install "
        "(7.x at 7.7.24 and master at 8.8.1), read for issue #17; OMV 8 also refuses a run that would remove the "
        "openmediavault package. The web interface's Install updates button calls Apt.upgrade",
        "medium",
    ),
    Assumption(
        "O-APT-UPGRADE-RESTART",
        "Upgrading the openmediavault package (or a plugin) restarts omv-engined while the job runs. Reads of the "
        "job's output can then fail for a while, as SSH or omv-rpc errors or as an RPC error, so this server may "
        "end the job lost or failed while apt goes on; afterwards `Apt.enumerateUpgraded` and "
        "`System.getInformation`'s `rebootRequired` show how it ended.",
        "our own guess, from the OMV web interface's upgrade dialog (it retries its reads and reloads the page when "
        "the upgrade ends) and from omv-engined being restarted by its package's maintainer scripts; not read in "
        "the source",
        "low",
    ),
    Assumption(
        "O-SMART-NOCHECK",
        "From OMV 8.9.4, `Smart.getList` takes an optional `nocheck` of `never` (the default), `sleep`, or `standby`, "
        "and with `standby` it does not run `smartctl` on a disk in standby or sleep, so the call does not spin the "
        "disk up. Every row then has a `powermode`: `STANDBY` or `SLEEP` for a skipped disk, otherwise what "
        "`smartctl` reported, or `UNKNOWN` when `nocheck` was not sent. A skipped disk's row has an empty "
        "`temperature` and an `overallstatus` of false, the shape that reads as no SMART data when `powermode` is "
        "ignored. OMV applies `limit` only after reading every disk, so the capability probe needs `nocheck` too. "
        "On OMV 7 and on OMV 8 before 8.9.4 the extra `nocheck` is ignored (the list's schema is "
        "`rpc.common.getlist`, and OMV's validator does not reject unknown properties), and rows have no "
        "`powermode`. omv_list_disks and the probe send `nocheck: standby`, show `power_mode` and no SMART fields "
        "for a sleeping row, and ask again without `nocheck` if OMV refuses it as invalid parameters; "
        "`wake_sleeping` leaves it out.",
        "openmediavault source, engined/rpc/smart.inc and datamodels/rpc.smart.json at 8.9.4 (upstream issue 2374), "
        "and rpc.common.getlist for the older versions, read for issue #85; not run on any NAS, and the exact "
        "wording of a refusal, the `powermode` values other than `STANDBY`, `SLEEP`, and `UNKNOWN`, and whether a "
        "disk really stays asleep are not checked",
        "medium",
        status="simulator-only",
        note=(
            "Partial. Step 17's last part, on 2026-12-22 on OMV 8.8.1 with virtual disks: `nocheck` was accepted "
            "(no retry note) and no row had a `powermode`. Not seen: OMV 8.9.4 or later, or a sleeping disk."
        ),
    ),
    Assumption(
        "O-DLNA-LIST",
        "The `openmediavault-minidlna` plugin (installed exactly when the service exists) provides the RPC service "
        "`MiniDLNA`, on OMV 7 as on 8. `getSettings` returns `enable`, `name`, `port`, `netinterface`, `strict`, "
        "`tivo`, `widelinks`, `rootcontainer`, `loglevel`, and `extraoptions`. `getShareList` is a list RPC whose rows "
        "have `uuid`, `sharedfolderref`, `mtype` (`A` audio, `P` images, `V` video, empty for all media), and "
        "`sharedfoldername`. Services.getStatus names the service `minidlna` and says whether it is running.",
        "openmediavault-minidlna plugin source (8.1), engined RPC and datamodels, as summarised in issue #99; "
        "not run on any NAS",
        "medium",
        status="simulator-only",
    ),
    Assumption(
        "O-DLNA-SET",
        "`MiniDLNA.setShare {uuid, sharedfolderref, mtype}` with the new-object uuid creates a share, and refuses a "
        "second one for the same shared folder. `MiniDLNA.setSettings` takes all ten settings `getSettings` returns, "
        "and saves them unchanged but for what the caller altered. Both only stage: they mark the module `minidlna` "
        "dirty and nothing changes until the apply.",
        "openmediavault-minidlna plugin source (8.1), engined RPC and datamodels, as summarised in issue #99; "
        "not run on any NAS",
        "low",
        status="simulator-only",
    ),
    Assumption(
        "O-DLNA-START",
        "Applying the `minidlna` module with the service enabled starts a daemon that is enabled but stopped, also "
        "when setSettings saved the same settings again.",
        "openmediavault-minidlna plugin source (8.1), engined RPC and datamodels, as summarised in issue #99; "
        "not run on any NAS",
        "low",
        status="simulator-only",
    ),
)

# by_id, not a dict comprehension: a repeated id fails at import instead of silently dropping an entry.
BY_ID = by_id(ASSUMPTIONS)


# The shared queries take the list as an argument (they serve every sibling); these default it to ours.
def unverified(assumptions: Iterable[Assumption] = ASSUMPTIONS) -> list[Assumption]:
    """Still ``simulator-only``. A contradicted assumption was checked, so it isn't counted here."""
    return _unverified(assumptions)


def contradicted(assumptions: Iterable[Assumption] = ASSUMPTIONS) -> list[Assumption]:
    """Seen wrong on hardware (``hardware-contradicted``); each note names the issue that changes the code."""
    return _contradicted(assumptions)
