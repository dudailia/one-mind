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
- **Skeptic phase-4 review → more post-hoc exploratory analyses** (none changes a verdict; all labelled exploratory).
  *Superseded numbers:* the values in this item and the one before it come from the pre-fix runs (e2-main, e2-loo,
  e2-replay, e2-diag, e1-subsets) and are kept as a record. On the fixed runs (`-fix`, see "Post-lock engine bug"
  below): P40 removal 0.113 → 0.023, P − C −0.000 [−0.003, 0.003]; other removals median 0.116 (range 0.066–0.153);
  5-step median P − C +0.021 [0.004, 0.042]; window mean −0.002 [−0.003, −0.001]; median steps above 5%: 0; peak in the
  shock period in 44 of 50 seeds; the median seed is 5022, whose peak bid is P28's, and P40 owns the peak bid in 35 of
  50 seeds (`e2-peaks-fix`); activity thresholds: 5% 0.708 vs 0.486, 20% 0.621 vs 0.543 (14%), 50% 0.584 vs 0.636 (69%).
  The quoted, current numbers are in `results/aggregate/tables.md`.
  - `scripts/e2_robustness.py` (run e2-loo): leave-one-out over every bot of P, C, N (capacity kept at the full-pool
    rule; a drop-nothing job reproduces e2-main exactly) and spike-robust dislocation measures. Removing **P40** (1970s exchange floor
    specialist) alone brings P's mean max deviation from 0.165 to 0.026 (C: 0.023); P − C becomes +0.003
    [0.0001, 0.0067]. No other single removal comes close (median over the other 39: 0.135; range 0.051–0.196, the
    max measure is path-sensitive). Spike-robust measures shrink P − C: max of the 5-step rolling median +0.039
    [0.018, 0.065]; mean deviation over the window −0.001 [−0.002, 0.000]. Median steps above 5% per P seed: 1. The P
    peak falls inside the 100-step shock period in 49 of 50 seeds.
  - Mechanism (from `scripts/e2_replay.py`, run e2-replay, with order owners): when the shock empties the bid side,
    P40's deep "stabilizing" bids, spaced by its own volatility estimate, become the best bid, so the mid jumps down for
    about a step. In the typical seed (5012, median P max deviation) the only bids at the peak are P40's 1-share bids at
    78.05 and 67.25. **The earlier "synchronized stop-loss exits" reading (seed 5000, step 1700) was wrong as a general
    mechanism**: that seed is atypical, and at its peak the bids swept to are also P40's.
  - The mid-fallback rule also hides distress in C: C markets have no bid on 75 of 1000 window steps per seed on
    average and fill 1572 of 2000 shock shares; those steps score as calm.
  - `scripts/e1_subsets.py` (run e1-subsets): P's diversity advantage over size-matched C subsets holds at activity
    thresholds of 0–5% of bins, weakens at 20% (16% of C subsets reach P), and is no longer detected at 50% (6 P bots; 69% reach P).
- **Stretch (exploratory) — PF model pool retired (D10).** The planned Fable model pool (D9) requested
  `claude-fable-5-2`, but all three calls made (86, 87, 94) were served by `claude-opus-5-5` according to the CLI's own
  `modelUsage` field. PF was stopped after 3 bots; those bots are kept in the log and excluded from the model comparison.
  The 17 unused calls are not reallocated. No primary result is affected.
- **Stretch (exploratory) — sensitivity (run `sensitivity`, `scripts/sensitivity.py`).** E1 across five tape regimes
  (10 tapes each) and E2 across 3 market sizes × 3 shock sizes (20 seeds each), plus P without P40. Post-hoc, not
  pre-registered; reported in `results/sensitivity/` (pre-fix engine; superseded by `sensitivity-fix` and
  `sensitivity-twin`, see "Stretch phase") and `docs/paper.md` §5.5.

