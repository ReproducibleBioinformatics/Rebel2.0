"""The REBEL knowledge base: one SQLite file.

What goes in is only what an install test has shown, never a guess:

* ``package_version``: every package version of every repository index a
  platform can see (CRAN snapshot, Bioconductor release), with its declared
  R dependencies;
* ``install_test``: a real install of a set of packages on a platform. A
  successful *verify* test stores the complete manifest of the resulting
  image: every R package and every apt package, with exact versions;
* ``apt_requirement``: system packages a given R package version needs on a
  platform, either to build (shown by a failure fixed by adding it) or at run
  time (shown by ``ldd`` on its compiled code + ``dpkg -S``);
* ``failure``: every failed build seen during exploration, with its class
  and log, so that triage can be audited and measured.

Releases are exported to plain JSON by ``rebel.export``.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from rebel.models import Ecosystem, PackageVersion, Platform, Requirement, Status

SCHEMA_VERSION = 8

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS platform (
    name         TEXT PRIMARY KEY,
    base_image   TEXT NOT NULL,
    arch         TEXT NOT NULL,
    os           TEXT NOT NULL,
    os_version   TEXT NOT NULL,
    r_version    TEXT NOT NULL,
    cran_repo    TEXT NOT NULL,
    bioc_version TEXT NOT NULL,
    apt_snapshot TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS package_version (
    id                  INTEGER PRIMARY KEY,
    ecosystem           TEXT NOT NULL CHECK (ecosystem IN ('cran', 'bioc')),
    name                TEXT NOT NULL,
    version             TEXT NOT NULL,
    repository          TEXT NOT NULL,
    path                TEXT NOT NULL DEFAULT '',
    depends             TEXT NOT NULL DEFAULT '[]',
    imports             TEXT NOT NULL DEFAULT '[]',
    linking_to          TEXT NOT NULL DEFAULT '[]',
    system_requirements TEXT NOT NULL DEFAULT '',
    license             TEXT NOT NULL DEFAULT '',
    needs_compilation   INTEGER NOT NULL DEFAULT 0,
    UNIQUE (repository, name, version, path)
);
CREATE INDEX IF NOT EXISTS package_version_name ON package_version (name);

CREATE TABLE IF NOT EXISTS install_test (
    id          INTEGER PRIMARY KEY,
    platform    TEXT NOT NULL REFERENCES platform(name),
    kind        TEXT NOT NULL CHECK (kind IN ('explore', 'verify', 'verify-offline', 'isolate')),
    targets     TEXT NOT NULL,             -- JSON list of requested package names
    status      TEXT NOT NULL CHECK (status IN ('ok', 'failed')),
    duration_s  REAL NOT NULL DEFAULT 0,
    dockerfile  TEXT NOT NULL DEFAULT '',  -- exact recipe that was built (verify)
    log_tail    TEXT NOT NULL DEFAULT '',
    started_at  TEXT NOT NULL
);

-- Complete manifest of a successful test: what is really in the image.
CREATE TABLE IF NOT EXISTS test_r_package (
    test_id INTEGER NOT NULL REFERENCES install_test(id),
    name    TEXT NOT NULL,
    version TEXT NOT NULL,
    PRIMARY KEY (test_id, name)
);
CREATE TABLE IF NOT EXISTS test_apt_package (
    test_id INTEGER NOT NULL REFERENCES install_test(id),
    name    TEXT NOT NULL,
    version TEXT NOT NULL,
    PRIMARY KEY (test_id, name)
);

CREATE TABLE IF NOT EXISTS apt_requirement (
    platform     TEXT NOT NULL REFERENCES platform(name),
    package      TEXT NOT NULL,   -- R package name
    version      TEXT NOT NULL,   -- R package version
    apt          TEXT NOT NULL,
    kind         TEXT NOT NULL CHECK (kind IN ('build', 'runtime')),
    evidence     TEXT NOT NULL DEFAULT '',
    test_id      INTEGER REFERENCES install_test(id),  -- verify test that confirmed it
    decided_by   TEXT NOT NULL DEFAULT '',  -- who proposed it: test (observed), resolver, agent, person
    PRIMARY KEY (platform, package, version, apt, kind)
);

-- What a package needs, as files: stable across distribution releases, while
-- apt package names are not (libcurl4 -> libcurl4t64, libicu70 -> libicu74).
-- kind: header (curl/curl.h), pkgconfig (libcurl), program (cmake), soname (libcurl.so.4)
CREATE TABLE IF NOT EXISTS file_requirement (
    platform  TEXT NOT NULL REFERENCES platform(name),
    package   TEXT NOT NULL,
    version   TEXT NOT NULL,
    kind      TEXT NOT NULL CHECK (kind IN ('header', 'pkgconfig', 'program', 'soname')),
    name      TEXT NOT NULL,
    apt       TEXT NOT NULL DEFAULT '',   -- the package that provided it on this platform
    test_id   INTEGER REFERENCES install_test(id),
    PRIMARY KEY (platform, package, version, kind, name)
);

-- Incompatibilities CRAN metadata does not declare, learned from failed group
-- builds: "package@version needs dep <op> dep_version" (usually an upper bound,
-- e.g. irlba 2.3.5 needs Matrix < 1.6-2). The resolver treats them like
-- declared constraints; they never add packages to a plan.
CREATE TABLE IF NOT EXISTS learned_constraint (
    platform    TEXT NOT NULL REFERENCES platform(name),
    package     TEXT NOT NULL,
    version     TEXT NOT NULL,
    dep         TEXT NOT NULL,
    op          TEXT NOT NULL CHECK (op IN ('<', '<=', '!=', '>=', '>', '==')),
    dep_version TEXT NOT NULL,
    evidence    TEXT NOT NULL,
    test_id     INTEGER REFERENCES install_test(id),
    decided_by  TEXT NOT NULL DEFAULT '',  -- agent, person, resolver
    -- 'trial': suggested by the agent, used only by the scan to re-plan, until the
    -- install of the version chosen with it passes ('confirmed') or fails (deleted)
    status      TEXT NOT NULL DEFAULT 'confirmed' CHECK (status IN ('trial', 'confirmed')),
    PRIMARY KEY (platform, package, version, dep, op, dep_version)
);

-- Packages that install alone but break together, with no version constraint
-- that explains it (otherwise it is a learned_constraint). JSON list of
-- [name, version] pairs; the resolver refuses plans containing all of them.
CREATE TABLE IF NOT EXISTS group_conflict (
    id          INTEGER PRIMARY KEY,
    platform    TEXT NOT NULL REFERENCES platform(name),
    members     TEXT NOT NULL,
    evidence    TEXT NOT NULL,
    test_id     INTEGER REFERENCES install_test(id),
    decided_by  TEXT NOT NULL DEFAULT '',
    UNIQUE (platform, members)
);

CREATE TABLE IF NOT EXISTS failure (
    id            INTEGER PRIMARY KEY,
    platform      TEXT NOT NULL REFERENCES platform(name),
    package       TEXT NOT NULL,
    version       TEXT NOT NULL,
    failure_class TEXT NOT NULL,
    log_tail      TEXT NOT NULL,
    fixed_by      TEXT NOT NULL DEFAULT '[]',  -- JSON list of apt packages added
    seen_at       TEXT NOT NULL
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _reqs_to_json(reqs: list[Requirement]) -> str:
    return json.dumps([asdict(r) for r in reqs])


def _reqs_from_json(text: str) -> list[Requirement]:
    return [Requirement(**r) for r in json.loads(text)]


class Database:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.init()

    def init(self) -> None:
        with self.conn:
            self._migrate()
            self.conn.executescript(SCHEMA)
            self.conn.execute(
                "INSERT OR IGNORE INTO meta (key, value) VALUES ('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )

    def _migrate(self) -> None:
        """Bring an older database file to the current schema."""
        row = None
        try:
            row = self.conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
        except sqlite3.OperationalError:
            return  # empty file
        version = int(row[0]) if row else SCHEMA_VERSION
        if version < 4:  # widen the CHECK on install_test.kind (SQLite needs a table rebuild)
            self.conn.execute("PRAGMA foreign_keys = OFF")
            # Legacy mode: do NOT rewrite the REFERENCES of other tables to the renamed table.
            self.conn.execute("PRAGMA legacy_alter_table = ON")
            self.conn.execute("ALTER TABLE install_test RENAME TO install_test_v2")
            self.conn.executescript(SCHEMA)
            self.conn.execute("INSERT INTO install_test SELECT * FROM install_test_v2")
            self.conn.execute("DROP TABLE install_test_v2")
            self.conn.execute("PRAGMA legacy_alter_table = OFF")
            self.conn.execute("PRAGMA foreign_keys = ON")
        if version < 6:
            cols = [r[1] for r in self.conn.execute("PRAGMA table_info(platform)")]
            if cols and "apt_snapshot" not in cols:
                self.conn.execute("ALTER TABLE platform ADD COLUMN apt_snapshot TEXT NOT NULL DEFAULT ''")
        if version < 7:
            for table in ("apt_requirement", "learned_constraint"):
                cols = [r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")]
                if cols and "decided_by" not in cols:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN decided_by TEXT NOT NULL DEFAULT ''")
        if version < 8:
            cols = [r[1] for r in self.conn.execute("PRAGMA table_info(learned_constraint)")]
            if cols and "status" not in cols:
                self.conn.execute("ALTER TABLE learned_constraint ADD COLUMN status TEXT NOT NULL "
                                  "DEFAULT 'confirmed' CHECK (status IN ('trial', 'confirmed'))")
        self.conn.execute("UPDATE meta SET value = ? WHERE key = 'schema_version'", (str(SCHEMA_VERSION),))

    def add_file_requirement(
        self, platform: str, package: str, version: str, kind: str, name: str,
        apt: str = "", test_id: int | None = None,
    ) -> None:
        with self.conn:
            self.conn.execute(
                """INSERT INTO file_requirement (platform, package, version, kind, name, apt, test_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT (platform, package, version, kind, name) DO UPDATE SET
                     apt = CASE WHEN excluded.apt != '' THEN excluded.apt ELSE file_requirement.apt END,
                     test_id = COALESCE(excluded.test_id, file_requirement.test_id)""",
                (platform, package, version, kind, name, apt, test_id),
            )

    def file_requirements(self, platform: str, package: str, version: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT kind, name, apt, test_id FROM file_requirement "
            "WHERE platform = ? AND package = ? AND version = ? ORDER BY kind, name",
            (platform, package, version),
        )
        return [dict(r) for r in rows]

    def add_learned_constraint(
        self, platform: str, package: str, version: str, dep: str, op: str, dep_version: str,
        evidence: str, test_id: int | None = None, decided_by: str = "", status: str = "confirmed",
    ) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO learned_constraint "
                "(platform, package, version, dep, op, dep_version, evidence, test_id, decided_by, status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (platform, package, version, dep, op, dep_version, evidence, test_id, decided_by, status),
            )

    def trial_constraints(self, platform: str) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM learned_constraint WHERE platform = ? AND status = 'trial' "
                                 "ORDER BY package, version, dep", (platform,))
        return [dict(r) for r in rows]

    def settle_constraint(self, platform: str, package: str, version: str, dep: str, op: str,
                          dep_version: str, test_id: int | None) -> None:
        """A trial constraint: confirmed by test ``test_id`` (it passed with it), or dropped (None)."""
        key = (platform, package, version, dep, op, dep_version)
        where = "platform = ? AND package = ? AND version = ? AND dep = ? AND op = ? AND dep_version = ?"
        with self.conn:
            if test_id is None:
                self.conn.execute(f"DELETE FROM learned_constraint WHERE {where} AND status = 'trial'", key)
            else:
                self.conn.execute(f"UPDATE learned_constraint SET status = 'confirmed', test_id = ?, "
                                  f"evidence = evidence || ' | confirmed by test ' || ? WHERE {where}",
                                  (test_id, test_id, *key))

    def add_group_conflict(self, platform: str, members: dict[str, str], evidence: str,
                           test_id: int | None = None, decided_by: str = "") -> None:
        with self.conn:
            self.conn.execute(
                "INSERT OR IGNORE INTO group_conflict (platform, members, evidence, test_id, decided_by) "
                "VALUES (?, ?, ?, ?, ?)",
                (platform, json.dumps(sorted(members.items())), evidence, test_id, decided_by),
            )

    def group_conflicts(self, platform: str) -> list[dict[str, str]]:
        rows = self.conn.execute("SELECT members FROM group_conflict WHERE platform = ? ORDER BY id", (platform,))
        return [dict(json.loads(r[0])) for r in rows]

    def last_isolate_test(self, platform: str, name: str, version: str) -> int | None:
        row = self.conn.execute(
            """SELECT t.id FROM test_r_package r JOIN install_test t ON t.id = r.test_id
               WHERE t.platform = ? AND t.kind = 'isolate' AND r.name = ? AND r.version = ?
               ORDER BY t.id DESC LIMIT 1""", (platform, name, version)).fetchone()
        return row[0] if row else None

    def last_isolate_status(self, platform: str) -> dict[tuple[str, str], str]:
        """{(name, version): status of its latest single-package test}."""
        rows = self.conn.execute(
            """SELECT r.name, r.version, t.status FROM test_r_package r
               JOIN install_test t ON t.id = r.test_id
               WHERE t.platform = ? AND t.kind = 'isolate' ORDER BY t.id""", (platform,))
        return {(r["name"], r["version"]): r["status"] for r in rows}

    def learned_constraints(self, platform: str, trial: bool = False) -> dict[tuple[str, str], list[Requirement]]:
        """{(package, version): [Requirement, ...]} for a platform (confirmed only, unless ``trial``)."""
        out: dict[tuple[str, str], list[Requirement]] = {}
        for r in self.conn.execute(
            "SELECT package, version, dep, op, dep_version FROM learned_constraint WHERE platform = ? "
            + ("" if trial else "AND status = 'confirmed' ") + "ORDER BY package, version, dep", (platform,)
        ):
            out.setdefault((r["package"], r["version"]), []).append(Requirement(r["dep"], r["op"], r["dep_version"]))
        return out

    def verified_set(self, platform: str, versions: dict[str, str]) -> int | None:
        """Id of a successful group build that contained exactly these versions (and maybe more)."""
        if not versions:
            return None
        for t in self.conn.execute(
            "SELECT id FROM install_test WHERE platform = ? AND kind IN ('verify', 'verify-offline') "
            "AND status = 'ok' ORDER BY id DESC", (platform,)
        ):
            have = dict(self.conn.execute("SELECT name, version FROM test_r_package WHERE test_id = ?", (t["id"],)).fetchall())
            if all(have.get(n) == v for n, v in versions.items()):
                return t["id"]
        return None

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Database":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # -- platforms -----------------------------------------------------------

    def add_platform(self, p: Platform) -> None:
        with self.conn:
            self.conn.execute(
                """INSERT OR REPLACE INTO platform
                   (name, base_image, arch, os, os_version, r_version, cran_repo, bioc_version, apt_snapshot)
                   VALUES (:name, :base_image, :arch, :os, :os_version, :r_version, :cran_repo, :bioc_version,
                           :apt_snapshot)""",
                asdict(p),
            )

    def get_platform(self, name: str) -> Platform:
        row = self.conn.execute("SELECT * FROM platform WHERE name = ?", (name,)).fetchone()
        if row is None:
            raise KeyError(f"unknown platform {name!r}; add it with 'rebel platform add'")
        return Platform(**dict(row))

    def platforms(self) -> list[Platform]:
        return [Platform(**dict(r)) for r in self.conn.execute("SELECT * FROM platform ORDER BY name")]

    # -- package index -------------------------------------------------------

    def add_package_versions(self, versions: Iterable[PackageVersion]) -> int:
        added = 0
        with self.conn:
            for pv in versions:
                cur = self.conn.execute(
                    """INSERT OR IGNORE INTO package_version
                       (ecosystem, name, version, repository, path, depends, imports, linking_to,
                        system_requirements, license, needs_compilation)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        pv.ecosystem.value, pv.name, pv.version, pv.repository, pv.path,
                        _reqs_to_json(pv.depends), _reqs_to_json(pv.imports),
                        _reqs_to_json(pv.linking_to), pv.system_requirements, pv.license,
                        int(pv.needs_compilation),
                    ),
                )
                added += cur.rowcount
        return added

    @staticmethod
    def _row_to_pv(r: sqlite3.Row) -> PackageVersion:
        return PackageVersion(
            ecosystem=Ecosystem(r["ecosystem"]),
            name=r["name"],
            version=r["version"],
            depends=_reqs_from_json(r["depends"]),
            imports=_reqs_from_json(r["imports"]),
            linking_to=_reqs_from_json(r["linking_to"]),
            system_requirements=r["system_requirements"],
            repository=r["repository"],
            path=r["path"],
            license=r["license"],
            needs_compilation=bool(r["needs_compilation"]),
        )

    def candidates(self, platform: Platform, archive_prefix: str = "") -> list[PackageVersion]:
        """Every package version visible from the platform's repositories, in search order.

        Versions fetched from the CRAN archive (``archive_prefix``) are visible
        from every platform: an archived tarball never changes.
        """
        out = []
        for _, repo in platform.repositories:
            rows = self.conn.execute(
                "SELECT * FROM package_version WHERE repository = ? ORDER BY name, id", (repo,)
            )
            out.extend(self._row_to_pv(r) for r in rows)
        if archive_prefix:
            rows = self.conn.execute(
                "SELECT * FROM package_version WHERE repository LIKE ? ORDER BY name, id",
                (archive_prefix.rstrip("/") + "/%",),
            )
            out.extend(self._row_to_pv(r) for r in rows)
        return out

    def archive_walked(self, name: str) -> bool:
        row = self.conn.execute("SELECT 1 FROM meta WHERE key = ?", (f"archive_walked:{name}",)).fetchone()
        return row is not None

    def set_archive_walked(self, name: str) -> None:
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (f"archive_walked:{name}", now()))

    # -- apt requirements -----------------------------------------------------

    def add_apt_requirement(
        self, platform: str, package: str, version: str, apt: str, kind: str,
        evidence: str = "", test_id: int | None = None, decided_by: str = "",
    ) -> None:
        with self.conn:
            self.conn.execute(
                """INSERT INTO apt_requirement (platform, package, version, apt, kind, evidence, test_id, decided_by)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT (platform, package, version, apt, kind) DO UPDATE SET
                     test_id = COALESCE(excluded.test_id, apt_requirement.test_id),
                     evidence = CASE WHEN apt_requirement.evidence = '' THEN excluded.evidence
                                     ELSE apt_requirement.evidence END,
                     decided_by = CASE WHEN apt_requirement.decided_by = '' THEN excluded.decided_by
                                       ELSE apt_requirement.decided_by END""",
                (platform, package, version, apt, kind, evidence, test_id, decided_by),
            )

    def apt_requirements(self, platform: str, package: str, version: str) -> list[dict]:
        rows = self.conn.execute(
            """SELECT apt, kind, evidence, test_id FROM apt_requirement
               WHERE platform = ? AND package = ? AND version = ? ORDER BY kind, apt""",
            (platform, package, version),
        )
        return [dict(r) for r in rows]

    def confirm_build_requirements(self, platform: str, packages: dict[str, str], test_id: int) -> None:
        """Mark build requirements of the packages in a successful verify test as confirmed."""
        with self.conn:
            for name, version in packages.items():
                self.conn.execute(
                    """UPDATE apt_requirement SET test_id = ?
                       WHERE platform = ? AND package = ? AND version = ? AND kind = 'build'""",
                    (test_id, platform, name, version),
                )

    # -- tests and failures -----------------------------------------------------

    def record_test(
        self, platform: str, kind: str, targets: list[str], status: Status,
        duration_s: float = 0, dockerfile: str = "", log_tail: str = "",
        r_packages: dict[str, str] | None = None, apt_packages: dict[str, str] | None = None,
    ) -> int:
        with self.conn:
            cur = self.conn.execute(
                """INSERT INTO install_test
                   (platform, kind, targets, status, duration_s, dockerfile, log_tail, started_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (platform, kind, json.dumps(targets), status.value, duration_s, dockerfile, log_tail, now()),
            )
            test_id = cur.lastrowid
            self.conn.executemany(
                "INSERT INTO test_r_package (test_id, name, version) VALUES (?, ?, ?)",
                [(test_id, n, v) for n, v in sorted((r_packages or {}).items())],
            )
            self.conn.executemany(
                "INSERT INTO test_apt_package (test_id, name, version) VALUES (?, ?, ?)",
                [(test_id, n, v) for n, v in sorted((apt_packages or {}).items())],
            )
        return test_id

    def record_failure(
        self, platform: str, package: str, version: str, failure_class: str, log_tail: str
    ) -> int:
        with self.conn:
            cur = self.conn.execute(
                """INSERT INTO failure (platform, package, version, failure_class, log_tail, seen_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (platform, package, version, failure_class, log_tail, now()),
            )
        return cur.lastrowid

    def mark_failure_fixed(self, platform: str, package: str, version: str, apt: list[str]) -> None:
        with self.conn:
            self.conn.execute(
                """UPDATE failure SET fixed_by = ?
                   WHERE id = (SELECT MAX(id) FROM failure WHERE platform = ? AND package = ? AND version = ?)""",
                (json.dumps(sorted(apt)), platform, package, version),
            )

    def verified_packages(self, platform: str) -> dict[str, str]:
        """{name: version} of every R package present in a successful verify test."""
        rows = self.conn.execute(
            """SELECT DISTINCT r.name, r.version FROM test_r_package r
               JOIN install_test t ON t.id = r.test_id
               WHERE t.platform = ? AND t.kind IN ('verify', 'verify-offline') AND t.status = 'ok'""",
            (platform,),
        )
        return {r["name"]: r["version"] for r in rows}

    def isolated_packages(self, platform: str) -> dict[str, str]:
        """{name: version} of R packages whose latest isolation test passed."""
        rows = self.conn.execute(
            """SELECT r.name, r.version, t.status FROM test_r_package r
               JOIN install_test t ON t.id = r.test_id
               WHERE t.platform = ? AND t.kind = 'isolate' ORDER BY t.id""",
            (platform,),
        )
        latest = {}
        for r in rows:
            latest[(r["name"], r["version"])] = r["status"]
        return {n: v for (n, v), st in latest.items() if st == "ok"}

    def tests(self, platform: str | None = None) -> list[dict]:
        sql = "SELECT id, platform, kind, targets, status, duration_s, started_at FROM install_test"
        args: tuple = ()
        if platform:
            sql += " WHERE platform = ?"
            args = (platform,)
        return [dict(r) | {"targets": json.loads(r["targets"])} for r in self.conn.execute(sql + " ORDER BY id", args)]

    def test_manifest(self, test_id: int) -> dict:
        r = self.conn.execute("SELECT name, version FROM test_r_package WHERE test_id = ? ORDER BY name", (test_id,))
        a = self.conn.execute("SELECT name, version FROM test_apt_package WHERE test_id = ? ORDER BY name", (test_id,))
        return {"r": {x["name"]: x["version"] for x in r}, "apt": {x["name"]: x["version"] for x in a}}
