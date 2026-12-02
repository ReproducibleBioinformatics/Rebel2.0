import json

from conftest import PLATFORM, FakeArchive

from rebel.baseline import BASELINE_APT, baseline_dockerfile, parse_manifest
from rebel.builder import build_context, make_recipe
from rebel.export import export
from rebel.models import PackageSpec, Status
from rebel.resolver import Resolver


def _plan(db, *names):
    return Resolver(db, FakeArchive()).resolve([PackageSpec.parse(n) for n in names], PLATFORM)


def test_baseline_is_distribution_r():
    df = baseline_dockerfile("ubuntu:24.04")
    assert df.startswith("FROM ubuntu:24.04\n")
    assert "r-base-core" in df and "r-recommended" not in df and "--no-install-recommends" in df


def test_recipe_uses_recorded_build_requirements(db):
    plan = _plan(db, "sf")
    db.add_apt_requirement(PLATFORM.name, "units", "0.8-5", "libudunits2-dev", "build", "test")
    recipe = make_recipe(db, plan)
    assert recipe.apt[: len(BASELINE_APT)] == BASELINE_APT
    assert "libudunits2-dev" in recipe.apt
    lines = recipe.files["r-packages.txt"].splitlines()
    wave, name, version, *urls = lines[-1].split()
    assert (name, version) == ("sf", "1.0-19") and int(wave) == len(plan.waves)
    assert urls[0].endswith("/cran/2026-12-01/src/contrib/sf_1.0-19.tar.gz")
    assert urls[-1].endswith("/Archive/sf/sf_1.0-19.tar.gz")


def test_build_context(db, tmp_path):
    plan = _plan(db, "SeuratObjectLike")
    build_context(db, plan, tmp_path / "ctx", offline=False)
    df = (tmp_path / "ctx" / "Dockerfile").read_text()
    assert "ARG BASE_IMAGE=ubuntu:24.04" in df and "FROM ${BASE_IMAGE}" in df
    assert "R 4.3.3 from apt" in df
    info = json.loads((tmp_path / "ctx" / "rebel-plan.json").read_text())
    assert {"name": "Matrix", "version": "1.6-5"}.items() <= next(p for p in info["r_packages"] if p["name"] == "Matrix").items()


def test_manifest_parsing():
    text = "noise\n### apt\nlibc6\t2.39-0ubuntu8\nr-base-core\t4.3.3-2build2\n### r\nMatrix\t1.6-5\n" \
           "### runtime\nsf\tlibgdal.so.34\tlibgdal34t64\nsf\tlibgeos_c.so.1\tlibgeos-c1t64\nsf\tlibgdal.so.34\tlibgdal34t64\n"
    m = parse_manifest(text)
    assert m["apt"]["r-base-core"] == "4.3.3-2build2"
    assert m["r"] == {"Matrix": "1.6-5"}
    assert m["runtime"] == {"sf": [["libgdal.so.34", "libgdal34t64"], ["libgeos_c.so.1", "libgeos-c1t64"]]}


def test_tests_manifest_and_requirements(db):
    db.add_apt_requirement(PLATFORM.name, "units", "0.8-5", "libudunits2-dev", "build", "fixed failure #1")
    tid = db.record_test(PLATFORM.name, "verify", ["units"], Status.OK,
                         r_packages={"units": "0.8-5", "Rcpp": "1.0.13"}, apt_packages={"libudunits2-dev": "2.2"})
    db.confirm_build_requirements(PLATFORM.name, {"units": "0.8-5"}, tid)
    db.add_apt_requirement(PLATFORM.name, "units", "0.8-5", "libudunits2-0", "runtime", "ldd", tid)
    reqs = db.apt_requirements(PLATFORM.name, "units", "0.8-5")
    assert {(r["apt"], r["kind"], r["test_id"]) for r in reqs} == {
        ("libudunits2-dev", "build", tid), ("libudunits2-0", "runtime", tid)}
    assert db.verified_packages(PLATFORM.name) == {"units": "0.8-5", "Rcpp": "1.0.13"}
    assert db.test_manifest(tid)["apt"] == {"libudunits2-dev": "2.2"}


