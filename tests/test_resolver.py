from conftest import ARCHIVE, PLATFORM, FakeArchive

from rebel.models import PackageSpec
from rebel.resolver import Resolver


def _resolve(db, *names, archive=None):
    r = Resolver(db, archive)
    return r, r.resolve([PackageSpec.parse(n) for n in names], PLATFORM)


def test_closure_order_and_waves(db):
    _, plan = _resolve(db, "sf", archive=FakeArchive())
    assert plan.versions["MASS"] == "7.3-60.0.1"
    names = [p.name for p in plan.packages]
    assert plan.ok, (plan.missing, [str(c) for c in plan.conflicts])
    for dep, dependant in [("Rcpp", "units"), ("wk", "s2"), ("MASS", "class"), ("s2", "sf")]:
        assert names.index(dep) < names.index(dependant)
    assert plan.waves[-1] == ["sf"]
    assert all(set(w) for w in plan.waves)


def test_matrix_case_goes_to_the_archive(db):
    """The classic case: R from apt (4.3.3) and a current package needing Matrix.

    Today's CRAN only has Matrix builds for R >= 4.4; the resolver must walk
    back the archive, newest first, and stop at the first version that fits.
    """
    archive = FakeArchive()
    r, plan = _resolve(db, "SeuratObjectLike", archive=archive)
    assert plan.ok
    assert plan.versions["Matrix"] == "1.6-5"
    assert archive.downloads == ["Matrix_1.7-5", "Matrix_1.7-0", "Matrix_1.6-5"]  # stopped there
    matrix = next(p for p in plan.packages if p.name == "Matrix")
    assert matrix.tarball_url == f"{ARCHIVE}/Matrix/Matrix_1.6-5.tar.gz"
    assert any("Matrix" in line for line in r.archive_log)

    # The archived versions are now in the database: resolving offline gives the same plan.
    _, again = _resolve(db, "SeuratObjectLike")
    assert again.versions == plan.versions


def test_without_archive_the_matrix_case_is_a_clear_conflict(db):
    _, plan = _resolve(db, "SeuratObjectLike")
    assert not plan.ok
    (c,) = plan.conflicts
    assert c.package == "Matrix" and "needs R >= 4.4" in c.reason and "4.3.3" in c.reason
    assert c.required_by == ["SeuratObjectLike"]


def test_incompatible_group_is_reported(db):
    """Matrix >= 1.7-0 cannot exist on R 4.3.3: the group has no solution."""
    _, plan = _resolve(db, "SeuratObjectLike", "wantsNewMatrix", archive=FakeArchive())
    assert not plan.ok
    assert any(c.package == "Matrix" and "wantsNewMatrix" in c.required_by for c in plan.conflicts)


def test_missing_and_r_version_conflicts(db):
    _, plan = _resolve(db, "needsNewR", "brokenDep", "nope")
    assert set(plan.missing) == {"doesNotExist", "nope"}
    assert any(c.package == "needsNewR" for c in plan.conflicts)


def test_bioc_and_explicit_ecosystem(db):
    _, plan = _resolve(db, "bioc:S4Vectors")
    assert [p.name for p in plan.packages] == ["BiocGenerics", "S4Vectors"]
    _, plan = _resolve(db, "cran:S4Vectors")
    assert "S4Vectors" in plan.missing


def test_resolution_is_deterministic(db):
    a = _resolve(db, "sf", "SeuratObjectLike", archive=FakeArchive())[1]
    b = _resolve(db, "SeuratObjectLike", "sf", archive=FakeArchive())[1]
    assert a.versions == b.versions and a.waves == b.waves


def test_blocking_dependency_is_stepped_back(db):
    """objLike 5.4.0 (current) needs Matrix >= 1.7-0, which no Matrix usable with
    R 4.3.3 provides. The fix is an older objLike, not a conflict: walk objLike's
    archive to the newest version whose own requirement on Matrix can be met."""
    archive = FakeArchive()
    r, plan = _resolve(db, "usesObjLike", archive=archive)
    assert plan.ok, [str(c) for c in plan.conflicts]
    assert plan.versions["objLike"] == "5.0.2"  # 5.1.0 still wants Matrix >= 1.7-0
    assert plan.versions["Matrix"] == "1.6-5"
    assert plan.versions["usesObjLike"] == "2.0.0"  # the requested package is untouched
    assert [d.split(" (")[0] for d in plan.downgrades] == ["objLike: 5.4.0 -> 5.0.2"]
    assert "Matrix >= 1.7-0" in plan.downgrades[0]
    assert "objLike_4.1.0" not in archive.downloads  # stopped at the first version that works


def test_requested_package_is_not_stepped_back_silently(db):
    _, plan = _resolve(db, "objLike", archive=FakeArchive())
    assert not plan.ok and not plan.downgrades
    (c,) = plan.conflicts
    assert c.package == "Matrix" and c.required_by == ["objLike"]
    assert "requested objLike would need to go back to 5.0.2" in c.reason


def test_step_back_respects_other_constraints_on_the_blocker(db):
    """usesObjLike asks objLike >= 4.0.0: an objLike older than that is not an option."""
    archive = FakeArchive()
    archive.versions["objLike"] = [("5.1.0", "4.1", [("Matrix", ">=", "1.7-0")]),
                                   ("3.9.0", "4.0", [("Matrix", ">=", "1.5-0")])]
    _, plan = _resolve(db, "usesObjLike", archive=archive)
    assert not plan.ok and not plan.downgrades
    (c,) = [c for c in plan.conflicts if c.package == "Matrix"]
    assert "no older objLike solves it (constraints on objLike: >= 4.0.0 from usesObjLike)" in c.reason


def test_package_removed_from_cran_comes_from_the_archive(db):
    r, plan = _resolve(db, "needsGone", archive=FakeArchive())
    assert plan.ok, plan.missing
    assert plan.versions["goneFromCran"] == "0.2.1"  # 0.3.0 needs R >= 4.5
    assert any("no longer on CRAN" in line for line in r.archive_log)
    _, offline = _resolve(db, "needsGone")  # now stored in the database
    assert offline.versions["goneFromCran"] == "0.2.1"


def test_unknown_name_is_still_missing(db):
    _, plan = _resolve(db, "needsGone", "doesNotExistAnywhere", archive=FakeArchive())
    assert "doesNotExistAnywhere" in plan.missing


def test_learned_incompatibility_is_honoured(db):
    """The Matrix 1.6-2 story: a package breaks with a newer Matrix without saying so.
    Once a failed group build shows it, the database records an upper bound."""
    from rebel.models import Status

    archive = FakeArchive()
    _, before = _resolve(db, "SeuratObjectLike", archive=archive)
    assert before.versions["Matrix"] == "1.6-5"
    db.add_learned_constraint(PLATFORM.name, "SeuratObjectLike", "5.4.0", "Matrix", "<", "1.6-5",
                              evidence="group build #7 failed: as_cholmod_sparse not provided")
    _, after = _resolve(db, "SeuratObjectLike", archive=archive)
    assert after.ok and after.versions["Matrix"] == "1.6-4"


def test_agent_constraint_is_used_only_by_the_scan_until_confirmed(db):
    """An agent constraint is on trial: only the scan re-plans with it; the resolver used for
    builds ignores it until an install passes with it (then confirmed) or it is dropped."""
    from rebel.models import Status

    from rebel.resolver import Resolver

    archive = FakeArchive()
    args = (PLATFORM.name, "SeuratObjectLike", "5.4.0", "Matrix", "<", "1.6-5")
    db.add_learned_constraint(*args, evidence="agent: as_cholmod_sparse", decided_by="agent", status="trial")

    def matrix(trial):
        plan = Resolver(db, archive, trial=trial).resolve([PackageSpec.parse("SeuratObjectLike")], PLATFORM)
        return plan.versions["Matrix"]

    assert matrix(trial=False) == "1.6-5" and matrix(trial=True) == "1.6-4"
    db.settle_constraint(*args, test_id=None)  # the install with it failed: gone
    assert db.trial_constraints(PLATFORM.name) == [] and matrix(trial=True) == "1.6-5"

    db.add_learned_constraint(*args, evidence="agent: as_cholmod_sparse", decided_by="agent", status="trial")
    tid = db.record_test(PLATFORM.name, "isolate", ["SeuratObjectLike"], Status.OK,
                         r_packages={"SeuratObjectLike": "5.4.0"})
    db.settle_constraint(*args, test_id=tid)  # it passed: knowledge, for every resolver
    assert matrix(trial=False) == "1.6-4"


