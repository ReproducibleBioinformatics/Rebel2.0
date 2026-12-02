"""Export the database as static JSON (GitHub Pages site, Zenodo release).

    <out>/platforms.json
    <out>/<platform>/index.json      every candidate version: deps, R requirement, sources
    <out>/<platform>/knowledge.json  apt requirements, verify tests with full manifests, failures
    <out>/<platform>/recipe.json     baseline apt list and install script (same as ``rebel build``)
    <out>/manifest.json              counts and SHA-256 of every file

``index.json`` is what lets the web page resolve *any* group of packages in
the browser with the same algorithm as ``rebel.resolver``.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from rebel import __version__
from rebel.db import SCHEMA_VERSION, Database
from rebel.baseline import BASELINE_APT
from rebel.builder import INSTALL_R
from rebel.models import CRAN_MIRROR
from rebel.sources.archive import CRAN_ARCHIVE


def _dump(path: Path, obj) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    path.write_text(data)
    return hashlib.sha256(data.encode()).hexdigest()


def platform_index(db: Database, platform) -> dict:
    """Compact candidate index for the browser resolver.

    ``{"repos": [[ecosystem, url], ...], "packages": {name: [[version, repo, path, deps], ...]}}``
    where ``deps`` is ``[[name, op, version], ...]`` (R itself included as ``"R"``).
    Source URLs are rebuilt in the browser exactly like ``PackageVersion.source_urls``.
    """
    repos: dict[str, int] = {}
    repo_list: list[list[str]] = []
    packages: dict[str, list] = {}
    for pv in db.candidates(platform, CRAN_ARCHIVE):
        if pv.repository not in repos:
            repos[pv.repository] = len(repo_list)
            repo_list.append([pv.ecosystem.value, pv.repository])
        deps = [[r.name, r.op, r.version] if r.op else [r.name] for r in pv.runtime_deps]
        packages.setdefault(pv.name, []).append([pv.version, repos[pv.repository], pv.path, deps])
    return {"repos": repo_list, "cran_mirror": CRAN_MIRROR, "packages": packages}


def recipe(platform) -> dict:
    """Everything the browser needs to write the same Dockerfile as ``rebel build``."""
    from rebel.baseline import use_snapshot

    snap = use_snapshot(platform.apt_snapshot).rstrip("& ") if platform.apt_snapshot else ""
    return {"baseline_apt": BASELINE_APT, "install_r": INSTALL_R, "base_image": platform.base_image,
            "apt_snapshot": platform.apt_snapshot, "apt_snapshot_cmd": snap}


def knowledge(db: Database, platform: str) -> dict:
    reqs: dict[str, dict] = {}
    for r in db.conn.execute(
        "SELECT package, version, apt, kind, evidence, test_id FROM apt_requirement WHERE platform = ? "
        "ORDER BY package, version, kind, apt", (platform,)
    ):
        key = f"{r['package']}@{r['version']}"
        reqs.setdefault(key, {"build": [], "runtime": []})[r["kind"]].append(
            {"apt": r["apt"], "evidence": r["evidence"], "confirmed_by_test": r["test_id"]}
        )
    tests = []
    for t in db.tests(platform):
        if t["kind"] == "isolate":
            continue  # summarised in isolated_packages
        entry = dict(t)
        if t["kind"] in ("verify", "verify-offline"):
            entry["manifest"] = db.test_manifest(t["id"])
            entry["dockerfile"] = db.conn.execute(
                "SELECT dockerfile FROM install_test WHERE id = ?", (t["id"],)
            ).fetchone()[0]
        tests.append(entry)
    fails = [
        dict(r) | {"fixed_by": json.loads(r["fixed_by"])}
        for r in db.conn.execute(
            "SELECT package, version, failure_class, fixed_by, seen_at, log_tail FROM failure "
            "WHERE platform = ? ORDER BY id", (platform,)
        )
    ]
    learned = [
        dict(r) for r in db.conn.execute(
            "SELECT package, version, dep, op, dep_version, evidence, test_id FROM learned_constraint "
            "WHERE platform = ? ORDER BY package, version, dep", (platform,))
    ]
    return {
        "learned_constraints": learned,
        "verified_packages": db.verified_packages(platform),
        "isolated_packages": db.isolated_packages(platform),
        "apt_requirements": reqs,
        "tests": tests,
        "failures": fails,
    }


def export(db: Database, out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    files, counts = {}, {}
    platforms = db.platforms()
    files["platforms.json"] = _dump(out / "platforms.json", [p.__dict__ for p in platforms])
    for p in platforms:
        idx = platform_index(db, p)
        kn = knowledge(db, p.name)
        files[f"{p.name}/index.json"] = _dump(out / p.name / "index.json", idx)
        files[f"{p.name}/knowledge.json"] = _dump(out / p.name / "knowledge.json", kn)
        files[f"{p.name}/recipe.json"] = _dump(out / p.name / "recipe.json", recipe(p))
        counts[p.name] = {
            "packages": len(idx["packages"]),
            "package_versions": sum(len(v) for v in idx["packages"].values()),
            "verified_packages": len(kn["verified_packages"]),
            "tests": len(kn["tests"]),
            "failures": len(kn["failures"]),
        }
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "rebel_version": __version__,
        "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "counts": counts,
        "sha256": files,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest
