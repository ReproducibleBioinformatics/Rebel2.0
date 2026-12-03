"""Exploration: install a plan in a live container, stop at the first failures.

This is the triage loop that a person (or, later, an AI agent) drives:

    rebel try  <platform> Seurat Signac        # installs wave by wave, stops on failure
    rebel fix  <platform> Seurat Signac --for sf --apt libgdal-dev
    rebel try  <platform> Seurat Signac        # resumes where it stopped

Whatever happens here is only a lead. Knowledge enters the database as
confirmed only after ``rebel verify`` rebuilds the whole plan from scratch.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

from rebel import failures
from rebel.baseline import INSTALL_ONE, apt_install, baseline_dockerfile
from rebel.db import Database
from rebel.docker import Docker
from rebel.models import Platform
from rebel.resolver import Plan


def baseline_image(docker: Docker, platform: Platform) -> str:
    """Build once the base image + distribution R, return its tag.

    With an apt snapshot the image is built by running the same RUN line in a
    container (machine-specific apt settings come from mounted files only).
    """
    dockerfile = baseline_dockerfile(platform.base_image, platform.apt_snapshot)
    digest = hashlib.sha256(f"{platform.arch}\n{dockerfile}".encode()).hexdigest()[:12]
    tag = f"rebel-baseline:{digest}"
    if docker.image_exists(tag):
        return tag
    if platform.apt_snapshot:
        script = "set -e\n" + dockerfile.split("RUN ", 1)[1]
        res = docker.image_from_script(platform.base_image, script, tag, platform.arch)
    else:
        res = docker.build_from_text(dockerfile, tag)
    if res.exit_code != 0:
        raise RuntimeError(f"baseline build failed:\n{res.output[-3000:]}")
    return tag


@dataclass
class WaveReport:
    installed: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)  # name -> failure class
    logs: dict[str, str] = field(default_factory=dict)
    blocked: dict[str, str] = field(default_factory=dict)  # name -> failed dependency (keep_going)
    done: bool = False


class Explorer:
    def __init__(self, db: Database, docker: Docker, platform: Platform, plan: Plan, jobs: int = 4,
                 container: str = ""):
        """``container``: reuse a named container (e.g. a batch run whose plan changed after
        triage); packages already installed at the planned version are skipped."""
        self.db, self.docker, self.platform, self.plan, self.jobs = db, docker, platform, plan, jobs
        key = json.dumps([platform.name, sorted(plan.versions.items())])
        self.container = container or "rebel-try-" + hashlib.sha256(key.encode()).hexdigest()[:12]

    def ensure_container(self) -> None:
        if not self.docker.exists(self.container):
            image = baseline_image(self.docker, self.platform)
            self.docker.start(self.container, image, self.platform.arch)
        elif not self.docker.is_running(self.container):
            self.docker.resume(self.container)  # e.g. after a machine restart: resume, do not rebuild
        # Always (re)write the helper, so a fixed script applies to a running container.
        setup = "mkdir -p /rebel/logs /rebel/src /rebel/status\ncat > /rebel/install_one.sh <<'REBEL_EOF'\n" \
                + INSTALL_ONE + "REBEL_EOF\nchmod +x /rebel/install_one.sh\n"
        self.docker.exec(self.container, setup)

    def known_build_apt(self) -> list[str]:
        apt = set()
        for pv in self.plan.packages:
            for req in self.db.apt_requirements(self.platform.name, pv.name, pv.version):
                if req["kind"] == "build":
                    apt.add(req["apt"])
        return sorted(apt)

    def install_apt(self, packages: list[str]) -> str:
        res = self.docker.exec(self.container, apt_install(packages, self.platform.apt_snapshot))
        if res.exit_code != 0:
            raise RuntimeError(f"apt-get failed:\n{res.output[-3000:]}")
        return res.output

    def statuses(self) -> dict[str, str]:
        res = self.docker.exec(self.container, 'for f in /rebel/status/*; do [ -e "$f" ] && echo "$(basename "$f") $(cat "$f")"; done; true')
        return dict(line.split(" ", 1) for line in res.output.split("\n") if " " in line)

    def run(self, keep_going: bool = False) -> WaveReport:
        """Install every pending wave.

        Default: stop after the first wave with failures (interactive triage).
        ``keep_going``: record failures, skip every package that depends on a
        failed one, and continue to the end (batch runs over many packages).
        """
        self.ensure_container()
        apt = self.known_build_apt()
        if apt:
            self.install_apt(apt)
        report = WaveReport()
        by_name = {p.name: p for p in self.plan.packages}
        deps = {p.name: {r.name for r in p.runtime_deps if r.name in by_name} for p in self.plan.packages}
        for i, wave in enumerate(self.plan.waves, 1):
            status = self.statuses()
            pending = []
            for n in wave:
                if status.get(n) == "ok":
                    continue
                bad = sorted(d for d in deps[n] if d in report.failed or d in report.blocked)
                if bad:
                    report.blocked[n] = bad[0]
                    continue
                pending.append(n)
            if not pending:
                continue
            lines = "".join(f"{n} {by_name[n].version} {' '.join(by_name[n].source_urls)}\n" for n in pending)
            script = (
                f"cat > /rebel/wave.txt <<'REBEL_EOF'\n{lines}REBEL_EOF\n"
                "while read -r n rest; do rm -f /rebel/status/$n; done < /rebel/wave.txt\n"
                f"xargs -P {self.jobs} -L 1 /rebel/install_one.sh < /rebel/wave.txt\n"
            )
            print(f"wave {i}/{len(self.plan.waves)}: {len(pending)} package(s)", flush=True)
            self.docker.exec(self.container, script)
            status = self.statuses()
            for n in pending:
                if status.get(n) == "ok":
                    report.installed.append(n)
                    continue
                log = self.docker.exec(self.container, f"tail -n 80 /rebel/logs/{n}.log").output
                cls = failures.classify(log)
                report.failed[n] = cls
                report.logs[n] = log
                self.db.record_failure(self.platform.name, n, by_name[n].version, cls, log)
            if report.failed and not keep_going:
                return report
        report.done = not report.failed and not report.blocked
        return report

    def fix(self, package: str, apt: list[str], by: str = "person") -> None:
        """Add system packages to the live container as the fix for ``package``."""
        pv = next(p for p in self.plan.packages if p.name == package)
        self.ensure_container()
        self.install_apt(apt)
        record_fix(self.db, self.platform.name, pv, apt, "exploration", by)
        self.docker.exec(self.container, f"rm -f /rebel/status/{package}")

    def discard(self) -> None:
        self.docker.remove(self.container)


FILE_KINDS = {"h": "header", "pc": "pkgconfig", "bin": "program"}


def record_fix(db: Database, platform: str, pv, apt: list[str], where: str, by: str = "person") -> None:
    """Store a triage decision: build requirements, plus the missing files the
    failure log names (the release-independent form of the same need)."""
    from rebel.contents import missing_items

    for a in apt:
        db.add_apt_requirement(platform, pv.name, pv.version, a, "build",
                               evidence=f"added during {where} after an install failure", decided_by=by)
    row = db.conn.execute(
        "SELECT log_tail FROM failure WHERE platform = ? AND package = ? AND version = ? ORDER BY id DESC LIMIT 1",
        (platform, pv.name, pv.version),
    ).fetchone()
    for kind, name in missing_items(row[0] if row else ""):
        if kind not in FILE_KINDS:  # e.g. a Debian package name suggested by the log
            continue
        db.add_file_requirement(platform, pv.name, pv.version, FILE_KINDS[kind], name,
                                apt[0] if len(apt) == 1 else "")
    db.mark_failure_fixed(platform, pv.name, pv.version, apt)
