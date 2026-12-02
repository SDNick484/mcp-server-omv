"""The method catalog: which OMV RPC methods exist, per OMV major. Section 6 of docs/plans/v1.md.

OMV has no RPC that lists its services or methods (section 3), so this is a catalog and not a live listing.
ASSUMPTION O-CATALOG: it is hand-compiled from the OMV source listing in docs/plans/v1.md (sections 3 and 4, read
in openmediavault 7.x at 7.7.24 and master at 8.8.1), plus methods of the same services added from memory of that
source. It was not generated from a NAS, and HARDWARE_VALIDATION.md step 6 compares it with one. Hardware run 1 did,
on OMV 8.2.7 and 8.8.1: five lines it found missing were not in the source either (``Apt.getSettings``,
``Apt.setSettings``, ``FileSystemMgmt.mount``, ``FileSystemMgmt.umount``, ``FsTab.getList``) and were removed (issue
#40). ``EnvVars`` came in OMV 8.2.8, so on 8.0 to 8.2.7 its four lines name methods the NAS lacks; the catalog has no
minor versions, and ``omv_rpc`` refuses every ``EnvVars`` call anyway.

``omv_list_methods`` serves it, filtered by the services the NAS has, and says what it is. Nothing here decides
whether a call is allowed: that is ``policy.check`` alone, and a method missing from the catalog is not refused
for that reason (``omv_rpc`` may still call it, and the policy treats an unknown method as a write).

The data is ``_DATA`` below, one method per line, sorted by service::

    Service.method              on both majors, named in the plan's source listing
    Service.method  8           on OMV 8 only (7: on OMV 7 only)
    Service.method  memory      added from memory of the OMV source, not named in the plan; less certain

``tests/test_catalog.py`` checks every line against the runner's name pattern and that every method a curated
tool calls is here for both majors. A task that makes a tool call a method adds its line here.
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
    8: "openmediavault master at 8.8.1",
}

# One method per line; see the module docstring for the flags. Add a line, do not reflow.
_DATA = """
Apt.enumerateUpgraded
Apt.getChangeLog
Apt.getSoftwareSettings  memory
Apt.getUpgradedList  memory
Apt.install
Apt.setSoftwareSettings
Apt.update
Apt.upgrade
Apt.upload
CertificateMgmt.create  memory
CertificateMgmt.createSsh  memory
CertificateMgmt.delete  memory
CertificateMgmt.deleteSsh  memory
CertificateMgmt.get  memory
CertificateMgmt.getDetail  memory
CertificateMgmt.getList  memory
CertificateMgmt.getSsh  memory
CertificateMgmt.getSshList  memory
CertificateMgmt.set  memory
CertificateMgmt.setSsh  memory
Config.applyChanges
Config.applyChangesBg
Config.delete
Config.get
Config.isDirty
Config.revertChanges
Config.set
Cron.delete  memory
Cron.execute
Cron.get  memory
Cron.getList  memory
Cron.set  memory
DiskMgmt.enumerateDevices
DiskMgmt.getHdParm  memory
DiskMgmt.getList  memory
DiskMgmt.rescan  memory
DiskMgmt.setHdParm  memory
DiskMgmt.wipe
EmailNotification.get
EmailNotification.sendTestEmail  memory
EmailNotification.set  memory
EnvVars.delete  8 memory
EnvVars.get  8 memory
EnvVars.getList  8 memory
EnvVars.set  8 memory
Exec.getOutput
Exec.isRunning
Exec.stop
FileSystemMgmt.create
FileSystemMgmt.createBtrfs
FileSystemMgmt.enumerateFilesystems
FileSystemMgmt.enumerateMountedFilesystems
FileSystemMgmt.getCandidates  memory
FileSystemMgmt.getList  memory
FileSystemMgmt.grow
FileSystemMgmt.umountByDir
FileSystemMgmt.umountByFsName
FolderBrowser.get  memory
FsTab.delete
FsTab.enumerateEntries  memory
FsTab.get  memory
FsTab.set
Iptables.getRules  memory
Iptables.getRules6  memory
Iptables.setRules  memory
Iptables.setRules6  memory
LogFile.clear
LogFile.getContent
LogFile.getList  memory
MdMgmt.add  memory
MdMgmt.create  memory
MdMgmt.delete  memory
MdMgmt.enumerateDevices
MdMgmt.getCandidates  memory
MdMgmt.getDetail
MdMgmt.getList
MdMgmt.grow  memory
MdMgmt.remove  memory
MdMgmt.setSyncAction  8
NFS.deleteShare
NFS.getSettings
NFS.getShare  memory
NFS.getShareList
NFS.setSettings  memory
NFS.setShare
Network.deleteInterface  memory
Network.enumerateConfiguredDevices  memory
Network.enumerateDevices  memory
Network.getBondIface  memory
Network.getBridgeIface  memory
Network.getEthernetIface  memory
Network.getGeneralSettings  memory
Network.getInterfaceList  memory
Network.getVlanIface  memory
Network.getWirelessIface  memory
Network.setBondIface  memory
Network.setBridgeIface  memory
Network.setEthernetIface  memory
Network.setGeneralSettings  memory
Network.setVlanIface  memory
Network.setWirelessIface  memory
Plugin.enumeratePlugins
Plugin.getList  memory
Plugin.install
Plugin.remove
Plugin.upload
PowerMgmt.deleteScheduledJob  memory
PowerMgmt.executeScheduledJob
PowerMgmt.get  memory
PowerMgmt.getScheduleList  memory
PowerMgmt.getScheduledJob  memory
PowerMgmt.set  memory
PowerMgmt.setScheduledJob
Quota.get  memory
Quota.set
Rsync.delete
Rsync.execute
Rsync.get  memory
Rsync.getList  memory
Rsync.set
Rsyncd.deleteModule  memory
Rsyncd.getModule  memory
Rsyncd.getModuleList  memory
Rsyncd.getSettings
Rsyncd.setModule
Rsyncd.setSettings  memory
SMB.deleteShare
SMB.emptyRecycleBin
SMB.getSettings
SMB.getShare  memory
SMB.getShareList
SMB.setSettings  memory
SMB.setShare
SSH.get
SSH.set
Services.getStatus
ShareMgmt.delete
ShareMgmt.deleteSnapshot
ShareMgmt.enumerateSharedFolders
ShareMgmt.get  memory
ShareMgmt.getCandidates
ShareMgmt.getFileACL  memory
ShareMgmt.getList
ShareMgmt.getPath  memory
ShareMgmt.getPrivileges  memory
ShareMgmt.restoreSnapshot
ShareMgmt.set
ShareMgmt.setFileACL
ShareMgmt.setPrivileges  memory
Smart.deleteScheduledTest  memory
Smart.executeScheduledTest
Smart.getAttributes
Smart.getInformation
Smart.getList
Smart.getScheduleList
Smart.getScheduledTest  memory
Smart.getSelfTestLogs
Smart.getSettings  memory
Smart.setScheduledTest  memory
Smart.setSettings  memory
System.getCpuGovernors  8
System.getDiagnosticReport
System.getInformation
System.getShells  memory
System.getTimeSettings  memory
System.getTimeZoneList  memory
System.hibernate
System.noop
System.reboot
System.setDate
System.setTimeSettings  memory
System.shutdown
System.standby
System.suspend
UserMgmt.authUser
UserMgmt.deleteGroup  memory
UserMgmt.deleteUser  memory
UserMgmt.enumerateAllGroups  memory
UserMgmt.enumerateAllUsers  memory
UserMgmt.enumerateGroups  memory
UserMgmt.enumerateUsers  memory
UserMgmt.getGroup  memory
UserMgmt.getGroupList  memory
UserMgmt.getSettings  memory
UserMgmt.getUser  memory
UserMgmt.getUserList  memory
UserMgmt.importGroups  memory
UserMgmt.importUsers  memory
UserMgmt.setGroup  memory
UserMgmt.setPasswordByContext  memory
UserMgmt.setSettings  memory
UserMgmt.setUser  memory
WebGui.getSettings  memory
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
