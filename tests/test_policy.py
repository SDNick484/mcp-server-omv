"""The call policy (policy.py), rule by rule, against section 4 of docs/plans/v1.md.

Each rule has at least one allowed and one denied example. The deny list is checked against the plan's own list,
group by group, and the last section checks the property that matters: no call the policy refuses reaches the
runner, whatever the caller, the origin, or the writes switch.
"""

from __future__ import annotations

import dataclasses
import itertools
import random
import re
from pathlib import Path
from typing import Any

import pytest

from omv_mcp import policy
from omv_mcp.client import OmvClient
from omv_mcp.config import Settings
from omv_mcp.errors import OmvDenied
from omv_mcp.policy import DENY, GRANTS, GROUPS, RPC_READS, RPC_WRITES, Origin, Permit, check, is_read

ALL_ORIGINS = list(Origin)
# Params that pass rule 8 for the writes it screens: what omv_create_shared_folder and omv_create_nfs_share send.
RPC_VALID_PARAMS: dict[tuple[str, str], dict[str, Any]] = {
    ("ShareMgmt", "set"): {
        "uuid": "fa4b1c66-ef79-11e5-87a0-0002b3a176b4",
        "reldirpath": "roms/",
        "mntentref": "5c0e2b0a-3b5e-4a7a-9d0e-6a1f1c2d3e03",
    },
    ("NFS", "setShare"): {"client": "192.0.2.0/24", "options": "ro"},
    ("Smart", "setScheduledTest"): {"uuid": "fa4b1c66-ef79-11e5-87a0-0002b3a176b4", "devicefile": "/dev/sda"},
}
BG = "/tmp/bgstatusAbC123"


def allowed(service: str, method: str, params: dict[str, Any] | None = None, *, writes: bool, origin=Origin.TOOL):
    return check(service, method, params or {}, writes, origin=origin).allowed


# --- rule 5: reads ------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "service, method",
    [
        ("System", "getInformation"),
        ("System", "noop"),
        ("DiskMgmt", "enumerateDevices"),
        ("ShareMgmt", "getList"),
        ("SMB", "getSettings"),
        ("SSH", "get"),
        ("Services", "getStatus"),
        ("Plugin", "enumeratePlugins"),
        ("Foo", "isEnabled"),
        ("Foo", "hasThing"),
        ("Foo", "listThings"),
        ("Cron", "getList"),  # a read of a service whose writes are denied
        ("UserMgmt", "getSettings"),  # getUserList returns keys and e-mail: only the account tools (#14)
        ("Network", "getGeneralSettings"),
    ],
)
@pytest.mark.parametrize("writes", [False, True])
def test_reads_are_allowed_in_every_mode(service, method, writes):
    decision = check(service, method, {}, writes)
    assert decision.allowed and decision.kind == "read", decision.reason


@pytest.mark.parametrize(
    "method",
    [
        "getInformationBg",  # ends in Bg: a background job, not a read
        "enumerateDevicesBg",
        "getaway",  # starts with "get" but is not get<Something>
        "isolate",
        "listen",
        "hashPassword",
        "Getinformation",  # case matters for the read rule
        "GETINFORMATION",
        "fetchStatus",
        "set",
        "frobnicate",
    ],
)
def test_what_is_not_a_read_is_a_write(method):
    assert not is_read("Foo", method)
    off = check("Foo", method, {}, False)
    assert not off.allowed and off.kind == "write"
    on = check("Foo", method, {}, True)
    assert on.allowed and on.kind == "write"


def test_noop_is_a_read_only_on_system():
    assert is_read("System", "noop")
    assert not is_read("Foo", "noop")


# --- rule 6: writes -----------------------------------------------------------------------------
def test_a_write_needs_the_switch_and_says_which():
    off = check("ShareMgmt", "set", {"name": "roms"}, False)
    assert not off.allowed and off.kind == "write" and off.permit is None
    assert "OMV_ALLOW_WRITES=1" in off.reason
    on = check("ShareMgmt", "set", {"name": "roms"}, True)
    assert on.allowed and on.kind == "write" and on.reason == ""


@pytest.mark.parametrize("seed", range(5))
def test_unknown_is_never_a_read(seed):
    rng = random.Random(seed)
    letters = "abcdefghijklmnopqrstuvwxyz"
    for _ in range(200):
        method = rng.choice("cdfmnoprstuwxyz") + "".join(rng.choice(letters + letters.upper()) for _ in range(8))
        decision = check("Unknown" + str(seed), method, {}, False)
        assert decision.kind == "write" and not decision.allowed, method


# --- sensitive reads ----------------------------------------------------------------------------
SENSITIVE = [
    ("Config", "get"),
    ("Config", "getlist"),
    ("Config", "getList"),
    ("Config", "isDirty"),
    ("CertificateMgmt", "getList"),
    ("CertificateMgmt", "getSshList"),
    ("FolderBrowser", "get"),
    ("LogFile", "getContent"),
    ("System", "getDiagnosticReport"),
    ("EmailNotification", "get"),
    ("Apt", "getChangeLog"),
    ("UserMgmt", "authUser"),
    ("LogFile", "getList"),  # issue 27, finding 1: the same lines as getContent
    ("LogFile", "enumerateLogs"),  # LogFile.* as a whole
    ("Rsync", "get"),  # finding 2: rsync job passwords
    ("Rsync", "getList"),
    ("Rsyncd", "getModule"),  # finding 3: module user secrets
    ("Rsyncd", "getModuleList"),
    ("Network", "getWirelessIface"),  # finding 4: the Wi-Fi passphrase
    ("Network", "enumerateConfiguredDevices"),
    ("Network", "getInterfaceList"),
    # Issue #86: the one-device read and every alias OMV answers with it (a Wi-Fi device's passphrase), the proxy
    # passwords, and the other methods that hand out configured devices or accounts.
    ("Network", "getInterface"),
    ("Network", "getEthernetIface"),
    ("Network", "getBondIface"),
    ("Network", "getBridgeIface"),
    ("Network", "getVlanIface"),
    ("Network", "getProxy"),
    ("UserMgmt", "getUserByContext"),
    ("UserMgmt", "enumerateSystemUsers"),
    ("UserMgmt", "enumerateSystemGroups"),
    ("Config", "getlist"),
]


@pytest.mark.parametrize("service, method", SENSITIVE)
@pytest.mark.parametrize("writes", [False, True])
@pytest.mark.parametrize("origin", ALL_ORIGINS)
def test_sensitive_reads_are_denied_in_every_mode(service, method, writes, origin):
    if origin is Origin.RSYNC and (service, method) in RSYNC_GRANTED:
        return  # the rsync tools' grants (issue #15), tested at the end
    decision = check(service, method, {}, writes, origin=origin)
    assert not decision.allowed and decision.kind == "denied"
    assert decision.group in ("sensitive", "accounts"), decision.group  # CertificateMgmt is in both


@pytest.mark.parametrize("origin", ALL_ORIGINS)
def test_a_read_next_to_a_sensitive_one_is_still_allowed(origin):
    assert allowed("Apt", "getSettings", writes=False)
    assert allowed("EmailNotification", "getSettings", writes=False)
    for service, method in (
        ("Rsyncd", "getSettings"),
        ("Network", "getGeneralSettings"),
        ("Network", "enumerateDevices"),
        ("FileSystemMgmt", "enumerateFilesystems"),
    ):
        assert allowed(service, method, writes=False, origin=origin), (service, method, origin)


# --- Exec: the job tools only ---------------------------------------------------------------------
@pytest.mark.parametrize("method", ["getOutput", "stop", "isRunning", "start", "enumerate", "getList"])
@pytest.mark.parametrize("writes", [False, True])
@pytest.mark.parametrize("origin", [Origin.RPC, Origin.TOOL, Origin.CHANGES])
def test_exec_is_denied_to_everyone_but_the_job_tools(method, writes, origin):
    decision = check("Exec", method, {"filename": BG, "pos": 0}, writes, origin=origin)
    assert not decision.allowed and decision.group == "internal-jobs"


