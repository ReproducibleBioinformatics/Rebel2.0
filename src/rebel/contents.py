"""Triage helper: which apt package ships a given file.

Ubuntu and Debian publish ``Contents-<arch>.gz``: every file of every package.
When a build log says that a pkg-config module, a header or a program is
missing, this index tells which apt package ships it, with no guessing:

    Dependency 'girepository-2.0' is required but not found
      -> usr/lib/x86_64-linux-gnu/pkgconfig/girepository-2.0.pc
      -> libgirepository-2.0-dev

Only the interesting part of the index is kept (pkg-config files, headers,
programs in /usr/bin), stored as gzipped JSON next to the database.
"""

from __future__ import annotations

import gzip
import json
import re
import urllib.request
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path


MIRRORS = {
    "amd64": "http://archive.ubuntu.com/ubuntu",
    "arm64": "http://ports.ubuntu.com/ubuntu-ports",
}
UBUNTU_SUITES = {"24.04": "noble", "22.04": "jammy", "26.04": "resolute"}

_MULTIARCH = re.compile(r"^usr/include/(?:x86_64|aarch64|arm|i386|powerpc64le|s390x)[\w-]*-linux-gnu\w*/")

# (kind, regex) - group 1 is the missing item.
LOG_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("pc", re.compile(r"Package '?([\w.+-]+?)'?,? (?:required by .*?, )?was not found in the pkg-config search path")),
    ("pc", re.compile(r"No package '([\w.+-]+)' found")),
    ("pc", re.compile(r"Package '([\w.+-]+)', required by '[^']*', not found")),
    ("pc", re.compile(r"Dependency '?([\w.+-]+)'? is required but not found")),
    ("pc", re.compile(r"(?:Run-time|Build-time)? ?dependency ([\w.+-]+) found: NO")),
    ("h", re.compile(r"fatal error: ([\w./+-]+\.h(?:pp)?): No such file or directory")),
    ("bin", re.compile(r"(?:^|\s)([\w.+-]+): (?:command )?not found")),
    ("bin", re.compile(r"Program '?([\w.+-]+)'? not found")),
    ("bin", re.compile(r"Cannot find ([\w.+-]+-config)\b")),
    ("bin", re.compile(r"\b([\w.+-]+-config) not found")),
    ("bin", re.compile(r"\b([a-z][\w+-]*) was not found\b")),
    ("bin", re.compile(r"(?m)^([a-z][\w+-]*) not found\s*$")),  # "cmake not found"  # "cmake was not found"
    ("bin", re.compile(r"checking for ([a-z][\w+-]*)\.\.\. no\b")),  # "checking for cmake... no"
    # autoconf: the configure step failed after this check (only used when the build failed)
    ("h", re.compile(r"checking for ([\w./+-]+\.h)\.\.\. no")),
    # the package itself names the Debian package (anticonf scripts: "* deb: libudunits2-dev")
    ("deb", re.compile(r"\*\s*deb:\s*([a-z0-9][a-z0-9.+-]+)")),
    ("deb", re.compile(r"[Ii]nstall the '([a-z0-9][a-z0-9.+-]+)' package")),
    ("h", re.compile(r"Cannot find ([\w./+-]+\.h)\b")),
    # a library the linker needs: libX.so ships in the -dev package
    ("lib", re.compile(r"checking for \S+ in -l([\w.+-]+)\.\.\. no")),
    ("lib", re.compile(r"cannot find -l([\w.+-]+)")),
]

# messages that name no file, but a well-known need
SPECIAL: list[tuple[re.Pattern[str], str, str]] = [
    (re.compile(r"Java interpreter '[^']*' does not work|JAVA_HOME (?:is not set|cannot be determined)"),
     "apt", "default-jdk"),
    (re.compile(r"no DISPLAY variable|no display name and no \$DISPLAY|cannot open display|couldn't connect to display"),
     "apt", "xvfb"),
]


def missing_items(log: str) -> list[tuple[str, str]]:
    """Extract ``(kind, name)`` pairs for every missing file the log mentions."""
    seen: dict[tuple[str, str], None] = {}
    for kind, pattern in LOG_PATTERNS:
        for m in pattern.finditer(log):
            seen.setdefault((kind, m.group(1)), None)
    for pattern, kind, name in SPECIAL:
        if pattern.search(log):
            seen.setdefault((kind, name), None)
    return list(seen)


_LIBSO = re.compile(r"usr/lib/(?:[\w.+-]+/)*lib([\w.+-]+?)\.(?:so|a)$")


