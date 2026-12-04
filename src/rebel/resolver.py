"""Resolve a whole list of requested packages at once, deterministically.

For each package name in the dependency closure, pick the newest candidate
that satisfies (a) the R version of the platform and (b) every version
constraint declared by the other selected packages. Picking a different
version can change the constraints, so the closure is recomputed until the
selection stops changing (a fixpoint). Same database + same request = same
plan, always.

When no version of a package A fits, the resolver looks at *who* blocks it.
Constraints on CRAN are almost always lower bounds that rise over time, so
an older version of the package B that imposes the constraint usually asks
for less. The resolver therefore steps B back (current index, then the CRAN
archive) to the newest version whose requirement on A can be met, and
recomputes. Requested packages are never stepped back silently: the conflict
is reported together with the older version that would work.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from rebel import rversion
from rebel.db import Database
from rebel.models import Ecosystem, PackageSpec, PackageVersion, Platform, Requirement
from rebel.sources.archive import CRAN_ARCHIVE
from rebel.sources.cran import BASE_PACKAGES


@dataclass
class Conflict:
    package: str
    reason: str
    required_by: list[str]

    def __str__(self) -> str:
        return f"{self.package}: {self.reason} (required by {', '.join(self.required_by) or 'request'})"


@dataclass
class Plan:
    platform: Platform
    request: list[str]
    packages: list[PackageVersion] = field(default_factory=list)  # install order
    waves: list[list[str]] = field(default_factory=list)  # packages installable in parallel
    required_by: dict[str, list[str]] = field(default_factory=dict)
    missing: dict[str, list[str]] = field(default_factory=dict)  # name -> required by
    conflicts: list[Conflict] = field(default_factory=list)
    downgrades: list[str] = field(default_factory=list)  # dependencies stepped back, and why
    held: list[str] = field(default_factory=list)  # kept at a verified version although a newer one fits
    warnings: list[str] = field(default_factory=list)  # known relations (group tests) touching this plan

    @property
    def ok(self) -> bool:
        return not self.missing and not self.conflicts

    @property
    def versions(self) -> dict[str, str]:
        return {p.name: p.version for p in self.packages}


def _satisfies(pv: PackageVersion, reqs: list[Requirement], r_version: str) -> bool:
    r = pv.r_requirement
    if r and r_version and not rversion.satisfies(r_version, r.op, r.version):
        return False
    return all(rversion.satisfies(pv.version, q.op, q.version) for q in reqs)


def _deps_satisfiable(pv: PackageVersion, by_name, r_version: str) -> bool:
    """One level deep: can every dependency of ``pv`` be met by some version usable with R?"""
    for req in pv.runtime_deps:
        if req.name in BASE_PACKAGES or req.name not in by_name:
            continue
        if not any(_satisfies(c, [req], r_version) for c in by_name[req.name]):
            return False
    return True


class Resolver:
    def __init__(self, db: Database, archive=None, max_rounds: int = 25, prefer_verified: bool = True,
                 trial: bool = False):
        """``archive``: an object with ``walk(name, known)`` (``CranArchive``), or None
        to resolve from the database only (offline).

        ``prefer_verified``: among the versions that fit, take the one already
        verified on the platform (the "safe path") before a newer, untested one.

        ``trial``: also use the constraints still on trial (only the scan, to test them).
        """
        self.db = db
        self.archive = archive
        self.prefer_verified = prefer_verified
        self.trial = trial
        self.max_rounds = max_rounds
        self.archive_log: list[str] = []

    def _from_archive(
        self, name: str, cands: list[PackageVersion], reqs: list[Requirement], platform: Platform
    ) -> PackageVersion | None:
        """Walk back the CRAN archive until a version fits; store what was read."""
        if self.archive is None or self.db.archive_walked(name):
            return None
        if not any(c.ecosystem is Ecosystem.CRAN for c in cands):
            return None
        known = {c.version for c in cands}
        for pv in self.archive.walk(name, known):
            self.db.add_package_versions([pv])
            cands.append(pv)
            if self._ok(pv, reqs, platform.r_version):
                self.archive_log.append(f"{name}: no current version fits, using archived {pv.version}")
                return pv
        self.db.set_archive_walked(name)
        return None

    def resolve(self, specs: list[PackageSpec], platform: Platform) -> Plan:
        by_name: dict[str, list[PackageVersion]] = defaultdict(list)
        for pv in self.db.candidates(platform, CRAN_ARCHIVE):
            by_name[pv.name].append(pv)
        for name in by_name:  # newest first; stable for equal versions (repo order)
            by_name[name].sort(key=lambda p: rversion.parse_version(p.version), reverse=True)
        roots = {s.name: s for s in specs}
        r_version = platform.r_version
        learned = self.db.learned_constraints(platform.name, self.trial)
        # learned constraints on R itself ("Deriv 4.2.0 needs R >= 4.4", undeclared in DESCRIPTION)
        self._learned_r = {k: [r for r in v if r.name == "R"] for k, v in learned.items()}
        learned = {k: [r for r in v if r.name != "R"] for k, v in learned.items()}
        preferred: dict[str, str] = {}
        if self.prefer_verified:
            preferred = self.db.verified_packages(platform.name) | self.db.isolated_packages(platform.name)

        selected: dict[str, PackageVersion] = {}
        # constraint lists hold (requirement, package that declared it)
        known: dict[str, list[tuple[Requirement, str]]] = defaultdict(list)
        banned: dict[str, set[str]] = defaultdict(set)  # versions excluded by a step-back
        plan = Plan(platform, [s.name for s in specs])
        for _ in range(self.max_rounds):
            plan.missing, plan.conflicts = {}, []
            constraints: dict[str, list[tuple[Requirement, str]]] = defaultdict(list)
            required_by: dict[str, list[str]] = defaultdict(list)
            new: dict[str, PackageVersion] = {}
            stepped_back = False
            queue = list(roots)
            while queue:
                name = queue.pop(0)
                if name in new or name in BASE_PACKAGES or name in plan.missing:
                    continue
                cands = by_name.get(name, [])
                if name in roots and roots[name].ecosystem is not None:
                    cands = [c for c in cands if c.ecosystem is roots[name].ecosystem]
                reqs = [r for r, _ in known[name]]
                if not cands and self._removed_from_cran(name, roots, by_name, reqs, platform):
                    cands = by_name[name]
                if not cands:
                    plan.missing[name] = required_by[name]
                    continue
                fit = [c for c in cands if c.version not in banned[name] and self._ok(c, reqs, r_version)]
                if not fit and (old := self._from_archive(name, cands, reqs, platform)):
                    cands.sort(key=lambda p: rversion.parse_version(p.version), reverse=True)
                    fit = [old]
                prev = selected.get(name)
                safe = next((c for c in fit if c.version == preferred.get(name)), None)
                pick = prev if prev in fit else (safe or (fit[0] if fit else None))
                if pick is None:
                    hints: list[str] = []
                    if self._unblock(name, cands, known, selected, roots, by_name, banned, platform, plan, hints):
                        stepped_back = True
                    conflict = self._explain(name, cands, reqs, required_by[name], platform)
                    if hints:
                        conflict.reason += "; " + "; ".join(hints)
                    plan.conflicts.append(conflict)
                    pick = cands[0]
                new[name] = pick
                for req in pick.runtime_deps:
                    if req.name in BASE_PACKAGES:
                        continue
                    constraints[req.name].append((req, pick.name))
                    required_by[req.name].append(pick.name)
                    queue.append(req.name)
                for req in learned.get((pick.name, pick.version), []):  # constrain, never add
                    constraints[req.name].append((req, pick.name))
            plan.required_by = {k: sorted(set(v)) for k, v in required_by.items()}
            stable = new == selected and constraints == known and not stepped_back
            selected, known = new, constraints
            if stable:
                break
        plan.packages, plan.waves = topo_waves(selected)
        chosen = {pv.name: pv.version for pv in plan.packages}
        for members in self.db.group_conflicts(platform.name):  # relations learned by group tests
            if all(chosen.get(n) == v for n, v in members.items()):
                what = ", ".join(f"{n} {v}" for n, v in sorted(members.items()))
                plan.warnings.append(f"known group problem: {what} (see rebel group / group_conflict)")
        for pv in plan.packages:  # report what the safe path kept back
            if preferred.get(pv.name) != pv.version:
                continue
            reqs = [r for r, _ in known[pv.name]]
            newer = [c for c in by_name.get(pv.name, [])
                     if rversion.compare(c.version, pv.version) > 0 and c.version not in banned[pv.name]
                     and self._ok(c, reqs, r_version) and _deps_satisfiable(c, by_name, r_version)]
            if newer:
                plan.held.append(f"{pv.name}: verified {pv.version} kept (newer untested: {newer[0].version})")
        return plan

    def _ok(self, pv: PackageVersion, reqs: list[Requirement], r_version: str) -> bool:
        """``_satisfies`` plus what installs taught us about the R this version really needs."""
        if not _satisfies(pv, reqs, r_version):
            return False
        return all(rversion.satisfies(r_version, r.op, r.version)
                   for r in getattr(self, "_learned_r", {}).get((pv.name, pv.version), []))

    def _removed_from_cran(self, name, roots, by_name, reqs, platform) -> bool:
        """A package absent from every index may have been removed from CRAN: its
        tarballs stay in the archive. Read them (newest first) like any archived version."""
        if self.archive is None or self.db.archive_walked(name):
            return False
        if name in roots and roots[name].ecosystem not in (None, Ecosystem.CRAN):
            return False
        found = False
        for pv in self.archive.walk(name, set()):
            self.db.add_package_versions([pv])
            by_name[name].append(pv)
            found = True
            if self._ok(pv, reqs, platform.r_version):
                self.archive_log.append(f"{name}: no longer on CRAN, using archived {pv.version}")
                by_name[name].sort(key=lambda c: rversion.parse_version(c.version), reverse=True)
                return True
        self.db.set_archive_walked(name)
        by_name[name].sort(key=lambda c: rversion.parse_version(c.version), reverse=True)
        return found

    def _older_versions(self, name: str, by_name, below: str):
        """Versions of ``name`` older than ``below``, newest first: index, then CRAN archive."""
        for c in list(by_name.get(name, [])):
            if rversion.compare(c.version, below) < 0:
                yield c
        cands = by_name.get(name, [])
        if self.archive is None or not any(c.ecosystem is Ecosystem.CRAN for c in cands):
            return
        if self.db.archive_walked(name):
            return
        for pv in self.archive.walk(name, {c.version for c in cands}):
            self.db.add_package_versions([pv])
            cands.append(pv)
            cands.sort(key=lambda p: rversion.parse_version(p.version), reverse=True)
            if rversion.compare(pv.version, below) < 0:
                yield pv
        self.db.set_archive_walked(name)

    def _unblock(self, name, cands, known, selected, roots, by_name, banned, platform, plan, hints) -> bool:
        """``name`` has no fitting version: step back the package that blocks it.

        Returns True when a dependency was stepped back (the caller recomputes).
        Requested packages are not changed; ``hints`` gets the version that would work.
        """
        r_version = platform.r_version
        usable = [a for a in cands if self._ok(a, [], r_version)]  # versions R accepts
        if not usable:
            return False
        blockers = [
            (req, src) for req, src in known[name]
            if not any(rversion.satisfies(a.version, req.op, req.version) for a in usable)
        ]
        for req, blocker in blockers:
            current = selected.get(blocker)
            if current is None:
                continue
            others = [r for r, s in known[name] if s != blocker]
            viable = [a for a in usable if all(rversion.satisfies(a.version, r.op, r.version) for r in others)]
            if not viable:
                continue
            blocker_reqs = [r for r, _ in known[blocker]]
            for older in self._older_versions(blocker, by_name, current.version):
                if older.version in banned[blocker] or not self._ok(older, blocker_reqs, r_version):
                    continue
                needs = [r for r in older.runtime_deps + self.db.learned_constraints(platform.name, self.trial).get(
                    (older.name, older.version), []) if r.name == name]
                if not any(all(rversion.satisfies(a.version, r.op, r.version) for r in needs) for a in viable):
                    continue
                why = (f"{blocker} {current.version} needs {name} {req.op} {req.version}, which no version "
                       f"usable with R {r_version} provides")
                if blocker in roots:
                    hints.append(f"requested {blocker} would need to go back to {older.version}")
                    return False
                banned[blocker] |= {
                    c.version for c in by_name[blocker] if rversion.compare(c.version, older.version) > 0
                }
                entry = f"{blocker}: {current.version} -> {older.version} ({why})"
                if not any(d.startswith(f"{blocker}: {current.version} -> {older.version} ") for d in plan.downgrades):
                    plan.downgrades.append(entry)
                return True
            limits = ", ".join(f"{r.op} {r.version} from {s}" for r, s in known[blocker] if r.op) or "none"
            hints.append(f"no older {blocker} solves it (constraints on {blocker}: {limits})")
        return False

    @staticmethod
    def _explain(name, cands, reqs, required_by, platform) -> Conflict:
        r_reqs = [c.r_requirement for c in cands]
        if platform.r_version and all(
            r and not rversion.satisfies(platform.r_version, r.op, r.version) for r in r_reqs
        ):
            lowest = min(r_reqs, key=lambda r: rversion.parse_version(r.version))
            reason = (f"every available version needs R {lowest.op} {lowest.version} or newer; "
                      f"platform has R {platform.r_version}")
        else:
            wanted = ", ".join(f"{q.op} {q.version}" for q in reqs if q.op) or "any"
            have = ", ".join(c.version for c in cands)
            reason = f"no version satisfies [{wanted}] with R {platform.r_version}; available: {have}"
        return Conflict(name, reason, sorted(set(required_by)))


def impact(db: Database, platform: str, package: str) -> dict[str, list[str]]:
    """What must be re-tested when ``package`` changes version on a platform (the cascade).

    rebuild - packages that compile against it (LinkingTo): their binaries embed its
              headers, so a new version can break them without any change on their side
              (the Matrix 1.6-2 / irlba / SeuratObject case)
    reload  - packages that only import it (Depends/Imports): a load test is enough
    Only verified packages are listed: unverified ones get tested anyway.
    """
    p = db.get_platform(platform)
    verified = db.verified_packages(platform) | db.isolated_packages(platform)
    out: dict[str, list[str]] = {"rebuild": [], "reload": []}
    for pv in db.candidates(p, CRAN_ARCHIVE):
        if verified.get(pv.name) != pv.version:
            continue
        if any(r.name == package for r in pv.linking_to):
            out["rebuild"].append(pv.name)
        elif any(r.name == package for r in [*pv.depends, *pv.imports]):
            out["reload"].append(pv.name)
    return {k: sorted(set(v)) for k, v in out.items()}


def verdict(db: Database, plan: Plan) -> tuple[str, str]:
    """Answer for the whole request, from what the database knows.

    verified    - these exact versions were installed together in a clean build
    compatible  - metadata say yes and every package was verified, but never all together
    impossible  - metadata or learned incompatibilities exclude it
    unknown     - some packages were never installed on this platform
    """
    if not plan.ok:
        return "impossible", "no compatible set of versions (see conflicts / missing)"
    name = plan.platform.name
    test_id = db.verified_set(name, plan.versions)
    if test_id:
        return "verified", f"installed together in clean build #{test_id}"
    known = db.verified_packages(name) | db.isolated_packages(name)
    untested = sorted(n for n, v in plan.versions.items() if known.get(n) != v)
    if untested:
        return "unknown", f"never installed on this platform: {', '.join(untested)}"
    return "compatible", "every package verified, but never all together"


def topo_waves(selected: dict[str, PackageVersion]) -> tuple[list[PackageVersion], list[list[str]]]:
    """Order packages so dependencies come first, grouped in parallel waves."""
    deps = {
        n: {r.name for r in pv.runtime_deps if r.name in selected and r.name != n}
        for n, pv in selected.items()
    }
    done: set[str] = set()
    waves: list[list[str]] = []
    while len(done) < len(selected):
        wave = sorted(n for n in selected if n not in done and deps[n] <= done)
        if not wave:  # dependency cycle (should not happen on CRAN): break it deterministically
            wave = [sorted(n for n in selected if n not in done)[0]]
        waves.append(wave)
        done.update(wave)
    order = [selected[n] for w in waves for n in w]
    return order, waves
