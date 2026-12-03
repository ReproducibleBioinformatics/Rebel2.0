# Results and feasibility (prototype, December 2026)

> Exploratory measurements made with the AI-generated prototype in this
> repository (see the README). Numbers come from one 4-core / 16 GB cloud
> machine and Docker; they are meant to size the real project, not to be
> quoted as benchmarks.

## Milestone: Seurat + Signac on the distribution's R

Request: **Seurat + Signac**, latest versions on CRAN (snapshot 2026-12-01),
R exactly as `apt` ships it, nothing upgraded.

| | Ubuntu 24.04 (amd64) | Ubuntu 22.04 (amd64) |
|---|---|---|
| R from apt | 4.3.3 | 4.1.2 |
| Bioconductor release for that R | 3.18 | 3.14 |
| Seurat / Signac / SeuratObject | 6.0.1 / 1.17.1 / 5.4.0 | 6.0.1 / 1.17.1 / 5.4.0 |
| R packages in the plan | 111 (70 compiled) | 111 |
| Resolution time | ~5 s (first time, archive walk included); 6 ms in the browser | ~1 s |
| Taken from the CRAN archive | Matrix 1.6-5, MASS 7.3-60.0.1 | Matrix 1.6-5, MASS 7.3-60.0.1, S7 0.2.2 |
| Install failures during exploration | 2 (`curl`, `openssl`) | 2 (`curl`, `openssl`) |
| Fix (apt) | `libcurl4-openssl-dev`, `libssl-dev` | same |
| Clean verified build | ✅ 12.9 min, 111 R + 258 apt packages | ✅ 11.9 min, 111 R + 249 apt packages |
| Second independent build, same manifest? | ✅ 12.5 min — **identical**: same 111 R and 258 apt packages, same versions | — |
| Offline bundle (`rebel build`) | 303 MB: 167 `.deb` + 111 R sources, written in < 2 min | 285 MB: 148 `.deb` + 111 R sources |
| **`docker build --network none`** | ✅ 15 min (sharing the CPU with another job); manifest **identical** to the online builds | ✅ 10.8 min with `rebel verify --offline` (container with `--network none`); manifest **identical** to the online build |
| Per-package isolation | 111/111 after triage; 3 hidden requirements found | 111/111 after triage; the same 3 hidden requirements; 20 min including the group build |

Both images load Seurat and Signac and run a minimal Seurat workflow
(`CreateSeuratObject` + `NormalizeData`).

### The Matrix case, measured

* Today's CRAN offers only Matrix 1.7-6, built for R ≥ 4.4 (and R ≥ 4.7).
  On the R that Ubuntu ships, `install.packages("Seurat")` cannot get a
  Matrix that satisfies SeuratObject (`Matrix >= 1.6-4`).
* REBEL keeps R fixed and walks the CRAN archive newest-first, reading the
  `DESCRIPTION` of each tarball: 1.7-5, ... down to **1.6-5**, the first
  that fits R and every constraint. Same for MASS.
* **Cross-check:** Ubuntu 24.04 itself packages `r-cran-matrix 1.6-5` and
  `r-cran-mass 7.3-60.0.1` — exactly the versions REBEL derived from
  dependency metadata alone.
* On Ubuntu 22.04 the distribution's `r-cran-matrix` is 1.4-0, too old for
  SeuratObject: the classic dead end. REBEL picks 1.6-5 from the archive.

### How common is it?

Over the whole CRAN index (25,892 packages, latest versions), with the
distribution's R:

| | Ubuntu 24.04 / R 4.3.3 | Ubuntu 22.04 / R 4.1.2 |
|---|---|---|
| Current version itself needs a newer R | 393 (1.5%) | 1,437 (5.5%) |
| **Some package in the dependency tree needs a newer R** | **9,568 (37.0%)** | **13,244 (51.2%)** |
| Most frequent culprits (direct) | MASS, Matrix, mgcv, rms, gsl | MASS, Matrix, readxl, mgcv, Hmisc |

So for more than a third of CRAN, "R from apt + install.packages" needs a
version search that today is done by hand. REBEL does it from metadata,
before installing anything.

### Offline, always the same

`rebel build` writes, by default, a context that needs **no network**:
`FROM ubuntu@sha256:…` (base image pinned by digest), then only local
files: the exact `.deb` files apt resolved on top of the base image, and the
exact R source tarballs. A real `docker build --network none` of the
Seurat + Signac context succeeded and produced the same manifest, package by
package, as the two online builds. Because the `.deb` files travel with the
recipe, apt mirrors dropping old versions, or packages being renamed in a later
release, no longer matter for rebuilding.

