# REBEL 2.0 — exploratory prototype

**Reproducible Environment Builder for Explicit Library resolution**

> [!IMPORTANT]
> **This repository is an exploration, not the product.**
> The code here was generated with AI assistance as a fast base to explore
> options, measure feasibility and estimate effort for REBEL 2.0. It is not
> meant to be maintained as it is: the project will be assigned to a person who
> will **rewrite all the code from scratch**, so that every line is written,
> reviewed and fully controlled by a human. Use the ideas, the data and the
> measurements; do not build on this code.
>
> In the terms of NLnet's
> [Generative AI policy](https://nlnet.nl/foundation/policies/generativeAI/),
> everything in this repository (code, documentation, web page, database) is
> **pre-existing GenAI-generated content**, produced while the funding
> application was under evaluation. Funded work will replace it with
> human-written versions.

## The idea

Reproducibility from files is solved well enough (CREDO showed near-100%
rebuilds from a Dockerfile plus the exact sources). What is still missing is
**accessibility**: being able to *install* a set of packages at all, on the
system people actually use, without skill, patience and luck.

REBEL 2.0 bets on a **deterministic knowledge base**, not on guessing:

* for every package version, on every pinned platform (Ubuntu release +
  architecture + the R that Ubuntu ships), the database holds the **complete
  dependency tree**: R packages with exact versions, R itself, and every
  system (apt) package, both to build and at run time;
* knowledge enters the database only when a **real install test** in a clean
  Docker container has shown it. Whoever proposes a fix during triage (a
  person today, an AI model later) only proposes; the test decides;
* when you ask for *Seurat + Signac on Ubuntu 24.04 with its R*, REBEL can
  trace back everything, tell you upfront whether a compatible set exists, and
  give you a Dockerfile that installs exactly that.

## The classic case: Matrix

The most common failure in Docker-based R work, and the reference case of
this prototype:

1. `FROM ubuntu:24.04`, then `apt-get install r-base` — R **4.3.3**, the R
   the distribution ships. This is what everybody does.
2. `install.packages("Seurat")` — fails, because today's CRAN only offers
   **Matrix 1.7-x, which requires R ≥ 4.4**. The usual way out is to
   upgrade R, or to fight with `remotes::install_version` by trial and error.

REBEL does neither. Keeping R 4.3.3 fixed, the resolver sees that no current
Matrix fits, walks back the **CRAN archive** newest-first reading each
`DESCRIPTION`, and stops at the first version compatible with R 4.3.3 *and*
with every constraint of the other packages: **Matrix 1.6-5**. The same
happens for MASS (7.3-60.0.1) and, on Ubuntu 22.04 / R 4.1.2, for S7. This
can be known **before** installing anything, by analysing dependencies.

## How it works

```
platform ──► index ──► resolve ──► try / fix ──► verify ──► export ──► web page
 (pinned)   (CRAN      (whole       (explore in   (clean       (JSON)    (docs/)
            snapshot,  request,     a live        rebuild,
            Bioc       archive      container,    full
            release)   if needed)   triage)       manifest)
```

| Step | What it does |
|---|---|
| **platform** | Pins everything that changes an install: base image, arch, the distribution's R, a dated CRAN snapshot (the scan date) and the Bioconductor release built for that R. |
| **index** | Imports the `PACKAGES` indexes the platform can see. Every candidate is kept, including R-specific builds of Recommended packages. |
| **resolve** | Resolves the *whole* request at once: newest version that fits R and every incoming constraint, recomputed until stable (deterministic). Goes to the CRAN archive only for the packages that need it. Reports missing packages and real incompatibilities. |
| **try / fix** | Installs the plan wave by wave (a wave only depends on earlier ones, so it installs in parallel) in a live container; stops on failures and records them. Triage adds apt packages (`rebel fix`) and resumes. |
| **verify** | Rebuilds the plan from a fresh base image with exactly the steps of the generated Dockerfile. On success it stores the full manifest: every apt and R package with version, plus run-time system libraries of each compiled package (`ldd` + `dpkg -S`). Only this confirms knowledge. |
| **export / docs** | Writes the database as JSON; the static page in `docs/` resolves any group of packages in the browser with the same algorithm and writes a Dockerfile. |

Matchers (regex rules mapping text to package names, used in REBEL 1.0) are
deliberately **not** part of this design. A distribution file index
(`rebel contents`, "which apt package ships `curl/curl.h`?") is kept only as a
factual lookup tool for whoever does triage.

## Status

See [`docs/RESULTS.md`](docs/RESULTS.md) for what has been installed and
verified so far, timings, and the feasibility assessment.

## Try it

Requirements: Python ≥ 3.10, Docker.

```bash
pip install -e '.[dev]'
pytest
```

```bash
rebel platform add ubuntu-24.04_R-4.3.3_amd64 --image ubuntu:24.04 --r-version 4.3.3 \
    --cran-repo https://packagemanager.posit.co/cran/2026-12-01 --bioc-version 3.18
rebel index update ubuntu-24.04_R-4.3.3_amd64
rebel resolve ubuntu-24.04_R-4.3.3_amd64 Seurat Signac
rebel try     ubuntu-24.04_R-4.3.3_amd64 Seurat Signac
rebel fix     ubuntu-24.04_R-4.3.3_amd64 Seurat Signac --for curl --apt libcurl4-openssl-dev
rebel verify  ubuntu-24.04_R-4.3.3_amd64 Seurat Signac
rebel build   ubuntu-24.04_R-4.3.3_amd64 Seurat Signac --out ctx/ --fetch
rebel export  docs/data
```

Machine-specific Docker settings (network mode, proxy variables, a CA file to
mount) go in an optional `rebel-docker.json`; they never enter recipes or the
database.

## Layout

```
src/rebel/
  models.py        platform, package versions, requests
  db.py            SQLite knowledge base (schema documented inline)
  sources/         CRAN/Bioconductor indexes, CRAN archive walker
  resolver.py      deterministic whole-request resolution
  baseline.py      the distribution + its R; install and manifest scripts
  explore.py       try / fix
  verify.py        clean rebuild + manifest
  builder.py       Dockerfile and build context
  export.py        JSON export for the web page and releases
  contents.py      distribution file index (triage helper)
docs/              GitHub Pages explorer (resolver.js is a port of resolver.py)
tests/
```

## Related work

[CREDO](https://doi.org/10.1186/s12859-024-05695-9) ·
[REBEL 1.0](https://github.com/Rebel-Project-Core) ·
[REBEL preprint](https://doi.org/10.64898/2026.04.04.716498) ·
[Jupydo](https://github.com/ReproducibleBioinformatics/Jupydo)
