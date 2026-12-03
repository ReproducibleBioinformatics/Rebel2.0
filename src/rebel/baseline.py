"""What every container starts from: the distribution and its own R.

This is the "classic" Docker recipe: ``FROM ubuntu`` then ``apt-get install``
R. REBEL deliberately keeps the R version the distribution ships (4.3.3 on
Ubuntu 24.04) and solves package versions around it, instead of upgrading R.

``r-base-dev`` brings the compilers and the headers R itself needs; Recommended
packages (``r-recommended``) are *not* installed, so Matrix, MASS, ... come
from CRAN like any other package and go through the same resolution.
"""

from __future__ import annotations

import re
import shlex

BASELINE_APT = ["ca-certificates", "curl", "r-base-core", "r-base-dev"]

_SAFE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+:-]*$")


def check_name(name: str) -> str:
    if not _SAFE.match(name):
        raise ValueError(f"refusing unsafe package name {name!r}")
    return name


_SNAPSHOT = re.compile(r"^\d{8}T\d{6}Z$")


def use_snapshot(snapshot: str) -> str:
    """Shell that points apt at snapshot.ubuntu.com for a timestamp (e.g. 20261201T000000Z).

    snapshot.ubuntu.com is HTTPS only and the bare Ubuntu image has no CA
    certificates. Installing them from the live mirror first would pull newer
    versions of shared libraries (libssl) than the snapshot has, and break it.
    Instead, ``ca-certificates`` itself comes from the snapshot, fetched once
    without TLS peer verification: apt's integrity does not rely on TLS but on
    the GPG-signed Release files and their hashes (Ubuntu's default mirrors are
    plain HTTP for the same reason). Every later apt call verifies TLS normally.
    Works with one-line (22.04) and deb822 (24.04) sources, amd64 and arm64.
    """
    if not _SNAPSHOT.match(snapshot):
        raise ValueError(f"apt snapshot must look like 20261201T000000Z, got {snapshot!r}")
    base = "https://snapshot.ubuntu.com"
    boot = "-o Acquire::https::Verify-Peer=false -o Acquire::https::Verify-Host=false"
    return (
        "sed -i -E "
        f"-e 's#https?://(archive|security)\\.ubuntu\\.com/ubuntu/?#{base}/ubuntu/{snapshot}/#g' "
        f"-e 's#https?://ports\\.ubuntu\\.com/ubuntu-ports/?#{base}/ubuntu-ports/{snapshot}/#g' "
        "$(ls /etc/apt/sources.list /etc/apt/sources.list.d/*.sources 2>/dev/null) && "
        f"apt-get {boot} update -q && "
        f"apt-get {boot} install -y -q --no-install-recommends ca-certificates && "
    )


# a stalled download must fail and retry, not hang the build for hours
APT_NET = "-o Acquire::http::Timeout=60 -o Acquire::https::Timeout=60 -o Acquire::Retries=3"


def apt_install(packages: list[str], snapshot: str = "") -> str:
    """Install apt packages, from the platform's dated snapshot when it has one."""
    if not packages:
        return ":"
    names = " ".join(shlex.quote(check_name(p)) for p in packages)
    return (
        "export DEBIAN_FRONTEND=noninteractive && "
        + (use_snapshot(snapshot) if snapshot else "")
        + f"apt-get {APT_NET} update -q && apt-get {APT_NET} install -y -q --no-install-recommends {names}"
    )


def baseline_dockerfile(base_image: str, snapshot: str = "") -> str:
    """The classic recipe: the distribution image plus the distribution's R."""
    return (
        f"FROM {base_image}\n"
        "RUN " + apt_install(BASELINE_APT, snapshot) + " && rm -rf /var/lib/apt/lists/*\n"
    )