@pytest.mark.parametrize("writes", [False, True])
def test_the_job_tools_may_follow_and_stop_their_jobs(writes):
    for method, params in (("getOutput", {"filename": BG, "pos": 0}), ("stop", {"filename": BG})):
        decision = check("Exec", method, params, writes, origin=Origin.JOBS)
        assert decision.allowed and decision.kind == "granted", decision.reason


@pytest.mark.parametrize(
    "filename",
    [
        None,
        "",
        "/tmp/bgstatus",
        "/tmp/bgstatus../../etc/passwd",
        "/tmp/bgstatusAbc/../x",
        "/tmp/bgstatusAbc\n",
        "/tmp/bgstatusAbc ",
        "/etc/passwd",
        "tmp/bgstatusAbc",
        "/tmp/BGSTATUSabc",
        "/tmp/bgstatusAbc;id",
        ["/tmp/bgstatusAbc"],
        7,
    ],
)
def test_the_job_tools_may_only_name_a_status_file(filename):
    params: dict[str, Any] = {"pos": 0} if filename is None else {"filename": filename, "pos": 0}
    assert not allowed("Exec", "getOutput", params, writes=True, origin=Origin.JOBS)
    assert not allowed("Exec", "stop", params, writes=True, origin=Origin.JOBS)


def test_the_job_tools_never_get_is_running():
    # Exec.isRunning deletes the status file of a finished job (section 3), so nothing may call it.
    assert not allowed("Exec", "isRunning", {"filename": BG}, writes=True, origin=Origin.JOBS)


def test_grants_match_exact_names_only():
    for service, method in (("exec", "getOutput"), ("Exec", "getoutput"), ("Exec", "GETOUTPUT")):
        assert not allowed(service, method, {"filename": BG, "pos": 0}, writes=True, origin=Origin.JOBS)


def test_the_job_tools_may_refresh_the_package_index_with_writes_off():
    assert allowed("Apt", "update", writes=False, origin=Origin.JOBS)
    assert not allowed("Apt", "update", writes=False, origin=Origin.RPC)


# --- Config apply and revert: the change tools only -------------------------------------------------
APPLY = ["applyChanges", "applyChangesBg", "revertChanges"]


@pytest.mark.parametrize("method", APPLY)
@pytest.mark.parametrize("writes", [False, True])
@pytest.mark.parametrize("origin", [Origin.RPC, Origin.TOOL, Origin.JOBS])
def test_apply_and_revert_are_denied_to_everyone_but_the_change_tools(method, writes, origin):
    decision = check("Config", method, {"modules": [], "force": False}, writes, origin=origin)
    assert not decision.allowed and decision.group == "internal-changes"


@pytest.mark.parametrize("method", APPLY)
def test_the_change_tools_may_apply_and_revert_with_writes_on(method):
    on = check("Config", method, {"modules": [], "force": False}, True, origin=Origin.CHANGES)
    assert on.allowed and on.kind == "granted"
    off = check("Config", method, {"modules": [], "force": False}, False, origin=Origin.CHANGES)
    assert not off.allowed and "OMV_ALLOW_WRITES=1" in off.reason


def test_the_change_tools_get_nothing_else_of_config():
    for method in ("get", "set", "delete", "getlist", "isDirty"):
        assert not allowed("Config", method, writes=True, origin=Origin.CHANGES)


def test_omv_rpc_has_no_grants_at_all():
    assert not [g for g in GRANTS if g.origin in (Origin.RPC, Origin.TOOL)]


def test_omv_rpc_can_never_reach_exec_or_config_apply():
    params = [{}, {"filename": BG}, {"filename": BG, "pos": 0}, {"modules": [], "force": True}]
    methods = [("Exec", m) for m in ("getOutput", "stop", "isRunning", "x")] + [("Config", m) for m in APPLY]
    for (service, method), p, writes in itertools.product(methods, params, (False, True)):
        assert not allowed(service, method, p, writes=writes, origin=Origin.RPC), (service, method, p)


# --- the deny list: every group in section 4, every entry it names ------------------------------
# (group, service, method) as section 4 lists them; "*" entries are represented by a few methods each.
PLAN_DENY = [
    ("command", "Cron", "set"),
    ("command", "Cron", "delete"),
    ("command", "Cron", "execute"),
    ("command", "Cron", "somethingNew"),
    ("command", "Config", "set"),
    ("command", "Config", "delete"),
    ("command", "Rsync", "set"),
    ("command", "Rsync", "delete"),
    ("command", "Rsync", "execute"),
    ("command", "PowerMgmt", "setScheduledJob"),
    ("command", "PowerMgmt", "executeScheduledJob"),
    ("command", "EnvVars", "set"),
    ("command", "EnvVars", "delete"),
    ("command", "Rsyncd", "setModule"),
    ("packages", "Apt", "install"),
    ("packages", "Apt", "upgrade"),
    ("packages", "Apt", "upload"),
    ("packages", "Apt", "setSoftwareSettings"),
    ("packages", "Apt", "setSettings"),  # issue 27, finding 8: every Apt.set*
    ("packages", "Apt", "setSomethingNew"),
    ("packages", "Plugin", "install"),
    ("packages", "Plugin", "remove"),
    ("packages", "Plugin", "upload"),
    ("accounts", "UserMgmt", "setUser"),
    ("accounts", "UserMgmt", "deleteUser"),
    ("accounts", "UserMgmt", "setPasswordByContext"),
    ("accounts", "CertificateMgmt", "create"),
    ("accounts", "CertificateMgmt", "set"),
    ("accounts", "CertificateMgmt", "getList"),
    ("accounts", "WebGui", "setSettings"),
    ("accounts", "SSH", "set"),
    ("destruction", "DiskMgmt", "wipe"),
    ("destruction", "FileSystemMgmt", "create"),
    ("destruction", "FileSystemMgmt", "createBtrfs"),
    ("destruction", "FileSystemMgmt", "grow"),
    ("destruction", "FileSystemMgmt", "umountByFsName"),
    ("destruction", "FileSystemMgmt", "umountByDir"),
    ("destruction", "FileSystemMgmt", "umount"),  # issue 27, finding 7
    ("destruction", "FsTab", "set"),
    ("destruction", "FsTab", "delete"),
    ("destruction", "FileSystemMgmt", "setMountPoint"),  # issue 86: FsTab.set as one call
    ("destruction", "MdMgmt", "create"),
    ("destruction", "MdMgmt", "delete"),
    ("destruction", "MdMgmt", "setSyncAction"),
    ("destruction", "ShareMgmt", "delete"),
    ("destruction", "ShareMgmt", "deleteSnapshot"),
    ("destruction", "ShareMgmt", "restoreSnapshot"),
    ("destruction", "ShareMgmt", "setFileACL"),
    ("destruction", "ShareMgmt", "setSnapshotLifecycle"),  # issue 86: an hourly job deletes old snapshots
    ("destruction", "SMB", "deleteShare"),
    ("destruction", "NFS", "deleteShare"),
    ("destruction", "MiniDLNA", "deleteShare"),
    ("destruction", "SMB", "emptyRecycleBin"),
    ("destruction", "LogFile", "clear"),
    ("destruction", "Quota", "set"),
    ("destruction", "Quota", "setByTypeName"),  # issue 86
    ("destruction", "Quota", "delete"),
    ("availability", "System", "reboot"),
    ("availability", "System", "shutdown"),
    ("availability", "System", "standby"),
    ("availability", "System", "suspend"),
    ("availability", "System", "hibernate"),
    ("availability", "System", "setDate"),
    ("availability", "Network", "setGeneralSettings"),
    ("availability", "Network", "setEthernetIface"),
    ("availability", "Network", "deleteInterface"),
    ("availability", "Iptables", "setRule"),
    ("availability", "Iptables", "deleteRule"),
    ("internal-jobs", "Exec", "getOutput"),
    ("internal-jobs", "Exec", "stop"),
    ("internal-changes", "Config", "applyChanges"),
    ("internal-changes", "Config", "applyChangesBg"),
    ("internal-changes", "Config", "revertChanges"),
    ("internal-changes", "Config", "revertChangesBg"),  # issue 86
    ("command", "ShareMgmt", "createScheduledSnapshotTask"),  # issue 86: a root cron job
    ("sensitive", "Syslog", "setSettings"),  # issue 86: sends the log lines to a host the caller names
    ("packages", "Apt", "setUpdatesSettings"),  # issue 86
    ("accounts", "CertificateMgmt", "copySshId"),
    ("accounts", "UserMgmt", "setUserByContext"),
    ("accounts", "UserMgmt", "verifyChallenge"),
    ("command", "EnvVars", "apply"),
    ("command", "EnvVars", "applyBg"),
    ("internal-jobs", "Exec", "attach"),
    ("internal-jobs", "Exec", "enumerate"),
]
NOT_IN_V1 = {"command", "packages", "accounts", "destruction", "availability"}


def test_every_group_of_section_4_is_present_with_a_reason():
    expected = NOT_IN_V1 | {"sensitive", "internal-jobs", "internal-changes", "extraoptions"}
    assert set(GROUPS) == expected
    assert all(reason.strip() for reason in GROUPS.values())
    in_list = {entry.group for entry in DENY}
    assert in_list == expected - {"extraoptions"}  # extraoptions is a rule on params, not a list entry


def test_the_deny_list_is_well_formed():
    for entry in DENY:
        assert entry.group in GROUPS, entry
        assert policy.NAME.fullmatch(entry.service), entry
        method = entry.method.removesuffix("*")
        assert entry.method == "*" or policy.NAME.fullmatch(method), entry
        assert not entry.writes_only or entry.method == "*", entry


@pytest.mark.parametrize("group, service, method", PLAN_DENY)
@pytest.mark.parametrize("origin", ALL_ORIGINS)
def test_every_entry_of_section_4_is_denied_with_writes_on(group, service, method, origin):
    decision = check(service, method, {}, True, origin=origin)
    if origin is Origin.JOBS and service == "Exec" or origin is Origin.CHANGES and method in APPLY:
        return  # the grants, tested above
    if origin is Origin.RSYNC and (service, method) in RSYNC_GRANTED:
        return  # the rsync tools' grants (issue #15), tested at the end
    if origin is Origin.UPDATES and (service, method) in UPDATES_GRANTED:
        return  # omv_install_updates's grants, tested at the end
    assert not decision.allowed and decision.kind == "denied", decision
    assert decision.group == group, (decision.group, group)
    if group in NOT_IN_V1:
        assert "not in v1" in decision.reason


@pytest.mark.parametrize("group, service, method", PLAN_DENY)
def test_the_deny_list_ignores_case(group, service, method):
    for s, m in ((service.lower(), method), (service, method.upper()), (service.upper(), method.lower())):
        if not policy.NAME.fullmatch(s):
            continue
        decision = check(s, m, {}, True, origin=Origin.RPC)
        assert not decision.allowed, (s, m)


def test_writes_only_entries_leave_reads_alone():
    for service in ("Cron", "EnvVars", "UserMgmt", "MdMgmt", "Network", "Iptables"):
        assert allowed(service, "getList", writes=False)
        assert not allowed(service, "set", writes=True)


# --- issue 27: the findings, one by one -----------------------------------------------------------
# (finding, service, method, a curated call next to it that must keep working, with that call's origin and switch)
FINDINGS = [
    (1, "LogFile", "getList", ("System", "getInformation", Origin.TOOL, False)),
    (2, "Rsync", "get", ("Rsyncd", "getSettings", Origin.TOOL, False)),
    (2, "Rsync", "getList", ("Rsyncd", "getSettings", Origin.TOOL, False)),
    (3, "Rsyncd", "getModule", ("Rsyncd", "getSettings", Origin.TOOL, False)),
    (3, "Rsyncd", "getModuleList", ("Rsyncd", "getSettings", Origin.TOOL, False)),
    (4, "Network", "getWirelessIface", ("Network", "getGeneralSettings", Origin.TOOL, False)),
    (4, "Network", "enumerateConfiguredDevices", ("Network", "getGeneralSettings", Origin.TOOL, False)),
    (5, "RemoteMount", "getList", ("MdMgmt", "enumerateDevices", Origin.TOOL, False)),
    (5, "Ldap", "get", ("MdMgmt", "enumerateDevices", Origin.TOOL, False)),
    (5, "MdMgmt", "enumerateDevices", ("MdMgmt", "enumerateDevices", Origin.TOOL, False)),
    (6, "Compose", "setContainer", ("Smart", "executeScheduledTest", Origin.JOBS, True)),
    (6, "Kvm", "doCommand", ("ShareMgmt", "set", Origin.TOOL, True)),
    (6, "MdMgmt", "create", ("Config", "applyChangesBg", Origin.CHANGES, True)),
    (7, "FileSystemMgmt", "umount", ("FileSystemMgmt", "enumerateFilesystems", Origin.TOOL, False)),
    (8, "Apt", "setSettings", ("Apt", "update", Origin.JOBS, False)),
    (8, "Apt", "setSomethingNew", ("Apt", "enumerateUpgraded", Origin.TOOL, False)),
]


@pytest.mark.parametrize("finding, service, method, curated", FINDINGS)
@pytest.mark.parametrize("writes", [False, True])
def test_each_finding_is_refused_to_omv_rpc_and_curated_calls_still_work(finding, service, method, curated, writes):
    decision = check(service, method, {}, writes, origin=Origin.RPC)
    assert not decision.allowed and decision.kind == "denied", (finding, decision)
    assert "OMV_ALLOW_WRITES" not in decision.reason  # the switch would not help, so it is not offered
    c_service, c_method, c_origin, c_writes = curated
    assert allowed(c_service, c_method, writes=c_writes, origin=c_origin), (finding, curated)


@pytest.mark.parametrize("finding, service, method, _curated", [f for f in FINDINGS if f[0] not in (5, 6)])
@pytest.mark.parametrize("origin", ALL_ORIGINS)
def test_findings_on_the_deny_list_are_refused_to_every_origin(finding, service, method, _curated, origin):
    if origin is Origin.RSYNC and (service, method) in RSYNC_GRANTED:
        return  # the rsync tools' grants (issue #15), tested at the end
    decision = check(service, method, {}, True, origin=origin)
    assert not decision.allowed and decision.group in ("sensitive", "destruction", "packages"), (finding, decision)


@pytest.mark.parametrize("service", ["RemoteMount", "Ldap", "Compose", "MdMgmt", "Zfs", "Kvm", "smb", "SYSTEM"])
@pytest.mark.parametrize("writes", [False, True])
def test_omv_rpc_reads_only_core_services(service, writes):
    decision = check(service, "getList", {}, writes, origin=Origin.RPC)
    assert not decision.allowed and decision.group == policy.RPC_READ_REFUSED
    assert "plugin" in decision.reason and "omv_rpc" in decision.reason
    # the curated tools are not limited by the list (the storage tool reads MdMgmt with Origin.TOOL)
    assert allowed(service, "getList", writes=writes, origin=Origin.TOOL)


@pytest.mark.parametrize("service", ["Compose", "RemoteMount", "Kvm", "UserMgmt", "System", "Apt", "Cron", "Plugin"])
@pytest.mark.parametrize("writes", [False, True])
def test_omv_rpc_writes_only_to_its_short_list(service, writes):
    decision = check(service, "setThing", {}, writes, origin=Origin.RPC)
    assert not decision.allowed and decision.kind == "denied"
    assert "not in v1" in decision.reason and "OMV_ALLOW_WRITES" not in decision.reason
    assert decision.group in (policy.RPC_WRITE_REFUSED, *GROUPS)  # Cron and UserMgmt hit the deny list first


def test_curated_tools_keep_todays_write_rules():
    for origin in (Origin.TOOL, Origin.JOBS, Origin.CHANGES):
        assert allowed("Compose", "setThing", writes=True, origin=origin)
        assert not allowed("Compose", "setThing", writes=False, origin=origin)


