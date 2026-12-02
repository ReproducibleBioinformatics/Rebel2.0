from __future__ import annotations

from pathlib import Path

import pytest

from rebel.db import Database
from rebel.models import Ecosystem, PackageVersion, Platform, Requirement
from rebel.sources.cran import read_index

FIXTURES = Path(__file__).parent / "fixtures"

PLATFORM = Platform(
    name="ubuntu-24.04_R-4.3.3_amd64", base_image="ubuntu:24.04", r_version="4.3.3",
    cran_repo="https://cran.example/cran/2026-12-01", bioc_version="3.18",
)
CRAN = f"{PLATFORM.cran_repo}/src/contrib"
BIOC = "https://bioconductor.org/packages/3.18/bioc/src/contrib"
ARCHIVE = "https://cloud.r-project.org/src/contrib/Archive"


class FakeArchive:
    """CRAN archive: old versions per package, newest first.

    Each entry: (version, minimum R, extra imports as (name, op, version)).
    """

    def __init__(self):
        self.downloads: list[str] = []
        self.versions = {
            "Matrix": [("1.7-5", "4.4", [("lattice", "", "")]), ("1.7-0", "4.4", [("lattice", "", "")]),
                       ("1.6-5", "3.5.0", [("lattice", "", "")]), ("1.6-4", "3.5.0", [("lattice", "", "")])],
            "MASS": [("7.3-60.2", "4.4.0", []), ("7.3-60.0.1", "4.0", [])],
            # The current objLike (index) needs Matrix >= 1.7-0; older ones asked for less.
            "objLike": [("5.1.0", "4.1", [("Matrix", ">=", "1.7-0")]),
                        ("5.0.2", "4.1", [("Matrix", ">=", "1.6-4")]),
                        ("4.1.0", "4.0", [("Matrix", ">=", "1.5-0")])],
            # Removed from CRAN: only in the archive, not in any index.
            "goneFromCran": [("0.3.0", "4.5", []), ("0.2.1", "3.0", [("lattice", "", "")])],
        }

    def walk(self, name, known=frozenset()):
        for version, r, imports in self.versions.get(name, []):
            if version in known:
                continue
            self.downloads.append(f"{name}_{version}")
            yield PackageVersion(
                Ecosystem.CRAN, name, version,
                depends=[Requirement("R", ">=", r), Requirement("methods")],
                imports=[Requirement(*i) for i in imports],
                repository=f"{ARCHIVE}/{name}",
            )


@pytest.fixture
def cran_packages():
    return list(read_index((FIXTURES / "PACKAGES").read_text(), Ecosystem.CRAN, CRAN))


@pytest.fixture
def db(tmp_path, cran_packages) -> Database:
    d = Database(tmp_path / "rebel.sqlite")
    d.add_platform(PLATFORM)
    d.add_package_versions(cran_packages)
    d.add_package_versions(read_index((FIXTURES / "BIOC_PACKAGES").read_text(), Ecosystem.BIOC, BIOC))
    yield d
    d.close()
