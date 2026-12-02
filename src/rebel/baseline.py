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


def apt_install(packages: list[str]) -> str:
    if not packages:
        return ":"
    names = " ".join(shlex.quote(check_name(p)) for p in packages)
    return (
        "export DEBIAN_FRONTEND=noninteractive && apt-get update -q && "
        f"apt-get install -y -q --no-install-recommends {names}"
    )


def baseline_dockerfile(base_image: str) -> str:
    """The classic recipe: the distribution image plus the distribution's R."""
    return (
        f"FROM {base_image}\n"
        "RUN " + apt_install(BASELINE_APT) + " && rm -rf /var/lib/apt/lists/*\n"
    )


# Installs one R package from its exact source tarball, logs, and records the outcome.
INSTALL_ONE = r"""#!/usr/bin/env bash
name="$1"; version="$2"; shift 2   # remaining arguments: source URLs, in order
log="/rebel/logs/$name.log"
src="/rebel/src/${name}_${version}.tar.gz"
check() { Rscript -e "q(status = !(packageVersion('$name') == package_version('$version')))" >/dev/null 2>&1; }
if check; then echo ok >"/rebel/status/$name"; exit 0; fi   # already there (resumed run)
{
  for url in "$@"; do
    [ -f "$src" ] && break
    echo "REBEL: $name $version from $url"
    curl -fsSL "$url" -o "$src" || rm -f "$src"
  done
  R CMD INSTALL "$src"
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
lib=$(Rscript -e 'cat(.libPaths()[1])')
for so in "$lib"/*/libs/*.so; do
  [ -e "$so" ] || continue
  pkg=$(basename "$(dirname "$(dirname "$so")")")
  ldd "$so" | awk '/=> \//{print $3}' | while read -r dep; do
    real=$(readlink -f "$dep")
    owner=$(dpkg -S "$real" 2>/dev/null || dpkg -S "$dep" 2>/dev/null | head -1)
    owner=${owner%%:*}
    [ -n "$owner" ] && printf '%s\t%s\n' "$pkg" "$owner"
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
        a, b = line.split("\t", 1)
        if section == "runtime":
            out["runtime"].setdefault(a.strip(), set()).add(b.strip())
        elif section in ("apt", "r"):
            out[section][a.strip()] = b.strip()
    out["runtime"] = {k: sorted(v) for k, v in out["runtime"].items()}
    return out