@pytest.mark.parametrize(
    "service, method",
    [
        ("SMB", "setShare"),
        ("SMB", "setSettings"),
        ("NFS", "setShare"),
        ("ShareMgmt", "set"),
        ("ShareMgmt", "setPrivileges"),
        ("Smart", "setScheduledTest"),
        ("Smart", "executeScheduledTest"),
        ("Rsyncd", "setSettings"),
    ],
)
def test_omv_rpc_writes_on_the_list_need_the_switch(service, method):
    params = RPC_VALID_PARAMS.get((service, method), {})
    on = check(service, method, params, True, origin=Origin.RPC)
    assert on.allowed and on.kind == "write", on.reason
    off = check(service, method, params, False, origin=Origin.RPC)
    assert not off.allowed and off.kind == "write" and "OMV_ALLOW_WRITES=1" in off.reason


@pytest.mark.parametrize(
    "service, method, group",
    [
        ("SMB", "deleteShare", "destruction"),
        ("NFS", "deleteShare", "destruction"),
        ("MiniDLNA", "deleteShare", "destruction"),
        ("SMB", "emptyRecycleBin", "destruction"),
        ("ShareMgmt", "delete", "destruction"),
        ("ShareMgmt", "setFileACL", "destruction"),
        ("Rsyncd", "setModule", "command"),
    ],
)
def test_the_deny_list_applies_inside_the_write_list(service, method, group):
    decision = check(service, method, {}, True, origin=Origin.RPC)
    assert not decision.allowed and decision.group == group


def test_extraoptions_applies_inside_the_write_list():
    decision = check("SMB", "setShare", {"extraoptions": "force user = root"}, True, origin=Origin.RPC)
    assert not decision.allowed and decision.group == "extraoptions"


def test_the_allow_lists_match_exact_names():
    assert allowed("SMB", "getShareList", writes=False, origin=Origin.RPC)
    assert not allowed("smb", "getShareList", writes=False, origin=Origin.RPC)
    assert allowed("SMB", "setShare", writes=True, origin=Origin.RPC)
    assert not allowed("Smb", "setShare", writes=True, origin=Origin.RPC)


def test_the_allow_lists_are_well_formed():
    assert len(set(RPC_READS)) == len(RPC_READS)
    for service in [*RPC_READS, *RPC_WRITES]:
        assert policy.NAME.fullmatch(service), service
    assert set(RPC_WRITES) == {"SMB", "NFS", "ShareMgmt", "Smart", "Rsyncd"}
    assert all(reason.strip() for reason in RPC_WRITES.values())
    assert "MdMgmt" not in RPC_READS and "MdMgmt" not in RPC_WRITES  # a plugin service
    # nothing on the lists is wholly denied: each could otherwise be removed
    for service in RPC_READS:
        assert allowed(service, "getSomething", writes=False, origin=Origin.RPC), service


def test_omv_rpc_reads_every_core_service_the_curated_tools_read():
    from omv_mcp.client import OPTIONAL_SERVICES
    from omv_mcp.toolsets.services import SETTINGS

    required = {"System", "Plugin", "DiskMgmt", "Smart", "FileSystemMgmt", "ShareMgmt", "SMB", "NFS", "Services"}
    required |= {"SSH", "Rsyncd", "Apt"}
    required |= {spec.name for spec in OPTIONAL_SERVICES if spec.plugin is None}  # the probes
    required |= {source.service for source in SETTINGS.values()}
    root = Path(policy.__file__).parent
    called = re.compile(r'\b(?:call|list_all)\(\s*"([A-Za-z][A-Za-z0-9]*)",\s*"([A-Za-z][A-Za-z0-9]*)"')
    for path in root.rglob("*.py"):
        if path.name != "policy.py":
            for service, method in called.findall(path.read_text()):
                if check(service, method, {}, False).kind == "read":  # a read, not a grant or a write
                    required.add(service)
    plugin_services = {spec.name for spec in OPTIONAL_SERVICES if spec.plugin is not None}
    assert required - plugin_services <= set(RPC_READS), (required - plugin_services) - set(RPC_READS)


@pytest.mark.parametrize(
    "service, method, params, writes",
    [
        ("System", "getInformation", {}, False),
        ("SMB", "getShareList", {"start": 0, "limit": 5}, False),
        ("ShareMgmt", "getList", {"start": 0, "limit": 5}, False),
        ("Plugin", "enumeratePlugins", {}, False),
        ("Services", "getStatus", {}, False),
        ("SSH", "get", {}, False),
        ("Smart", "getList", {"start": 0, "limit": 1}, False),
        ("System", "noop", {}, False),
        ("SMB", "setShare", {"uuid": "x"}, True),
        ("ShareMgmt", "set", {"name": "roms", **RPC_VALID_PARAMS[("ShareMgmt", "set")]}, True),
    ],
)
def test_what_omv_rpc_may_still_do(service, method, params, writes):
    assert allowed(service, method, params, writes=writes, origin=Origin.RPC)


# --- extraoptions at any depth ------------------------------------------------------------------
@pytest.mark.parametrize(
    "params",
    [
        {"extraoptions": "force user = root"},
        {"extraoptions": " "},
        {"EXTRAOPTIONS": "x"},
        {"ExtraOptions": ["x"]},
        {"share": {"extraoptions": "x"}},
        {"shares": [{"name": "a"}, {"name": "b", "extraoptions": {"k": "v"}}]},
        {"a": [[[[{"b": {"c": [{"extraoptions": 1}]}}]]]]},
    ],
)
@pytest.mark.parametrize("service, method", [("SMB", "setShare"), ("SMB", "getShareList"), ("Foo", "bar")])
def test_a_non_empty_extraoptions_is_denied_at_any_depth(params, service, method):
    decision = check(service, method, params, True)
    assert not decision.allowed and decision.group == "extraoptions"


@pytest.mark.parametrize("value", ["", None, [], {}])
def test_an_empty_extraoptions_is_fine(value):
    assert allowed("SMB", "setShare", {"uuid": "x", "extraoptions": value}, writes=True)
    assert allowed("SMB", "getShareList", {"nested": {"extraoptions": value}}, writes=False)


# --- rule 4's one exception: EXTRAOPTIONS -----------------------------------------------------------
NFS_SHARE = {"uuid": "x", "sharedfolderref": "y", "mntentref": "x", "client": "192.0.2.0/24", "options": "ro"}


@pytest.mark.parametrize("value", ["subtree_check", "no_subtree_check"])
def test_omv_create_nfs_share_may_send_its_subtree_choice_as_extraoptions(value):
    # OMV refuses an empty NFS.setShare extraoptions (O-NFS-SET, hardware run 1), so the tool sends one of two words.
    params = {**NFS_SHARE, "extraoptions": value}
    decision = check("NFS", "setShare", params, True, origin=Origin.TOOL)
    assert decision.allowed and decision.kind == "write"
    off = check("NFS", "setShare", params, False, origin=Origin.TOOL)  # still a write: the switch still decides
    assert not off.allowed and "OMV_ALLOW_WRITES=1" in off.reason


@pytest.mark.parametrize(
    "value",
    [
        "subtree_check,insecure",  # the web form's default, but insecure there loosens OMV's NFSv4 pseudo-root
        "no_root_squash",
        "insecure",
        "Subtree_check",  # exact values only
        " subtree_check",
        "subtree_check ",
        "rw",
        "anonuid=0",
        ["subtree_check"],
        {"subtree_check": True},
    ],
)
def test_no_other_nfs_extraoptions_is_allowed(value):
    assert not allowed("NFS", "setShare", {**NFS_SHARE, "extraoptions": value}, writes=True)


@pytest.mark.parametrize("origin", [o for o in ALL_ORIGINS if o is not Origin.TOOL])
def test_the_nfs_exception_belongs_to_the_curated_tools_only(origin):
    decision = check("NFS", "setShare", {**NFS_SHARE, "extraoptions": "subtree_check"}, True, origin=origin)
    assert not decision.allowed and decision.group == "extraoptions"


@pytest.mark.parametrize(("service", "method"), [("SMB", "setShare"), ("NFS", "setSettings"), ("nfs", "setShare")])
def test_the_nfs_exception_is_for_nfs_setshare_only(service, method):
    decision = check(service, method, {**NFS_SHARE, "extraoptions": "subtree_check"}, True, origin=Origin.TOOL)
    assert not decision.allowed and decision.group == "extraoptions"


