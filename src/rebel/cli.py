"""REBEL 2.0 prototype command line.

Typical session:

    rebel platform add ubuntu-24.04_R-4.3.3_amd64 --image ubuntu:24.04 --r-version 4.3.3 \
        --cran-repo https://packagemanager.posit.co/cran/2026-12-01 --bioc-version 3.18
    rebel index update ubuntu-24.04_R-4.3.3_amd64
    rebel resolve ubuntu-24.04_R-4.3.3_amd64 Seurat Signac
    rebel try     ubuntu-24.04_R-4.3.3_amd64 Seurat Signac      # explore, stops on failures
    rebel fix     ubuntu-24.04_R-4.3.3_amd64 Seurat Signac --for hdf5r --apt libhdf5-dev
    rebel verify  ubuntu-24.04_R-4.3.3_amd64 Seurat Signac      # clean rebuild + manifest
    rebel build   ubuntu-24.04_R-4.3.3_amd64 Seurat Signac --out ctx/      # offline bundle
    rebel verify  ubuntu-24.04_R-4.3.3_amd64 Seurat Signac --offline ctx/  # no-network rebuild
    rebel export  site/data
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from rebel import __version__
from rebel.db import Database
from rebel.models import PackageSpec, Platform


def _print(obj) -> None:
    print(json.dumps(obj, indent=2, default=str))


def _plan(db: Database, args, offline: bool = False):
    from rebel.resolver import Resolver
    from rebel.sources.archive import CranArchive

    platform = db.get_platform(args.platform)
    resolver = Resolver(db, None if offline else CranArchive(), prefer_verified=not getattr(args, "newest", False))
    plan = resolver.resolve([PackageSpec.parse(s) for s in args.packages], platform)
    for line in resolver.archive_log:
        print(f"archive: {line}", file=sys.stderr)
    return plan


def _docker():
    from rebel.docker import Docker, DockerConfig

    return Docker(DockerConfig.load())


def cmd_platform_add(db: Database, args) -> int:
    db.add_platform(Platform(
        name=args.name, base_image=args.image, arch=args.arch, os=args.os, os_version=args.os_version,
        r_version=args.r_version, cran_repo=args.cran_repo, bioc_version=args.bioc_version,
        apt_snapshot=args.apt_snapshot,
    ))
    _print([p.__dict__ for p in db.platforms()])
    return 0


def cmd_platform_derive(db: Database, args) -> int:
    from rebel import platforms

    new = platforms.derived(db.get_platform(args.old), args.new, args.date)
    db.add_platform(new)
    print(f"{new.name}: CRAN {new.cran_repo}, apt snapshot {new.apt_snapshot}")
    if not args.no_index:
        cmd_index_update(db, argparse.Namespace(platform=new.name))
    counts = platforms.inherit_knowledge(db, args.old, new.name)
    print(f"hints inherited from {args.old}: {counts['apt']} apt build requirements, "
          f"{counts['file']} file requirements, {counts['learned']} learned incompatibilities (all unconfirmed)")
    return 0


def cmd_index_update(db: Database, args) -> int:
    from rebel.sources.cran import fetch_index, read_index

    platform = db.get_platform(args.platform)
    for eco, repo in platform.repositories:
        added = db.add_package_versions(read_index(fetch_index(repo), eco, repo))
        print(f"{repo}: {added} new package versions")
    return 0


def cmd_resolve(db: Database, args) -> int:
    plan = _plan(db, args, getattr(args, "offline", False))
    if getattr(args, "json", False):
        from rebel.builder import make_recipe, plan_json

        _print(plan_json(plan, make_recipe(db, plan)))
    else:
        from rebel.resolver import verdict

        state, why = verdict(db, plan)
        print(f"{state.upper()}: {why}")
        print(f"{len(plan.packages)} R packages in {len(plan.waves)} waves")
        for d in plan.downgrades:
            print(f"STEPPED BACK {d}")
        for h in plan.held:
            print(f"HELD {h}")
        for w in plan.warnings:
            print(f"WARNING {w}")
        for p in plan.packages:
            print(f"  {p.name} {p.version} [{p.ecosystem.value}]")
        for name, by in plan.missing.items():
            print(f"MISSING {name} (required by {', '.join(by) or 'request'})")
        for c in plan.conflicts:
            print(f"CONFLICT {c}")
    return 0 if plan.ok else 1


def cmd_try(db: Database, args) -> int:
    from rebel.explore import Explorer

    plan = _plan(db, args)
    if not plan.ok:
        return cmd_resolve(db, args)
    ex = Explorer(db, _docker(), plan.platform, plan, jobs=args.jobs, container=args.container or "")
    if args.discard:
        ex.discard()
        print(f"removed {ex.container}")
        return 0
    report = ex.run(keep_going=args.keep_going)
    print(f"container {ex.container}: {len(report.installed)} installed in this run, "
          f"{len(report.failed)} failed, {len(report.blocked)} skipped (a dependency failed), done={report.done}")
    if args.report:
        Path(args.report).write_text(json.dumps({
            "installed": report.installed, "failed": report.failed, "blocked": report.blocked,
            "logs": report.logs}, indent=1))
    for name, cls in report.failed.items():
        print(f"\n===== FAILED {name} [{cls}]\n{report.logs[name][-3000:]}")
    return 0 if report.done else 1


def cmd_fix(db: Database, args) -> int:
    from rebel.explore import Explorer, record_fix

    if args.version:  # a package version tested by 'rebel scan': record only
        from types import SimpleNamespace

        db.get_platform(args.platform)
        record_fix(db, args.platform, SimpleNamespace(name=args.for_package, version=args.version), args.apt,
                   "scan", args.by)
        print(f"{args.for_package} {args.version}: recorded {' '.join(args.apt)}; run 'rebel scan --retry-failed'")
        return 0
    plan = _plan(db, args)
    if args.isolated:  # no live container: only the knowledge is recorded
        pv = next(p for p in plan.packages if p.name == args.for_package)
        record_fix(db, plan.platform.name, pv, args.apt, "isolation", args.by)
        print(f"{args.for_package}: recorded {' '.join(args.apt)}; run 'rebel isolate --only {args.for_package}'")
        return 0
    Explorer(db, _docker(), plan.platform, plan, container=getattr(args, "container", "") or "").fix(
        args.for_package, args.apt, args.by)
    print(f"{args.for_package}: added {' '.join(args.apt)}; run 'rebel try' again")
    return 0


def cmd_isolate(db: Database, args) -> int:
    from rebel.isolate import Isolator

    plan = _plan(db, args)
    if not plan.ok:
        return cmd_resolve(db, args)
    workdir = Path(args.workdir) / plan.platform.name if args.workdir else None
    iso = Isolator(db, _docker(), plan, jobs=args.jobs, workdir=workdir)
    report = iso.run(only=args.only or None, reuse_library=bool(args.only) or args.reuse_library)
    print(f"isolation: {len(report.ok)} ok, {len(report.failed)} failed"
          + (f" (library from verify test #{report.test_id})" if report.test_id else ""))
    for name, cls in report.failed.items():
        print(f"\n===== FAILED {name} [{cls}]\n{report.logs[name][-3000:]}")
    return 0 if not report.failed else 1


def cmd_verify(db: Database, args) -> int:
    from rebel.verify import verify

    plan = _plan(db, args)
    if not plan.ok:
        return cmd_resolve(db, args)
    context = None
    if args.offline:
        from rebel.builder import build_context

        context = Path(args.offline)
        if not (context / "rebel-plan.json").exists():
            print(f"writing offline build context to {context} ...", flush=True)
            build_context(db, plan, context, offline=True, docker=_docker())
    res = verify(db, _docker(), plan, keep=args.keep, context=context)
    mode = "offline (no network)" if context else "online"
    print(f"verify test #{res.test_id} [{mode}]: {res.status.value} in {res.duration_s / 60:.1f} min; "
          f"{len(res.manifest['r'])} R packages, {len(res.manifest['apt'])} apt packages in the image")
    if res.status.value != "ok":
        print(res.log_tail)
    return 0 if res.status.value == "ok" else 1


def cmd_build(db: Database, args) -> int:
    from rebel.builder import build_context

    plan = _plan(db, args)
    if not plan.ok and not args.force:
        return cmd_resolve(db, args)
    build_context(db, plan, Path(args.out), offline=not args.online, docker=None if args.online else _docker())
    print(f"{'online' if args.online else 'offline'} build context written to {args.out}")
    return 0


def cmd_impact(db: Database, args) -> int:
    from rebel.resolver import impact

    got = impact(db, args.platform, args.package)
    print(f"if {args.package} changes version on {args.platform}:")
    print(f"  rebuild ({len(got['rebuild'])}, compile against it): {' '.join(got['rebuild']) or '-'}")
    print(f"  reload  ({len(got['reload'])}, import it): {' '.join(got['reload']) or '-'}")
    print("promote the new version with a group build, e.g.:")
    print(f"  rebel verify {args.platform} --newest {' '.join(got['rebuild'] + got['reload']) or args.package}")
    return 0


def _agent(args):
    from rebel.agent import CommandAgent, NoAgent

    return CommandAgent(args.agent) if args.agent else NoAgent()


def cmd_group(db: Database, args) -> int:
    from rebel.group import GroupTester
    from rebel.scan import Scanner
    from rebel.sources.archive import CranArchive

    roots = list(args.packages)
    scanner = Scanner(db, _docker(), db.get_platform(args.platform), Path(args.cache), args.jobs,
                      _agent(args), timeout=args.timeout, archive=CranArchive())
    report = GroupTester(scanner).run(roots)
    counts: dict[str, int] = {}
    for st in report.loads.values():
        counts[st] = counts.get(st, 0) + 1
    print(f"groups: {[len(g) for g in report.groups]}; incompatibilities: {len(report.conflicts)}; "
          f"loads: {counts}; {report.seconds / 3600:.1f} h")
    if args.report:
        Path(args.report).write_text(json.dumps(report.to_json(), indent=1))
    return 0 if counts.get("ok", 0) == len(roots) else 1


def cmd_scan(db: Database, args) -> int:
    from rebel.scan import Scanner
    from rebel.sources.archive import CranArchive

    scanner = Scanner(db, _docker(), db.get_platform(args.platform), Path(args.cache), args.jobs,
                      _agent(args), args.retry_failed, args.rounds, args.timeout, CranArchive())
    report = scanner.run(args.packages)
    counts: dict[str, int] = {}
    for st in report.roots.values():
        counts[st] = counts.get(st, 0) + 1
    nodes: dict[str, int] = {}
    for st in report.nodes.values():
        nodes[st] = nodes.get(st, 0) + 1
    print(f"requests: {counts}; package versions: {nodes}; agent fixes: {len(report.agent_fixes)}; "
          f"agent constraints: {len(report.confirmed)} confirmed, {len(report.rejected)} rejected; "
          f"{report.seconds / 3600:.1f} h")
    if args.report:
        Path(args.report).write_text(json.dumps(report.to_json(), indent=1))
    return 0


def cmd_learn(db: Database, args) -> int:
    import re

    m = re.match(r"^\s*([A-Za-z0-9._]+)\s*(<=|>=|==|!=|<|>)\s*(\S+)\s*$", args.needs)
    if not m:
        raise SystemExit("--needs must look like 'Matrix < 1.6-2'")
    db.get_platform(args.platform)
    db.add_learned_constraint(args.platform, args.package, args.version, *m.groups(), args.evidence, args.test,
                              args.by)
    print(f"learned: {args.package} {args.version} needs {' '.join(m.groups())} on {args.platform}")
    return 0


def cmd_export(db: Database, args) -> int:
    from rebel.export import export

    _print(export(db, Path(args.out))["counts"])
    return 0


def cmd_contents_fetch(db: Database, args) -> int:
    from rebel import contents

    files = contents.download_contents(args.suite, args.arch, Path(args.cache))
    index = contents.build_index(files)
    contents.save_index(index, Path(args.out))
    print(f"{args.out}: " + ", ".join(f"{len(v)} {k}" for k, v in index.items()))
    return 0


def cmd_contents_which(db: Database, args) -> int:
    from rebel.contents import FileIndex

    index = FileIndex.load(Path(args.index))
    _print({f: index.which(f) for f in args.files})
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="rebel", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version=f"rebel {__version__}")
    p.add_argument("--db", default="rebel.sqlite")
    sub = p.add_subparsers(dest="command", required=True)

    pl = sub.add_parser("platform", help="build platforms").add_subparsers(dest="sub", required=True)
    pa = pl.add_parser("add", help="add or replace a platform")
    pa.add_argument("name")
    pa.add_argument("--image", required=True)
    pa.add_argument("--arch", default="amd64", choices=["amd64", "arm64"])
    pa.add_argument("--os", default="ubuntu")
    pa.add_argument("--os-version", default="24.04")
    pa.add_argument("--r-version", required=True, help="the R version the distribution ships")
    pa.add_argument("--cran-repo", required=True, help="dated CRAN snapshot URL (the scan date)")
    pa.add_argument("--bioc-version", default="", help="Bioconductor release matching that R")
    pa.add_argument("--apt-snapshot", default="", help="snapshot.ubuntu.com timestamp, e.g. 20261201T000000Z")
    pa.set_defaults(func=cmd_platform_add)

    pd = pl.add_parser("derive", help="routine update: a new platform at a new date, inheriting hints")
    pd.add_argument("old")
    pd.add_argument("new")
    pd.add_argument("--date", required=True, help="scan date YYYY-MM-DD (CRAN and apt snapshots)")
    pd.add_argument("--no-index", action="store_true", help="do not download the new indexes now")
    pd.set_defaults(func=cmd_platform_derive)

    ix = sub.add_parser("index", help="package indexes").add_subparsers(dest="sub", required=True)
    iu = ix.add_parser("update", help="download the PACKAGES indexes of a platform")
    iu.add_argument("platform")
    iu.set_defaults(func=cmd_index_update)

    def with_request(c):
        c.add_argument("platform")
        c.add_argument("packages", nargs="*", help="e.g. Seurat Signac bioc:DESeq2")
        c.add_argument("--packages-file", help="read more package names from a file (one per line)")
        c.add_argument("--newest", action="store_true",
                       help="take the newest fitting versions instead of the verified ones (safe path)")
        return c

    r = with_request(sub.add_parser("resolve", help="compute the install plan"))
    r.add_argument("--json", action="store_true")
    r.add_argument("--offline", action="store_true", help="do not read the CRAN archive")
    r.set_defaults(func=cmd_resolve)

    t = with_request(sub.add_parser("try", help="explore: install in a live container, stop on failures"))
    t.add_argument("--jobs", type=int, default=4)
    t.add_argument("--discard", action="store_true", help="remove the exploration container")
    t.add_argument("--keep-going", action="store_true",
                   help="do not stop at failures: skip their dependants and continue (batch runs)")
    t.add_argument("--report", help="write installed / failed / skipped and failure logs to this JSON file")
    t.add_argument("--container", help="reuse this exploration container (e.g. after the plan changed)")
    t.set_defaults(func=cmd_try)

    f = with_request(sub.add_parser("fix", help="add apt packages as the fix for a failed package"))
    f.add_argument("--for", dest="for_package", required=True)
    f.add_argument("--apt", nargs="+", required=True)
    f.add_argument("--isolated", action="store_true", help="record a fix found by 'rebel isolate'")
    f.add_argument("--version", help="record the fix for this exact version (a 'rebel scan' failure)")
    f.add_argument("--by", choices=["person", "agent"], default="person", help="who decided the fix")
    f.set_defaults(func=cmd_fix)

    i = with_request(sub.add_parser("isolate", help="per-package attribution of build requirements"))
    i.add_argument("--jobs", type=int, default=4)
    i.add_argument("--only", nargs="+", help="re-test these packages, reusing the library of the last run")
    i.add_argument("--workdir", default=".rebel-cache/isolate", help="where the compiled library is kept")
    i.add_argument("--reuse-library", action="store_true", help="reuse the compiled library of the last run")
    i.set_defaults(func=cmd_isolate)

    v = with_request(sub.add_parser("verify", help="clean rebuild of the plan; stores the full manifest"))
    v.add_argument("--keep", action="store_true", help="keep the container for inspection")
    v.add_argument("--offline", metavar="CONTEXT",
                   help="verify the offline build context in CONTEXT (written if missing) with no network")
    v.set_defaults(func=cmd_verify)

    b = with_request(sub.add_parser("build", help="write a Docker build context"))
    b.add_argument("--out", required=True)
    b.add_argument("--online", action="store_true",
                   help="download apt and R sources at build time instead of bundling them")
    b.add_argument("--force", action="store_true")
    b.set_defaults(func=cmd_build)

    im = sub.add_parser("impact", help="what must be re-tested when a package changes version (cascade)")
    im.add_argument("platform")
    im.add_argument("package")
    im.set_defaults(func=cmd_impact)

    le = sub.add_parser("learn", help="record an incompatibility shown by a failed group build")
    le.add_argument("platform")
    le.add_argument("package")
    le.add_argument("version")
    le.add_argument("--needs", required=True, help="e.g. 'Matrix < 1.6-2'")
    le.add_argument("--evidence", required=True, help="what showed it (error message, test)")
    le.add_argument("--test", type=int, help="id of the failed install test")
    le.add_argument("--by", choices=["person", "agent"], default="person", help="who decided it")
    le.set_defaults(func=cmd_learn)

    sc = sub.add_parser("scan", help="test every package of many requests on its own (fills the database)")
    sc.add_argument("platform")
    sc.add_argument("packages", nargs="*")
    sc.add_argument("--packages-file", help="read more package names from a file (one per line)")
    sc.add_argument("--jobs", type=int, default=4)
    sc.add_argument("--cache", default=".rebel-cache/scan", help="compiled libraries of tested packages")
    sc.add_argument("--agent", help="discovery agent command (JSON on stdin/stdout, see rebel/agent.py)")
    sc.add_argument("--rounds", type=int, default=6, help="agent suggestions per package before giving up")
    sc.add_argument("--retry-failed", action="store_true", help="re-test package versions that failed before")
    sc.add_argument("--timeout", type=int, default=3600, help="seconds per package install")
    sc.add_argument("--report", help="write the scan report to this JSON file")
    sc.set_defaults(func=cmd_scan)

    gr = sub.add_parser("group", help="all packages together: partition by incompatibility, build, load")
    gr.add_argument("platform")
    gr.add_argument("packages", nargs="*")
    gr.add_argument("--packages-file", help="read more package names from a file (one per line)")
    gr.add_argument("--jobs", type=int, default=4)
    gr.add_argument("--cache", default=".rebel-cache/scan", help="compiled libraries (shared with scan)")
    gr.add_argument("--agent", help="discovery agent command used while building missing versions")
    gr.add_argument("--timeout", type=int, default=3600, help="seconds per package install")
    gr.add_argument("--report", help="write the group report to this JSON file")
    gr.set_defaults(func=cmd_group)

    e = sub.add_parser("export", help="write the database as JSON (GitHub Pages, Zenodo)")
    e.add_argument("out")
    e.set_defaults(func=cmd_export)

    ct = sub.add_parser("contents", help="Ubuntu file index (a tool for the discovery agent)")
    ct = ct.add_subparsers(dest="sub", required=True)
    cf = ct.add_parser("fetch", help="download Ubuntu Contents files and build the index")
    cf.add_argument("--suite", default="noble")
    cf.add_argument("--arch", default="amd64", choices=["amd64", "arm64"])
    cf.add_argument("--cache", default=".rebel-cache")
    cf.add_argument("--out", default="contents-noble-amd64.json.gz")
    cf.set_defaults(func=cmd_contents_fetch)
    ce = ct.add_parser("which", help="which Ubuntu packages ship these files (a tool for the agent)")
    ce.add_argument("index")
    ce.add_argument("files", nargs="+")
    ce.set_defaults(func=cmd_contents_which)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if hasattr(args, "packages_file"):
        if args.packages_file:
            args.packages += Path(args.packages_file).read_text().split()
        if not args.packages:
            raise SystemExit("give package names or --packages-file")
    with Database(args.db) as db:
        return args.func(db, args)


if __name__ == "__main__":
    sys.exit(main())
