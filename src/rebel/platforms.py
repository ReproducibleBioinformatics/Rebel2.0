"""Platform lifecycle: the routine update (e.g. every six months).

A scan is tied to one date: the CRAN snapshot and the apt snapshot of that
day. An update never edits an existing platform (its recipes must stay
rebuildable); it creates a *new* platform with a new date, next to the old one.

What the old platform learned is copied as **hints** (no confirming test):
apt build requirements, file-level requirements and learned incompatibilities.
Hints make exploration and triage of the new platform cheap; only new tests
on the new platform confirm them. Test results are never copied.
"""

from __future__ import annotations

import re
from dataclasses import replace

from rebel import rversion
from rebel.db import Database
from rebel.models import Platform


def apt_snapshot_for(date: str) -> str:
    """2027-06-01 -> 20270601T000000Z (snapshot.ubuntu.com timestamp)."""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        raise ValueError(f"date must be YYYY-MM-DD, got {date!r}")
    return date.replace("-", "") + "T000000Z"


def derived(old: Platform, name: str, date: str) -> Platform:
    if not re.search(r"\d{4}-\d{2}-\d{2}", old.cran_repo):
        raise ValueError(f"cannot find a date in the CRAN snapshot URL {old.cran_repo!r}")
    cran = re.sub(r"\d{4}-\d{2}-\d{2}", date, old.cran_repo)
    return replace(old, name=name, cran_repo=cran, apt_snapshot=apt_snapshot_for(date))


def inherit_knowledge(db: Database, old: str, new: str) -> dict[str, int]:
    """Copy what ``old`` learned to ``new`` as unconfirmed hints.

    Requirements are keyed by package *version*. For each package, a hint is
    attached to the same version if the new platform still offers it, and to
    the newest version the new platform offers (a new version usually needs
    the same system packages as the previous one).
    """
    new_platform = db.get_platform(new)
    offered: dict[str, list[str]] = {}
    for pv in db.candidates(new_platform):
        offered.setdefault(pv.name, []).append(pv.version)

    def targets(package: str, version: str) -> set[str]:
        versions = offered.get(package, [])
        out = {version} if version in versions else set()
        if versions:
            out.add(max(versions, key=rversion.parse_version))
        return out

    counts = {"apt": 0, "file": 0, "learned": 0}
    for r in db.conn.execute(
        "SELECT package, version, apt, evidence FROM apt_requirement WHERE platform = ? AND kind = 'build'", (old,)
    ).fetchall():
        for v in targets(r["package"], r["version"]):
            db.add_apt_requirement(new, r["package"], v, r["apt"], "build",
                                   evidence=f"hint inherited from {old} ({r['package']} {r['version']})")
            counts["apt"] += 1
    for r in db.conn.execute(
        "SELECT package, version, kind, name, apt FROM file_requirement WHERE platform = ? AND kind != 'soname'", (old,)
    ).fetchall():
        for v in targets(r["package"], r["version"]):
            db.add_file_requirement(new, r["package"], v, r["kind"], r["name"], r["apt"])
            counts["file"] += 1
    for r in db.conn.execute(
        "SELECT package, version, dep, op, dep_version, evidence FROM learned_constraint WHERE platform = ?", (old,)
    ).fetchall():
        if r["version"] in offered.get(r["package"], []):  # incompatibilities hold for that exact version
            db.add_learned_constraint(new, r["package"], r["version"], r["dep"], r["op"], r["dep_version"],
                                      f"inherited from {old}: {r['evidence']}")
            counts["learned"] += 1
    return counts