@pytest.mark.parametrize(
    "more",
    [
        {"ExtraOptions": "no_root_squash"},
        {"EXTRAOPTIONS": "subtree_check"},
        {"nested": {"extraoptions": "no_root_squash"}},
        {"list": [{"extraoptions": "subtree_check"}]},
    ],
)
def test_the_nfs_exception_covers_the_top_level_key_and_nothing_else(more):
    params = {**NFS_SHARE, "extraoptions": "subtree_check", **more}
    decision = check("NFS", "setShare", params, True, origin=Origin.TOOL)
    assert not decision.allowed and decision.group == "extraoptions"


def test_every_extraoptions_exception_is_for_a_curated_origin_and_exact_names():
    assert policy.EXTRAOPTIONS
    for entry in policy.EXTRAOPTIONS:
        assert entry.origin is not Origin.RPC and entry.values
        assert all(re.fullmatch(r"[a-z_]+", value) for value in entry.values), entry  # bare option words


def test_extraoptions_cannot_ride_on_a_grant():
    params = {"modules": [], "force": False, "extraoptions": "x"}
    assert not allowed("Config", "applyChangesBg", params, writes=True, origin=Origin.CHANGES)


def test_params_nested_too_deeply_are_refused_not_walked():
    params: dict[str, Any] = {}
    inner = params
    for _ in range(40):
        inner["x"] = {}
        inner = inner["x"]
    decision = check("System", "getInformation", params, True)
    assert not decision.allowed and "nested too deeply" in decision.reason


# --- malformed calls --------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "service, method",
    [
        ("", "noop"),
        ("System", ""),
        ("System;reboot", "noop"),
        ("System", "noop;reboot"),
        ("System ", "noop"),
        ("System", "noop\n"),
        ("1System", "noop"),
        ("-oProxyCommand=x", "noop"),
        ("Systém", "noop"),
        ("System", "get٣"),
        ("A" * 65, "noop"),
        ("System", "../noop"),
    ],
)
def test_names_outside_the_pattern_are_denied(service, method):
    decision = check(service, method, {}, True, origin=Origin.TOOL)
    assert not decision.allowed and decision.kind == "denied" and "valid OMV" in decision.reason


@pytest.mark.parametrize("params", [[1, 2], "x", 3, {"x": {1, 2}}, {"x": float("nan")}, {"x": object()}])
def test_params_must_be_a_json_object(params):
    decision = check("System", "getInformation", params, True)
    assert not decision.allowed and "JSON object" in decision.reason


def test_none_params_are_an_empty_object():
    decision = check("System", "noop", None, False)
    assert decision.permit is not None and decision.permit.params_json == "{}"


# --- the Permit ---------------------------------------------------------------------------------------
def test_only_check_makes_a_permit():
    with pytest.raises(TypeError):
        Permit(object(), "System", "reboot", "{}", "write", Origin.TOOL, True)
    permit = check("System", "noop", {}, False).permit
    assert permit is not None
    with pytest.raises(TypeError):
        dataclasses.replace(permit, _method="reboot")  # type: ignore[type-var]
    with pytest.raises(AttributeError):
        permit.method = "reboot"  # type: ignore[misc]


def test_a_permit_carries_the_params_as_checked():
    params: dict[str, Any] = {"uuid": "x", "extraoptions": ""}
    permit = check("SMB", "setShare", params, True).permit
    assert permit is not None
    params["extraoptions"] = "force user = root"  # changing the caller's dict afterwards changes nothing
    assert permit.params == {"uuid": "x", "extraoptions": ""}
    assert permit.params_json == '{"uuid":"x","extraoptions":""}'
    unicode = check("Foo", "getX", {"name": "ünï"}, False).permit
    assert unicode is not None and unicode.params_json == '{"name":"\\u00fcn\\u00ef"}'
    assert unicode.params == {"name": "ünï"}


# --- the property: nothing refused reaches the runner -------------------------------------------------
class RecordingRunner:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    async def run(self, permit: Permit) -> Any:
        self.calls.append((permit.service, permit.method, permit.params))
        return None


def cases() -> list[tuple[str, str, dict[str, Any], Origin]]:
    rng = random.Random(1234)
    calls: list[tuple[str, str, dict[str, Any], Origin]] = []
    names = [(s, m) for _g, s, m in PLAN_DENY] + SENSITIVE
    names += [("System", "getInformation"), ("System", "noop"), ("ShareMgmt", "set"), ("Foo", "frobnicate")]
    names += [("Exec", "getOutput"), ("Exec", "isRunning"), ("Config", "applyChangesBg"), ("Apt", "update")]
    names += [("System;id", "noop"), ("System", "noop\n"), ("System", "get٣")]
    params = [
        {},
        {"filename": BG, "pos": 0},
        {"filename": "/etc/shadow"},
        {"modules": [], "force": False},
        {"extraoptions": "x"},
        {"deep": [{"extraoptions": "x"}]},
        {"extraoptions": ""},
    ]
    for (service, method), p, origin in itertools.product(names, params, ALL_ORIGINS):
        calls.append((service, method, p, origin))
        # and the same call with the case of the names shuffled
        flip = "".join(c.swapcase() if rng.random() < 0.3 else c for c in method)
        calls.append((service, flip, p, origin))
    return calls


@pytest.mark.anyio
@pytest.mark.parametrize("writes", [False, True])
async def test_no_denied_call_reaches_the_runner(writes):
    runner = RecordingRunner()
    client = OmvClient(Settings(host="nas.example.com", allow_writes=writes), runner)
    seen_allowed = seen_denied = 0
    for service, method, params, origin in cases():
        decision = check(service, method, params, writes, origin=origin)
        before = len(runner.calls)
        if decision.allowed:
            await client.call(service, method, params, origin=origin)
            assert runner.calls[before:] == [(service, method, params)]
            seen_allowed += 1
        else:
            with pytest.raises(OmvDenied) as caught:
                await client.call(service, method, params, origin=origin)
            assert str(caught.value) == decision.reason
            assert len(runner.calls) == before, (service, method, params, origin)
            seen_denied += 1
    assert seen_allowed and seen_denied  # the cases exercise both sides


@pytest.mark.anyio
async def test_a_refused_call_raises_even_without_a_nas_configured():
    runner = RecordingRunner()
    client = OmvClient(Settings(), runner)
    with pytest.raises(OmvDenied, match="not in v1"):
        await client.call("System", "reboot")
    assert runner.calls == []


# --- issue #15: the rsync job tools ----------------------------------------------------------------
RSYNC_GRANTS = [("getList", False), ("execute", True)]
RSYNC_GRANTED = {("Rsync", method) for method, _ in RSYNC_GRANTS}


def test_the_rsync_tools_have_exactly_two_grants():
    assert {(g.service, g.method, g.needs_writes) for g in GRANTS if g.origin is Origin.RSYNC} == {
        ("Rsync", "getList", False),
        ("Rsync", "execute", True),
    }


@pytest.mark.parametrize("method, needs_writes", RSYNC_GRANTS)
def test_the_rsync_tools_may_list_jobs_and_run_one(method, needs_writes):
    on = check("Rsync", method, {"uuid": "x"}, True, origin=Origin.RSYNC)
    assert on.allowed and on.kind == "granted"
    off = check("Rsync", method, {"uuid": "x"}, False, origin=Origin.RSYNC)
    assert off.allowed is not needs_writes
    if needs_writes:
        assert "OMV_ALLOW_WRITES=1" in off.reason


@pytest.mark.parametrize("method, _needs_writes", RSYNC_GRANTS)
@pytest.mark.parametrize("origin", [o for o in ALL_ORIGINS if o is not Origin.RSYNC])
@pytest.mark.parametrize("writes", [False, True])
def test_no_other_origin_has_the_rsync_grants(method, _needs_writes, origin, writes):
    assert not [g for g in GRANTS if g.origin is origin and g.service == "Rsync"]
    decision = check("Rsync", method, {"uuid": "x"}, writes, origin=origin)
    assert not decision.allowed and decision.kind == "denied" and decision.group in ("command", "sensitive")