def _parse_contents(lines: Iterable[str]) -> Iterator[tuple[str, str, list[str]]]:
    """Yield ``(kind, key, packages)`` for the files REBEL cares about."""
    for line in lines:
        path, _, owners = line.rstrip("\n").rpartition(" ")
        path = path.strip()
        if not path or not owners:
            continue
        pkgs = [o.rsplit("/", 1)[-1] for o in owners.split(",")]
        if path.endswith(".pc") and "/pkgconfig/" in path:
            yield "pc", path.rsplit("/", 1)[1][:-3], pkgs
        elif path.startswith("usr/include/"):
            rel = _MULTIARCH.sub("", path) if _MULTIARCH.match(path) else path[len("usr/include/"):]
            yield "h", rel, pkgs
        elif path.startswith(("usr/bin/", "usr/sbin/")) and path.count("/") == 2:
            yield "bin", path.rsplit("/", 1)[1], pkgs
        elif path.startswith("usr/lib/") and "/include/" in path and path.endswith((".h", ".hpp")):
            yield "h", path.split("/include/", 1)[1], pkgs  # e.g. usr/lib/x86_64-linux-gnu/openmpi/include/mpi.h
        elif _LIBSO.match(path):
            yield "lib", _LIBSO.match(path).group(1), pkgs


def build_index(contents_files: Iterable[Path]) -> dict[str, dict[str, list[str]]]:
    index: dict[str, dict[str, set[str]]] = {"pc": {}, "h": {}, "bin": {}, "lib": {}}
    for path in contents_files:
        with gzip.open(path, "rt", encoding="utf-8", errors="replace") as f:
            for kind, key, pkgs in _parse_contents(f):
                index[kind].setdefault(key, set()).update(pkgs)
    return {k: {key: sorted(v) for key, v in d.items()} for k, d in index.items()}


def download_contents(suite: str, arch: str, dest: Path, pockets=("", "-updates")) -> list[Path]:
    dest.mkdir(parents=True, exist_ok=True)
    out = []
    for pocket in pockets:
        url = f"{MIRRORS[arch]}/dists/{suite}{pocket}/Contents-{arch}.gz"
        target = dest / f"Contents-{suite}{pocket}-{arch}.gz"
        if not target.exists():
            with urllib.request.urlopen(url, timeout=600) as resp, target.open("wb") as f:
                while chunk := resp.read(1 << 20):
                    f.write(chunk)
        out.append(target)
    return out


def save_index(index: dict, path: Path) -> None:
    with gzip.open(path, "wt", encoding="utf-8") as f:
        json.dump(index, f, separators=(",", ":"), sort_keys=True)


def load_index(path: Path) -> dict[str, dict[str, list[str]]]:
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def _rank(pkgs: list[str], kind: str) -> list[str]:
    """Prefer -dev packages for build inputs; skip obviously wrong candidates."""
    if kind in ("pc", "h", "lib"):
        dev = [p for p in pkgs if p.endswith("-dev")]
        pkgs = dev or pkgs
    # Many packages ship the same file (e.g. mingw cross headers); take the first few.
    return [p for p in pkgs if "mingw" not in p][:2]


@dataclass
class FileIndex:
    """Lookup in the distribution file index (a tool for whoever does triage).

    It answers a factual question ("which package ships girepository-2.0.pc?").
    The answer is still only a candidate fix until an install test passes.
    """

    index: dict[str, dict[str, list[str]]]

    @classmethod
    def load(cls, path: Path) -> "FileIndex":
        return cls(load_index(path))

    def packages(self) -> set[str]:
        if not hasattr(self, "_packages"):
            self._packages = {p for table in self.index.values() for pkgs in table.values() for p in pkgs}
        return self._packages

    def lookup(self, kind: str, name: str) -> list[str]:
        if kind == "apt":  # curated name from SPECIAL (may be a metapackage that ships no file)
            return [name]
        if kind == "deb":  # suggested by the package: accept only names this distribution has
            return [name] if name in self.packages() else []
        table = self.index.get(kind, {})
        if name in table:
            return _rank(table[name], kind)
        if kind == "h":  # "parser.h" may be reported without its directory
            hits = sorted((k for k in table if k.endswith("/" + name)), key=lambda k: (k.count("/"), k))
            if hits and (len(hits) == 1 or hits[0].count("/") < hits[1].count("/")):
                return _rank(table[hits[0]], kind)  # the shallowest path: tcl8.6/tk.h, not .../generic/tk.h
        return []

    def explain(self, log: str) -> list[dict]:
        """Every missing file mentioned in ``log`` and the packages that ship it."""
        return [
            {"missing": f"{kind}:{name}", "apt": self.lookup(kind, name)}
            for kind, name in missing_items(log)
        ]
