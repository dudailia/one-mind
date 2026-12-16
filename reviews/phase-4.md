# Phase 4 review (skeptic) — E1, E2, E3, aggregate

Reviewer: skeptic subagent, 2026-12-16. All checks were read-only. Reviewer scripts are in the session scratchpad
(`/private/tmp/claude-501/s/434676776399/scratchpad/`: `hashcheck.py`, `e1chk.py`, `e1sub.py`, `e1pin.py`, `e1warm.py`,
`e2chk.py`, `e2robust.py`, `e2peak.py`, `e2loo.py`). Nothing was written to `results/`. The E2 counterfactuals ran in
memory with `run_e2.build_market`/`Market` and the e2-main config. The sanity arm (nothing dropped) reproduces the
e2-main per-seed max_dev exactly (max abs diff 0.0).

## What holds (verified)
- **Ordering.** Lock commit 0a1b797 at 07:47:46Z, hash commit b598368 at 07:47:55Z. e1-main was created 07:49:46Z with
  elapsed 106.7 s, so it started at about 07:48:00Z, after the lock. e2-main ran at 07:54Z. Both have `git_commit`
  b598368 and are clean at start and end. `primary_check.primary = true` in both summaries, with analysis commit = run commit.
- **Bots.** My own independent extractor (regex over `result` in the raw stdout JSON, not `onemind.validate.extract_code`)
  finds 80/80 P/N bot files byte-identical to a code block in the raw output of their valid attempt. `modelUsage` is
  `claude-opus-5-5` only, in all 80. `scripts/verify_bots.py` also passes (sha 12bcdedc…, matching PROGRESS).
- **Artifacts.** `MANIFEST.sha256` verifies for e1-main and e2-main. `results/determinism/compare_e{1,2}.json` are all
  identical.
- **Pairing and shared inputs.** The fundamental paths are identical across P/C/N/none for every seed. Tapes and seeds are
  shared, and limits are equal (n_valid = 40 in every pool, so 100 / 10 per bot). There were no timeouts, exceptions,
  init failures or clipped/invalid orders in any pool.
- **Numbers.** Every number in PROGRESS.md lines 109–117 and in `results/aggregate/tables.md` matches
  `e1_summary.json` / `e2_summary.json` to the rounding shown. Run IDs are present. Pre-registered sensitivities are
  labelled as such. E3 and e2-diag are labelled exploratory / post-hoc. No post-hoc number is presented as a verdict.

The four pre-registered verdicts stand as computed. The problems are in **interpretation and mechanism**, and one of
them is large.

## Findings

### M1 (major): H3/H3b is driven almost entirely by one generated bot, P40, and by the mid-price rule. The stated mechanism is wrong.
- Where: PROGRESS.md:121–123 ("thin P books + synchronized stop-loss exits of a few high-risk short-horizon personas (e.g.
  seed 5000 step 1700: P02, P07, P08 …)"), DEVIATIONS.md:45–49, and site/src/copy.ts:328 ("markets of persona bots
  crashed harder"; uncommitted designer edit).
- **Evidence 1: leave-one-out** (`e2loo.py`; capacity kept at the n = 40 rule, the removed bot is replaced by an inert
  slot; 50 seeds; paired bootstrap 10,000, seed 13):

  | P pool | mean max dev | P − C | 95% CI |
  |---|---|---|---|
  | as run (sanity) | 0.1646 | +0.142 | [0.097, 0.191] |
  | without P40 | **0.0264** | **+0.0034** | **[0.0001, 0.0067]** |
  | without P01 | 0.149 | +0.126 | [0.085, 0.172] |
  | without P39 | 0.139 | +0.116 | [0.075, 0.162] |

  Removing one of 40 bots removes 98% of the H3 effect.
