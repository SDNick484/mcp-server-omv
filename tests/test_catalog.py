"""The method catalog (catalog.py) and what omv_list_methods says about it.

The main check: every method a curated tool calls is in the catalog for OMV 7 and 8. The set of those methods is
not a list written here, which would only know the tools that existed when this file was written. It is found by
reading the code (``curated_calls``): every ``.py`` file under ``src/omv_mcp/`` except the policy (whose deny list
names methods no tool calls), the catalog itself, and the synced files, plus the optional-service probes and every
success fixture under ``tests/fixtures/``. So a tool module merged later is covered without editing this file.

The scan finds a service and method written as two string literals next to each other: in a call's positional
arguments (``client.call("Smart", "getList", ...)``, ``run_job("label", "Apt", "update", {})``), in a tuple or list
(``("Apt", "update")`` in a table), or as ``service=``/``method=`` keywords. A call whose names are built at run time
(an f-string, or variables from somewhere else) is not seen; ``test_the_scan_finds_each_form`` shows what is.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest
from mcp import Client

from omv_mcp import catalog, server
from omv_mcp.catalog import MAJORS, METHODS, _parse
from omv_mcp.client import OPTIONAL_SERVICES
from omv_mcp.runner import NAME
from tests.conftest import FIXTURES

ROOT = Path(__file__).parent.parent
SRC = ROOT / "src" / "omv_mcp"
# Synced from mcp-server-shared (no OMV calls), the policy (its deny list is not calls), and the catalog itself.
NOT_SCANNED = {
    "remote.py",
    "logsafe.py",
    "tasks.py",
    "ratelimit.py",
    "registry.py",
    "lookup.py",
    "tools.py",
    "feedback.py",
    "policy.py",
    "catalog.py",
    "assumptions.py",
}
SERVICE = re.compile(r"[A-Z][A-Za-z0-9]{0,63}\Z")  # OMV services are capitalized: System, ShareMgmt, SMB
METHOD = re.compile(r"[a-z][A-Za-z0-9]{0,63}\Z")  # methods are not: getList, noop


def _literal(node: ast.AST) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _pairs(values: list[ast.expr]) -> set[tuple[str, str]]:
    texts = [_literal(v) for v in values]
    return {
        (a, b)
        for a, b in zip(texts, texts[1:], strict=False)
        if a is not None and b is not None and SERVICE.match(a) and METHOD.match(b)
    }


def calls_in_source(source: str) -> set[tuple[str, str]]:
    """Every (service, method) written as adjacent string literals in ``source``."""
    found: set[tuple[str, str]] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call):
            found |= _pairs(node.args)
            keywords = {k.arg: _literal(k.value) for k in node.keywords}
            service, method = keywords.get("service"), keywords.get("method")
            if service and method and SERVICE.match(service) and METHOD.match(method):
                found.add((service, method))
        elif isinstance(node, ast.Tuple | ast.List):
            found |= _pairs(node.elts)
    return found


def scanned_files() -> list[Path]:
    return [p for p in sorted(SRC.rglob("*.py")) if p.name not in NOT_SCANNED]


def curated_calls() -> set[tuple[str, str]]:
    """The methods this server's own code calls: the scan, plus the optional-service probes."""
    found: set[tuple[str, str]] = set()
    for path in scanned_files():
        found |= calls_in_source(path.read_text(encoding="utf-8"))
    found |= {(spec.name, spec.probe_method) for spec in OPTIONAL_SERVICES}
    return found


def fixture_calls(major: int) -> set[tuple[str, str]]:
    """Each success fixture's ``<Service>.<method>``. Error fixtures may be for a method that is absent."""
    found = set()
    for path in (FIXTURES / f"omv{major}").glob("*.json"):
        if path.name.endswith(".error.json"):
            continue
        service, method, _json = path.name.split(".")
        found.add((service, method))
    return found


# --- the catalog's own lines --------------------------------------------------------------------
def test_every_entry_satisfies_the_name_pattern():
    assert METHODS, "the catalog is empty"
    for m in METHODS:
        assert NAME.fullmatch(m.service) and NAME.fullmatch(m.method), m
        assert m.majors and m.majors <= set(MAJORS), m


def test_there_are_no_repeats():
    names = [(m.service, m.method) for m in METHODS]
    assert len(names) == len(set(names))


@pytest.mark.parametrize(
    "text",
    [
        "System.noop.extra",
        "Systemnoop",
        "System.no op",
        "System.",
        ".noop",
        "System.$(id)",
        "System.noop 9",
        "System.noop maybe",
        "System.noop\nSystem.noop",
    ],
)
def test_a_bad_line_fails_at_import(text):
    with pytest.raises(ValueError):
        _parse(text)


def test_a_good_line_parses_with_its_flags():
    (both, eight, guess) = _parse("A.b\nC.d  8\nE.f  memory\n")
    assert both.majors == {7, 8} and not both.from_memory
    assert eight.majors == {8}
    assert guess.from_memory and guess.majors == {7, 8}


def test_the_omv8_only_methods_from_the_plan_are_only_on_8():
    # docs/plans/v1.md section 3: OMV 8 adds EnvVars, System.getCpuGovernors, and MdMgmt.setSyncAction.
    for service, method in (("System", "getCpuGovernors"), ("MdMgmt", "setSyncAction")):
        assert catalog.has(8, service, method) and not catalog.has(7, service, method)
    assert "EnvVars" in catalog.services(8) and "EnvVars" not in catalog.services(7)