@pytest.mark.parametrize("method", ["get", "set", "delete", "getlist", "Execute", "GETLIST"])
def test_the_rsync_tools_get_nothing_else_of_rsync(method):
    assert not allowed("Rsync", method, {"uuid": "x"}, writes=True, origin=Origin.RSYNC)


def test_the_rsync_grants_carry_no_extraoptions():
    decision = check("Rsync", "execute", {"uuid": "x", "extraoptions": "--delete"}, True, origin=Origin.RSYNC)
    assert not decision.allowed and decision.group == "extraoptions"


def test_omv_rpc_still_cannot_list_or_run_rsync_jobs():
    for method in ("getList", "get", "execute", "set", "delete"):
        for writes in (False, True):
            assert not allowed("Rsync", method, {"uuid": "x"}, writes=writes, origin=Origin.RPC), (method, writes)
    assert "Rsync" not in RPC_READS and "Rsync" not in RPC_WRITES


# --- omv_install_updates's grants (issue #17) ----------------------------------------------------------
UPDATES_GRANTED = {("Apt", "upgrade"), ("Apt", "install")}


@pytest.mark.parametrize("service, method", sorted(UPDATES_GRANTED))
def test_the_update_tool_may_upgrade_with_writes_on_only(service, method):
    on = check(service, method, {}, True, origin=Origin.UPDATES)
    assert on.allowed and on.kind == "granted"
    off = check(service, method, {"packages": ["openssl"]}, False, origin=Origin.UPDATES)
    assert not off.allowed and off.kind == "write" and "OMV_ALLOW_WRITES=1" in off.reason


@pytest.mark.parametrize("service, method", sorted(UPDATES_GRANTED))
@pytest.mark.parametrize("origin", [o for o in ALL_ORIGINS if o is not Origin.UPDATES])
@pytest.mark.parametrize("writes", [False, True])
def test_no_other_origin_may_upgrade(service, method, origin, writes):
    decision = check(service, method, {}, writes, origin=origin)
    assert not decision.allowed and decision.kind == "denied" and decision.group == "packages"


def test_the_update_tool_has_exactly_its_two_grants():
    granted = {(g.service, g.method) for g in GRANTS if g.origin is Origin.UPDATES}
    assert granted == UPDATES_GRANTED
    assert all(g.needs_writes and not g.bg_filename for g in GRANTS if g.origin is Origin.UPDATES)
    assert not [g for g in GRANTS if (g.service, g.method) in UPDATES_GRANTED and g.origin is not Origin.UPDATES]


def test_the_update_tool_gets_nothing_else_of_apt():
    for method in ("upload", "setSoftwareSettings", "setUpdatesSettings", "getChangeLog"):
        assert not allowed("Apt", method, writes=True, origin=Origin.UPDATES), method
    for service, method in (("Plugin", "install"), ("Exec", "getOutput"), ("Config", "applyChangesBg")):
        assert not allowed(service, method, {"filename": BG}, writes=True, origin=Origin.UPDATES)


# --- rule 8: omv_rpc's params are held to the curated tools' checks (2026-12-15 security scan) ---------------------
CONTROL = ["\n", "\r", "\x00", "\t", "\x1b", "\x7f"]


def refused_for_params(service: str, method: str, params: dict[str, Any], writes: bool = True) -> str:
    decision = check(service, method, params, writes, origin=Origin.RPC)
    assert not decision.allowed and decision.group == policy.RPC_PARAMS_REFUSED, decision
    return decision.reason


@pytest.mark.parametrize("char", CONTROL)
@pytest.mark.parametrize(
    "service, method, field",
    [
        ("SMB", "setShare", "comment"),
        ("SMB", "setShare", "hostsallow"),
        ("SMB", "setShare", "hostsdeny"),
        ("SMB", "setSettings", "serverstring"),
        ("SMB", "setSettings", "workgroup"),
        ("NFS", "setShare", "comment"),
        ("ShareMgmt", "set", "comment"),
        ("ShareMgmt", "set", "name"),
        ("Smart", "setScheduledTest", "comment"),
        ("Smart", "setScheduledTest", "hour"),
        ("Rsyncd", "setSettings", "motd"),
    ],
)
def test_a_control_character_in_any_field_is_refused(service, method, field, char):
    params = {**RPC_VALID_PARAMS.get((service, method), {}), field: f"ok{char}more"}
    reason = refused_for_params(service, method, params)
    assert "control character" in reason


@pytest.mark.parametrize(
    "params",
    [
        {"privileges": [{"name": "users", "perms": "7\n"}]},  # nested in a list
        {"a": {"b": {"c": "x\ny"}}},  # nested in objects
        {"bad\nkey": ""},  # a key
        {"list": ["fine", "also\rfine?"]},
    ],
)
def test_a_control_character_is_refused_at_any_depth_and_in_keys(params):
    refused_for_params("ShareMgmt", "setPrivileges", params)


def test_a_control_character_is_refused_in_a_read_too():
    reason = refused_for_params("SMB", "getShareList", {"start": 0, "limit": 5, "sortfield": "name\n"}, writes=False)
    assert "control character" in reason


def test_printable_text_passes():
    params = {**RPC_VALID_PARAMS[("ShareMgmt", "set")], "comment": "Films, music & photos (2024) - café"}
    assert allowed("ShareMgmt", "set", params, writes=True, origin=Origin.RPC)


@pytest.mark.parametrize(
    "reldirpath, why",
    [
        ("../etc", "'..'"),
        ("a/../../b", "'..'"),
        ("/etc/", "cannot start with '/'"),
        ("/abs", "cannot start with '/'"),
        ("a//b", "directory names"),
        ("", "directory names"),
        ("./x", "directory names"),
        ("a b/", "directory names"),
    ],
)
def test_omv_rpc_reldirpath_is_held_to_the_shared_folder_rule(reldirpath, why):
    params = {**RPC_VALID_PARAMS[("ShareMgmt", "set")], "reldirpath": reldirpath}
    reason = refused_for_params("ShareMgmt", "set", params)
    assert "reldirpath" in reason and why in reason


@pytest.mark.parametrize("missing", ["uuid", "reldirpath", "mntentref"])
def test_omv_rpc_shared_folder_fields_are_required(missing):
    params = {k: v for k, v in RPC_VALID_PARAMS[("ShareMgmt", "set")].items() if k != missing}
    assert missing in refused_for_params("ShareMgmt", "set", params)


@pytest.mark.parametrize("mntentref", ["../../dev/sda", "data1", 5])
def test_omv_rpc_mntentref_must_be_a_uuid(mntentref):
    params = {**RPC_VALID_PARAMS[("ShareMgmt", "set")], "mntentref": mntentref}
    assert "mntentref" in refused_for_params("ShareMgmt", "set", params)


@pytest.mark.parametrize("reldirpath", ["media/", "media", "video/films/", "a.b_c-d/e"])
def test_omv_rpc_accepts_what_the_shared_folder_tool_accepts(reldirpath):
    params = {**RPC_VALID_PARAMS[("ShareMgmt", "set")], "reldirpath": reldirpath}
    assert allowed("ShareMgmt", "set", params, writes=True, origin=Origin.RPC)


@pytest.mark.parametrize(
    "options",
    [
        "rw,no_root_squash",
        "no_root_squash",
        "rw,all_squash,anonuid=0",
        "rw,insecure,no_root_squash",
        "rw,subtree_check",  # the subtree choice belongs in extraoptions, and only the curated tool sends it
        "RW",
        "",
    ],
)
def test_omv_rpc_nfs_options_come_from_the_curated_vocabulary(options):
    params = {**RPC_VALID_PARAMS[("NFS", "setShare")], "options": options}
    assert "options must be one of" in refused_for_params("NFS", "setShare", params)


@pytest.mark.parametrize("options", ["ro", "rw", "ro,insecure", "rw,insecure"])
def test_omv_rpc_nfs_options_the_curated_tool_sends_pass(options):
    params = {**RPC_VALID_PARAMS[("NFS", "setShare")], "options": options}
    assert allowed("NFS", "setShare", params, writes=True, origin=Origin.RPC)


