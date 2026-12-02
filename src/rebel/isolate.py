"""Per-package attribution of build requirements.

A group build (``verify``) proves that a whole plan installs, but it cannot
say *which* package needs which system package: once ``libcurl4-openssl-dev``
is installed for ``curl``, ``RCurl`` builds too and never reveals that it
needs it as well.

This pass asks, for every package X of a verified plan:

    "Do the build requirements recorded for X and for its dependency tree
     suffice to build X, on the bare platform?"

To keep it to one compilation per package, the dependencies are not rebuilt:
their compiled R libraries are copied from the verified build. Compiled R
libraries do not provide headers, so they cannot hide a missing ``-dev``
package; their run-time libraries are installed from the recorded run-time
requirements.

A failure means the database lacks something for X: it is recorded, triaged
(``rebel fix --isolated``) and the package is re-tested.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from rebel import failures
from rebel.baseline import apt_install
from rebel.db import Database
from rebel.docker import Docker
from rebel.explore import baseline_image
from rebel.models import PackageVersion, Status
from rebel.resolver import Plan
from rebel.sources.cran import BASE_PACKAGES
from rebel.verify import verify

SITE_LIB = "/usr/local/lib/R/site-library"


def closure(name: str, plan: Plan) -> list[str]:
    """Dependencies of ``name`` inside the plan (not including itself)."""
    by = {p.name: p for p in plan.packages}
    seen: set[str] = set()
    stack = [r.name for r in by[name].runtime_deps]
    while stack:
        n = stack.pop()
        if n in seen or n in BASE_PACKAGES or n not in by:
            continue
        seen.add(n)
        stack.extend(r.name for r in by[n].runtime_deps)
    return sorted(seen)


@dataclass
class IsolationReport:
    test_id: int = 0
    ok: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)
    logs: dict[str, str] = field(default_factory=dict)


class Isolator:
    def __init__(self, db: Database, docker: Docker, plan: Plan, jobs: int = 4, workdir: Path | None = None):
        self.db, self.docker, self.plan, self.jobs = db, docker, plan, jobs
        self.platform = plan.platform
        self.workdir = workdir or Path(tempfile.mkdtemp(prefix="rebel-isolate-"))
        self.lib = self.workdir / "site-library"

    # -- requirements known to the database ---------------------------------------

    def _reqs(self, pv: PackageVersion, kind: str) -> set[str]:
        rows = self.db.apt_requirements(self.platform.name, pv.name, pv.version)
        return {r["apt"] for r in rows if r["kind"] == kind}

    def apt_for(self, name: str) -> list[str]:
        by = {p.name: p for p in self.plan.packages}
        deps = closure(name, self.plan)
        apt = set(self._reqs(by[name], "build"))
        for d in deps:
            apt |= self._reqs(by[d], "build") | self._reqs(by[d], "runtime")
        return sorted(apt)

    # -- steps ----------------------------------------------------------------------

    def build_library(self) -> int:
        """Verified group build, kept alive to copy its compiled R library out."""
        res = verify(self.db, self.docker, self.plan, keep=True)
        if res.status is not Status.OK:
            raise RuntimeError(f"verify failed, cannot isolate:\n{res.log_tail}")
        name = res.container
        try:
            shutil.rmtree(self.lib, ignore_errors=True)  # docker cp nests into an existing dir
            self.lib.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run([self.docker.bin, "cp", f"{name}:{SITE_LIB}", str(self.lib)], check=True,
                           capture_output=True)
        finally:
            self.docker.remove(name)
        return res.test_id

    def test_one(self, name: str, image: str, apt: list[str]) -> tuple[str, bool, str, float]:
        start = time.monotonic()
        name, ok, log = self._test_one(name, image, apt)
        return name, ok, log, time.monotonic() - start

    def _test_one(self, name: str, image: str, apt: list[str]) -> tuple[str, bool, str]:
        pv = next(p for p in self.plan.packages if p.name == name)
        deps = closure(name, self.plan)
        cname = f"rebel-iso-{uuid.uuid4().hex[:8]}"
        self.docker.start(cname, image, self.platform.arch)
        try:
            if deps:
                tar = subprocess.Popen(["tar", "-C", str(self.lib), "-cf", "-", *deps], stdout=subprocess.PIPE)
                subprocess.run([self.docker.bin, "cp", "-", f"{cname}:{SITE_LIB}"], stdin=tar.stdout, check=True,
                               capture_output=True)
                tar.wait()
            log = ""
            if apt:
                r = self.docker.exec(cname, apt_install(apt, self.platform.apt_snapshot))
                if r.exit_code != 0:
                    return name, False, "apt-get failed:\n" + failures.tail(r.output, 40)
            urls = " ".join(pv.source_urls)
            script = (
                f"set -u; f=/tmp/{name}.tar.gz; for u in {urls}; do [ -f $f ] && break; "
                "curl -fsSL $u -o $f || rm -f $f; done\n"
                f"R CMD INSTALL $f 2>&1 && Rscript -e \"q(status = !(packageVersion('{name}') == "
                f"package_version('{pv.version}')))\"\n"
            )
            r = self.docker.exec(cname, script)
            log += r.output
            return name, r.exit_code == 0, failures.tail(log, 80)
        finally:
            self.docker.remove(cname)

    def run(self, only: list[str] | None = None, reuse_library: bool = False) -> IsolationReport:
        report = IsolationReport()
        if not (reuse_library and self.lib.exists()):
            report.test_id = self.build_library()
        image = baseline_image(self.docker, self.platform)
        names = only or [p.name for p in self.plan.packages]
        apt = {n: self.apt_for(n) for n in names}  # database reads stay in this thread
        with ThreadPoolExecutor(self.jobs) as pool:
            for name, ok, log, seconds in pool.map(lambda n: self.test_one(n, image, apt[n]), names):
                pv = next(p for p in self.plan.packages if p.name == name)
                # results are consumed here, in the main thread (sqlite connection)
                tid = self.db.record_test(self.platform.name, "isolate", [name],
                                          Status.OK if ok else Status.FAILED, duration_s=seconds,
                                          log_tail="" if ok else log, r_packages={name: pv.version})
                if ok:
                    self.db.confirm_build_requirements(self.platform.name, {name: pv.version}, tid)
                    report.ok.append(name)
                else:
                    cls = failures.classify(log)
                    self.db.record_failure(self.platform.name, name, pv.version, cls, log)
                    report.failed[name] = cls
                    report.logs[name] = log
                print(f"  {name}: {'ok' if ok else 'FAILED'}", flush=True)
        return report