# Installs one R package from its exact source tarball, logs, and records the outcome.
INSTALL_ONE = r"""#!/usr/bin/env bash
name="$1"; version="$2"; shift 2   # remaining arguments: source URLs, in order
log="/rebel/logs/$name.log"
src="/rebel/src/${name}_${version}.tar.gz"
check() { Rscript -e "q(status = !(packageVersion('$name') == package_version('$version')))" >/dev/null 2>&1; }
if check; then echo ok >"/rebel/status/$name"; exit 0; fi   # already there (resumed run)
lib=$(Rscript -e 'cat(.libPaths()[1])')
{
  # a tarball left half-downloaded by an interrupted run is discarded
  [ -f "$src" ] && ! gzip -t "$src" 2>/dev/null && rm -f "$src"
  for url in "$@"; do
    [ -f "$src" ] && break
    echo "REBEL: $name $version from $url"
    if curl -fsSL "$url" -o "$src.part" && gzip -t "$src.part"; then mv "$src.part" "$src"; else rm -f "$src.part"; fi
  done
  rm -rf "$lib/00LOCK-$name"   # lock left by an interrupted install
  # a package that hangs (e.g. a Tcl/Tk GUI waiting for a display) must not stall a batch
  timeout --kill-after=60 "${REBEL_TIMEOUT:-3600}" R CMD INSTALL "$src" </dev/null
  [ $? -eq 124 ] && echo "REBEL: timeout after ${REBEL_TIMEOUT:-3600}s"
} >"$log" 2>&1
if Rscript -e "q(status = !(packageVersion('$name') == package_version('$version')))" >>"$log" 2>&1; then
  echo ok >"/rebel/status/$name"
else
  echo failed >"/rebel/status/$name"
fi
"""


# Collects the full manifest of an image: apt packages, R packages, and which
# apt package provides each shared library the compiled R packages link to.
MANIFEST = r"""
set -e
echo '### apt'
dpkg-query -W -f='${Package}\t${Version}\n'
echo '### r'
Rscript -e 'ip <- installed.packages(lib.loc = .libPaths()[1]); for (i in seq_len(nrow(ip))) cat(ip[i, "Package"], "\t", ip[i, "Version"], "\n", sep = "")'
echo '### runtime'
# Only DIRECT dependencies (ELF NEEDED entries) of each package's shared objects;
# libraries owned by R itself or by the C runtime are not package-specific.
lib=$(Rscript -e 'cat(.libPaths()[1])')
for so in "$lib"/*/libs/*.so; do
  [ -e "$so" ] || continue
  pkg=$(basename "$(dirname "$(dirname "$so")")")
  needed=$(readelf -d "$so" | sed -n 's/.*(NEEDED).*\[\(.*\)\].*/\1/p')
  ldd "$so" | awk '/=> \//{print $1, $3}' | while read -r soname path; do
    case " $(echo $needed) " in *" $soname "*) ;; *) continue ;; esac
    owner=$(dpkg -S "$(readlink -f "$path")" 2>/dev/null || dpkg -S "$path" 2>/dev/null)
    owner=${owner%%:*}
    case "$owner" in ""|r-base-core|libc6|libgcc-s1|libstdc++6) continue ;; esac
    printf '%s\t%s\t%s\n' "$pkg" "$soname" "$owner"
  done
done | sort -u
"""


def parse_manifest(text: str) -> dict:
    """Parse the output of ``MANIFEST`` into apt, r and runtime sections."""
    out: dict = {"apt": {}, "r": {}, "runtime": {}}
    section = None
    for line in text.splitlines():
        if line.startswith("### "):
            section = line[4:].strip()
            continue
        if section is None or "\t" not in line:
            continue
        parts = [x.strip() for x in line.split("\t")]
        if section == "runtime" and len(parts) == 3:
            pkg, soname, owner = parts
            out["runtime"].setdefault(pkg, set()).add((soname, owner))
        elif section in ("apt", "r") and len(parts) == 2:
            out[section][parts[0]] = parts[1]
    # runtime: {R package: [[soname, apt package], ...]}
    out["runtime"] = {k: [list(x) for x in sorted(v)] for k, v in out["runtime"].items()}
    return out
