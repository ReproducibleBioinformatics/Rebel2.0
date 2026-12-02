"""R package versions (``1.2-3``, ``0.99.1``) and constraint checks."""

from __future__ import annotations

import re

_SPLIT = re.compile(r"[.-]")


def parse_version(version: str) -> tuple[int, ...]:
    """Turn an R version string into a comparable tuple of integers."""
    parts = []
    for piece in _SPLIT.split(version.strip()):
        if not piece:
            continue
        digits = re.match(r"\d+", piece)
        parts.append(int(digits.group()) if digits else 0)
    return tuple(parts)


def compare(a: str, b: str) -> int:
    """Return -1, 0 or 1 like the classic ``cmp``. Missing parts count as 0."""
    ta, tb = parse_version(a), parse_version(b)
    width = max(len(ta), len(tb))
    ta += (0,) * (width - len(ta))
    tb += (0,) * (width - len(tb))
    return (ta > tb) - (ta < tb)


def satisfies(version: str, op: str, wanted: str) -> bool:
    """True when ``version`` satisfies ``op wanted`` (e.g. ``>= 1.0``)."""
    if not op:
        return True
    c = compare(version, wanted)
    return {
        ">=": c >= 0,
        ">": c > 0,
        "<=": c <= 0,
        "<": c < 0,
        "==": c == 0,
        "=": c == 0,
        "!=": c != 0,
    }[op]