def test_failures_are_recorded_and_fixed(db):
    db.record_failure(PLATFORM.name, "units", "0.8-5", "configure_error", "udunits2.h not found")
    db.mark_failure_fixed(PLATFORM.name, "units", "0.8-5", ["libudunits2-dev"])
    row = db.conn.execute("SELECT fixed_by FROM failure").fetchone()
    assert json.loads(row[0]) == ["libudunits2-dev"]


def test_reimport_is_idempotent(db, cran_packages):
    assert db.add_package_versions(cran_packages) == 0


def test_export_for_the_web_page(db, tmp_path):
    plan = _plan(db, "SeuratObjectLike")  # pulls Matrix 1.6-5 from the fake archive into the DB
    assert plan.ok
    m = export(db, tmp_path / "data")
    idx = json.loads((tmp_path / "data" / PLATFORM.name / "index.json").read_text())
    matrix_versions = [e[0] for e in idx["packages"]["Matrix"]]
    assert "1.6-5" in matrix_versions and "1.7-6" in matrix_versions
    ver, repo, path, deps = next(e for e in idx["packages"]["Matrix"] if e[0] == "1.6-5")
    assert idx["repos"][repo][1].endswith("/Archive/Matrix") and ["R", ">=", "3.5.0"] in deps
    recipe = json.loads((tmp_path / "data" / PLATFORM.name / "recipe.json").read_text())
    assert recipe["baseline_apt"] == BASELINE_APT and "install_one" in recipe["install_r"]
    assert m["counts"][PLATFORM.name]["packages"] == len(idx["packages"])


def test_isolation_requirements_come_from_package_and_its_tree(db):
    from rebel.isolate import Isolator, closure

    plan = _plan(db, "sf")
    assert closure("units", plan) == ["Rcpp"]
    assert "units" in closure("sf", plan) and "sf" not in closure("sf", plan)
    db.add_apt_requirement(PLATFORM.name, "units", "0.8-5", "libudunits2-dev", "build")
    db.add_apt_requirement(PLATFORM.name, "units", "0.8-5", "libudunits2-0", "runtime")
    db.add_apt_requirement(PLATFORM.name, "sf", "1.0-19", "libgdal-dev", "build")
    iso = Isolator(db, docker=None, plan=plan)
    # sf: its own build requirement + build and run-time requirements of its tree
    assert iso.apt_for("sf") == ["libgdal-dev", "libudunits2-0", "libudunits2-dev"]
    # Rcpp knows nothing about units' needs
    assert iso.apt_for("Rcpp") == []


def test_migration_from_schema_v2_keeps_references(tmp_path):
    import sqlite3

    from rebel.db import SCHEMA, Database

    path = tmp_path / "old.sqlite"
    conn = sqlite3.connect(path)
    v2 = SCHEMA.replace("'explore', 'verify', 'verify-offline', 'isolate'", "'explore', 'verify'")
    conn.executescript(v2)
    conn.execute("INSERT INTO meta VALUES ('schema_version', '2')")
    v2 = v2.replace(",\n    apt_snapshot TEXT NOT NULL DEFAULT ''", "")  # v2 had no apt_snapshot
    conn.executescript("DROP TABLE platform;")
    conn.executescript(v2[v2.index("CREATE TABLE IF NOT EXISTS platform"):v2.index("CREATE TABLE IF NOT EXISTS package_version")])
    conn.execute("INSERT INTO platform VALUES ('p', 'ubuntu:24.04', 'amd64', 'ubuntu', '24.04', '4.3.3', 'x', '3.18')")
    conn.execute("INSERT INTO install_test (platform, kind, targets, status, started_at) VALUES ('p', 'verify', '[]', 'ok', 'now')")
    conn.commit()
    conn.close()
    db = Database(path)
    assert not db.conn.execute("SELECT name FROM sqlite_master WHERE sql LIKE '%install_test_v2%'").fetchall()
    tid = db.record_test("p", "isolate", ["x"], Status.OK, r_packages={"x": "1"})
    assert tid == 2 and db.test_manifest(tid)["r"] == {"x": "1"}
    assert db.get_platform("p").apt_snapshot == ""  # column added by the v6 migration