- **Evidence 2: what happens at the peak** (`e2peak.py`). P40 is the "1970s NYSE specialist". It lays depth bids at
  2/4/7 × `vol` below its quote, where `vol` = std of recent trade-price changes (bots/P/P40.py, the `depth_levels` block
  near the end of `_quote`). When the shock empties the bid side, P40's deep bids become the best bid. Market sells
  (from the shock seller and P05) then print against them far below F, which inflates `vol`, which pushes the ladder deeper.
  - Seed 5017, step 1597: best ask 71.94, best bid 6.33 (one P40 share), so mid 39.13 with F = 98.74 → dev 0.604.
    Trades printed at 6.33–49.89.
  - Seed 5022, step 1527: bid side empty except P40's bid at 15.25 → mid 47.80, F 100.70.
  - The next step the mid snaps back (71.94, 80.31).
- **Evidence 3: the spike lasts one step** (`e2chk.py`, `e2robust.py`, from saved e2-main mids):
  - Peak timing: 49/50 P peaks fall during the shock itself (steps 1500–1599). The median number of steps with dev > 5%
    in a P market is **1**.
  - Seed 5000's peak is at step 1705 and is the *atypical* case, so it is not a fair illustration of the mechanism.
  - A spike-robust measure shrinks P − C by 4–6×. All CIs below are paired bootstraps, 10,000 resamples:

    | measure | P − C | 95% CI |
    |---|---|---|
    | max of 3-step rolling median of \|mid−F\|/F | +0.066 | [0.034, 0.104] |
    | max of 5-step rolling median | +0.039 | [0.018, 0.065] |
    | max of 11-step rolling median | +0.027 | [0.010, 0.047] |
    | 99th percentile over the window | +0.025 | [0.009, 0.044] |

  - Time-averaged |mid−F|/F over the window: P 0.0051, C 0.0062, N 0.0116, so P − C = −0.0011 [−0.0021, 0.0001].
    On average over the post-shock window, P markets are **not** further from F than C markets.
- **Evidence 4: C's distress is invisible to the metric.** In C markets the bid side is empty on 75.4 of 1000 window
  steps on average (P 11.8, none 30.9, N 0; from e2-diag), and C fills only 1572 of 2000 shock shares (none 1873,
  P 1856, N 2000).
  - On a no-bid step the mid falls back to the best ask, and the unfilled market sells are dropped.
  - So C "absorbs" the shock partly by having no bid. The pre-registered metric scores that as calm.
  - The diagnostic "peak always on a two-sided step" does not address this. It only says that the max is not taken on a
    one-sided step.
- **Fix.**
  1. Keep the H3/H3b labels exactly as computed. They are pre-registered and correct under the rule.
  2. Add a committed, labelled exploratory script (run ID such as `e2-loo`) that reproduces the leave-one-out table
     (ideally all 40 P bots, plus C/N leave-one-out for symmetry) and the rolling-median / time-average measures. Put
     those numbers in tables.md under "exploratory, post-hoc".
  3. Rewrite the mechanism text in PROGRESS.md:121–123 and DEVIATIONS.md (post-lock entry) around P40's
     volatility-scaled deep bid ladder, the empty bid side, and the mid rule. Drop or demote the "synchronized stop-loss"
     story; the evidence does not show that it drives the effect.
  4. Report no-bid steps and shock fill per pool next to H3 everywhere.
  5. Replace the site copy "crashed harder" with something like: "the price briefly (typically for one step) printed
     far below value, driven by one bot's deep quotes".

### M2 (major, write-up): the H1 "opposite" result depends on sparse and once-only bots. Among regularly trading bots, P is not more diverse than C.
- Where: PROGRESS.md:111–114 and anything downstream that says "persona bots are more diverse than classic designs".
- **Evidence: activity thresholds** (`e1chk.py`, `e1sub.py`; exploratory). P's median bot is active in 5.2% of bins;
  C's median bot in 45%.

  | activity ≥ | P n | P N_eff/n | C n | C N_eff/n | C subsets of P's size: median [2.5–97.5%] | share of C subsets ≥ P |
  |---|---|---|---|---|---|---|
  | 5% | 20 | 0.710 | 35 | 0.340 | 0.48 [0.37, 0.59] | 0% |
  | 20% | 11 | 0.625 | 27 | 0.302 | 0.54 [0.39, 0.70] | 12% |
  | 50% | 6 | 0.589 | 19 | 0.303 | 0.62 [0.43, 0.81] | 63% |

  N_eff/n rises mechanically as n falls, so the raw C N_eff/n is not the fair comparison; the size-matched C subsets are.
  Against those, the P advantage is clear at 5%, weak at 20%, and gone at 50%.
