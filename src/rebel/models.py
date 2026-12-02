"""Plain data structures shared by every REBEL component."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


CRAN_MIRROR = "https://cloud.r-project.org"


class Ecosystem(str, Enum):
    CRAN = "cran"
    BIOC = "bioc"


class Status(str, Enum):
    OK = "ok"
    FAILED = "failed"


@dataclass(frozen=True)
class Platform:
    """A build target, fully pinned.

    Everything that changes the outcome of an install is part of the
    platform: base image, architecture, the R that the distribution ships,
    and *which* package repositories are visible (a dated CRAN snapshot and a
    Bioconductor release). Two installs on the same platform see exactly the
    same universe of packages.
    """

    name: str
    base_image: str
    arch: str = "amd64"
    os: str = "ubuntu"
    os_version: str = "24.04"
    r_version: str = ""
    cran_repo: str = ""  # e.g. https://packagemanager.posit.co/cran/2024-04-20
    bioc_version: str = ""  # e.g. 3.18
    apt_snapshot: str = ""  # snapshot.ubuntu.com timestamp, e.g. 20261201T000000Z ("" = live mirror)

    @property
    def repositories(self) -> list[tuple[Ecosystem, str]]:
        """(ecosystem, src/contrib URL) in the order R would search them."""
        repos = []
        if self.cran_repo:
            repos.append((Ecosystem.CRAN, f"{self.cran_repo.rstrip('/')}/src/contrib"))
        if self.bioc_version:
            base = f"https://bioconductor.org/packages/{self.bioc_version}"
            for sub in ("bioc", "data/annotation", "data/experiment"):
                repos.append((Ecosystem.BIOC, f"{base}/{sub}/src/contrib"))
        return repos


@dataclass(frozen=True)
class Requirement:
    """A dependency as declared by a package, e.g. ``Rcpp (>= 1.0.0)``."""

    name: str
    op: str = ""
    version: str = ""

    def __str__(self) -> str:
        return f"{self.name} ({self.op} {self.version})" if self.op else self.name


@dataclass
class PackageVersion:
    """One version of a package as listed in a repository index."""

    ecosystem: Ecosystem
    name: str
    version: str
    depends: list[Requirement] = field(default_factory=list)
    imports: list[Requirement] = field(default_factory=list)
    linking_to: list[Requirement] = field(default_factory=list)
    system_requirements: str = ""
    repository: str = ""  # the src/contrib URL of the index it came from
    path: str = ""  # sub-directory in the repository (CRAN "Recommended" builds)
    license: str = ""
    needs_compilation: bool = False

    @property
    def key(self) -> str:
        return f"{self.name}@{self.version}"

    @property
    def runtime_deps(self) -> list[Requirement]:
        """Dependencies needed to install and load the package (no Suggests)."""
        return [*self.depends, *self.imports, *self.linking_to]

    @property
    def r_requirement(self) -> Requirement | None:
        return next((r for r in self.depends if r.name == "R"), None)

    @property
    def source_urls(self) -> list[str]:
        """Where the exact source tarball can be downloaded, in order of preference.

        A CRAN tarball is the same file on every mirror; once a newer version
        is released it moves to the archive. Listing all locations keeps old
        recipes buildable.
        """
        urls = [self.tarball_url]
        if self.ecosystem is Ecosystem.CRAN:
            file = f"{self.name}_{self.version}.tar.gz"
            for u in (f"{CRAN_MIRROR}/src/contrib/{file}", f"{CRAN_MIRROR}/src/contrib/Archive/{self.name}/{file}"):
                if u not in urls:
                    urls.append(u)
        return urls

    @property
    def tarball_url(self) -> str:
        base = self.repository.rstrip("/")
        if self.path:
            base = f"{base}/{self.path.strip('/')}"
        return f"{base}/{self.name}_{self.version}.tar.gz"


@dataclass(frozen=True)
class PackageSpec:
    """What a user asks for: ``Seurat``, ``r:Seurat`` or ``bioc:DESeq2``."""

    name: str
    ecosystem: Ecosystem | None = None  # None = any R repository

    @classmethod
    def parse(cls, text: str) -> "PackageSpec":
        prefix, sep, rest = text.partition(":")
        if not sep:
            return cls(text.strip())
        prefix = prefix.lower()
        if prefix == "r":
            return cls(rest.strip())
        if prefix in ("cran", "bioc"):
            return cls(rest.strip(), Ecosystem(prefix))
        raise ValueError(f"unknown ecosystem prefix {prefix!r} in {text!r} (use r:, cran: or bioc:)")