### Per-package attribution (isolation)

A group build cannot tell which package needs what: once
`libcurl4-openssl-dev` was added for `curl`, three more packages that also
need it built silently. The isolation pass re-tests each package on the bare
platform with only the requirements recorded for it and its dependency tree
(dependencies copied pre-compiled, so each package is compiled once). On
Ubuntu 24.04 it found exactly those three:

| Package | Failure alone | Recorded fix |
|---|---|---|
| RCurl | `Cannot find curl-config` | `libcurl4-openssl-dev` |
| Rhtslib | `fatal error: curl/curl.h` | `libcurl4-openssl-dev` |
| Rsamtools | `cannot find -lcurl` | `libcurl4-openssl-dev` |

After recording them, all 111 packages build alone. Asking the database for
`RCurl` only now yields a correct recipe. Ubuntu 22.04 showed the same three,
with the same errors — but knowledge is still recorded per platform, because
the apt names differ between releases (`libcurl4` vs `libcurl4t64`).

Each fix is also stored as the **file** that was missing (`curl/curl.h`,
`openssl/opensslv.h`, the `curl-config` program) and every compiled package's
linked **sonames** (`libcurl.so.4`, `libssl.so.3`, `libicu*.so`), so the same
need can be mapped to the right apt name on another release.


## Second reference case: stepping back a dependency (EpiModel)

The resolver also steps back the package that *imposes* an impossible
constraint, not only the one that receives it. Real case on Ubuntu 22.04 /
R 4.1.2, request **EpiModel** (68 packages):

* today's `tergm` 4.2.2 requires `ergm >= 4.9.0`, but no `ergm` usable with
  R 4.1.2 is that new (the newest usable is 4.8.1);
* constraints are lower bounds that rise over time, so an older `tergm` asks
  for less: the resolver walks `tergm` back to **4.2.1** and `ergm.multi`
  back to **0.2.1.1** (from the archive), keeping EpiModel itself at its
  current version 2.7.0.

| | Result |
|---|---|
| `install.packages("EpiModel")`, R 4.1.2 from apt, today's CRAN | ❌ `dependencies 'ergm', 'ergm.multi', 'MASS', 'Matrix', 'S7' are not available` |
| REBEL plan (tergm 4.2.1, ergm 4.8.1, ergm.multi 0.2.1.1, Matrix 1.6-5, MASS 7.3-60.0.1, S7 0.2.2) | ✅ 68/68 installed in 4 min, zero failures; an SI epidemic model runs; clean verified build in 5.3 min |

How often: among the 40 most-depended-upon packages that have no current
version usable with R 4.1.2, **72 cases** were found where a package's
current version asks for a dependency newer than anything usable (e.g.
`myTAI` → `S7 >= 1.0.0`, ten packages → `xgboost >= 3.1`, `seqmagick` →
`yulab.utils >= 0.2.5`). Requested packages are never stepped back silently:
for `myTAI` the answer is *"requested myTAI would need to go back to 2.3.7"*.
And when no step-back can work, the resolver says why: `gglycan` needs
`ggtangle >= 0.1.0`, every such `ggtangle` needs a `yulab.utils` that R 4.1.2
cannot have, so the request is impossible on that platform.

## Large-scale test: the 1,000 packages of REBEL 1.0

The random sample of 1,000 CRAN packages from the REBEL 1.0 test harness
(`cran_packages_sampled.txt`), on Ubuntu 24.04 with the distribution's R 4.3.3
(CRAN snapshot 2026-12-01). Every root and its whole tree (2,538 R packages,
16 waves) is installed from source in one long-lived container, 4 packages in
parallel; a failed package skips everything that depends on it.

| | packages that install (out of 1,000) |
|---|---|
| bare `install.packages()`, same image, same CRAN, Bioconductor 3.18 | 400 (40.0%) |
| REBEL 2.0 prototype, after the first full pass | 906 (90.6%) |
| REBEL 2.0 prototype, after two triage rounds | **984 (98.4%)** |

The REBEL 1.0 harness figures (67.2% bare, 75.6% REBEL 1.0) are not used:
they came from another image, R version, date and installer, so they are not
comparable. The bare baseline is re-run under exactly the conditions above:
the same baseline image (Ubuntu 24.04 + apt R, nothing else), current CRAN +
Bioconductor 3.18, one root at a time in one shared container, no system
packages added, success = the package loads.

Why the 600 bare failures fail (classified from the logs):

| cause | roots |
|---|---|
| a recommended package (mostly Matrix, MASS) in its current version needs R ≥ 4.4 | 341 |
| missing system library or tool (no apt packages added) | 175 |
| the package itself is not available for R 4.3.3 | 72 |
| another dependency needs a newer R | 11 |
| other | 1 |

So on a stock distribution R, more than half of the bare failures are the
"current CRAN assumes current R" problem that the resolver solves, and most of
the rest are the system requirements the DB records.

Before any build, the resolver finds 998 of the 1,000 solvable with R 4.3.3:
`rmsb` needs a newer R in every version. `datanugget` was impossible too,
until the resolver learned to step back a blocker: now `datanugget` 1.4.0
resolves, but it has not been built yet.

**What the triage was** (two rounds, every decision recorded in the database):

* 40 missing system libraries or tools, e.g. `libudunits2-dev` (units) and
  `libharfbuzz-dev libfribidi-dev` (textshaping). Those two alone blocked 62
  roots. One fix often unblocks dozens of packages.
* Constraints CRAN does not declare, learned from the failure log:
  * `Deriv` 4.3.0, `GenSA` 1.1.15 and `pbdMPI` 0.5-5 use C API of a newer R
    (`R_getVarEx` comes from R 4.5). The resolver then picks older versions
    on its own.
  * `epitools`: the archive's oldest version, 0.09, compares as *newer* than
    0.5-10.1, the same way R compares versions. It has no NAMESPACE, so it
    cannot install on any R ≥ 2.14. Once this is learned, 0.5-10.1 is chosen.
  * Six packages (DSSP, RLumModel, sdpdth, covTestR, LassoGEE, CoOL) force
    C++11, which RcppArmadillo 15 no longer supports, so they need
    `RcppArmadillo < 15`.
* **A real group incompatibility.** Other roots of the sample *require*
  RcppArmadillo ≥ 15.0.2-2. Those six (plus `sandbox`, which needs
  RLumModel) cannot live in the same environment as the rest. Each works on
  its own with RcppArmadillo 14.6.3. They were built in a separate container:
  7/7.
* **Hidden requirements exposed by the separate container.** rJava also needs
  `libtirpc-dev`, and sf needs `libgdal-dev`. Both had worked in the big
  container only because another package had already installed those
  libraries. This is why every claim has to be confirmed by isolation or a
  clean group build.

**The 14 roots that still fail**, by cause:

| cause | roots |
|---|---|
| system tool too old on Ubuntu 24.04: rjags 4-17 needs JAGS 5 (Ubuntu ships 4.3.2); salso and clarabel need a newer Rust | lcra, NCC, BayesianMediationA, SAME, batchmix, aramappings |
| downloads during the build (MPCR clones BLAS with git, arcgisutils fetches Rust crates) | MPCR, arcpbf |
| needs a display to load (Tcl/Tk, Java AWT): install-time load check fails, one hangs | iplots, cncaGUI, loon.ggplot |
| not yet investigated (Stan model syntax, an undeclared newer dependency, compiler error) | oncomsm, ggaligner (treeio), EasyMx (OpenMx) |

The first group points to a missing feature: learned constraints must cover
*system* tools (rustc, JAGS), not only R and R packages. Then the resolver
can step back `rjags` to 4-16 the same way it steps back for R. The second
group cannot be built offline as packaged; it needs vendoring or exclusion.
The third needs a virtual display (`xvfb-run`) in the test harness.

**Time.** About 6 hours of wall clock for the 2,538 packages on 4 parallel
jobs. That includes two machine restarts (resumed without losing work) and
one package hanging for 70 minutes. After the hang, the harness got a
per-package timeout. Triage took about an hour of looking at logs per round,
and failures clustered heavily.

## What the database holds after the milestone

* every package version visible from each platform (CRAN snapshot + Bioc
  release) with its declared dependencies, plus archived versions read on
  demand;
* for each verified build: the complete manifest (every apt and R package
  with exact version) and the Dockerfile that produced it;
* per R package and platform: build requirements (shown by a failure fixed
  by adding the apt package) and run-time requirements (ELF `NEEDED` of its
  shared objects → owning apt package), e.g. `curl → libcurl4t64`,
  `Rsamtools → zlib1g, libbz2-1.0, liblzma5, libcurl4t64`, `stringi → libicu74`;
* the triage log of every failure and its fix.

## Feasibility

### What worked better than expected

* **Determinism.** Same database + same request = same plan, in Python and
  in the browser (verified identical on both platforms).
* **Version search from metadata** solves the most common real-world failure
  without touching R, and agrees with the distribution's own choices.
* **Few system-dependency failures** for this request: `r-base-dev` already
  brings many headers; the two missing ones were found exactly by a file
  lookup in Ubuntu's `Contents` index (no guessing).
