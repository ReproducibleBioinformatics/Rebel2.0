# REBEL 2.0 knowledge base (exploratory)

`rebel.sqlite` is the database produced by the prototype runs described in
[`docs/RESULTS.md`](../docs/RESULTS.md). Schema version 6, documented inline in
[`src/rebel/db.py`](../src/rebel/db.py).

| Table | Content |
|---|---|
| `platform` | Ubuntu 24.04 / R 4.3.3 / Bioc 3.18 and Ubuntu 22.04 / R 4.1.2 / Bioc 3.14, amd64, CRAN snapshot 2026-12-01, apt snapshot (snapshot.ubuntu.com) of the same date |
| `package_version` | every CRAN / Bioconductor version visible from those platforms, plus archived versions read on demand (Matrix, MASS, S7, RcppArmadillo, ...) |
| `install_test` | group builds (`verify`, `verify-offline`) and per-package builds (`isolate`), with the Dockerfile used |
| `test_r_package`, `test_apt_package` | complete manifest of every successful build: each R and apt package with its exact version |
| `apt_requirement` | per R package version and platform: apt packages needed to build and at run time, with evidence and the confirming test |
| `file_requirement` | the same needs as files (headers, programs, sonames): stable across Ubuntu releases |
| `learned_constraint` | incompatibilities CRAN does not declare, learned from failed builds: upper bounds on a dependency (`RcppArmadillo < 15`) or on R itself (`Deriv 4.3.0` needs R > 4.3.3) |
| `failure` | every failed build seen, its log, class and fix (triage log), including the large-scale run over the 1,000 REBEL 1.0 packages |

Use it with the CLI from the repository root:

```bash
rebel --db db/rebel.sqlite resolve ubuntu-24.04_R-4.3.3_amd64 Seurat Signac
rebel --db db/rebel.sqlite export docs/data
```

Like the code, this is exploratory data from an AI-assisted prototype, kept
to measure feasibility; the real database will be rebuilt from scratch.
