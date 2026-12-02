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