## Post-lock engine bug: sandbox import (found 2026-12-16 ~10:40 UTC by the test engineer; fixed, primary runs re-run)
- **Bug.** Some ndarray methods (`.max() .min() .mean() .std() .var() .prod() .any() .all() .clip()`) make numpy's C
  code lazily import `numpy._core._methods` through the calling frame's builtins, i.e. through the bot's restricted
  `__import__`, which rejected it. In a fresh process these methods therefore raised `SandboxViolation` inside bot code
  until non-sandboxed code had called them once; after that numpy's cache made them work. Bot behavior depended on
  process history.
- **Effect on e1-main / e2-main.** Two persona bots wrap their logic in `except Exception: return []` and so went silent
  without any counted exception: **P04** (`pr.max() - pr.min()`) and **P35** (`.mean()`/`.std()`). In e2-main, P04
  traded only its step-0 order and P35 nothing in every P run. In e1-main, P35 traded nothing on all 30 tapes, and P04 was
  silent on tapes 1000–1006 (the first job of each of the 7 spawn workers, before the cache warmed) and active on the
  rest. No N or C bot was affected. e1-rerun / e2-rerun matched byte for byte only because job scheduling repeated.
- **Why not caught earlier.** The determinism tests ran within one process, where the cache state is constant. The bug
  raised no engine exception, so the exclusions rule never fired.
- **Fix** (`onemind/sandbox.py`, `_safe_import`): imports of `numpy.*` submodules (reachable only from numpy's own C
  code; the static check still rejects every import except `math`/`numpy` and every dunder name) are performed for
  real, and the caller still gets only the safe numpy namespace. Regression test:
  `tests/test_sandbox_runtime.py::test_bot_behaviour_does_not_depend_on_numpy_warmup` (fails before the fix, passes
  after); `test_ndarray_methods_work_in_a_fresh_interpreter` now passes.
- **Decision (lead, owner asleep; simpler defensible option).** The pre-registered exclusions rule says an engine bug is
  fixed, the full experiment re-run with the same settings, and the fix recorded here. This bug did not raise, but it is
  an engine bug that changed what the locked bots did, so we apply the same rule: **e1-fix and e2-fix (same configs,
  seeds and bots, fixed engine) are the primary results from now on.** e1-main / e2-main are kept, unedited, and their
  numbers are reported next to the re-runs, so the change is visible. e1-fix-rerun / e2-fix-rerun repeat the runs with
  a different worker count to show that results no longer depend on scheduling. Every exploratory analysis built on
  e1-main / e2-main (e2-diag, e2-loo, e2-replay, e1-subsets, sensitivity, E3, site data) is re-run on the fixed runs.

## Stretch phase (exploratory / replication; none of it changes a pre-registered verdict)
- **Stretch pools generated and run** (Phase 7, call cap raised to 250 by the owner for the stretch only, D3): P2 (40,
  replication), PS (Sonnet, 20), PH (Haiku, 20), A1/A2/A3 (prompt ablations, 20 each). 228 of 250 calls used in total
  (82 primary + 146 stretch). All 140 kept stretch bots are valid and byte-identical to the raw output
  (`scripts/verify_bots.py`, now covering every generated pool); all are valid under the final sandbox
  (`scripts/revalidate.py`). Runs `e1-stretch`, `e2-stretch` (same configuration, tapes and seeds as the primary runs),
  analysis `stretch` (`scripts/analyze_stretch.py`). PF (3 bots, requested Fable, served Opus, D10) was not run.
- **Sensitivity re-run on the fixed engine** (`sensitivity-fix`) supersedes `sensitivity`, which ran on the buggy
  sandbox. Both are kept; only `sensitivity-fix` is quoted.
