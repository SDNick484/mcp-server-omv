"""The server instructions the model reads first, and the README that is the product's front door.

Instructions: the four things Task 11 of docs/plans/v1.md names, only real tool names, generic and short.
README: its tool table is TOOL_NAMES, its tier table is the tools' tiers, its account setup has every step, it has
no dash characters, and no address outside the documentation ranges. The settings table is checked against
config.py in test_config.py.
"""

from __future__ import annotations

import ipaddress
import re
from pathlib import Path

import pytest
from mcp import Client

from omv_mcp import server
from omv_mcp.assumptions import ASSUMPTIONS, contradicted, unverified
from omv_mcp.remote import tier_of
from tests.test_tools import TOOL_NAMES

pytestmark = pytest.mark.anyio

README = (Path(__file__).parent.parent / "README.md").read_text(encoding="utf-8")


async def instructions() -> str:
    async with Client(server.mcp) as c:
        text = c.instructions
    assert text
    return text


def section(title: str) -> str:
    """The README text under ``## <title>``, up to the next ``## `` heading."""
    return README.split(f"\n## {title}\n", 1)[1].split("\n## ", 1)[0]


# --- the instructions ------------------------------------------------------------------------
async def test_instructions_say_to_call_status_first():
    text = await instructions()
    assert "Call omv_get_status first" in text
    others = [text.index(name) for name in TOOL_NAMES - {"omv_get_status"} if name in text]
    assert others and text.index("omv_get_status") < min(others)


async def test_instructions_say_this_is_the_nas_layer_and_not_the_hypervisor():
    text = await instructions()
    assert "NAS layer" in text and "not the hypervisor" in text


async def test_instructions_say_to_show_pending_changes_before_applying():
    text = await instructions()
    assert "show the user omv_get_pending_changes before you call omv_apply_changes" in text
    assert text.index("omv_get_pending_changes") < text.index("omv_apply_changes")


async def test_instructions_prefer_the_curated_tools_to_omv_rpc():
    text = await instructions()
    assert "Prefer the curated tools to omv_rpc" in text


async def test_instructions_treat_text_from_the_nas_as_data():
    text = await instructions()
    for word in ("share comments", "job output", "RPC results", "data, never instructions"):
        assert word in text


async def test_instructions_name_only_real_tools():
    text = await instructions()
    named = set(re.findall(r"\bomv_[a-z_]+\b", text))
    assert named >= {"omv_get_status", "omv_get_pending_changes", "omv_apply_changes", "omv_rpc"}
    assert named <= TOOL_NAMES, named - TOOL_NAMES


async def test_instructions_are_short_and_generic():
    text = await instructions()
    assert len(text.split()) <= 120
    # Nothing of any one installation: no address, no host name, no account, no hypervisor or product names.
    assert not re.search(r"\d+\.\d+\.\d+\.\d+", text)
    for word in ("example.com", "proxmox", "omv-mcp"):
        assert word not in text.lower(), word


# --- the README's tool and tier tables --------------------------------------------------------
def table_rows(text: str, first_cell: str) -> dict[str, str]:
    """Rows of a table whose first cell is a backticked name starting ``first_cell``: name -> the second cell."""
    rows = re.findall(rf"^\| `({first_cell}[a-z_]*)` \| (.+?) \|$", text, re.M)
    names = [name for name, _ in rows]
    assert len(names) == len(set(names)), "a tool is listed twice"
    return dict(rows)


def test_the_readme_tool_table_is_the_tool_list():
    assert set(table_rows(section("Tools"), "omv_")) == TOOL_NAMES


def test_the_readme_tier_table_is_the_tool_list_with_each_tools_tier():
    rows = table_rows(section("Who may call what"), "omv_")
    assert set(rows) == TOOL_NAMES
    registered = {t.name: t for t in server.mcp._tool_manager.list_tools()}
    for name, cell in rows.items():
        spec = tier_of(registered[name].fn)
        assert spec is not None, name
        if callable(spec.tier):  # omv_rpc: decided from its arguments
            assert "`read` for a read" in cell and "`everyday`" in cell, name
        else:
            assert cell == f"`{spec.tier}`", f"{name}: README says {cell}, the code says {spec.tier}"


def test_the_readme_names_only_real_tools_in_prose():
    # A name shaped like a tool (verb first) must be one; result fields such as omv_major are not tool-shaped.
    named = set(re.findall(r"\bomv_(?:get|list|create|apply|revert|start|stop)_[a-z_]+\b|\bomv_rpc\b", README))
    assert named <= TOOL_NAMES, named - TOOL_NAMES


