"""CRAN / Bioconductor ``PACKAGES`` indexes."""

from __future__ import annotations

import re
import urllib.request
from collections.abc import Iterator

from rebel.models import Ecosystem, PackageVersion, Requirement
from rebel.sources.dcf import parse_dcf

# Packages shipped with R itself (priority "base"): never installed from a repository.
BASE_PACKAGES = frozenset(
    {
        "R", "base", "compiler", "datasets", "graphics", "grDevices", "grid",
        "methods", "parallel", "splines", "stats", "stats4", "tcltk", "tools",
        "utils",
    }
)

# Some servers (Bioconductor) refuse Python's default user agent.
USER_AGENT = "rebel/0.1 (reproducible environment builder)"

_REQ = re.compile(r"^\s*([A-Za-z0-9._]+)\s*(?:\(\s*([<>=!]+)\s*([^)\s]+)\s*\))?\s*$")


def parse_requirements(field: str) -> list[Requirement]:
    """Parse ``"R (>= 3.5), Rcpp (>= 1.0.0), methods"`` into requirements."""
    out = []
    for chunk in field.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        m = _REQ.match(chunk)
        if not m:
            raise ValueError(f"cannot parse requirement {chunk!r}")
        name, op, version = m.groups()
        out.append(Requirement(name, op or "", version or ""))
    return out


def read_index(text: str, ecosystem: Ecosystem, repository: str) -> Iterator[PackageVersion]:
    """Turn the text of a ``PACKAGES`` file into ``PackageVersion`` objects.

    One index can list the same package several times: CRAN publishes
    "Recommended" packages built for different R versions under different
    ``Path`` sub-directories (e.g. Matrix 1.7-0 for R >= 4.4 next to 1.6-5).
    All of them are kept; choosing is the resolver's job.
    """
    for rec in parse_dcf(text):
        yield PackageVersion(
            ecosystem=ecosystem,
            name=rec["Package"],
            version=rec["Version"],
            depends=parse_requirements(rec.get("Depends", "")),
            imports=parse_requirements(rec.get("Imports", "")),
            linking_to=parse_requirements(rec.get("LinkingTo", "")),
            system_requirements=rec.get("SystemRequirements", ""),
            repository=repository,
            path=rec.get("Path", ""),
            license=rec.get("License", ""),
            needs_compilation=rec.get("NeedsCompilation", "no").lower() == "yes",
        )


def fetch_index(repository: str, timeout: float = 120) -> str:
    """Download ``<repository>/PACKAGES``."""
    req = urllib.request.Request(f"{repository.rstrip('/')}/PACKAGES", headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")