* **Build cost is moderate when packages are built in dependency order**
  inside one container: 111 packages in ~13 minutes on 4 cores.

### Where the real effort is

1. **Full scan cost.** REBEL 1.0 needed ~2 weeks for 1,000 packages because
   every test reinstalled the whole dependency tree in a fresh container.
   Measured here on 4 cores: a group build of 111 packages (70 compiled) takes
   ~12.5 min, i.e. ~27 core-seconds per package; the isolation pass adds
   ~8 min for 111 packages because dependencies are reused pre-compiled.
   Only 22% of CRAN needs compilation (63% in this tree), so ~20 core-seconds
   per package is a reasonable average: all of CRAN ≈ 150 core-hours for the
   group build + ~100 for isolation, per platform. That is ~2.5 days on a
   4-core machine, or ~8 hours on 32 cores; two Ubuntu releases × two
   architectures fit in a few days on the machines planned in the budget.
   Failed packages and re-tests add to this. *To be confirmed by a real full
   run.*
2. **Attribution of build requirements.** Solved in the prototype by the
   isolation pass (see above); it roughly doubles compile time.
3. **Triage.** In the large-scale run 9% of the roots failed before any triage. Failures
   cluster: one missing library explains many packages, and missing
   headers / pkg-config modules / programs map deterministically to apt
   packages through the distribution file index. What remains (configure
   scripts with custom checks, network access during build, broken
   packages) needs an agent or a person; their proposals only count once a
   test passes.
4. **Undeclared incompatibilities.** CRAN constraints are lower bounds. An
   older package can break with a newer dependency without saying so; only
   group builds reveal it. Groups are tested on demand (when someone asks)
   and cached, not enumerated.
5. **Keeping it alive.** Re-scan only what changed between CRAN snapshots;
   offline bundles keep old recipes buildable without any mirror; Bioconductor
   is frozen per release, which helps.
6. **Storage.** One offline bundle for Seurat + Signac is ~300 MB. Storing
   `.deb` files and R tarballs once, by content hash, instead of per recipe,
   keeps a full-CRAN archive in the tens of GB per platform (R sources ≈ 1 MB
   on average), within reach of Zenodo records split per platform.

### Alternatives considered

| Option | Verdict |
|---|---|
| Ship the image tarball | Reproducible, but opaque and does not help anyone *build* a new environment. Complementary, not a replacement. |
| r2u / Posit binaries | Fast, apt-resolved; tied to CRAN's own (latest) R builds, not to "the R your distribution ships". Useful as a source of binaries later. |
| conda-forge / pixi | One solver for R + system libraries, but incomplete Bioconductor coverage and the stability issues noted in the proposal. |
| Nix / Guix | Fully deterministic trees down to libc — the closest to the vision — but a different ecosystem from the Ubuntu + Docker setups users actually run. |

### System packages: names and versions over time

R and Bioconductor keep every version online, under stable names. apt does not:

* **Versions disappear.** Ubuntu mirrors keep only the latest version of each
  package; `libssl-dev 3.0.2-0ubuntu1.30` will not be downloadable from them
  next year. This is the bigger risk for rebuilding old recipes.
* **Names change between releases** (never within one): `libcurl4` →
  `libcurl4t64` (64-bit `time_t` transition), `libicu70` → `libicu74`.

Planned answers, in order of importance:

1. **Dated apt snapshots** — `snapshot.ubuntu.com` (official; Debian has had
   `snapshot.debian.org` since 2005) serves the whole archive as it was at
   any timestamp: `apt-get update --snapshot 20261201T000000Z`. Same role as
   the dated CRAN snapshot. *Not tested yet: the host is not reachable from
   the environment used for this prototype.*
2. **Requirements stored as files** (`file_requirement` table): what a
   package really needs is `curl/curl.h` and `libcurl.so.4`, not a package
   name. Files are stable across releases; the apt name on each release is a
   lookup in that release's `Contents` index. Sonames are recorded from every
   verified build, headers / pkg-config modules / programs from every fixed
   failure.
3. **Ship the `.deb` files** in the bundle for fully offline archives (the
   CREDO approach), when needed.

### Open questions for the real implementation

* Per-package licence data (already captured from `DESCRIPTION`, not yet
  analysed).
* Python (PyPI) with the same model; the first prototype iteration had a
  PyPI scanner.
* arm64 runs (needs the second machine).
* Database release format and cadence (Zenodo).
* Constraints on system tools (Rust, JAGS, Java) in `learned_constraint`;
  packages that download during build; GUI packages that need a display.
