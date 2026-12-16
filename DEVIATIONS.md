# Deviations and disclosures

Anything that departs from `PREREGISTRATION.md`, or that a reader should know about the order in which things were done.

## Before the pre-registration lock
- **2026-12-16, engine development (Phase 1/2).** While sanity-checking the open-loop replay and the N_eff code, the
  lead computed pool C's N_eff on a single 3000-step test tape (seed 101): normalized N_eff 0.49 / 0.34 / 0.17 at bin
  sizes 1 / 10 / 50 steps. Pool C had already been committed (commit 7bac260), so its bots could not be tuned on this.
  The pre-registered bin size (10 steps) was chosen after seeing these three numbers; the reason for choosing it is
  statistical (enough bins per bot for an unbiased participation ratio; a 10-step bin absorbs one-step timing noise),
  and the paper reports bin sizes 1 and 50 as sensitivity analyses. No behavior of pools P or N was looked at before the lock.
  From this point on, runner scripts were tested only on throwaway dummy bots until the lock.
- **Order of commits around generation (skeptic phase-2 m12).** The smoke call (call 1, 05:55:20 UTC) ran about 1.5
  minutes before the prompt templates were committed (commit 894e96e, 05:56:57 UTC); its logged prompt hash matches the
  committed template. The first P/N call ran 2 s after that commit. Pool C was committed at 05:58:14 UTC (commit
  7bac260), about a minute after P/N generation had started: "written before generation" is not supported by commit times;
  what holds is that C was committed before any behavioral data of any pool existed.
- **Generator ran older code (skeptic phase-2 m12).** The generation process was started at commit 894e96e and kept
  running while the sandbox (D7) and `scripts/generate.py` (stretch pool definitions, no change to core P/N prompts,
  verified by sha256) were changed. It therefore validated with the older sandbox; every bot was re-validated under the
  final sandbox (`scripts/revalidate.py`): 120/120 valid, no status change.
- **Decision rules sharpened before the lock (skeptic phase-2 M1, M2).** In the draft, H2 counted "CI includes 0" as
  support; that would report an uninformative result as a finding. Before any P/N behavior was seen, all tests got
  three-way outcome labels, H2 an equivalence margin of 0.05 in N_eff/n, Bonferroni CIs were added as a reported
  robustness line, and a binding "Primary analysis" section (run IDs, guards on config/tree/seeds, determinism re-runs)
  was added. Also added before the lock: a "drop mostly-disabled bots" sensitivity, explicit resample counts and seeds for
  the secondary analyses, an `__init__` time budget in E1 (E2 already had one), init-timeouts counted instead of
  crashing, and in E2 bots whose `__init__` fails kept as zero columns (as in E1).
- **Second pre-lock round (skeptic phase-2 re-check R1–R7).** Before the lock: the analysis now refuses to run on a
  primary run ID unless the binding files are clean and identical to the run's commit, and records the analysis commit;
  the runners refuse to start a primary run unless the pre-registration reads LOCKED and binding files are clean, never
  overwrite a primary run, and record tree state at start and end; `ci()` returns NaN instead of crashing on an all-NaN
  bootstrap; timeouts/exceptions/init failures are counted per pool; `scripts/compare_runs.py` defines the determinism
  comparison. The test suite also found an engine bug fixed before the lock: a limit price so large that its tick value
  overflows (e.g. 1e306) raised OverflowError instead of being dropped as an invalid order. No validated bot sends such
  prices (re-validation unchanged, 120/120).

## After the pre-registration lock (commit 0a1b797)
- **Primary runs** e1-main and e2-main ran exactly as pre-registered (all guards passed; code commit b598368). The
  determinism re-runs e1-rerun and e2-rerun are identical to the primary runs on every compared file
  (`results/determinism/compare_e1.json`, `compare_e2.json`). No deviation.
- **E3 (exploratory) bug fix, non-binding code.** `scripts/analyze_e3.py` crashed on a bin/return length mismatch in the
  trend feature; fixed so that the position change in bin k is correlated with the return over bin k−1. E3 was not
  pre-registered beyond being labelled exploratory.
- **Post-hoc exploratory E2 diagnostics** (`scripts/e2_diagnostics.py`, run e2-diag), added after seeing the E2 result
  because the pre-registered mid understates dislocation when one book side is empty (C had more such steps). Findings:
  the peak always falls on a two-sided step (two-sided-only measure = primary measure for every pool); P − C stays
  positive with the 95% CI above 0 under all alternative price measures, but its size depends on the measure (mid +0.142,
  per-step VWAP +0.060, last trade +0.413). These diagnostics do not change H3/H3b; they qualify their magnitude.