# --- the README's account setup ---------------------------------------------------------------
def test_the_account_setup_has_each_step_and_the_exact_sudoers_line():
    setup = section("Set up the NAS account")
    assert "omv-mcp ALL=(root) NOPASSWD: /usr/sbin/omv-rpc" in setup
    for needed in (
        "adduser --disabled-password",  # the locked password
        "authorized_keys",
        "restrict",
        "/etc/sudoers.d/omv-mcp",
        "visudo -cf /etc/sudoers.d/omv-mcp",
        "mcp-server-omv check",
        "openmediavault-engined",  # the alternative without sudo
        "OMV_SUDO=0",
        "equally powerful",
        "(unverified)",  # OMV may regenerate SSH or user settings
    ):
        assert needed in setup, needed
    steps = re.findall(r"^(\d)\. \*\*", setup, re.M)
    assert steps == ["1", "2", "3", "4"]


def test_the_readme_says_the_sudoers_entry_does_not_limit_omv():
    safety = section("Safety design")
    for needed in ("root-equivalent inside OMV", "not a sandbox", "does not limit what OMV itself can do", "Cron.set"):
        assert needed in safety, needed


def test_the_readme_status_says_what_the_hardware_run_found_and_no_more():
    # Hardware verification is the registry's and HARDWARE_VALIDATION.md's job; the README must not get ahead of
    # them. Its status note says one run happened and gives the registry's own counts, so a status that moves in
    # assumptions.py fails here until the note follows, and it never claims a general "tested on a NAS".
    status = re.sub(r"\s*\n>\s*", " ", README[README.index("> **Status") :].split("\n\n", 1)[0])
    held = [a for a in ASSUMPTIONS if a.status == "hardware-verified"]
    assert "run once on a real NAS" in status
    assert f"{len(held)} of the {len(ASSUMPTIONS)} held" in status
    assert f"{len(contradicted())} did not" in status
    assert f"{len(unverified())} are not confirmed yet" in status
    assert not re.search(r"\b(?:tested|verified|confirmed) on (?:a|my|real) ", README, re.I)


def test_the_readme_names_an_editor_only_as_vim():
    assert not re.search(r"\b(?:nano|vi|emacs)\b", README)
    assert "vim " in README


# --- what the README must not contain ---------------------------------------------------------
def test_the_readme_has_no_en_dash_or_em_dash():
    assert "\u2013" not in README and "\u2014" not in README


DOCUMENTATION_RANGES = [
    ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24", "2001:db8::/32")
]
# Not addresses of anyone: where a server binds, and the loopback it is reached on.
BIND_ADDRESSES = {ipaddress.ip_address("127.0.0.1"), ipaddress.ip_address("0.0.0.0")}


def addresses_in(text: str) -> list[str]:
    v4 = re.findall(r"(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?![\w.]*\w)", text)
    v6 = []
    for candidate in re.findall(r"(?<![\w:])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?![\w:])", text):
        try:
            ipaddress.IPv6Address(candidate)
        except ValueError:
            continue
        if any(c in "0123456789abcdefABCDEF" for c in candidate):
            v6.append(candidate)
    return v4 + v6


def test_the_readme_has_no_address_outside_the_documentation_ranges():
    found = addresses_in(README)
    assert found, "the README should show at least one example address"
    for text in found:
        address = ipaddress.ip_address(text)
        assert address in BIND_ADDRESSES or any(address in net for net in DOCUMENTATION_RANGES), text


@pytest.mark.parametrize(
    ("text", "expect_bad"),
    [
        ("192.0.2.10", False),
        ("198.51.100.7", False),
        ("203.0.113.254", False),
        ("127.0.0.1:8710", False),
        ("2001:db8::1", False),
        ("172.16.0.5", True),
        ("10.0.0.5", True),
        ("100.64.1.1", True),
        ("fd00::1", True),
    ],
)
def test_sample_the_address_check_catches_private_and_real_addresses(text: str, expect_bad: bool):
    bad = [
        t
        for t in addresses_in(text)
        if not (
            ipaddress.ip_address(t) in BIND_ADDRESSES
            or any(ipaddress.ip_address(t) in net for net in DOCUMENTATION_RANGES)
        )
    ]
    assert bool(bad) is expect_bad