# Counted from the OpenMediaVault source for issue #86 (openmediavault 7.x at 7.7.24 and master at 8.9.5): the
# registerMethod() calls of the core services, MdMgmt, and EnvVars, plus the seven MiniDLNA
# plugin methods. A dropped or doubled line changes the count.
LINES = {7: 273, 8: 284}
SERVICE_COUNT = {7: 33, 8: 34}


@pytest.mark.parametrize("major", MAJORS)
def test_the_catalog_has_every_line_the_source_registers(major):
    assert len(catalog.names(major)) == LINES[major]
    assert len(catalog.services(major)) == SERVICE_COUNT[major]


def test_no_line_is_marked_as_from_memory_now_that_the_source_was_read():
    assert not [m.name for m in METHODS if m.from_memory]


def test_the_services_the_first_catalog_lacked_are_there_for_both_majors():
    for major in MAJORS:
        services = catalog.services(major)
        for service in ("Notification", "PerfStats", "Rrd", "Syslog"):
            assert service in services, (major, service)
        assert services["Syslog"] == ["getSettings", "setSettings"]
        assert services["Rrd"] == ["generate", "getGraph"]


@pytest.mark.parametrize(
    "name",
    [
        "ShareMgmt.enumerateSnapshots",
        "ShareMgmt.createSnapshot",
        "Network.getProxy",
        "Smart.getListBg",
        "Config.getlist",  # OMV registers this one with a lower-case l; case matters
        "Config.revertChangesBg",
        "Exec.attach",
        "System.getTopInfo",
        "SMB.getStats",
    ],
)
@pytest.mark.parametrize("major", MAJORS)
def test_a_method_added_from_the_source_is_on_both_majors(name, major):
    service, method = name.split(".")
    assert catalog.has(major, service, method)


@pytest.mark.parametrize("name", ["Config.getList", "Smart.getlistbg"])
def test_a_wrong_case_spelling_is_not_in_the_catalog(name):
    service, method = name.split(".")
    assert not any(catalog.has(major, service, method) for major in MAJORS)


def test_the_methods_only_on_omv_8_are_the_ones_the_source_has_there_only():
    only8 = {m.name for m in METHODS if m.majors == {8}}
    assert only8 == {
        "EnvVars.apply",
        "EnvVars.applyBg",
        "EnvVars.delete",
        "EnvVars.enumerate",
        "EnvVars.get",
        "EnvVars.getList",
        "EnvVars.set",
        "MdMgmt.setSyncAction",
        "System.getCpuGovernors",
        "UserMgmt.verifyChallenge",
        "WebGui.getAutoLogoutSettings",
    }
    assert not {m.name for m in METHODS if m.majors == {7}}


def test_names_and_services_agree():
    for major in MAJORS:
        flat = [f"{s}.{m}" for s, methods in catalog.services(major).items() for m in methods]
        assert sorted(flat) == catalog.names(major)


def test_every_major_has_a_source():
    assert set(catalog.SOURCE) == set(MAJORS)


# --- every method a curated tool calls is in it -------------------------------------------------
def test_the_scan_finds_each_form():
    sample = """
client.call("System", "getInformation")
await client.list_all("ShareMgmt", "getList", {"sortfield": "name"})
run_job("refresh updates", "Apt", "update", {})
KINDS = {"smart_test": ("Smart", "executeScheduledTest"), "x": ["SMB", "getShareList"]}
client.call(service="NFS", method="getShareList")
log.info("SMB share %s", name)           # not a method
raise OmvError("SMB", "Share created")    # capitalized second word: not a method
client.call(service, method)              # names from variables: not seen
"""
    assert calls_in_source(sample) == {
        ("System", "getInformation"),
        ("ShareMgmt", "getList"),
        ("Apt", "update"),
        ("Smart", "executeScheduledTest"),
        ("SMB", "getShareList"),
        ("NFS", "getShareList"),
    }


def test_the_scan_sees_the_calls_that_exist_today():
    # If these vanish, the scan is broken, not the code: these calls are in client.py, status.py, and doctor.py.
    found = curated_calls()
    assert {("System", "getInformation"), ("Plugin", "enumeratePlugins"), ("System", "noop")} <= found
    assert ("MdMgmt", "enumerateDevices") in found
    assert any(p.name == "status.py" for p in scanned_files())


@pytest.mark.parametrize("major", MAJORS)
def test_every_method_a_curated_tool_calls_is_in_the_catalog(major):
    missing = sorted(f"{s}.{m}" for s, m in curated_calls() if not catalog.has(major, s, m))
    assert not missing, f"not in catalog.py for OMV {major} (add a line to _DATA): {missing}"


@pytest.mark.parametrize("major", MAJORS)
def test_every_fixture_names_a_method_in_the_catalog(major):
    missing = sorted(f"{s}.{m}" for s, m in fixture_calls(major) if not catalog.has(major, s, m))
    assert not missing, f"fixtures under omv{major}/ for methods not in catalog.py: {missing}"


# --- omv_list_methods says what it is -----------------------------------------------------------
@pytest.mark.anyio
@pytest.mark.parametrize("fake_runner", [7, 8], indirect=True)
async def test_omv_list_methods_says_it_is_a_catalog(fake_runner):
    async with Client(server.mcp) as c:
        tool = {t.name: t for t in (await c.list_tools()).tools}["omv_list_methods"]
        result = await c.call_tool("omv_list_methods", {})
    assert "catalog" in tool.description and "not a live listing" in tool.description
    assert not result.is_error
    answer = result.structured_content
    assert answer is not None
    assert answer["live"] is False
    assert "catalog" in answer["source"] and "not a live listing" in answer["source"]
    assert catalog.SOURCE[fake_runner.major] in answer["source"]
    assert answer["omv_major"] == fake_runner.major
    json.dumps(answer)  # plain JSON
