"""Older package versions from the CRAN archive.

The current index holds one version per package (plus R-specific builds of
Recommended packages). When none of them fits the platform, e.g. the only
Matrix in today's CRAN needs R >= 4.4 and the platform runs the R 4.3.3 of
Ubuntu 24.04, the resolver asks this module for older versions.

Versions are read newest first, and only as far back as needed: the
``DESCRIPTION`` of each archived tarball is downloaded, parsed and stored in
the database, so the next resolution does not hit the network again.
"""

from __future__ import annotations

import io
import re
import tarfile
import urllib.request
from collections.abc import Iterator

from rebel import rversion
from rebel.models import Ecosystem, PackageVersion
from rebel.sources.cran import USER_AGENT, parse_requirements
from rebel.sources.dcf import parse_dcf

CRAN_ARCHIVE = "https://cloud.r-project.org/src/contrib/Archive"


def _get(url: str, timeout: float = 120) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def archived_versions(name: str, archive: str = CRAN_ARCHIVE) -> list[str]:
    """All archived versions of a package, newest first."""
    try:
        html = _get(f"{archive}/{name}/").decode("utf-8", errors="replace")
    except OSError:
        return []
    versions = set(re.findall(rf'href="{re.escape(name)}_([^"/]+)\.tar\.gz"', html))
    return sorted(versions, key=rversion.parse_version, reverse=True)


def description(name: str, version: str, archive: str = CRAN_ARCHIVE) -> PackageVersion:
    """Download one archived tarball and read its DESCRIPTION."""
    repo = f"{archive}/{name}"
    data = _get(f"{repo}/{name}_{version}.tar.gz")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        member = tar.extractfile(f"{name}/DESCRIPTION")
        if member is None:
            raise ValueError(f"no DESCRIPTION in {name} {version}")
        rec = next(parse_dcf(member.read().decode("utf-8", errors="replace")))
    return PackageVersion(
        ecosystem=Ecosystem.CRAN,
        name=name,
        version=rec.get("Version", version),
        depends=parse_requirements(rec.get("Depends", "")),
        imports=parse_requirements(rec.get("Imports", "")),
        linking_to=parse_requirements(rec.get("LinkingTo", "")),
        system_requirements=rec.get("SystemRequirements", ""),
        repository=repo,
        license=rec.get("License", ""),
        needs_compilation=rec.get("NeedsCompilation", "no").lower() == "yes",
    )


class CranArchive:
    """Lazy, newest-first walk over the archive of one package."""

    def __init__(self, archive: str = CRAN_ARCHIVE):
        self.archive = archive

    def walk(self, name: str, known: set[str] = frozenset()) -> Iterator[PackageVersion]:
        """Yield archived versions newest first, skipping (not re-downloading) ``known`` ones."""
        for version in archived_versions(name, self.archive):
            if version in known:
                continue
            try:
                yield description(name, version, self.archive)
            except (OSError, ValueError, tarfile.TarError):
                continue
