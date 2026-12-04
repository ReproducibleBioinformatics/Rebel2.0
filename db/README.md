# REBEL 2.0 knowledge base (exploratory)

`rebel.sqlite` is the database produced by the prototype runs described in
[`docs/RESULTS.md`](../docs/RESULTS.md). Schema version 8, documented inline in
[`src/rebel/db.py`](../src/rebel/db.py).

| Table | Content |
|---|---|
| `platform` | Ubuntu 24.04 / R 4.3.3 / Bioc 3.18 and Ubuntu 22.04 / R 4.1.2 / Bioc 3.14, amd64, CRAN snapshot 2026-12-01, apt snapshot (snapshot.ubuntu.com) of the same date |
| `package_version` | every CRAN / Bioconductor version visible from those platforms, plus archived versions read on demand (Matrix, MASS, S7, RcppArmadillo, ...) |
| `install_test` | per-package builds (`isolate`, from `rebel scan`), load tests of many packages together (`group`, from `rebel group`), clean rebuilds (`verify`, `verify-offline`); each with its recipe and log |
| `test_r_package`, `test_apt_package` | complete manifest of every successful build: each R and apt package with its exact version |
| `apt_requirement` | per R package version and platform: apt packages needed to build and at run time, with evidence, the confirming test and who decided it (`decided_by`: `test`, `rule`, `agent`, `person`) |
| `file_requirement` | the same needs as files (headers, programs, sonames): stable across Ubuntu releases |
| `learned_constraint` | incompatibilities CRAN does not declare, learned from failed builds: upper bounds on a dependency (`RcppArmadillo < 15`) or on R itself (`Deriv 4.3.0` needs R >= 4.4), with `decided_by`. A constraint suggested by the agent is `status = trial` (used only by the scan to re-plan) until the install of the version chosen with it passes (`confirmed`, with that test) or fails (deleted) |
| `group_conflict` | relations between packages found by putting them together: versions that cannot share one environment, or a package that builds but does not load next to the others |
| `failure` | every failed build seen, its log, class and fix (triage log), including the large-scale run over the 1,000 REBEL 1.0 packages |

Use it with the CLI from the repository root:

```bash
rebel --db db/rebel.sqlite resolve ubuntu-24.04_R-4.3.3_amd64 Seurat Signac
rebel --db db/rebel.sqlite export docs/data
```

Like the code, this is exploratory data from an AI-assisted prototype, kept
to measure feasibility; the real database will be rebuilt from scratch.
