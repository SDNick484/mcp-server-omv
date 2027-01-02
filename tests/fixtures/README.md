# Test fixtures

What `FakeRunner` (in `tests/conftest.py`) answers with: one file per RPC call, per OMV major, in `omv7/` and
`omv8/`. Tests never contact a NAS.

- `<Service>.<method>.json` is the call's result. Every file has a `_source` key saying where it came from (the
  loader strips it). A result that is not a JSON object (`null`, a string, a list) goes under `_result`:
  `{"_source": "...", "_result": null}`. Otherwise the rest of the object is the result.
- `<Service>.<method>.error.json` is what `omv-rpc` prints on stderr when the call fails,
  `{"_source": "...", "response": null, "error": {"code": N, "message": "...", "trace": "..."}}`, and is raised
  through the same parser the real runner uses.
- A call with neither file, and no answer scripted in the test, fails the test and names the file to add.

`omv7/` and `omv8/` are hand-built from the OpenMediaVault source; `_source` says so. `omv8-recorded/` holds what a
real OMV 8.8.1 NAS answered to the storage and share reads (#42), replayed by `tests/test_recorded.py`. The hand-built
files stay because they cover what that NAS does not have: a healthy SMART disk, a sleeping disk, a labelled
filesystem, an external drive, and attribute and self-test rows. Where the two differ, the recording is what OMV sends:

- `devicefile` is a by-id path in `DiskMgmt` and `Smart` rows and a by-uuid path in `FileSystemMgmt` rows, `Smart` rows
  have `model` and no `devicemodel`, `temperature` and sizes are strings, and `used` is a human string.
- `ShareMgmt.getList` rows have no `mode` (#44).

## Index

One row per file, one file per line, so parallel branches each add their own rows. `test_runner.py` checks this
list against the files.

| Fixture | Source |
| ------- | ------ |
| `omv7/System.noop.json` | hand-built, OMV 7.7.24 source |
| `omv8/System.noop.json` | hand-built, OMV 8.8.1 source; the answer corrected from a hardware recording (OMV 8.2.7): a JSON string, not null |
| `omv7/System.getInformation.json` | hand-built, OMV 7.7.24 source; the NAS `nas` (system disk, two data disks, one external NVMe drive) |
| `omv7/Plugin.enumeratePlugins.json` | hand-built, OMV 7.7.24 source; the md and minidlna plugins are installed here; also a plugin at its newest version with a `section` and no `repository`, and a bare name-and-flag row (`omv_list_plugins`, `O-PLUGIN-FIELDS`) |
| `omv7/SMB.getSettings.json` | hand-built, OMV 7.7.24 source; a capability probe, SMB present |
| `omv7/NFS.getSettings.json` | hand-built, OMV 7.7.24 source; a capability probe, NFS present |
| `omv7/Rsyncd.getSettings.json` | hand-built, OMV 7.7.24 source; a capability probe, rsync server present and disabled |
| `omv7/Smart.getList.json` | hand-built, OMV 7.7.24 source; a capability probe, the four disks of `nas` |
| `omv7/Apt.enumerateUpgraded.json` | hand-built, OMV 7.7.24 source, rows shaped as OMV 8.2.7 sent them (`oldversion` is the installed version, #43); a capability probe, three upgradable packages |
| `omv8/System.getInformation.json` | hand-built, OMV 8.8.1 source; the NAS `nas` (system disk, two data disks, one external NVMe drive), with changes pending: `dirtyModules` the object OMV 8.2.7 sent in hardware run 1 |
| `omv8/Plugin.enumeratePlugins.json` | hand-built, OMV 8.8.1 source; the md plugin is absent here and minidlna installed; also an installed plugin with a newer version available (`oldversion` is a guess, `O-PLUGIN-FIELDS`) and a bare name-and-flag row |
| `omv8/SMB.getSettings.json` | hand-built, OMV 8.8.1 source; a capability probe, SMB present |
| `omv8/NFS.getSettings.json` | hand-built, OMV 8.8.1 source; a capability probe, NFS present |
| `omv8/Rsyncd.getSettings.json` | hand-built, OMV 8.8.1 source; a capability probe, rsync server present and disabled |
| `omv8/Smart.getList.json` | hand-built, OMV 8.8.1 source with the 8.9.4 `powermode` on every row (`O-SMART-NOCHECK`); a capability probe, the four disks of `nas`, one (`/dev/sdc`) asleep as OMV answers `nocheck: standby`: `STANDBY`, an empty `temperature`, `overallstatus` false. The `omv7/` file has no `powermode`, so both shapes are tested |
| `omv8/Apt.enumerateUpgraded.json` | hand-built, OMV 8.8.1 source; a capability probe, no upgradable packages |
| `omv7/MdMgmt.enumerateDevices.json` | hand-built, OMV 7.7.24 source; the md plugin is installed, no arrays |
| `omv8/MdMgmt.enumerateDevices.error.json` | hand-built in the shape OMV 8.2.7 answered in hardware run 1; the md plugin is absent, so error code 0, "not found" |
| `omv7/Services.getStatus.json` | hand-built, OMV 7.7.24 source; eight services of `nas`: ssh, samba, nfs, ntp, and minidlna running, rsyncd, snmp, and ftp off (SMB named `samba` as OMV 8.2.7 did; OMV 7 not seen) |
| `omv8/Services.getStatus.json` | hand-built, OMV 8.8.1 source; eight services of `nas`: ssh, samba, nfs, ntp, and minidlna running, rsyncd, snmp, and ftp off (SMB named `samba` as in hardware run 1) |
| `omv7/SSH.get.json` | hand-built, OMV 7.7.24 source; SSH settings of `nas`: key-only login, no root login, no forwarding |
| `omv8/SSH.get.json` | hand-built, OMV 8.8.1 source; SSH settings of `nas`: key-only login, no root login, no forwarding |
| `omv7/ShareMgmt.getList.json` | hand-built, OMV 7.7.24 source; the shared folders of `nas`: media, backups, roms, and scratch (not shared) |
| `omv7/ShareMgmt.getCandidates.json` | hand-built, OMV 7.7.24 source; the three mounted filesystems of `nas` |
| `omv7/SMB.getShareList.json` | hand-built, OMV 7.7.24 source; three SMB shares, one disabled and one open to guests |
| `omv7/NFS.getShareList.json` | hand-built, OMV 7.7.24 source; three NFS shares, two clients on one folder, as the web form saves them (`options` ro or rw, `extraoptions` subtree_check,insecure) |
| `omv8/ShareMgmt.getList.json` | hand-built, OMV 8.8.1 source; the shared folders of `nas`: media, backups, roms, and scratch (not shared) |
| `omv8/ShareMgmt.getCandidates.json` | hand-built, OMV 8.8.1 source; the three mounted filesystems of `nas` |
| `omv8/SMB.getShareList.json` | hand-built, OMV 8.8.1 source; three SMB shares, one disabled and one open to guests |
| `omv8/NFS.getShareList.json` | hand-built, OMV 8.8.1 source; three NFS shares, two clients on one folder, as the web form saves them (`options` ro or rw, `extraoptions` subtree_check,insecure) |
| `omv7/DiskMgmt.enumerateDevices.json` | hand-built, OMV 7.7.24 source; the four disks of `nas` (system disk, two data disks, external NVMe drive) |
| `omv8/DiskMgmt.enumerateDevices.json` | hand-built, OMV 8.8.1 source; the four disks of `nas` (system disk, two data disks, external NVMe drive) |
| `omv7/Smart.getInformation.json` | hand-built, OMV 7.7.24 source; the identity block of `/dev/sdb`, whatever the device asked |
| `omv8/Smart.getInformation.json` | hand-built, OMV 8.8.1 source; the identity block of `/dev/sdb`, whatever the device asked |
| `omv7/Smart.getAttributes.json` | hand-built, OMV 7.7.24 source; the attributes of `/dev/sdb`, a healthy disk, whatever the device asked |
| `omv8/Smart.getAttributes.json` | hand-built, OMV 8.8.1 source; the attributes of `/dev/sdb`, a healthy disk, whatever the device asked |
| `omv7/Smart.getSelfTestLogs.json` | hand-built, OMV 7.7.24 source; two passed self-tests of `/dev/sdb`, whatever the device asked |
| `omv8/Smart.getSelfTestLogs.json` | hand-built, OMV 8.8.1 source; two passed self-tests of `/dev/sdb`, whatever the device asked |
| `omv7/FileSystemMgmt.enumerateFilesystems.json` | hand-built, OMV 7.7.24 source; the system, two data, and external filesystems, plus one unmounted partition on the external drive |
| `omv8/FileSystemMgmt.enumerateFilesystems.json` | hand-built, OMV 8.8.1 source; the system, two data, and external filesystems, plus one unmounted partition on the external drive |
| `omv7/Apt.update.json` | hand-built, OMV 7.7.24 source; the status file of a package index refresh |
| `omv7/Exec.getOutput.json` | hand-built, OMV 7.7.24 source; a job that has ended well |
| `omv7/Exec.stop.json` | hand-built, OMV 7.7.24 source; SIGTERM sent, nothing returned |
| `omv7/Smart.getScheduleList.json` | hand-built, OMV 7.7.24 source; short and long tests on `/dev/sdb`, a short one on `/dev/sdd` |
| `omv7/Smart.executeScheduledTest.json` | hand-built, OMV 7.7.24 source; the status file of a scheduled self-test |
| `omv8/Apt.update.json` | hand-built, OMV 8.8.1 source; the status file of a package index refresh |
| `omv8/Exec.getOutput.json` | hand-built, OMV 8.8.1 source; a job that has ended well |
| `omv8/Exec.stop.json` | hand-built, OMV 8.8.1 source; SIGTERM sent, nothing returned |
| `omv8/Smart.getScheduleList.json` | hand-built, OMV 8.8.1 source; short and long tests on `/dev/sdb`, a short one on `/dev/sdd` |
| `omv8/Smart.executeScheduledTest.json` | hand-built, OMV 8.8.1 source; the status file of a scheduled self-test |
| `omv7/ShareMgmt.set.json` | hand-built, OMV 7.7.24 source; the stored object of a new shared folder |
| `omv7/SMB.setShare.json` | hand-built, OMV 7.7.24 source; the stored object of a new SMB share with this server's defaults |
| `omv7/NFS.setShare.json` | hand-built, OMV 7.7.24 source; the stored object of a new NFS share, with what `omv_create_nfs_share` sends by default (`ro`, `subtree_check`) |
| `omv7/Smart.setScheduledTest.json` | hand-built, OMV 7.7.24; the stored object of a new SMART schedule, a disabled short test of `/dev/sda` (not read in the source) |
| `omv7/Config.applyChangesBg.json` | hand-built, OMV 7.7.24 source; the status file of an apply |
| `omv7/Config.revertChanges.json` | hand-built, OMV 7.7.24 source; a revert returns nothing |
| `omv8/ShareMgmt.set.json` | hand-built, OMV 8.8.1 source; the stored object of a new shared folder |
| `omv8/SMB.setShare.json` | hand-built, OMV 8.8.1 source; the stored object of a new SMB share with this server's defaults |
| `omv8/NFS.setShare.json` | hand-built, OMV 8.8.1 source; the stored object of a new NFS share, with what `omv_create_nfs_share` sends by default (`ro`, `subtree_check`) |
| `omv8/Smart.setScheduledTest.json` | hand-built, OMV 8.8.1; the stored object of a new SMART schedule, a disabled short test of `/dev/sda` (not read in the source) |
| `omv8/Config.applyChangesBg.json` | hand-built, OMV 8.8.1 source; the status file of an apply |
| `omv8/Config.revertChanges.json` | hand-built, OMV 8.8.1 source; a revert returns nothing |
| `omv7/UserMgmt.getUserList.json` | hand-built, OMV 7.7.24 source; the non-system users of `nas`: alex (in `_ssh`, two SSH keys, an e-mail address), jordan, and mediabox |
| `omv7/UserMgmt.getGroupList.json` | hand-built, OMV 7.7.24 source; the non-system groups of `nas`: media and backup |
| `omv7/UserMgmt.enumerateAllGroups.json` | hand-built, OMV 7.7.24 source; every group of `nas` (a few system groups, `users` and `_ssh` among them, and media and backup) |
| `omv8/UserMgmt.getUserList.json` | hand-built, OMV 8.8.1 source; the non-system users of `nas`: alex (in `_ssh`, two SSH keys, an e-mail address), jordan, and mediabox |
| `omv8/UserMgmt.getGroupList.json` | hand-built, OMV 8.8.1 source; the non-system groups of `nas`: media and backup |
| `omv8/UserMgmt.enumerateAllGroups.json` | hand-built, OMV 8.8.1 source; every group of `nas` (a few system groups, `users` and `_ssh` among them, and media and backup) |
| `omv7/Rsync.getList.json` | hand-built, OMV 7.7.24 source; three rsync jobs of `nas`: a local mirror with `--delete`, a push to an rsync daemon with a password and extra options, and a disabled pull over SSH |
| `omv8/Rsync.getList.json` | hand-built, OMV 8.8.1 source; the same three rsync jobs, the pull's minute a list as OMV 8's data model allows |
| `omv7/Rsync.execute.json` | hand-built, OMV 7.7.24 source; the status file of an rsync job run |
| `omv8/Rsync.execute.json` | hand-built, OMV 8.8.1 source; the status file of an rsync job run |
| `omv7/Apt.upgrade.json` | hand-built, OMV 7.7.24 source; the status file of an upgrade of every package |
| `omv7/Apt.install.json` | hand-built, OMV 7.7.24 source; the status file of an install of named packages |
| `omv8/Apt.upgrade.json` | hand-built, OMV 8.8.1 source; the status file of an upgrade of every package |
| `omv8/Apt.install.json` | hand-built, OMV 8.8.1 source; the status file of an install of named packages |
| `omv8-recorded/DiskMgmt.enumerateDevices.json` | recorded from OMV 8.8.1 on 2027-01-01; three virtual disks, by-id device files, sizes as digit strings |
| `omv8-recorded/Smart.getList.json` | recorded from OMV 8.8.1 on 2027-01-01; the same disks, all `BAD_STATUS` with no SMART; `model`, and `temperature` a string |
| `omv8-recorded/Smart.getInformation.json` | recorded from OMV 8.8.1 on 2027-01-01; the identity object of the system disk, SMART unavailable |
| `omv8-recorded/FileSystemMgmt.enumerateFilesystems.json` | recorded from OMV 8.8.1 on 2027-01-01; three unlabelled ext4 filesystems, an EFI partition, and swap; `used` a human string |
| `omv8-recorded/ShareMgmt.getCandidates.json` | recorded from OMV 8.8.1 on 2027-01-01; the three filesystems, each described by its device file |
| `omv8-recorded/ShareMgmt.getList.json` | recorded from OMV 8.8.1 on 2027-01-01; seven shared folders, renamed by hand |
| `omv8-recorded/SMB.getShareList.json` | recorded from OMV 8.8.1 on 2027-01-01; three SMB shares, one open to guests |
| `omv8-recorded/NFS.getShareList.json` | recorded from OMV 8.8.1 on 2027-01-01; four NFS shares, client ranges replaced by hand |
| `omv7/MiniDLNA.getSettings.json` | hand-built, OMV 7.7.24, openmediavault-minidlna 8.1 source; DLNA enabled, no extra options (`O-DLNA-LIST`, `O-DLNA-SET`) |
| `omv7/MiniDLNA.getShareList.json` | hand-built, OMV 7.7.24, openmediavault-minidlna 8.1 source; one DLNA share, media as video (`O-DLNA-LIST`, `O-DLNA-SET`) |
| `omv7/MiniDLNA.setShare.json` | hand-built, OMV 7.7.24, openmediavault-minidlna 8.1 source; the stored object of a new DLNA share (`O-DLNA-LIST`, `O-DLNA-SET`) |
| `omv7/MiniDLNA.setSettings.json` | hand-built, OMV 7.7.24, openmediavault-minidlna 8.1 source; the stored settings (`O-DLNA-LIST`, `O-DLNA-SET`) |
| `omv8/MiniDLNA.getSettings.json` | hand-built, OMV 8.8.1, openmediavault-minidlna 8.1 source; DLNA enabled, no extra options (`O-DLNA-LIST`, `O-DLNA-SET`) |
| `omv8/MiniDLNA.getShareList.json` | hand-built, OMV 8.8.1, openmediavault-minidlna 8.1 source; one DLNA share, media as video (`O-DLNA-LIST`, `O-DLNA-SET`) |
| `omv8/MiniDLNA.setShare.json` | hand-built, OMV 8.8.1, openmediavault-minidlna 8.1 source; the stored object of a new DLNA share (`O-DLNA-LIST`, `O-DLNA-SET`) |
| `omv8/MiniDLNA.setSettings.json` | hand-built, OMV 8.8.1, openmediavault-minidlna 8.1 source; the stored settings (`O-DLNA-LIST`, `O-DLNA-SET`) |