- **Once-only and pinned bots.**
  - 9 P bots hold more than 50% of their behavior variance in the first 500 steps of each tape: P05, P08, P18, P22, P23,
    P25, P27, P30, P33. Most of them buy to +100 in the first steps and hold. 9 P bots are pinned at |pos| = 100 for
    more than 50% of steps.
  - Dropping the warm-up does not lower P (0.786 after dropping the first 500 steps), and dropping the pinned bots
    raises it (0.811). So this is not an inflation bug. But "diversity" here largely means "bots that trade rarely or
    once, at different times".
- **The hidden twin is a start-of-tape artifact.** P25 × P33 (corr 0.983) means both buy to +100 in the first 10-step
  bin of every tape. P33 has zero variance after bin 0, and 82% of P25's absolute change sits in bin 0. "Different
  code, same behavior" (PROGRESS.md:125) is literally true but misleading; say what the behavior is.
- **C's construction.** Within-family correlation is low for 7 of the 8 C families (0.03–0.29; MMK 0.91). C's low
  N_eff/n therefore comes from cross-family structure (trend vs contrarian), which the participation ratio folds
  together, as the prereg already warns.
- **Fix.** Add the threshold table above (from a committed exploratory script with a run ID) next to H1. In the
  write-up, describe P's diversity as "heterogeneous activity levels and timing", not "many independent active minds".

### M3 (major, write-up): N's collapse is mostly an open-loop artifact in magnitude, though not in direction.
- Where: PROGRESS.md:112–114 ("the neutral prompt collapses", "passive share 0.995").
- **Evidence** (closed loop, e2-main `closed_loop_neff`):
  - N mean pairwise correlation is 0.076 closed-loop vs 0.490 open-loop. N_eff is 6.4 vs 3.6, and N_eff/n is 0.160
    [0.155, 0.167].
  - N's passive share is 0.53 closed-loop, not 0.995. The 0.995 is a shadow-fill number: every N quoter is filled by
    the same arrival, with no competition. In E1, N maker volume is 54.2M shares vs P 4.3M.
  - H2's direction survives closed-loop: P − N = +0.452 [0.439, 0.462].
- **Fix.** Every place that quotes N_eff = 3.6 or passive share 0.995 must quote the closed-loop 6.4 / 0.160 / 0.53
  beside it and explain the shadow-fill mechanism. "Collapse to 3.6 minds" alone overstates it.

### m1 (minor): the CIs look absurdly tight and must carry their scope everywhere.
- Example: H1 CI [−0.389, −0.375].
- The bootstrap is over tapes and seeds, with fixed bots (prereg "Scope of inference"). Re-drawing 40 bots would plausibly
  move N_eff/n by far more than 0.01: one bot (P40) moves the H3 mean from 0.026 to 0.165.
- **Fix.** Next to every CI, state "conditional on these 40 bots". Treat Phase 7's P2 replication as the real
  uncertainty check.

### m2 (minor): E2 capacity is fair as pre-registered.
- P's 4 zero-variance E1 bots (P10, P28, P29, P35) still hold 100 capacity each in E2, so P deploys at most about 3600
  of 4000. That biases against H3, not for it.
- **Fix.** None needed beyond one sentence.

### m3 (minor): the recovery-time table needs a caption.
- Where: tables.md, E2 table.
- N has 16 of 50 runs censored at 1000, so its mean (441) is driven by the censoring cap.
- **Fix.** Add "censored at 1000" to the table caption.

