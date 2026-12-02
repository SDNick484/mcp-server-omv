"""Keep the assumption registry, the code and the docs in step.

assumptions.py is the source of truth. This fails when:
- an assumption is missing from the README's verification table (or its confidence or status
  there differs), or from HARDWARE_VALIDATION.md
- the docs or code cite an id that isn't in the registry (a typo, or a removed assumption)
- an assumption is cited nowhere in the code or tests (nothing depends on it, so why keep it?)

The registry starts empty, and every rule above holds trivially then. Each one is also exercised on
sample data below (the SAMPLE_* tests), so a rule that stopped working would fail now, not when the first
real assumption lands.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from omv_mcp import registry
from omv_mcp.assumptions import ASSUMPTIONS, BY_ID, Assumption, contradicted, unverified

ROOT = Path(__file__).parent.parent
ID = re.compile(r"\bO-[A-Z0-9]+(?:-[A-Z0-9]+)*\b")
DOCS = ("README.md", "HARDWARE_VALIDATION.md")
README_ROW = re.compile(r"^\| `(O-[A-Z0-9-]+)`\s*\| (\w+)\s*\| ([\w-]+)\s*\|$", re.M)


def cited_in(paths: list[Path]) -> set[str]:
    return {m for path in paths for m in ID.findall(path.read_text())}


def readme_rows(text: str) -> dict[str, tuple[str, str]]:
    return {r[0]: (r[1], r[2]) for r in README_ROW.findall(text)}


def code_files() -> list[Path]:
    code = sorted((ROOT / "src").rglob("*.py")) + sorted((ROOT / "tests").glob("test_*.py"))
    return [p for p in code if p.name not in ("assumptions.py", "test_assumptions.py")]


def test_ids_are_unique_and_well_formed():
    ids = [a.id for a in ASSUMPTIONS]
    assert len(ids) == len(set(ids))
    assert all(ID.fullmatch(i) for i in ids)


@pytest.mark.parametrize("doc", DOCS)
def test_every_assumption_is_in_each_doc(doc):
    assert set(BY_ID) <= cited_in([ROOT / doc]), set(BY_ID) - cited_in([ROOT / doc])


@pytest.mark.parametrize("doc", DOCS)
def test_docs_cite_only_real_ids(doc):
    assert cited_in([ROOT / doc]) <= set(BY_ID)


def test_readme_table_matches_the_registry():
    rows = readme_rows((ROOT / "README.md").read_text())
    assert rows == {a.id: (a.confidence, a.status) for a in ASSUMPTIONS}


def test_code_cites_only_real_ids_and_every_id_is_used():
    cited = cited_in(code_files())
    assert cited <= set(BY_ID), cited - set(BY_ID)
    assert set(BY_ID) <= cited, f"assumptions nothing cites: {set(BY_ID) - cited}"


def test_the_readme_has_a_verification_table_to_check():
    # An empty registry passes the table check above even if the table were deleted. Keep the header.
    text = (ROOT / "README.md").read_text()
    assert "## Verification status" in text and "| Assumption" in text.split("## Verification status", 1)[1]


def test_hardware_validation_has_its_table_and_a_place_for_steps():
    text = (ROOT / "HARDWARE_VALIDATION.md").read_text()
    assert "## Before you start" in text and "## Which step confirms what" in text
    assert "<!-- Numbered steps go here" in text


# --- the shared registry (registry.py) is the machinery ---------------------------------------
SAMPLE = (
    Assumption("O-X", "claim", "source", "low"),
    Assumption("O-Y", "claim", "source", "high", status="hardware-contradicted", note="saw otherwise"),
    Assumption("O-Z", "claim", "source", "high", status="hardware-verified", note="verified in lab"),
)


def test_the_record_is_the_shared_one():
    assert Assumption is registry.Assumption
    assert registry.by_id(ASSUMPTIONS) == BY_ID


def test_a_contradicted_assumption_is_not_unverified():
    assert [a.id for a in unverified(SAMPLE)] == ["O-X"]
    assert [a.id for a in contradicted(SAMPLE)] == ["O-Y"]


def test_queries_default_to_this_servers_list():
    assert unverified() == [a for a in ASSUMPTIONS if a.status == "simulator-only"]
    assert contradicted() == [a for a in ASSUMPTIONS if a.status == "hardware-contradicted"]


def test_a_typo_in_a_status_fails_at_import_time():
    with pytest.raises(ValueError, match="hardware-verfied"):
        Assumption("O-X", "claim", "source", "low", status="hardware-verfied")  # type: ignore[arg-type]


def test_a_repeated_id_fails_at_import_time():
    with pytest.raises(ValueError):
        registry.by_id((SAMPLE[0], SAMPLE[0]))


# --- the rules themselves, on sample data -----------------------------------------------------
def test_sample_the_id_pattern_finds_ids_and_only_ids():
    text = "see O-RPC-CLI and `O-SMB-SET-DEFAULTS`, not TWO-WAY or O- or o-lower"
    assert set(ID.findall(text)) == {"O-RPC-CLI", "O-SMB-SET-DEFAULTS"}


def test_sample_a_readme_row_is_matched_with_its_confidence_and_status():
    text = "| Assumption | Confidence | Status |\n| --- | --- | --- |\n| `O-RPC-CLI` | high | simulator-only |\n"
    assert readme_rows(text) == {"O-RPC-CLI": ("high", "simulator-only")}


def test_sample_a_wrong_status_in_the_readme_would_differ_from_the_registry():
    text = "| `O-X` | low | hardware-verified |\n"
    assert readme_rows(text) != {a.id: (a.confidence, a.status) for a in SAMPLE[:1]}


def test_sample_an_id_cited_nowhere_is_found_missing(tmp_path):
    cites = tmp_path / "uses.py"
    cites.write_text("# ASSUMPTION O-X\n")
    cited = cited_in([cites])
    assert {a.id for a in SAMPLE} - cited == {"O-Y", "O-Z"}
    assert cited - {a.id for a in SAMPLE} == set()