def test_offline_dockerfile_uses_only_local_files(db):
    from rebel.builder import render_dockerfile

    plan = _plan(db, "SeuratObjectLike")
    df = render_dockerfile(make_recipe(db, plan, offline=True), plan, "ubuntu@sha256:abc")
    assert "FROM ubuntu@sha256:abc" in df
    assert "apt-get update" not in df and "COPY bundle/deb/" in df and "COPY bundle/r/" in df


def test_isolated_packages_use_latest_result(db):
    db.record_test(PLATFORM.name, "isolate", ["RCurl"], Status.FAILED, r_packages={"RCurl": "1.98"})
    assert db.isolated_packages(PLATFORM.name) == {}
    db.record_test(PLATFORM.name, "isolate", ["RCurl"], Status.OK, r_packages={"RCurl": "1.98"})
    assert db.isolated_packages(PLATFORM.name) == {"RCurl": "1.98"}


def test_snapshot_in_recipes():
    from dataclasses import replace

    from rebel.baseline import apt_install, baseline_dockerfile, use_snapshot

    cmd = apt_install(["libssl-dev"], "20261201T000000Z")
    head, tail = cmd.split("ca-certificates", 1)
    assert "snapshot.ubuntu.com" in head  # ca-certificates comes from the snapshot, not the live mirror
    assert "Verify-Peer=false" in head and "Verify-Peer" not in tail  # only the bootstrap skips TLS checks
    assert "snapshot.ubuntu.com/ubuntu/20261201T000000Z/" in cmd and cmd.endswith("libssl-dev")
    assert "snapshot.ubuntu.com" not in apt_install(["libssl-dev"])
    assert "20261201T000000Z" in baseline_dockerfile("ubuntu:24.04", "20261201T000000Z")
    import pytest
    with pytest.raises(ValueError):
        use_snapshot("2026-12-01")


def test_online_dockerfile_uses_platform_snapshot(db):
    from dataclasses import replace

    from rebel.builder import render_dockerfile

    plan = _plan(db, "SeuratObjectLike")
    plan.platform = replace(plan.platform, apt_snapshot="20261201T000000Z")
    df = render_dockerfile(make_recipe(db, plan), plan)
    assert "snapshot.ubuntu.com as of 20261201T000000Z" in df


def test_derive_platform_inherits_hints_not_tests(db, cran_packages):
    from rebel import platforms

    db.add_apt_requirement(PLATFORM.name, "units", "0.8-5", "libudunits2-dev", "build", "fixed failure", None)
    db.add_file_requirement(PLATFORM.name, "units", "0.8-5", "header", "udunits2.h", "libudunits2-dev")
    db.add_learned_constraint(PLATFORM.name, "units", "0.8-5", "Rcpp", "<", "9", "test")
    db.record_test(PLATFORM.name, "verify", ["units"], Status.OK, r_packages={"units": "0.8-5"})
    new = platforms.derived(PLATFORM, "next", "2027-06-01")
    assert new.cran_repo == "https://cran.example/cran/2027-06-01"
    assert new.apt_snapshot == "20270601T000000Z"
    db.add_platform(new)
    # pretend the new snapshot has units 0.8-5 (unchanged) and 0.8-7 (new)
    newrepo = f"{new.cran_repo}/src/contrib"
    db.add_package_versions([replace_repo(p, newrepo) for p in cran_packages if p.name == "units"])
    db.add_package_versions([replace_repo(p, newrepo, "0.8-7") for p in cran_packages if p.name == "units"])
    counts = platforms.inherit_knowledge(db, PLATFORM.name, "next")
    assert counts == {"apt": 2, "file": 2, "learned": 1}
    for v in ("0.8-5", "0.8-7"):
        (req,) = db.apt_requirements("next", "units", v)
        assert req["apt"] == "libudunits2-dev" and req["test_id"] is None and "hint" in req["evidence"]
    assert db.verified_packages("next") == {}  # tests are never copied


def replace_repo(pv, repo, version=None):
    from dataclasses import replace

    return replace(pv, repository=repo, version=version or pv.version)
