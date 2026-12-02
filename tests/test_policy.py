"""The call policy (policy.py), rule by rule, against section 4 of docs/plans/v1.md.

Each rule has at least one allowed and one denied example. The deny list is checked against the plan's own list,
group by group, and the last section checks the property that matters: no call the policy refuses reaches the
runner, whatever the caller, the origin, or the writes switch.
"""

from __future__ import annotations

import dataclasses
import itertools
import random
from typing import Any

import pytest

from omv_mcp import policy
from omv_mcp.client import OmvClient
from omv_mcp.config import Settings
from omv_mcp.errors import OmvDenied
from omv_mcp.policy import DENY, GRANTS, GROUPS, Origin, Permit, check, is_read

ALL_ORIGINS = list(Origin)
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
        ("UserMgmt", "getUserList"),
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
]


@pytest.mark.parametrize("service, method", SENSITIVE)
@pytest.mark.parametrize("writes", [False, True])
@pytest.mark.parametrize("origin", ALL_ORIGINS)
def test_sensitive_reads_are_denied_in_every_mode(service, method, writes, origin):
    decision = check(service, method, {}, writes, origin=origin)
    assert not decision.allowed and decision.kind == "denied"
    assert decision.group in ("sensitive", "accounts"), decision.group  # CertificateMgmt is in both


def test_a_read_next_to_a_sensitive_one_is_still_allowed():
    assert allowed("LogFile", "getList", writes=False)
    assert allowed("Apt", "getSettings", writes=False)
    assert allowed("EmailNotification", "getSettings", writes=False)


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
    ("destruction", "FsTab", "set"),
    ("destruction", "FsTab", "delete"),
    ("destruction", "MdMgmt", "create"),
    ("destruction", "MdMgmt", "delete"),
    ("destruction", "MdMgmt", "setSyncAction"),
    ("destruction", "ShareMgmt", "delete"),
    ("destruction", "ShareMgmt", "deleteSnapshot"),
    ("destruction", "ShareMgmt", "restoreSnapshot"),
    ("destruction", "ShareMgmt", "setFileACL"),
    ("destruction", "SMB", "deleteShare"),
    ("destruction", "NFS", "deleteShare"),
    ("destruction", "SMB", "emptyRecycleBin"),
    ("destruction", "LogFile", "clear"),
    ("destruction", "Quota", "set"),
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
        assert entry.method == "*" or policy.NAME.fullmatch(entry.method), entry
        assert not entry.writes_only or entry.method == "*", entry


@pytest.mark.parametrize("group, service, method", PLAN_DENY)
@pytest.mark.parametrize("origin", ALL_ORIGINS)
def test_every_entry_of_section_4_is_denied_with_writes_on(group, service, method, origin):
    decision = check(service, method, {}, True, origin=origin)
    if origin is Origin.JOBS and service == "Exec" or origin is Origin.CHANGES and method in APPLY:
        return  # the grants, tested above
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
