"""Byte sizes for tool results: the exact number and a short string a person can read.

Storage and shares both report sizes, and OMV is loose about how it spells them (an integer, a float, or a digit
string, depending on the call), so the tools go through here instead of each guessing. A size in a result is a
``Size``: ``{"bytes": 2000398934016, "human": "1.8 TiB"}``. The human string uses binary units (KiB, MiB, GiB,
TiB, PiB), which is how OMV's own web interface shows them.
"""

from __future__ import annotations

from typing import Any

from typing_extensions import TypedDict

__all__ = ["Size", "human_bytes", "size", "to_bytes"]

_UNITS = ("KiB", "MiB", "GiB", "TiB", "PiB")


class Size(TypedDict):
    bytes: int
    human: str  # "1.8 TiB", "512 B"


def to_bytes(value: Any) -> int | None:
    """A byte count from what OMV sent: an int, an integral float, or a digit string. None for anything else.

    Booleans, negative numbers, fractions, and text that is not a whole number are None, never a guess.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float):
        return int(value) if value >= 0 and value == int(value) else None
    if isinstance(value, str) and value.strip().isascii() and value.strip().isdigit():
        return int(value.strip())
    return None


def human_bytes(count: int) -> str:
    """``count`` bytes as a short string with one decimal: ``0 B``, ``512 B``, ``1.5 KiB``, ``1.8 TiB``."""
    if count < 1024:
        return f"{count} B"
    number = float(count) / 1024
    index = 0
    while number >= 1023.95 and index < len(_UNITS) - 1:  # 1023.96 would print as "1024.0": take the next unit
        number /= 1024
        index += 1
    unit = _UNITS[index]
    return f"{number:.1f} {unit}"


def size(value: Any) -> Size | None:
    """``{"bytes", "human"}`` for what OMV sent as a size, or None when it is not a usable byte count."""
    count = to_bytes(value)
    if count is None:
        return None
    return {"bytes": count, "human": human_bytes(count)}