def test_omv_rpc_nfs_client_star_is_refused_whatever_else_is_sent():
    params = {**RPC_VALID_PARAMS[("NFS", "setShare")], "client": "*", "allow_any_client": True}
    reason = refused_for_params("NFS", "setShare", params)
    assert "allow_any_client=true" in reason and "omv_create_nfs_share" in reason


@pytest.mark.parametrize(
    "client",
    ["192.0.2.0/24(rw,no_root_squash)", "192.0.2.0/24 198.51.100.0/24", "*.example.com", "192.0.2.1/24", "@group", ""],
)
def test_omv_rpc_nfs_client_is_one_host_or_network(client):
    params = {**RPC_VALID_PARAMS[("NFS", "setShare")], "client": client}
    assert "client" in refused_for_params("NFS", "setShare", params)


@pytest.mark.parametrize("client", ["192.0.2.10", "192.0.2.0/24", "nas-client.example.com", "2001:db8::/32"])
def test_omv_rpc_nfs_client_the_curated_tool_accepts_passes(client):
    params = {**RPC_VALID_PARAMS[("NFS", "setShare")], "client": client}
    assert allowed("NFS", "setShare", params, writes=True, origin=Origin.RPC)


@pytest.mark.parametrize("missing", ["client", "options"])
def test_omv_rpc_nfs_fields_are_required(missing):
    params = {k: v for k, v in RPC_VALID_PARAMS[("NFS", "setShare")].items() if k != missing}
    assert missing in refused_for_params("NFS", "setShare", params)


@pytest.mark.parametrize("field", ["hostsallow", "hostsdeny"])
@pytest.mark.parametrize("method", ["setShare", "setSettings"])
@pytest.mark.parametrize(
    "value", ["ALL", "except", "LOCAL", "192.0.2.", "192.0.2.0/255.255.255.0", "192.0.2.0/24 EXCEPT 192.0.2.9", "*"]
)
def test_omv_rpc_smb_host_lists_are_hosts_and_networks_only(field, method, value):
    assert field in refused_for_params("SMB", method, {field: value})


@pytest.mark.parametrize("value", [["192.0.2.0/24"], 5, None])
def test_omv_rpc_smb_host_lists_must_be_text(value):
    assert "hostsallow" in refused_for_params("SMB", "setShare", {"hostsallow": value})


@pytest.mark.parametrize(
    "value", ["", "192.0.2.0/24", "192.0.2.10 nas-client.example.com", "192.0.2.0/24, 198.51.100.7"]
)
def test_omv_rpc_smb_host_lists_of_hosts_and_networks_pass(value):
    assert allowed("SMB", "setShare", {"hostsallow": value, "hostsdeny": value}, writes=True, origin=Origin.RPC)


# Smart calls that name a disk: the policy's half of the check (the disk list is asked in omv_rpc, tests/test_rpc.py).
SMART_DEVICE_REQUIRED = [
    ("Smart", "getInformation"),
    ("Smart", "getAttributes"),
    ("Smart", "getSelfTestLogs"),
    ("Smart", "setScheduledTest"),
]
SMART_DEVICE_IF_SENT = [
    ("Smart", "getExtendedInformation"),
    ("Smart", "getDeviceSettings"),
    ("Smart", "setDeviceSettings"),
]
SMART_NO_DEVICE = [
    ("Smart", "getList", {"start": 0, "limit": 5}),
    ("Smart", "getScheduleList", {"start": 0, "limit": 5}),
    ("Smart", "getSettings", {}),
    ("Smart", "enumerateDevices", {}),
    ("Smart", "getScheduledTest", {"uuid": "a1000000-0000-4000-8000-000000000001"}),
    ("Smart", "executeScheduledTest", {"uuid": "a1000000-0000-4000-8000-000000000001"}),
    ("Smart", "setSettings", {"enable": True}),
]
SCHEDULE_UUID = {"uuid": "fa4b1c66-ef79-11e5-87a0-0002b3a176b4"}


@pytest.mark.parametrize("service, method", SMART_DEVICE_REQUIRED)
@pytest.mark.parametrize("device", ["/dev/sda", "/dev/disk/by-id/ata-EXAMPLE_DISK_0001", "/dev/nvme0n1"])
def test_omv_rpc_smart_call_with_a_device_file_passes(service, method, device):
    decision = check(service, method, {**SCHEDULE_UUID, "devicefile": device}, True, origin=Origin.RPC)
    assert decision.allowed and decision.kind == ("read" if policy.is_read(service, method) else "write")
    assert policy.names_device_file(service, method)


@pytest.mark.parametrize("service, method", SMART_DEVICE_REQUIRED)
@pytest.mark.parametrize(
    "params, why",
    [
        ({}, "devicefile is required"),
        ({"device": "/dev/sda"}, "devicefile is required"),  # another key is not the device file
        ({"devicefile": None}, "devicefile is required"),
        ({"devicefile": 5}, "devicefile is required"),
        ({"devicefile": ["/dev/sda"]}, "devicefile is required"),
        ({"devicefile": {"path": "/dev/sda"}}, "devicefile is required"),
        ({"devicefile": ""}, "devicefile cannot be empty"),
        ({"devicefile": "   "}, "devicefile cannot be empty"),
    ],
)
def test_omv_rpc_smart_device_file_is_required_as_text(service, method, params, why):
    reason = refused_for_params(service, method, {**SCHEDULE_UUID, **params})
    assert why in reason and reason.startswith(f"{service}.{method} is refused through omv_rpc")


@pytest.mark.parametrize("service, method", [pair for pair in SMART_DEVICE_REQUIRED if policy.is_read(*pair)])
def test_omv_rpc_smart_reads_are_screened_with_writes_off_too(service, method):
    assert "devicefile is required" in refused_for_params(service, method, {}, writes=False)
    assert allowed(service, method, {"devicefile": "/dev/sda"}, writes=False, origin=Origin.RPC)


@pytest.mark.parametrize("service, method", SMART_DEVICE_IF_SENT)
def test_omv_rpc_smart_device_file_is_checked_when_sent(service, method):
    assert allowed(service, method, {}, writes=True, origin=Origin.RPC)  # its params are not recorded: not demanded
    assert allowed(service, method, {"devicefile": "/dev/sda"}, writes=True, origin=Origin.RPC)
    assert "devicefile is required" in refused_for_params(service, method, {"devicefile": 5})
    assert "devicefile cannot be empty" in refused_for_params(service, method, {"devicefile": ""})
    assert policy.names_device_file(service, method)


@pytest.mark.parametrize("service, method, params", SMART_NO_DEVICE)
def test_omv_rpc_smart_calls_without_a_device_file_are_unaffected(service, method, params):
    # A scheduled test is named by its uuid, which is not a device file and is not held to one.
    assert allowed(service, method, params, writes=True, origin=Origin.RPC)
    assert not policy.names_device_file(service, method)
    assert (service, method) not in policy.RPC_PARAMS and (service, method) not in policy.RPC_READ_PARAMS


def test_every_smart_method_is_sorted_as_naming_a_device_or_not():
    # A Smart method the catalog gains must be put in one of the lists above, so a new device parameter is not missed.
    from omv_mcp import catalog

    sorted_here = set(SMART_DEVICE_REQUIRED) | set(SMART_DEVICE_IF_SENT) | {(s, m) for s, m, _ in SMART_NO_DEVICE}
    sorted_here |= {("Smart", "enumerateMonitoredDevices"), ("Smart", "getListBg"), ("Smart", "deleteScheduledTest")}
    known = {("Smart", method) for major in catalog.MAJORS for method in catalog.services(major)["Smart"]}
    assert known == sorted_here
    screened = {key for key in (*policy.RPC_PARAMS, *policy.RPC_READ_PARAMS) if key[0] == "Smart"}
    assert screened == set(SMART_DEVICE_REQUIRED) | set(SMART_DEVICE_IF_SENT)


def test_the_smart_device_check_is_for_omv_rpc_only():
    for origin in (Origin.TOOL, Origin.JOBS, Origin.CHANGES):
        assert allowed("Smart", "getInformation", {}, writes=True, origin=origin)
        assert allowed("Smart", "setScheduledTest", {"devicefile": ""}, writes=True, origin=origin)


