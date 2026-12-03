"""Classify why an install failed, from its log.

The class is stored with every failed test so that failure triage can start
from the biggest groups ("300 packages fail on the same missing header").
"""

from __future__ import annotations

import re

# Ordered: the first matching rule wins.
RULES: list[tuple[str, re.Pattern[str]]] = [
    ("r_version", re.compile(r"requires R (?:version )?>=|is not available for this version of R|depends on R \(>=", re.I)),
    ("missing_header", re.compile(r"fatal error: [^\s:]+\.h(?:pp)?: No such file or directory")),
    ("missing_pkgconfig", re.compile(r"Package '?[\w.+-]+'? was not found in the pkg-config search path|No package '[\w.+-]+' found|Dependency '?[\w.+-]+'? is required but not found")),
    ("missing_library", re.compile(r"cannot find -l[\w.+-]+|error while loading shared libraries")),
    ("missing_program", re.compile(r"(?:command not found|not found in PATH|Cannot find [\w.-]+ executable|Cannot find [\w.+-]+-config\b)", re.I)),
    ("configure_error", re.compile(r"configure: error:")),
    ("dependency_unavailable", re.compile(r"dependenc(?:y|ies) .* (?:is|are) not available|package '[\w.]+' is not available", re.I)),
    ("network", re.compile(r"Could not resolve host|Temporary failure in name resolution|cannot open URL|Connection (?:refused|timed out)", re.I)),
    ("compilation", re.compile(r"compilation terminated|ERROR: compilation failed|error: command '.*' failed")),
]


def classify(log: str, timed_out: bool = False) -> str:
    if timed_out or "REBEL: timeout after" in log:
        return "timeout"
    for name, pattern in RULES:
        if pattern.search(log):
            return name
    return "unknown"


def tail(log: str, lines: int = 60) -> str:
    return "\n".join(log.splitlines()[-lines:])
