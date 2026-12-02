"""Verification: rebuild a whole plan from scratch and store the manifest.

A fresh container of the plain base image executes exactly the recipe
steps of the generated Dockerfile. On success the complete manifest goes in
the database: every apt package and every R package with its version, plus
the run-time system libraries of each compiled R package (``ldd`` on its
shared objects, owner found with ``dpkg -S``).

Only a verify test confirms knowledge; exploration results are leads.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from rebel import failures
from rebel.baseline import MANIFEST, parse_manifest
from rebel.builder import make_recipe, render_dockerfile
from rebel.db import Database
from rebel.docker import Docker
from rebel.models import Status
from rebel.resolver import Plan


@dataclass
class VerifyResult:
    test_id: int
    status: Status
    duration_s: float
    manifest: dict
    log_tail: str
    container: str = ""  # set when keep=True


def _write_files(files: dict[str, str]) -> str:
    out = ["mkdir -p /opt/rebel/bundle"]
    for name, content in files.items():
        out.append(f"cat > /opt/rebel/{name} <<'REBEL_EOF'\n{content}REBEL_EOF")
    return "\n".join(out) + "\n"


def verify(db: Database, docker: Docker, plan: Plan, keep: bool = False, context: Path | None = None) -> VerifyResult:
    """Rebuild ``plan`` from scratch.

    With ``context`` (an offline build context from ``rebel build``), the
    container runs with **no network**: the build can only use the pinned base
    image and the files in ``context/bundle``. Success proves the recipe is
    self-contained.
    """
    offline = context is not None
    recipe = make_recipe(db, plan, offline)
    if offline:
        info = json.loads((context / "rebel-plan.json").read_text())
        base_ref = info["base_image_digest"]
        image = base_ref
    else:
        base_ref = ""
        image = docker.config.image(plan.platform.base_image)
    dockerfile = render_dockerfile(recipe, plan, base_ref)
    name = f"rebel-verify-{uuid.uuid4().hex[:8]}"
    start = time.monotonic()
    docker.start(name, image, plan.platform.arch, offline=offline)
    try:
        if offline:
            docker.copy_in(name, context / "bundle" / "deb", "/opt/rebel/deb")
            docker.copy_in(name, context / "bundle" / "r", "/opt/rebel/bundle/r")
        log = docker.exec(name, _write_files(recipe.files)).output
        ok = True
        for step in recipe.steps:
            res = docker.exec(name, "set -e\n" + step + "\n")
            log += res.output
            if res.exit_code != 0:
                ok = False
                break
        manifest = parse_manifest(docker.exec(name, MANIFEST).output) if ok else {"apt": {}, "r": {}, "runtime": {}}
    finally:
        if not keep:
            docker.remove(name)
    duration = time.monotonic() - start
    status = Status.OK if ok else Status.FAILED
    test_id = db.record_test(
        plan.platform.name, "verify-offline" if offline else "verify", plan.request, status, duration, dockerfile,
        failures.tail(log, 120), manifest["r"], manifest["apt"],
    )
    if ok:
        db.confirm_build_requirements(plan.platform.name, plan.versions, test_id)
        for pkg, links in manifest["runtime"].items():
            version = manifest["r"].get(pkg)
            for soname, apt in links:
                db.add_apt_requirement(plan.platform.name, pkg, version, apt, "runtime",
                                       evidence=f"links {soname}", test_id=test_id)
                db.add_file_requirement(plan.platform.name, pkg, version, "soname", soname, apt, test_id)
    return VerifyResult(test_id, status, duration, manifest, failures.tail(log, 120), name if keep else "")
