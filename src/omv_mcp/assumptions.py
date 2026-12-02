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
    Assumption(
        "O-RPC-CLI",
        "`/usr/sbin/omv-rpc -u admin <service> <method> <json params>` makes one RPC call in the admin context. On "
        "success it exits 0 and prints only the JSON result on stdout (`null` for a method that returns nothing, "
        "such as System.noop); on an RPC error it exits 1 and prints the error on stderr.",
        "openmediavault source, usr/sbin/omv-rpc (7.x at 7.7.24 and master at 8.8.1), as read for docs/plans/v1.md "
        "section 2",
        "medium",
    ),
    Assumption(
        "O-RPC-ERROR",
        'The error omv-rpc prints on stderr is one JSON object, {"response":null,"error":{"code":N,"message":"...",'
        '"trace":"..."}}, with an integer code, a message a person can read, and the PHP trace in its own field.',
        "openmediavault source, omv-rpc's error handler and the RPC exception serialization (7.x and master); "
        "docs/plans/v1.md section 3 notes it is unverified that the exact text reaches stderr",
        "medium",
    ),
    Assumption(
        "O-SUDO",
        "A non-root account with a NOPASSWD sudoers entry for `/usr/sbin/omv-rpc` can run `sudo -n /usr/sbin/omv-rpc "
        "...` over a non-interactive SSH session with no TTY. Without that entry, `sudo -n` exits 1 with a line "
        "starting `sudo: ` on stderr instead of prompting.",
        "sudo(8) and sudoers(5) for -n; the account setup in docs/plans/v1.md section 4. Depends on the NAS's sudoers "
        "defaults (requiretty, secure_path), which this server cannot see",
        "medium",
    ),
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
