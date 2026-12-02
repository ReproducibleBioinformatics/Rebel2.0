from __future__ import annotations

from pathlib import Path

import pytest

from rebel.db import Database
from rebel.models import Ecosystem, PackageVersion, Platform, Requirement
from rebel.sources.cran import read_index

FIXTURES = Path(__file__).parent / "fixtures"

PLATFORM = Platform(
    name="ubuntu-24.04_R-4.3.3_amd64", base_image="ubuntu:24.04", r_version="4.3.3",
    cran_repo="https://cran.example/snap", bioc_version="3.18",
)
CRAN = f"{PLATFORM.cran_repo}/src/contrib"
BIOC = "https://bioconductor.org/packages/3.18/bioc/src/contrib"
ARCHIVE = "https://cloud.r-project.org/src/contrib/Archive"


class FakeArchive:
    """CRAN archive with a few old Matrix versions, newest first."""

    def __init__(self):
        self.downloads: list[str] = []
        self.versions = {
            "Matrix": [("1.7-5", "4.4"), ("1.7-0", "4.4"), ("1.6-5", "3.5.0"), ("1.6-4", "3.5.0")],
            "MASS": [("7.3-60.2", "4.4.0"), ("7.3-60.0.1", "4.0")],
        }

    def walk(self, name, known=frozenset()):
        for version, r in self.versions.get(name, []):
            if version in known:
                continue
            self.downloads.append(f"{name}_{version}")
            yield PackageVersion(
                Ecosystem.CRAN, name, version,
                depends=[Requirement("R", ">=", r), Requirement("methods")],
                imports=[Requirement("lattice")] if name == "Matrix" else [],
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