### m4 (minor): tables.md does not show the e2-diag numbers that PROGRESS quotes.
- PROGRESS quotes the mid / VWAP / last-trade measures, but tables.md only lists E3 items, without the e2-diag run ID.
- **Fix.** Add an "Exploratory (post-hoc), run e2-diag" block to tables.md, so every prose number traces to
  `aggregate.py` output.

### m5 (minor): the "last trade" measure is meaningless here.
- Last-trade P − C = +0.413 comes from single 1-share prints against P40's stink bids (e.g. 6.33 vs F 98.7).
- **Fix.** Do not headline it.

### m6 (minor): uncommitted site edits make claims the evidence does not support.
- `git status` shows 7 site files modified and uncommitted (designer iteration 2), including copy.ts:182 ("spread out …
  behaved like N independent minds") and :328 ("crashed harder").
- **Fix.** Gate both behind the M1/M2 qualifiers before the site is committed.

### Docs
README and paper results are still placeholders (paper.md:10, :79), and limitations.md does not contradict the results.
That is fine for now.

## What the write-up MUST say to be honest
1. **H1.** "Opposite in this simulator: persona bots' N_eff/n 0.750 vs classic 0.365 (CI conditional on these bots).
   Much of the gap comes from persona bots that trade rarely or once. Among bots active in ≥ 50% of bins (6 P bots),
   P is not more diverse than size-matched C subsets." Pool C is 8 designs × 5 parameters, coded by the author.
2. **H2.** "Contradicted: personas added diversity relative to a neutral prompt." The neutral pool is near-uniformly
   passive quoting. Its open-loop N_eff of 3.6 is inflated by the shadow-fill model; closed-loop it is 6.4 of 40
   (0.160). Both framings differ, not just the card.
3. **H3/H3b.** "Supported on both, as pre-registered. Exploratory, post-hoc analysis shows the effect is almost entirely
   one bot (P40, a 'specialist' persona) whose volatility-scaled deep bids become the best bid when the shock empties the
   book.
   - Without it, P − C is +0.003 [0.000, 0.007].
   - The dislocation is typically one step long.
   - The time-averaged deviation is not larger for P.
   - C markets instead lose their bid side for ~75 steps and fill 21% less of the shock, which the pre-registered metric
     does not register."

   This must be led with as prominently as the "supported" label. It is a finding about fragility to a single bot's
   quoting rule, not about herding.
4. **The twin.** The one hidden-twin pair is two bots that buy the maximum at the start of every tape.
5. **Framing.** Everything is "in this simulator", "bots written by claude-opus-5-5 in December 2026", with no transfer to
   real markets.

## Verdict: **pass with fixes**
No bug fakes a verdict: ordering, guards, determinism, bot integrity and the numbers all check out. But the current
interpretation (PROGRESS.md:118–126, the site copy) overstates H1, H2-magnitude and H3. M1–M3 must be fixed in text,
with committed exploratory scripts and run IDs, before Phase 5 copy or Phase 6 write-up is finalized.

## PLAN.md Phase 4 acceptance checklist
- E1 effective minds on shared fixed-seed tapes, position-change behavior, per-pool N_eff, bootstrap over tapes: **met**
- E1 hierarchical clustering + 2D embedding for the site (`e1_embedding.json`): **met**
- E2 closed loop, equal capital, same background, identical shock, max |price−F|/F and recovery time: **met** (as
  pre-registered; the interpretation caveats in M1 apply)
- E3 exploratory (code vs behavior similarity, hidden twins, persona traits), labelled exploratory: **met** (twin
  interpretation, M2)
- `scripts/aggregate.py` → tables with bootstrap 95% CIs and `site/data/*.json`: **met** (e2-diag missing from
  tables.md, m4)
- Pre-registration committed before primary analysis: **met**
- Determinism (same seed → identical outputs): **met** (`results/determinism/`)
- Generated bots unedited / byte-identical to raw: **met** (independent check, 80/80)
- Every prose number traceable to a results file with a run ID: **partly met** (e2-diag numbers are not in tables.md;
  the reviewer's leave-one-out and robust measures still need a committed script)
