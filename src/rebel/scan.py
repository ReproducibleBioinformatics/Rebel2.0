"""Single-package scan: test every package of many requests on its own.

For each requested package the resolver computes its own plan (alone, not
together with the others). Every package version that appears in any of
those plans is a *node*; each node is installed in a fresh container from the
bare platform image, with:

* its dependencies copied in already compiled, from earlier successful nodes
  (each package is compiled once; compiled R libraries carry no headers, so
  they cannot hide a missing ``-dev`` package);
* the system packages the database knows for it and for its dependency tree.

So a success means: "with what the database knows, this package builds on the
bare platform". A failure is recorded with its log. If the log names a missing
file (header, pkg-config module, program) and the distribution file index
names the apt package that ships it, that package is added and the node is
re-tested: this automatic step is recorded as ``decided_by = 'rule'``. Fixes
proposed by an agent or a person are recorded with their author too, so the
share of what works without any intervention can always be measured.

Every node result is a ``kind = 'isolate'`` install test; the compiled
library is cached on the host for the dependants (cache only, never shipped).
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
import uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from pathlib import Path

from rebel import failures
from rebel.baseline import MANIFEST, apt_install, parse_manifest
from rebel.contents import FileIndex
from rebel.db import Database
from rebel.docker import Docker
from rebel.explore import FILE_KINDS, baseline_image
from rebel.models import PackageSpec, PackageVersion, Platform, Status
from rebel.resolver import Resolver
from rebel.sources.cran import BASE_PACKAGES

SITE_LIB = "/usr/local/lib/R/site-library"
# a JDK needs R CMD javareconf; xvfb gives packages that open a window at install a display
INSTALL_ENV = ("command -v javac >/dev/null && R CMD javareconf >/dev/null 2>&1\n"
               "XVFB=''; command -v xvfb-run >/dev/null && XVFB='xvfb-run -a'\n")
Node = tuple[str, str]  # (name, version)

# A build log that shows the version does not fit this R, whatever its DESCRIPTION says.
_R_API_TOO_NEW = re.compile(r"'((?:Rf_|R_)\w+)' was not declared in this scope|undefined symbol: ((?:Rf_|R_)\w+)")
_TOO_OLD = re.compile(r"a 'NAMESPACE' file is required")
# the compiler error is inside the headers of a LinkingTo dependency: this version needs an older one
_DEP_HEADER_ERROR = re.compile(r"site-library/([A-Za-z][\w.]*)/include/[^\s:]+:\d+:\d+: error:")


def r_limit(log: str, r_version: str) -> tuple[str, str, str] | None:
    """``(op, R version, evidence)`` if the log shows the package version needs another R.

    * it calls an R C API entry point this R does not have -> it needs a newer R;
    * it has no NAMESPACE (written before R 3.0.0) -> it needs an older R.
    The resolver then skips this version (learned constraint) and takes another one.
    """
    if m := _R_API_TOO_NEW.search(log):
        major, minor = (int(x) for x in r_version.split(".")[:2])
        return ">=", f"{major}.{minor + 1}.0", f"uses {m.group(1) or m.group(2)}, missing from R {r_version}"
    if _TOO_OLD.search(log):
        return "<", "3.0.0", "no NAMESPACE file: written for R < 3.0.0"
    return None


@dataclass
class ScanReport:
    roots: dict[str, str] = field(default_factory=dict)  # root -> ok / failed / blocked / impossible
    nodes: dict[Node, str] = field(default_factory=dict)  # node -> ok / failed / blocked
    failed: dict[Node, str] = field(default_factory=dict)  # node -> failure class
    blocked: dict[Node, Node] = field(default_factory=dict)  # node -> failed dependency
    impossible: dict[str, str] = field(default_factory=dict)  # root -> resolver reason
    rule_fixes: dict[Node, list[str]] = field(default_factory=dict)
    learned: dict[Node, str] = field(default_factory=dict)  # node -> R constraint learned by rule
    passes: int = 0
    inconsistent: int = 0  # nodes seen with different dependency versions in different plans
    seconds: float = 0

    def to_json(self) -> dict:
        key = lambda n: f"{n[0]}@{n[1]}"  # noqa: E731
        return {
            "roots": self.roots, "impossible": self.impossible,
            "nodes": {key(n): s for n, s in self.nodes.items()},
            "failed": {key(n): c for n, c in self.failed.items()},
            "blocked": {key(n): key(d) for n, d in self.blocked.items()},
            "rule_fixes": {key(n): a for n, a in self.rule_fixes.items()},
            "learned": {key(n): c for n, c in self.learned.items()}, "passes": self.passes,
            "inconsistent": self.inconsistent, "seconds": round(self.seconds),
        }


@dataclass
class Attempt:
    node: Node
    ok: bool
    log: str
    added: list[str]  # apt packages added by the file-index rule
    files: list[tuple[str, str, str]]  # (kind, file, apt) behind each rule fix
    runtime: list[list[str]]  # [[soname, apt], ...]
    seconds: float
    recipe: str


class Scanner:
    def __init__(self, db: Database, docker: Docker, platform: Platform, cache: Path, jobs: int = 4,
                 file_index: FileIndex | None = None, retry_failed: bool = False, max_rule_rounds: int = 3,
                 timeout: int = 3600, archive=None):
        self.db, self.docker, self.platform, self.jobs = db, docker, platform, jobs
        self.cache = cache.resolve() / platform.name
        self.index, self.retry_failed = file_index, retry_failed
        self.max_rule_rounds, self.timeout, self.archive = max_rule_rounds, timeout, archive
        self.pv: dict[Node, PackageVersion] = {}
        self.deps: dict[Node, list[Node]] = {}  # direct dependencies, as nodes
        self.root_node: dict[str, Node] = {}

    # -- planning ---------------------------------------------------------------

    def plan(self, roots: list[str], report: ScanReport) -> None:
        resolver = Resolver(self.db, self.archive)
        for i, root in enumerate(roots, 1):
            plan = resolver.resolve([PackageSpec.parse(root)], self.platform)
            if not plan.ok:
                reasons = [c.reason for c in plan.conflicts] + [f"{m} not found" for m in plan.missing]
                report.impossible[root] = "; ".join(reasons)[:500]
                report.roots[root] = "impossible"
                continue
            name = PackageSpec.parse(root).name
            self.root_node[root] = (name, plan.versions[name])
            report.inconsistent += self.add_plan(plan)
            if i % 100 == 0:
                print(f"resolved {i}/{len(roots)}", flush=True)

    def add_plan(self, plan) -> int:
        """Add the package versions of a resolver plan as nodes; return how many were already
        known with other dependency versions (a version's dependencies differ between plans)."""
        v = plan.versions
        inconsistent = 0
        for p in plan.packages:
            node = (p.name, p.version)
            deps = sorted({(r.name, v[r.name]) for r in p.runtime_deps
                           if r.name in v and r.name not in BASE_PACKAGES and r.name != p.name})
            if node in self.deps:
                inconsistent += self.deps[node] != deps
                continue
            self.pv[node], self.deps[node] = p, deps
        return inconsistent

    def closure(self, node: Node) -> list[Node]:
        seen: set[Node] = set()
        stack = list(self.deps[node])
        while stack:
            n = stack.pop()
            if n not in seen:
                seen.add(n)
                stack.extend(self.deps[n])
        return sorted(seen)

    def known_apt(self, node: Node) -> list[str]:
        """Build requirements of the node, run-time requirements of its tree, and build
        requirements of its LinkingTo dependencies (their headers may include system headers).

        Build requirements of other dependencies are not needed: they arrive compiled. Adding
        them would also bring conflicting -dev packages together (RCurl's libcurl4-gnutls-dev
        and curl's libcurl4-openssl-dev)."""
        def reqs(n: Node, kinds: tuple[str, ...]) -> set[str]:
            return {r["apt"] for r in self.db.apt_requirements(self.platform.name, *n) if r["kind"] in kinds}
        apt = reqs(node, ("build",))
        linking = {r.name for r in self.pv[node].linking_to}
        for d in self.closure(node):
            apt |= reqs(d, ("build", "runtime") if d[0] in linking else ("runtime",))
        return sorted(apt)

    # -- one node (worker thread: no database access here) ---------------------------

    def _lib(self, node: Node) -> Path:
        return self.cache / node[0] / node[1]

    def cached(self, node: Node) -> bool:
        return (self._lib(node) / node[0] / "DESCRIPTION").exists()

    def baseline(self) -> str:
        return baseline_image(self.docker, self.platform)

    def copy_libs(self, cname: str, nodes: list[Node]) -> str:
        """Copy the compiled libraries of ``nodes`` into the container; '' or the error."""
        if not nodes:
            return ""
        args = ["tar", "-cf", "-"]
        for d in nodes:
            args += ["-C", str(self._lib(d)), d[0]]
        tar = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        cp = subprocess.run([self.docker.bin, "cp", "-", f"{cname}:{SITE_LIB}"], stdin=tar.stdout,
                            capture_output=True, text=True)
        tar.wait()
        if cp.returncode or tar.returncode:
            err = (tar.stderr.read().decode() if tar.stderr else "") + cp.stderr
            return "REBEL: could not copy the compiled dependencies\n" + err[-2000:]
        return ""

    def test(self, node: Node, image: str, apt: list[str]) -> Attempt:
        start = time.monotonic()
        added: list[str] = []
        files: list[tuple[str, str, str]] = []
        tried: set[str] = set()
        rounds = 0
        while True:
            try:
                ok, log, runtime, recipe = self._install(node, image, sorted(set(apt) | set(added)))
            except Exception as e:  # infrastructure error: a failed attempt, not a crashed scan
                ok, log, runtime, recipe = False, f"REBEL: harness error: {e!r}", [], ""
            if ok or not self.index or rounds >= self.max_rule_rounds * 2:
                break
            if log.startswith("REBEL: apt-get failed") and added:
                tried.add(added.pop())  # the last guess broke apt (a conflict): drop it, try the next
                if files and files[-1][2] in tried:
                    files.pop()
                rounds += 1
                if rounds > self.max_rule_rounds * 2:
                    break
                continue
            hits = self.index.explain(log)
            own = [h for h in hits if h["missing"].startswith(("apt:", "deb:")) and h["apt"]]
            pick = None
            for hit in own or hits:  # the package's own "deb:" suggestion beats a file lookup
                a = next((x for x in hit["apt"] if x not in apt and x not in added and x not in tried), None)
                if a:
                    pick = a
                    kind, fname = hit["missing"].split(":", 1)
                    if kind in FILE_KINDS:
                        files.append((FILE_KINDS[kind], fname, a))
                    break
            if pick is None:
                break
            added.append(pick)  # one guess at a time: the file index names the missing file's package
            rounds += 1
        return Attempt(node, ok, log, added, files, runtime, time.monotonic() - start, recipe)

    def _install(self, node: Node, image: str, apt: list[str]) -> tuple[bool, str, list[list[str]], str]:
        name, version = node
        pv = self.pv[node]
        deps = self.closure(node)
        recipe = json.dumps({"deps": [f"{n}@{v}" for n, v in deps], "apt": apt})
        cname = f"rebel-scan-{uuid.uuid4().hex[:8]}"
        self.docker.start(cname, image, self.platform.arch)
        try:
            if err := self.copy_libs(cname, deps):
                return False, err, [], recipe
            if apt:
                r = self.docker.exec(cname, apt_install(apt, self.platform.apt_snapshot))
                if r.exit_code != 0:
                    return False, "REBEL: apt-get failed\n" + failures.tail(r.output, 40), [], recipe
            urls = " ".join(pv.source_urls)
            check = f"q(status = !(packageVersion('{name}') == package_version('{version}')))"
            script = (
                f"f=/tmp/{name}_{version}.tar.gz; for u in {urls}; do [ -f $f ] && break; "
                "curl -fsSL $u -o $f.part && gzip -t $f.part && mv $f.part $f || rm -f $f.part; done\n"
                f"{INSTALL_ENV}"
                f"timeout --kill-after=60 {self.timeout} $XVFB R CMD INSTALL $f </dev/null 2>&1\n"
                f"[ $? -eq 124 ] && echo 'REBEL: timeout after {self.timeout}s'\n"
                f"Rscript -e \"{check}\" 2>&1\n"
            )
            r = self.docker.exec(cname, script)
            if r.exit_code != 0:
                return False, failures.tail(r.output, 80), [], recipe
            out = self._lib(node)
            shutil.rmtree(out, ignore_errors=True)
            out.mkdir(parents=True)
            subprocess.run([self.docker.bin, "cp", f"{cname}:{SITE_LIB}/{name}", str(out)], check=True,
                           capture_output=True)
            runtime = parse_manifest(self.docker.exec(cname, MANIFEST).output)["runtime"].get(name, [])
            return True, "", runtime, recipe
        finally:
            self.docker.remove(cname)

    # -- the whole scan (main thread: all database writes) ------------------------------

    def record(self, a: Attempt, report: ScanReport | None = None) -> int:
        name, version = a.node
        p = self.platform.name
        tid = self.db.record_test(p, "isolate", [name], Status.OK if a.ok else Status.FAILED,
                                  duration_s=a.seconds, dockerfile=a.recipe,
                                  log_tail="" if a.ok else a.log, r_packages={name: version})
        if a.ok:  # a rule fix is knowledge only once the install passed with it
            for apt in a.added:
                self.db.add_apt_requirement(p, name, version, apt, "build", decided_by="rule",
                                            evidence="file index: ships a file the failure log named as missing",
                                            test_id=tid)
            for kind, fname, apt in a.files:
                self.db.add_file_requirement(p, name, version, kind, fname, apt, tid)
            self.db.confirm_build_requirements(p, {name: version}, tid)
            for soname, apt in a.runtime:
                self.db.add_apt_requirement(p, name, version, apt, "runtime", evidence=f"links {soname}",
                                            test_id=tid, decided_by="test")
                self.db.add_file_requirement(p, name, version, "soname", soname, apt, tid)
        else:
            self.db.record_failure(p, name, version, failures.classify(a.log), a.log)
            if lim := r_limit(a.log, self.platform.r_version):
                op, rv, why = lim
                self.db.add_learned_constraint(p, name, version, "R", op, rv, why, tid, decided_by="rule")
                if report is not None:
                    report.learned[a.node] = f"R {op} {rv}"
            elif m := _DEP_HEADER_ERROR.search(a.log):
                dep = m.group(1)
                dv = next((v for d, v in self.closure(a.node) if d == dep), None)
                if dv and dep != name:
                    self.db.add_learned_constraint(p, name, version, dep, "<", dv,
                                                   f"does not compile against the headers of {dep} {dv}",
                                                   tid, decided_by="rule")
                    if report is not None:
                        report.learned[a.node] = f"{dep} < {dv}"
        return tid

    def run(self, roots: list[str], max_passes: int = 3) -> ScanReport:
        """Scan; when a rule learned that a version does not fit this R, re-plan and scan again
        (only the new versions and their dependants are built: the rest is cached)."""
        t0 = time.monotonic()
        report = ScanReport()
        self.learn_from_failures(report)
        for _ in range(max_passes):
            report.passes += 1
            before = len(report.learned)
            for f in ("roots", "nodes", "failed", "blocked", "impossible"):
                getattr(report, f).clear()
            report.inconsistent = 0
            self.pv, self.deps, self.root_node = {}, {}, {}
            self._pass(roots, report)
            self.retry_failed = False  # later passes build only the versions the new constraints chose
            if len(report.learned) == before:
                break
            print(f"pass {report.passes}: {len(report.learned) - before} versions do not fit R "
                  f"{self.platform.r_version}; re-planning", flush=True)
        report.seconds = time.monotonic() - t0
        return report

    def learn_from_failures(self, report: ScanReport) -> None:
        """Apply the R-limit rule to failures recorded before the rule existed."""
        p = self.platform.name
        done = {k for k, v in self.db.learned_constraints(p).items() if any(r.name == "R" for r in v)}
        rows = self.db.conn.execute(
            "SELECT t.id, r.name, r.version, t.log_tail FROM install_test t "
            "JOIN test_r_package r ON r.test_id = t.id "
            "WHERE t.platform = ? AND t.kind = 'isolate' AND t.status != 'ok'", (p,)).fetchall()
        for tid, name, version, log in rows:
            if (name, version) in done:
                continue
            if lim := r_limit(log or "", self.platform.r_version):
                op, rv, why = lim
                self.db.add_learned_constraint(p, name, version, "R", op, rv, why, tid, decided_by="rule")
                report.learned[(name, version)] = f"R {op} {rv}"
                done.add((name, version))

    def _pass(self, roots: list[str], report: ScanReport) -> None:
        self.plan(roots, report)
        self.schedule(report)
        for root, node in self.root_node.items():
            st = report.nodes.get(node, "blocked")
            if st == "ok":
                bad = next((d for d in self.closure(node) if report.nodes.get(d) != "ok"), None)
                st = "ok" if bad is None else "blocked"
            report.roots[root] = st

    def schedule(self, report: ScanReport) -> None:
        """Build every node not yet built (dependencies first, ``jobs`` at a time)."""
        last = self.db.last_isolate_status(self.platform.name)
        state: dict[Node, str] = {}
        for n in self.deps:
            if last.get(n) == "ok" and self.cached(n):
                state[n] = "ok"
            elif last.get(n) == "failed" and not self.retry_failed:
                state[n] = "failed"
                report.failed[n] = "earlier"
        print(f"{len(self.deps)} package versions, {sum(s == 'ok' for s in state.values())} already ok, "
              f"{len(report.impossible)} requests impossible", flush=True)
        image = baseline_image(self.docker, self.platform)
        running: dict = {}
        done_count = 0
        with ThreadPoolExecutor(self.jobs) as pool:
            while True:
                for n in sorted(self.deps):
                    if n in state or n in running.values() or len(running) >= self.jobs:
                        continue
                    bad = next((d for d in self.deps[n] if state.get(d) in ("failed", "blocked")), None)
                    if bad:
                        state[n] = "blocked"
                        report.blocked[n] = bad
                        continue
                    if all(state.get(d) == "ok" for d in self.deps[n]):
                        running[pool.submit(self.test, n, image, self.known_apt(n))] = n
                if not running:
                    break
                finished, _ = wait(list(running), return_when=FIRST_COMPLETED)
                for fut in finished:
                    n = running.pop(fut)
                    a = fut.result()
                    self.record(a, report)
                    state[n] = "ok" if a.ok else "failed"
                    if a.added:
                        report.rule_fixes[n] = a.added
                    if not a.ok:
                        report.failed[n] = failures.classify(a.log)
                    done_count += 1
                    print(f"[{done_count}] {n[0]} {n[1]}: {'ok' if a.ok else 'FAILED ' + report.failed[n]}"
                          f"{' +' + ','.join(a.added) if a.added else ''} ({a.seconds:.0f}s)", flush=True)
        report.nodes = state
