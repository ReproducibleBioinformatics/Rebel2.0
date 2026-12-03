"""A tool for the discovery agent: which Ubuntu package ships a given file.

Ubuntu publishes ``Contents-<arch>.gz``: every file of every package. Given a
file the agent decided is missing (it reads the log, REBEL does not), this
index answers which package ships it::

    rebel contents which contents-noble-amd64.json.gz girepository-2.0.pc
      -> libgirepository-2.0-dev

Only the interesting part of the index is kept (pkg-config files, headers,
programs in /usr/bin, libraries), stored as gzipped JSON.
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
        table = self.index.get(kind, {})
        if name in table:
            return _rank(table[name], kind)
        if kind == "h":  # "parser.h" may be reported without its directory
            hits = sorted((k for k in table if k.endswith("/" + name)), key=lambda k: (k.count("/"), k))
            if hits and (len(hits) == 1 or hits[0].count("/") < hits[1].count("/")):
                return _rank(table[hits[0]], kind)  # the shallowest path: tcl8.6/tk.h, not .../generic/tk.h
        return []

    def which(self, path: str) -> list[str]:
        """Ubuntu packages that ship a file, given as a path or a name: ``curl/curl.h``,
        ``libcurl.pc``, ``/usr/bin/cmake``, ``libgmp.so`` (a tool for the discovery agent)."""
        name = path.rsplit("/usr/include/", 1)[-1].lstrip("/")
        base = name.rsplit("/", 1)[-1]
        if base.endswith(".pc"):
            return self.lookup("pc", base[:-3])
        if base.endswith((".h", ".hpp")):
            return self.lookup("h", name)
        if m := re.match(r"lib(.+?)\.(?:so|a)(?:\.[\d.]+)?$", base):
            return self.lookup("lib", m.group(1))
        return self.lookup("bin", base)
