"""The method catalog: which OMV RPC methods exist, per OMV major. Section 6 of docs/plans/v1.md.

OMV has no RPC that lists its services or methods (section 3), so this is a catalog and not a live listing.
ASSUMPTION O-CATALOG: it was read from the OpenMediaVault source, not from a NAS: every ``registerMethod(...)`` call
in the RPC service classes (``engined/rpc/`` in ``deb/openmediavault``, plus ``deb/openmediavault-md`` for the md
plugin's ``MdMgmt``), in openmediavault 7.x at 7.7.24 (commit fa3125f, 2026-03-24) and master at 8.9.5 (commit
2bdfecb, 2026-12-22). Only method names were taken, with the major each one is registered on. The catalog covers the
core services, the md plugin, ``EnvVars`` (core since OMV 8), and the MiniDLNA plugin's seven methods (from
openmediavault-minidlna 8.1, listed on both majors; ASSUMPTION O-DLNA-LIST); other plugins' services are not in it.
It was not generated from a NAS, and HARDWARE_VALIDATION.md step 6 compares it with one. Hardware run 1 did, on OMV
8.2.7 and 8.8.1: five lines it found missing were not in the source either (``Apt.getSettings``,
``Apt.setSettings``, ``FileSystemMgmt.mount``, ``FileSystemMgmt.umount``, ``FsTab.getList``) and were removed (issue
#40). ``EnvVars`` came in OMV 8.2.8, so on 8.0 to 8.2.7 its lines name methods the NAS lacks; the catalog has no
minor versions, and ``omv_rpc`` refuses every ``EnvVars`` call anyway.

``omv_list_methods`` serves it, filtered by the services the NAS has, and says what it is. Nothing here decides
whether a call is allowed: that is ``policy.check`` alone, and a method missing from the catalog is not refused
for that reason (``omv_rpc`` may still call it, and the policy treats an unknown method as a write). Many lines are
methods the policy refuses; the catalog says what OMV registers, and ``omv_rpc`` says what it will call.

The data is ``_DATA`` below, one method per line, sorted by service::

    Service.method              on both majors
    Service.method  8           on OMV 8 only (7: on OMV 7 only)
    Service.method  memory      not confirmed in the source; less certain (no line has it today)

``tests/test_catalog.py`` checks every line against the runner's name pattern, that every method a curated
tool calls is here for both majors, and the number of lines per major. A task that makes a tool call a method adds
its line here.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from .runner import NAME

__all__ = ["MAJORS", "SOURCE", "Method", "METHODS", "has", "names", "services"]

MAJORS = (7, 8)

# What the catalog was read from, per major: what omv_list_methods reports. ASSUMPTION O-CATALOG
SOURCE: dict[int, str] = {
    7: "openmediavault 7.x at 7.7.24",
    8: "openmediavault master at 8.9.5",
}

# One method per line; see the module docstring for the flags. Add a line, do not reflow.
_DATA = """
Apt.enumerateUpgraded
Apt.getChangeLog
Apt.getSoftwareSettings
Apt.getUpdatesSettings
Apt.getUpgradedList
Apt.install
Apt.setSoftwareSettings
Apt.setUpdatesSettings
Apt.update
Apt.upgrade
Apt.upload
CertificateMgmt.copySshId
CertificateMgmt.create
CertificateMgmt.createSsh
CertificateMgmt.delete
CertificateMgmt.deleteSsh
CertificateMgmt.get
CertificateMgmt.getDetail
CertificateMgmt.getList
CertificateMgmt.getSsh
CertificateMgmt.getSshList
CertificateMgmt.set
CertificateMgmt.setSsh
Config.applyChanges
Config.applyChangesBg
Config.delete
Config.get
Config.getlist
Config.isDirty
Config.revertChanges
Config.revertChangesBg
Config.set
Cron.delete
Cron.execute
Cron.get
Cron.getList
Cron.set
DiskMgmt.enumerateDevices
DiskMgmt.getHdParm
DiskMgmt.getList
DiskMgmt.getListBg
DiskMgmt.rescan
DiskMgmt.setHdParm
DiskMgmt.wipe
EmailNotification.get
EmailNotification.sendTestEmail
EmailNotification.set
EnvVars.apply  8
EnvVars.applyBg  8
EnvVars.delete  8
EnvVars.enumerate  8
EnvVars.get  8
EnvVars.getList  8
EnvVars.set  8
Exec.attach
Exec.enumerate
Exec.getOutput
Exec.isRunning
Exec.stop
FileSystemMgmt.create
FileSystemMgmt.createBtrfs
FileSystemMgmt.enumerateFilesystems
FileSystemMgmt.enumerateMountedFilesystems
FileSystemMgmt.getCandidates
FileSystemMgmt.getCandidatesBg
FileSystemMgmt.getDetails
FileSystemMgmt.getList
FileSystemMgmt.getListBg
FileSystemMgmt.getMountCandidates
FileSystemMgmt.grow
FileSystemMgmt.hasFilesystem
FileSystemMgmt.setMountPoint
FileSystemMgmt.umountByDir
FileSystemMgmt.umountByFsName
FolderBrowser.get
FsTab.delete
FsTab.enumerateEntries
FsTab.get
FsTab.getByDir
FsTab.getByFsName
FsTab.set
Iptables.deleteRule
Iptables.getRule
Iptables.getRules
Iptables.getRules6
Iptables.setRule
Iptables.setRules
Iptables.setRules6
LogFile.clear
LogFile.getContent
LogFile.getList
MdMgmt.add
MdMgmt.create
MdMgmt.delete
MdMgmt.enumerateDevices
MdMgmt.get
MdMgmt.getCandidates
MdMgmt.getDetail
MdMgmt.getList
MdMgmt.getSlaves
MdMgmt.grow
MdMgmt.remove
MdMgmt.setSyncAction  8
MiniDLNA.deleteShare
MiniDLNA.doRescan
MiniDLNA.getSettings
MiniDLNA.getShare
MiniDLNA.getShareList
MiniDLNA.setSettings
MiniDLNA.setShare
NFS.deleteShare
NFS.getSettings
NFS.getShare
NFS.getShareList
NFS.getStats
NFS.setSettings
NFS.setShare
Network.deleteInterface
Network.enumerateBondSlaves
Network.enumerateBridgeSlaves
Network.enumerateConfiguredDevices
Network.enumerateDevices
Network.enumerateDevicesList
Network.getBondIface
Network.getBridgeIface
Network.getEthernetCandidates
Network.getEthernetIface
Network.getGeneralSettings
Network.getInformation
Network.getInterface
Network.getInterfaceList
Network.getProxy
Network.getVlanCandidates
Network.getVlanIface
Network.getWirelessCandidates
Network.getWirelessIface
Network.identify
Network.setBondIface
Network.setBridgeIface
Network.setEthernetIface
Network.setGeneralSettings
Network.setProxy
Network.setVlanIface
Network.setWirelessIface
Notification.get
Notification.getList
Notification.isEnabled
Notification.set
Notification.setList
PerfStats.get
PerfStats.set
Plugin.enumeratePlugins
Plugin.getList
Plugin.install
Plugin.remove
Plugin.upload
PowerMgmt.deleteScheduledJob
PowerMgmt.enumerateStandbyModes
PowerMgmt.executeScheduledJob
PowerMgmt.get
PowerMgmt.getScheduleList
PowerMgmt.getScheduledJob
PowerMgmt.set
PowerMgmt.setScheduledJob
Quota.delete
Quota.get
Quota.getByTypeName
Quota.set
Quota.setByTypeName
Rrd.generate
Rrd.getGraph
Rsync.delete
Rsync.execute
Rsync.get
Rsync.getList
Rsync.set
Rsyncd.deleteModule
Rsyncd.getModule
Rsyncd.getModuleList
Rsyncd.getSettings
Rsyncd.setModule
Rsyncd.setSettings
SMB.deleteShare
SMB.emptyRecycleBin
SMB.getSettings
SMB.getShare
SMB.getShareList
SMB.getStats
SMB.setSettings
SMB.setShare
SSH.get
SSH.getStats
SSH.set
Services.getStatus
ShareMgmt.copyPrivileges
ShareMgmt.createScheduledSnapshotTask
ShareMgmt.createSnapshot
ShareMgmt.delete
ShareMgmt.deleteSnapshot
ShareMgmt.enumerateAllScheduledSnapshotTasks
ShareMgmt.enumerateAllSnapshots
ShareMgmt.enumerateScheduledSnapshotTasks
ShareMgmt.enumerateSharedFolders
ShareMgmt.enumerateSnapshots
ShareMgmt.fromSnapshot
ShareMgmt.get
ShareMgmt.getCandidates
ShareMgmt.getFileACL
ShareMgmt.getList
ShareMgmt.getPath
ShareMgmt.getPrivileges
ShareMgmt.getPrivilegesByRole
ShareMgmt.getSnapshotLifecycle
ShareMgmt.restoreSnapshot
ShareMgmt.set
ShareMgmt.setFileACL
ShareMgmt.setPrivileges
ShareMgmt.setPrivilegesByRole
ShareMgmt.setSnapshotLifecycle
Smart.deleteScheduledTest
Smart.enumerateDevices
Smart.enumerateMonitoredDevices
Smart.executeScheduledTest
Smart.getAttributes
Smart.getDeviceSettings
Smart.getExtendedInformation
Smart.getInformation
Smart.getList
Smart.getListBg
Smart.getScheduleList
Smart.getScheduledTest
Smart.getSelfTestLogs
Smart.getSettings
Smart.setDeviceSettings
Smart.setScheduledTest
Smart.setSettings
Syslog.getSettings
Syslog.setSettings
System.getCpuGovernors  8
System.getCpuStats
System.getDiagnosticReport
System.getInformation
System.getShells
System.getTimeSettings
System.getTimeZoneList
System.getTopInfo
System.hibernate
System.noop
System.reboot
System.setDate
System.setTimeSettings
System.shutdown
System.standby
System.suspend
UserMgmt.authUser
UserMgmt.deleteGroup
UserMgmt.deleteUser
UserMgmt.enumerateAllGroups
UserMgmt.enumerateAllUsers
UserMgmt.enumerateGroups
UserMgmt.enumerateSystemGroups
UserMgmt.enumerateSystemUsers
UserMgmt.enumerateUsers
UserMgmt.getGroup
UserMgmt.getGroupList
UserMgmt.getSettings
UserMgmt.getUser
UserMgmt.getUserByContext
UserMgmt.getUserList
UserMgmt.importGroups
UserMgmt.importUsers
UserMgmt.setGroup
UserMgmt.setPasswordByContext
UserMgmt.setSettings
UserMgmt.setUser
UserMgmt.setUserByContext
UserMgmt.verifyChallenge  8
WebGui.clearLocalStorageItems
WebGui.dismissWelcomeMessage
WebGui.getAutoLogoutSettings  8
WebGui.getLocalStorageItems
WebGui.getSettings
WebGui.setLocalStorageItem
WebGui.setSettings
"""


@dataclass(frozen=True)
class Method:
    """One catalog line."""

    service: str
    method: str
    majors: frozenset[int]  # the OMV majors it exists on
    from_memory: bool  # not named in the plan's source listing; less certain

    @property
    def name(self) -> str:
        return f"{self.service}.{self.method}"


def _parse(text: str) -> tuple[Method, ...]:
    """The lines of ``_DATA``. Raises ``ValueError`` on a malformed or repeated line, so a typo fails at import."""
    found: list[Method] = []
    seen: set[tuple[str, str]] = set()
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        name, *flags = line.split()
        service, dot, method = name.partition(".")
        if not dot or not NAME.fullmatch(service) or not NAME.fullmatch(method):
            raise ValueError(f"catalog line {number}: {name!r} is not Service.method")
        majors = {int(flag) for flag in flags if flag.isdigit()}
        unknown = {flag for flag in flags if not flag.isdigit() and flag != "memory"}
        if unknown or not majors <= set(MAJORS):
            raise ValueError(f"catalog line {number}: unknown flags in {line!r}")
        if (service, method) in seen:
            raise ValueError(f"catalog line {number}: {name} is listed twice")
        seen.add((service, method))
        found.append(Method(service, method, frozenset(majors or MAJORS), "memory" in flags))
    return tuple(found)


METHODS: tuple[Method, ...] = _parse(_DATA)


def _for(major: int) -> Iterable[Method]:
    return (m for m in METHODS if major in m.majors)


def has(major: int, service: str, method: str) -> bool:
    """Whether the catalog lists ``service.method`` for OMV ``major`` (exact names; case matters)."""
    return any(m.service == service and m.method == method for m in _for(major))


def names(major: int) -> list[str]:
    """Every ``Service.method`` the catalog lists for OMV ``major``, sorted."""
    return sorted(m.name for m in _for(major))


def services(major: int) -> dict[str, list[str]]:
    """The catalog for OMV ``major``: each service's method names, both sorted."""
    out: dict[str, list[str]] = {}
    for m in sorted(_for(major), key=lambda m: (m.service, m.method)):
        out.setdefault(m.service, []).append(m.method)
    return out