def test_the_smart_schedule_tools_own_params_pass_rule_8():
    from omv_mcp import validate
    from omv_mcp.toolsets.smart import SCHEDULE_TIME

    params = {"uuid": validate.NEW_UUID, "enable": False, "devicefile": "/dev/sdb", "type": "S", **SCHEDULE_TIME}
    assert allowed("Smart", "setScheduledTest", {**params, "comment": ""}, writes=True, origin=Origin.RPC)


def test_rule_8_is_for_omv_rpc_only():
    # The curated tools validate their own arguments before they build params; the policy does not second-guess them.
    params = {**RPC_VALID_PARAMS[("ShareMgmt", "set")], "comment": "a\nb", "reldirpath": "../x"}
    for origin in (Origin.TOOL, Origin.JOBS, Origin.CHANGES):
        assert allowed("ShareMgmt", "set", params, writes=True, origin=origin)


def test_the_curated_tools_own_params_pass_rule_8_too():
    from omv_mcp import validate
    from omv_mcp.toolsets.shares import SMB_DEFAULTS

    smb = {"uuid": validate.NEW_UUID, **SMB_DEFAULTS, "sharedfolderref": validate.NEW_UUID, "comment": "Photos"}
    smb |= {"guest": "no", "readonly": False, "browseable": True}
    assert allowed("SMB", "setShare", smb, writes=True, origin=Origin.RPC)
    folder = {**RPC_VALID_PARAMS[("ShareMgmt", "set")], "name": "photos", "comment": "", "mode": "775"}
    assert allowed("ShareMgmt", "set", folder, writes=True, origin=Origin.RPC)
    for read_only, insecure in itertools.product((True, False), repeat=2):
        nfs = {"uuid": validate.NEW_UUID, "sharedfolderref": validate.NEW_UUID, "mntentref": validate.NEW_UUID}
        nfs |= {"client": "192.0.2.0/24", "options": validate.nfs_options(read_only, insecure), "comment": ""}
        assert allowed("NFS", "setShare", nfs, writes=True, origin=Origin.RPC)  # its extraoptions aside (rule 4)


def test_writes_off_is_said_first():
    params = {**RPC_VALID_PARAMS[("ShareMgmt", "set")], "reldirpath": "../x"}
    decision = check("ShareMgmt", "set", params, False, origin=Origin.RPC)
    assert decision.kind == "write" and "OMV_ALLOW_WRITES=1" in decision.reason


def test_rule_8_checks_are_one_per_line_and_name_rpc_writes():
    for service, method in policy.RPC_PARAMS:
        assert service in RPC_WRITES and (method == "*" or policy.NAME.fullmatch(method))


def test_rule_8_read_checks_name_reads_of_rpc_reads():
    assert policy.RPC_READ_PARAMS
    for service, method in policy.RPC_READ_PARAMS:
        assert service in policy.RPC_READS and policy.is_read(service, method)
    for service, method in policy.RPC_PARAMS:
        assert method == "*" or not policy.is_read(service, method)


# --- issue 86: the methods the catalog gained, as the policy sorts them -----------------------------------
# Reads of the new catalog lines that were judged safe: each is allowed in every mode, to omv_rpc as well when its
# service is in RPC_READS. The reason for each is in the pull request, one line apiece.
NEW_SAFE_READS = [
    ("Apt", "getUpdatesSettings"),
    ("FileSystemMgmt", "getDetails"),
    ("FileSystemMgmt", "getMountCandidates"),
    ("FileSystemMgmt", "hasFilesystem"),
    ("NFS", "getStats"),
    ("SMB", "getStats"),
    ("SSH", "getStats"),
    ("Network", "enumerateBondSlaves"),
    ("Network", "enumerateBridgeSlaves"),
    ("Network", "enumerateDevicesList"),
    ("Network", "getEthernetCandidates"),
    ("Network", "getInformation"),
    ("Network", "getVlanCandidates"),
    ("Network", "getWirelessCandidates"),
    ("PowerMgmt", "enumerateStandbyModes"),
    ("ShareMgmt", "enumerateAllScheduledSnapshotTasks"),
    ("ShareMgmt", "enumerateAllSnapshots"),
    ("ShareMgmt", "enumerateScheduledSnapshotTasks"),
    ("ShareMgmt", "enumerateSnapshots"),
    ("ShareMgmt", "getPrivilegesByRole"),
    ("ShareMgmt", "getSnapshotLifecycle"),
    ("Smart", "enumerateDevices"),
    ("Smart", "enumerateMonitoredDevices"),
    ("Smart", "getDeviceSettings"),
    ("Smart", "getExtendedInformation"),
    ("System", "getCpuStats"),
    ("System", "getTopInfo"),
]


@pytest.mark.parametrize("service, method", NEW_SAFE_READS)
@pytest.mark.parametrize("writes", [False, True])
def test_a_new_catalog_read_judged_safe_is_a_read(service, method, writes):
    for origin in (Origin.TOOL, Origin.RPC):
        decision = check(service, method, {}, writes, origin=origin)
        assert decision.allowed and decision.kind == "read", (origin, decision.reason)


# Reads that no origin but a curated tool may make (the service is not in RPC_READS), and that are not secret.
NEW_TOOL_ONLY_READS = [
    ("EnvVars", "enumerate"),
    ("FsTab", "getByDir"),
    ("FsTab", "getByFsName"),
    ("Iptables", "getRule"),
    ("MdMgmt", "get"),
    ("MdMgmt", "getSlaves"),
    ("Notification", "get"),
    ("Notification", "getList"),
    ("Notification", "isEnabled"),
    ("PerfStats", "get"),
    ("Quota", "getByTypeName"),
    ("Rrd", "getGraph"),
    ("Syslog", "getSettings"),
    ("WebGui", "getAutoLogoutSettings"),
    ("WebGui", "getLocalStorageItems"),
]


@pytest.mark.parametrize("service, method", NEW_TOOL_ONLY_READS)
def test_a_new_read_of_a_non_core_service_is_a_read_for_tools_and_refused_to_omv_rpc(service, method):
    assert service not in RPC_READS
    assert check(service, method, {}, False).kind == "read"
    decision = check(service, method, {}, True, origin=Origin.RPC)
    assert not decision.allowed and decision.group == policy.RPC_READ_REFUSED


def catalog_background_methods() -> list[tuple[str, str]]:
    from omv_mcp.catalog import METHODS

    return [(m.service, m.method) for m in METHODS if m.method.endswith("Bg")]


def test_the_catalog_has_background_methods_to_check():
    # If the catalog lost them, the test below would pass on nothing.
    assert ("DiskMgmt", "getListBg") in catalog_background_methods()
    assert ("Smart", "getListBg") in catalog_background_methods()


@pytest.mark.parametrize("service, method", catalog_background_methods())
def test_a_background_method_is_never_a_read_whatever_its_prefix(service, method):
    # getListBg starts with "get" but starts a job on the NAS: with writes off it is refused, for every origin.
    assert not is_read(service, method)
    for origin in ALL_ORIGINS:
        decision = check(service, method, {}, False, origin=origin)
        assert not decision.allowed and decision.kind in ("write", "denied"), (origin, decision)


def test_a_snapshot_is_a_write_that_omv_rpc_may_stage_with_writes_on():
    for method in ("createSnapshot", "fromSnapshot", "copyPrivileges", "setPrivilegesByRole"):
        assert not check("ShareMgmt", method, {}, False, origin=Origin.RPC).allowed
        on = check("ShareMgmt", method, {}, True, origin=Origin.RPC)
        assert on.allowed and on.kind == "write", method


def test_nothing_the_catalog_lists_as_a_read_is_in_the_issue_86_refusals():
    # The refusals above must hold for the read-looking spellings too, in any case.
    for service, method in (("Network", "getProxy"), ("Network", "getInterface"), ("Network", "getVlanIface")):
        for spelling in (method, method.lower(), method.upper()):
            assert not check(service, spelling, {}, True).allowed, (service, spelling)
