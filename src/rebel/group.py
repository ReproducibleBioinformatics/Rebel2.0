"""Group test: all requested packages together, and the relations between them.

After the single-package scan, the requested packages are put together:

1. **Partition.** The resolver looks for one set of versions for all of them.
   Packages that cannot share an environment (no common version of some
   dependency, e.g. C++11 packages that need RcppArmadillo < 15 next to
   packages that need >= 15) are moved to another group. Every such
   incompatibility is stored as a ``group_conflict`` relation.
2. **Build.** Versions chosen for a group that the scan has not built yet are
   built the same way as in the scan (one fresh container each, dependencies
   precompiled).
3. **Load.** One container per group gets the whole library and the run-time
   system packages of every member; then every requested package is loaded
   (``library()``) in its own R process, under a virtual display. A package
   that does not load is stored with its log; if it loaded fine on its own
   (same versions) the failure is a relation of the group.

Every group is one ``kind = 'group'`` install test with all its versions.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field

from rebel import failures
from rebel.baseline import apt_install
from rebel.models import PackageSpec, Status
from rebel.resolver import Plan, Resolver
from rebel.scan import SITE_LIB, ScanReport, Scanner

# loads need no compiler; a virtual display lets GUI packages (tcltk, rgl, loon...) load
LOAD_TOOLS = ["xvfb", "xauth"]


@dataclass
class GroupReport:
    groups: list[list[str]] = field(default_factory=list)  # roots of each group
    conflicts: list[dict] = field(default_factory=list)  # {root, group, reason}
    loads: dict[str, str] = field(default_factory=dict)  # root -> ok / failed / not built / impossible
    errors: dict[str, str] = field(default_factory=dict)  # root -> last lines of the failed load
    seconds: float = 0

    def to_json(self) -> dict:
        return {"groups": self.groups, "conflicts": self.conflicts, "loads": self.loads,
                "errors": self.errors, "seconds": round(self.seconds)}


class GroupTester:
    def __init__(self, scanner: Scanner, load_timeout: int = 300):
        self.s = scanner
        self.db, self.docker, self.platform = scanner.db, scanner.docker, scanner.platform
        self.load_timeout = load_timeout
        self.resolver = Resolver(self.db, scanner.archive)

    def resolve(self, roots: list[str]) -> Plan:
        return self.resolver.resolve([PackageSpec.parse(r) for r in roots], self.platform)

    # -- 1. partition ---------------------------------------------------------------

    def partition(self, roots: list[str], report: GroupReport) -> list[tuple[list[str], Plan]]:
        alone: dict[str, Plan] = {}
        for r in roots:
            p = self.resolve([r])
            if p.ok:
                alone[r] = p
            else:
                report.loads[r] = "impossible"
        names = {r: {pv.name for pv in p.packages} for r, p in alone.items()}

        group, moved = list(alone), []
        while True:  # drop from the big group the roots whose tree touches a conflict
            plan = self.resolve(group)
            if plan.ok:
                break
            bad = {c.package for c in plan.conflicts} | set(plan.missing)
            out = [r for r in group if names[r] & bad] or group[-1:]
            moved += out
            group = [r for r in group if r not in out]
        groups = [(group, plan)]

        for r in moved:  # place each one in the first group it fits, else a new group
            for i, (g, _) in enumerate(groups):
                p = self.resolve(g + [r])
                if p.ok:
                    groups[i] = (g + [r], p)
                    break
                self._conflict(r, g, i, p, alone, report)
            else:
                groups.append(([r], alone[r]))
        report.groups = [g for g, _ in groups]
        return groups

    def _conflict(self, root: str, group: list[str], index: int, plan: Plan, alone: dict[str, Plan],
                  report: GroupReport) -> None:
        reason = "; ".join(str(c) for c in plan.conflicts)[:1000]
        report.conflicts.append({"root": root, "group": index, "reason": reason})
        own = alone[root].versions
        members = {root: own[PackageSpec.parse(root).name]}
        for c in plan.conflicts:  # the package with no common version, and who asked for it
            if c.package in own:
                members[c.package] = own[c.package]
        self.db.add_group_conflict(self.platform.name, members, f"group {index}: {reason}", decided_by="resolver")

    # -- 2. build what the scan did not -------------------------------------------------

    def build(self, groups: list[tuple[list[str], Plan]]) -> ScanReport:
        s = self.s
        s.pv, s.deps, s.root_node = {}, {}, {}
        for _, plan in groups:
            s.add_plan(plan)
        report = ScanReport()
        s.schedule(report)
        return report

    # -- 3. load everything together ----------------------------------------------------

    def load(self, index: int, roots: list[str], plan: Plan, built: ScanReport, report: GroupReport) -> int:
        s = self.s
        nodes = [(p.name, p.version) for p in plan.packages]
        missing = [n for n in nodes if built.nodes.get(n) != "ok"]
        if missing:
            for r in roots:
                name = PackageSpec.parse(r).name
                tree = {name} | {d[0] for d in s.closure((name, plan.versions[name]))}
                bad = [f"{n}@{v}" for n, v in missing if n in tree]
                if bad:
                    report.loads[r] = "not built"
                    report.errors[r] = "not built: " + ", ".join(bad[:5])
            roots = [r for r in roots if r not in report.loads]
            nodes = [n for n in nodes if n not in missing]
        apt = set(LOAD_TOOLS)
        for n in nodes:
            apt |= {r["apt"] for r in self.db.apt_requirements(self.platform.name, *n) if r["kind"] == "runtime"}
        cname = f"rebel-group-{uuid.uuid4().hex[:8]}"
        start = time.monotonic()
        image = s.baseline()
        self.docker.start(cname, image, self.platform.arch)
        try:
            log = s.copy_libs(cname, nodes)
            ok = not log
            if ok:
                r = self.docker.exec(cname, apt_install(sorted(apt), self.platform.apt_snapshot))
                ok = r.exit_code == 0
                log = "" if ok else "REBEL: apt-get failed\n" + failures.tail(r.output, 40)
            results: dict[str, str] = {}
            if ok:
                names = " ".join(PackageSpec.parse(r).name for r in roots)
                script = (
                    "Xvfb :99 -screen 0 1024x768x24 >/dev/null 2>&1 & export DISPLAY=:99; sleep 1\n"
                    f"for p in {names}; do\n"
                    f"  out=$(timeout {self.load_timeout} Rscript -e \"suppressMessages(library($p))\" 2>&1 </dev/null)\n"
                    "  if [ $? -eq 0 ]; then echo \"REBEL-LOAD $p ok\"; else\n"
                    "    echo \"REBEL-LOAD $p failed\"; echo \"$out\" | tail -15 | sed \"s/^/REBEL-ERR $p /\"; fi\n"
                    "done\n"
                )
                out = self.docker.exec(cname, script).output
                errs: dict[str, list[str]] = {}
                for line in out.splitlines():
                    if line.startswith("REBEL-LOAD "):
                        _, p, st = line.split(" ", 2)
                        results[p] = st
                    elif line.startswith("REBEL-ERR "):
                        _, p, rest = (line.split(" ", 2) + [""])[:3]
                        errs.setdefault(p, []).append(rest)
                log = "\n".join(f"{p}: {' | '.join(e[-5:])}" for p, e in errs.items())
        finally:
            self.docker.remove(cname)
        duration = time.monotonic() - start
        versions = dict(nodes)
        all_ok = ok and all(st == "ok" for st in results.values())
        tid = self.db.record_test(self.platform.name, "group", roots, Status.OK if all_ok else Status.FAILED,
                                  duration_s=duration, log_tail=failures.tail(log, 200), r_packages=versions,
                                  apt_packages={a: "" for a in sorted(apt)})
        for r in roots:
            name = PackageSpec.parse(r).name
            st = results.get(name, "failed" if not ok else "missing")
            report.loads[r] = st
            if st != "ok":
                err = log if not ok else next((l for l in log.splitlines() if l.startswith(name + ":")), "")
                report.errors[r] = err[-600:]
                self.db.record_failure(self.platform.name, name, versions.get(name, ""), "load", err)
                self.db.add_group_conflict(self.platform.name, {name: versions.get(name, "")},
                                           f"built, but does not load in group {index} (test {tid}): {err[-300:]}",
                                           test_id=tid, decided_by="test")
        return tid

    def run(self, roots: list[str]) -> GroupReport:
        t0 = time.monotonic()
        report = GroupReport()
        groups = self.partition(roots, report)
        print(f"{len(groups)} groups: {[len(g) for g, _ in groups]}; {len(report.conflicts)} incompatibilities; "
              f"{sum(v == 'impossible' for v in report.loads.values())} impossible", flush=True)
        built = self.build(groups)
        for i, (g, plan) in enumerate(groups):
            tid = self.load(i, g, plan, built, report)
            ok = sum(report.loads.get(r) == "ok" for r in g)
            print(f"group {i}: {ok}/{len(g)} load (test {tid})", flush=True)
        report.seconds = time.monotonic() - t0
        return report