- **Market mixer: first grid superseded.** The first grid (run `mixer`, fixed engine) produced mids of 4 to 50,000 times
  F in 11 P runs, all with P40. Tracing one run (seed 5007, 20% AI) showed P40 with sell orders resting at about 60 and
  90 times F; once the other orders on one side were gone, one of them became the best quote, and the background market
  maker, which quotes around the mid, followed. In 8 of those 11 runs the runaway began before the shock, and it also
  occurred in the same seed without a shock. `scripts/mixer.py` now also runs each seed's no-shock twin, records the
  pre-shock max, and flags runs whose |mid − F|/F exceeds 0.5 before the shock or in the twin ("runaway"). The re-run
  (`mixer-twin`) is the one quoted; site and tables report medians and runaway counts and means without runaway runs.
  The primary E2 runs were checked with the same test: no P, C, N or background-only market exceeded 0.5 before the
  shock or in its twin (one P market, seed 5041, exceeded it after the shock: 0.506). The 0.5 threshold was chosen after
  seeing the first grid. The same shock-independent runaway also occurred in 2 of 50 markets of the A1 ablation pool
  (seeds 5044 before the shock, 5005 in the twin), which contains no P40; so it is a property of the mid-following
  market maker plus far-away resting orders, not of P40 alone. This was missed in the first write-up (Phase 13 skeptic,
  M1) and corrected.
- **Peak owners** (`scripts/e2_peak_owners.py`, run `e2-peaks-fix`, added after the fixed runs): the owner of the best
  bid at each P seed's peak. It was added because the median-seed replay of the fixed run (seed 5022) showed P28's bid,
  not P40's, at the peak, and a single seed could not say which bot drives the mean. P40 owns it in 35 of 50 seeds
  (88.7% of the summed max deviation).
- **Stretch E2 medians and runaway seeds** were added to `scripts/analyze_stretch.py` after its first output showed an
  A1 mean of 0.232 with a CI reaching 0.62: one seed (5003), in which the A1 market's mid reached about 11 times F after
  the shock. Without it the A1 mean is 0.028.
- **Phase 13 skeptic corrections** (`reviews/phase-13.md`): "did not replicate" for P2's E2 replaced by "the large
  effect did not recur" (P2 − C +0.003 [0.001, 0.006], which the locked sign rule would still call "supported");
  docs now say the re-run *extends* the exclusions rule (which covers engine errors) rather than follows it; A1's two
  shock-independent runaways reported; 20-bot pools' E2 no longer compared with the 40-bot C; `sensitivity.py` gained
  no-shock twins and runaway counts (run `sensitivity-twin`; same means as `sensitivity-fix`). In the small market 5
  of 20 P seeds run away before the shock or in the twin, and P without P40, C, N and background-only never exceed 0.5.

## Pre-posting robustness check (2026-12-16, after all other results; exploratory, post-hoc)
- **Activity filters and activity-weighted N_eff** (`scripts/e1_activity.py`, run `e1-activity`), requested by the
  owner before posting. Not pre-registered; does not change H1/H2. The weighting (N_eff_w = 1 / Σ w_i w_j C_ij², w =
  each bot's share of its pool's trade-steps, with a traded-volume variant) and the thresholds (bottom 25% per pool;
  10, 50, 100 trade-steps per tape) were chosen before looking at their output, after seeing the activity
  distributions (P median 64.4 trade-steps per tape, N 4001.9). Result: the per-bot gap (N_eff/n) survives every
  filter, but the activity-weighted persona count is 5.4 (N 3.6, C 6.7), so the persona-vs-neutral gap shrinks from
  27.9 vs 3.6 to 5.4 vs 3.6, and weighted P falls below C (P − C −1.4 [−1.7, −1.2]).
- **Headline copy changed in response.** The README, the site hero and the three LinkedIn variants now lead with the
  neutral-prompt finding, give the activity-weighted counts next to the pre-registered ones, and describe H3 as driven by
  one bot (P40) and a weakness of this simulator (a single resting order can set the best bid, and the mid and the
  background market maker follow it). `scripts/check_numbers.py` checks that every number in that copy is in
  `results/aggregate/tables.md`. The 6.7 for C was first written as 6.8, a double rounding of the 6.75 printed in
  tables.md (true value 6.7498); tables.md now prints these values to 4 decimals.