def test_learned_constraint_never_adds_packages(db):
    db.add_learned_constraint(PLATFORM.name, "DBI", "1.2.3", "Matrix", "<", "1.6-5", evidence="test")
    _, plan = _resolve(db, "DBI")
    assert plan.versions == {"DBI": "1.2.3"}


def test_verdict(db):
    from rebel.models import Status
    from rebel.resolver import verdict

    _, plan = _resolve(db, "units")
    assert verdict(db, plan)[0] == "unknown"
    db.record_test(PLATFORM.name, "isolate", ["units"], Status.OK, r_packages={"units": "0.8-5"})
    db.record_test(PLATFORM.name, "isolate", ["Rcpp"], Status.OK, r_packages={"Rcpp": "1.0.13"})
    assert verdict(db, plan)[0] == "compatible"
    tid = db.record_test(PLATFORM.name, "verify", ["units"], Status.OK,
                         r_packages={"units": "0.8-5", "Rcpp": "1.0.13", "other": "1"})
    assert verdict(db, plan) == ("verified", f"installed together in clean build #{tid}")
    _, bad = _resolve(db, "nope")
    assert verdict(db, bad)[0] == "impossible"


def test_safe_path_prefers_the_verified_version(db):
    """A verified older version beats a newer untested one, unless --newest is asked."""
    from rebel.models import Status

    archive = FakeArchive()
    _, plan = _resolve(db, "SeuratObjectLike", archive=archive)
    assert plan.versions["Matrix"] == "1.6-5"
    db.add_package_versions(pv for pv in FakeArchive().walk("Matrix") if pv.version == "1.6-4")  # it was installed
    db.record_test(PLATFORM.name, "verify", ["x"], Status.OK, r_packages={"Matrix": "1.6-4", "lattice": "0.22-7"})
    r = Resolver(db, archive)
    safe = r.resolve([PackageSpec("SeuratObjectLike")], PLATFORM)
    assert safe.versions["Matrix"] == "1.6-4"
    assert safe.held == ["Matrix: verified 1.6-4 kept (newer untested: 1.6-5)"]
    newest = Resolver(db, archive, prefer_verified=False).resolve([PackageSpec("SeuratObjectLike")], PLATFORM)
    assert newest.versions["Matrix"] == "1.6-5" and not newest.held


def test_impact_lists_rebuilds_and_reloads(db):
    from rebel.models import Status
    from rebel.resolver import impact

    plan = _resolve(db, "sf", archive=FakeArchive())[1]
    db.record_test(PLATFORM.name, "verify", ["sf"], Status.OK, r_packages=plan.versions)
    got = impact(db, PLATFORM.name, "Rcpp")
    assert {"sf", "s2", "units"} <= set(got["rebuild"])  # LinkingTo: Rcpp
    assert "Rcpp" not in got["rebuild"] + got["reload"]
    assert impact(db, PLATFORM.name, "DBI") == {"rebuild": [], "reload": ["sf"]}


def test_learned_r_requirement_steps_back_the_package(db):
    """objLike 5.0.2 compiles only on R >= 4.4 (uses a new C API) but its DESCRIPTION
    does not say so. Once learned, the resolver takes the next older version."""
    archive = FakeArchive()
    _, plan = _resolve(db, "usesObjLike", archive=archive)
    assert plan.versions["objLike"] == "5.0.2"
    db.add_learned_constraint(PLATFORM.name, "objLike", "5.0.2", "R", ">=", "4.4",
                              evidence="Rf_allocLang was not declared in this scope")
    _, plan = _resolve(db, "usesObjLike", archive=archive)
    assert plan.ok and plan.versions["objLike"] == "4.1.0"
