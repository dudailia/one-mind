# Skeptic review: Phase 13, final pass over the post-lock fix and the stretch work

Scope: everything after `reviews/phase-6.md` (b72e861) up to 48f3b75. That covers the sandbox fix 201fa62 and the
e1-fix/e2-fix primary re-runs; stretch generation (P2, PS, PH, A1–A3, PF); `analyze_stretch.py` / `stretch`;
`mixer` / `mixer-twin`; `e2-peaks-fix`; `sensitivity-fix`; README, paper.md/.pdf, limitations, pitch, LinkedIn,
video and writeup. I skipped `site/` except `site/data/*.json`. Severity: MUST-FIX means honesty or correctness,
SHOULD-FIX is real but secondary, NIT is cosmetic.

## What I checked and found in order (no action)
- **PREREGISTRATION.md is unchanged.** sha256 `6c78c8d0…d80b` matches the lock commit 0a1b797. Between the lock
  (b598368) and HEAD the binding paths changed in two places only: `onemind/sandbox.py` (+10 lines) and
  `onemind/verdicts.py` (PRIMARY_RUNS).
- **The fix is minimal and the regression test is real.** I copied `onemind/` to the scratchpad with
  `git show 201fa62^:onemind/sandbox.py` and ran the test's `WARM_VS_COLD` probe against both copies:
  - pre-fix: cold ≠ warm, and cold prints `import of 'numpy._core._methods' not allowed`;
  - fixed: cold == warm.
  So the test fails before the fix and passes after it. Returning `SAFE_NP` is harmless because CPython's
  `PyImport_Import` discards what `__import__` returns and reads `sys.modules`. Bot source still cannot name
  `__import__`/`importlib` (static check), so no new module object reaches bot code.
- **No other runtime import is refused.** I wrapped `_safe_import` to log refusals and ran `validate_source` (300
  steps) for all 263 bot files, all pools, in one process starting cold: 0 refused imports, 0 invalid.
- **Only P04 and P35 changed between e1-main and e1-fix.** e1-main vs e1-fix positions are identical for N and C;
  in P only columns 3 and 34 (P04, P35) differ. In E2 only `e2_P.npz` differs.
  `results/determinism/compare_e{1,2}_fix.json`: all files identical.
- **Timing and guards.** The decision to make the -fix runs primary (PRIMARY_RUNS in 201fa62, 10:36 UTC) predates
  the -fix runs (10:38 and 10:42 UTC, run commit 201fa62, clean). The guards still refuse overrides and overwrites
  for `e1-fix`, `e2-fix`, `e1-fix-rerun` and `e2-main` (I called `check_runner_args`/`check_runner_start`). Both
  summaries have `primary_check.primary = True`.
- **Bots are unedited.**
  - `scripts/verify_bots.py`: 223 byte-identical, 0 mismatched, 0 orphans.
  - My own independent check, written from `calls.jsonl` → `stdout_file` → fenced code blocks, not from
    `status.json`: 223/223 match, no orphans.
  - `generation/revalidation.json`: every pool all valid (A1–A3 20/20, P2 40/40, PS/PH 20/20, PF 3/3).
- **Calls and models.** 228 calls (call ids 1–228): smoke 1, P 40, N 41, P2 40, PS 21, PH 20, A1 21, A2 21,
  A3 20, PF 3. That is 146 stretch calls and 3 stretch retries, all `global/nonlocal` failures. Logged prompt hashes
  match the prompt files. The models reported match the requested ones everywhere except PF (requested
  `claude-fable-5-2`, served `claude-opus-5-5` ×3, D10). The guard (`scripts/generate.py:216`) and the PF refusal
  (`:282`) are in place.
- **Ablation prompts match the description.** A2 and A3 differ from `persona.txt`/`neutral.txt` by one appended
  sentence. A1 swaps the card for `archetype (era, venue)`.
- **Stretch runs used the same inputs as the primary runs.** Tapes are identical (`cmp` on `e1_tapes.json`), mids
  are identical, E2 seeds and fundamentals are identical, and `e1-stretch`/`e2-stretch` configs equal the
  committed yaml. Both ran at f408ab6, after the fix. No exceptions or timeouts in any stretch pool.
- **Mixer internals are consistent.** The 100%-P, 100%-N and 0% cells reproduce e2-fix per-seed maxima exactly
  (max abs diff 0.0). The shock-window maxima of `mixer` and `mixer-twin` are identical in all 440 runs. "8 of
  those 11 runs began before the shock" is correct (pre_max > 0.5 in 8 of the 11 first-grid runs above 3×F). The
  runaway test is applied to P and N alike, and the C draw is shared between them.
- **Peak owners replay correctly.** `all_identical_to_source: true`, 50 seeds. P40 is the main owner in 35 seeds
  with 0.887 of the summed max deviation. No peak lies above F, so best-bid ownership is the right side to look at.
  The tie-break is conservative against P40 (seed 5018: MM 7 vs P40 6 goes to MM). Seed 5022: P28 2@94.04, ask
  99.10 (MM, P40), F 100.64, as the paper says.
- **Tests and tooling.**
  - `uv run pytest -q`: 365 passed, 3 skipped.
  - `--runslow`: 368 passed.
  - `ruff check .`: clean.
  - `onemind` coverage: 100% (1092 statements).
  - `check_posts.py`: 1094, 1209 and 772 characters.
  - `docs/paper.pdf` has the same text as paper.md (pdftotext spot checks: 0.113, 35 of 50, All 22 flagged, 0.686, 368, P 56%).
- **Spot-checked numbers.** 41 numbers in README, paper, limitations, pitch, LinkedIn and video match tables.md or
  the run JSON:
  - E1 and verdicts: 27.85/37, 3.63, 14.59; 0.753/0.091/0.365; −0.388 [−0.392, −0.376]; +0.662 [0.650, 0.665];
    bin1 0.914/0.062/0.503; bin50 0.551/0.102/0.213; active 0.708/0.091/0.340.
  - Closed loop: 0.635 (24.1 of 38), 0.278, 0.160 (6.4). Passive shares 0.71/0.995/0.22 (E1) and 0.56/0.53/0.39 (E2).
  - E2 table: 0.113/0.040/0.099/186(1); C 153(1); N 139(16); none 184(3); P − C +0.090 [0.055, 0.128];
    H3b +0.094 [0.058, 0.133]; recovery +16 [−38, 66]; N − C excess +0.001.
  - Leave-one-out and robust measures: P40 −0.000 [−0.003, 0.003]; other removals median 0.116 (0.066–0.153);
    P28 0.066 / +0.043 [0.016, 0.075]; med5 +0.021 [0.004, 0.042]; p99 +0.012 [−0.001, 0.028]; mean −0.002;
    7.8 steps; 44/50; VWAP +0.037 [0.019, 0.058]; last trade +0.31; 75 and 1572.
  - e1-subsets-fix: 0.708/0.486, 0.621/0.543/14%, 0.584/0.636/69%.
  - Stretch: 0.686, −0.067, −0.321, 0.950, 0.754, 0.937, −0.196, −0.014, 0.716, 0.983, 0.177, 0.269, +0.033,
    +0.091, −0.235; persona corr 0.31/0.18/0.01.
  - Mixer: 22 + 8 runs; medians 0.022→0.031, 0.021–0.029, 0.040, 0.147, 0.042; 4 of 20 censored.
  - Sensitivity: all 18 cells of the paper table; regime ranges 0.70–0.80, 0.33–0.44, 0.09–0.10.
  - Other: 16.5%→11.3%, 1873/2000, 368 tests.

  No stale e1-main/e2-main-era number (0.165, 0.142, 27.0 of 36, 273, 5012, 49/50) appears as current in README,
  paper, limitations, pitch, posts, video, writeup or site/data. They appear only in the clearly labelled before/after
  table. Exception: DEVIATIONS.md (S6).

## MUST-FIX

### M1. A1's shock-independent runaways were computed, then dropped from every table and text, and the "always P40" story depends on that
- **Where:** `scripts/aggregate.py:528` prints only `seeds_max_above` and drops `seeds_pre_or_twin_above`, so
  `results/aggregate/tables.md:239` hides them. Also docs/paper.md:337–338, :347–349 and :392–393;
  docs/limitations.md:20–24; DEVIATIONS.md "Stretch phase".
- **Evidence:**
  - `results/stretch/stretch_summary.json` → `e2.pools.A1.runaway.seeds_pre_or_twin_above = [5005, 5044]`.
  - From `results/e2-stretch/e2_A1.npz`, seed 5005: no-shock twin max |mid−F|/F **0.897**.
  - Seed 5044: **pre-shock** max **0.657**.
  - Both are exactly the "runaway" category the mixer excludes (|dev| > 0.5 before the shock or in the twin).
  - A1 contains only personas P01–P20 (`ls bots/A1`), so **no P40**.
  - Meanwhile paper :347–348 says "All 22 flagged runs contain P40". Limitations :23–24 says it happened "always with
    bot P40 present … and once after the shock in the A1 ablation pool". Paper :392–393 attributes the weakness to
    "the same bot".
  - The shock-independent runaway is not P40-specific. The one A1 case the docs do mention (5003, post-shock) is the
    least damaging to the story. The two that contradict it are left out.
- **Fix:**
  - Add a `pre/twin > 0.5` column to the stretch E2 table in `aggregate.py`.
  - paper §5.6 after :338: "Two other A1 markets ran away without the shock's help: seed 5044 reached 0.66 before the
    shock, and seed 5005's no-shock twin reached 0.90. A1 contains no P40 (personas P01–P20 only)."
  - paper §5.7 :347–349 and limitations :22–24: "All 22 flagged mixer runs contain P40, but the same shock-independent
    runaway also occurred in 2 of 50 A1 markets (no P40), so it is a property of the mid-following market maker plus
    far-away resting orders, not of one bot."
  - Paper :392 "The same bot also shows a weakness" → "P40, and at least one A1 bot, also expose a weakness".
  - Add the same to DEVIATIONS "Stretch phase".

### M2. "The crash result did not replicate" contradicts the CI its own tables print
- **Where:** README.md:52–54 ("It did **not** reproduce the crash result"), docs/paper.md:42–43 and :326–328 ("The
  E2 reading does not replicate … is a property of one generated bot, not of persona prompting"), :391,
  limitations.md:85–86 and :109, PROGRESS.md:22–23, linkedin_post.md:15/:30/:46, video_script.md:18, writeup:40.
- **Evidence:**
  - P2 − C max dev +0.0033 [0.001, 0.006] (tables.md:242).
  - Recomputed from the npz with the H3b form (shock max minus no-shock twin max): +0.0031 [0.0005, 0.0057].
  - Applied to P2, the locked rule (`onemind/verdicts.py` directional) labels both "supported", i.e. "supported on
    both", at 1/30 of P's size (+0.090).
  - Phase 6's MAJOR finding 2 was this same error: "vanishes" written over a CI that lay entirely above 0.
  - "Not of persona prompting" is a causal generalisation from two pools. `sensitivity-fix` also shows P without P40
    adding +0.016 to +0.027 in thin markets and at the 4000 shock.
- **Fix:**
  - README:53–54: "It reproduced only a tiny gap (P2 − C +0.003 [0.001, 0.006], about 1/30 of P's +0.090; the CI is
    above 0, so the locked sign rule would still read 'supported'): the large crash effect did not recur."
  - paper :326–328: "**The size of the E2 effect does not replicate.** P2 − C is +0.003 [0.001, 0.006] (excess over the
    no-shock twin +0.003 [0.0005, 0.006]). Under the locked rule that would still read 'supported on both', but at 1/30
    of P's size. Its P40, from the same card, did not reproduce the spike. In this one replication, the large effect
    looks like a property of one generated bot rather than of persona prompting in general."
  - Use the same "the large effect did not recur" wording in limitations :85–86 and :109, the posts, the video and
    the writeup. "lost the crash" can stay in the 60-second voice-over only if the caption shows +0.003 [0.001, 0.006].

### M3. The paper and README say the re-run follows the exclusions rule. It extends that rule: a deviation presented as compliance
- **Where:** docs/paper.md:39–40 and :134–135 ("The pre-registered exclusions rule says that an engine bug is fixed
  and the full experiment re-run, so `e1-fix` and `e2-fix` are the primary runs"), README.md:19–20,
  limitations.md:72, writeup:44–45.
- **Evidence:** PREREGISTRATION.md "Exclusions": "Only runs where the engine raised an error. An engine exception
  aborts the whole experiment run … the bug would be fixed, the full experiment re-run". This bug raised nothing.
  DEVIATIONS.md:87 itself says "the exclusions rule never fired", and :93–95 calls the decision "simpler defensible
  option … we apply the same rule". DEVIATIONS is honest. The paper's paraphrase drops the trigger condition, which
  turns a disclosed deviation into apparent compliance. I agree with the decision: it was committed before the -fix
  runs existed, it lowers the authors' own supported effect, and both runs are shown. Only the wording is wrong.
- **Fix:** paper :134–135: "The pre-registered exclusions rule covers engine errors: the bug is fixed and the full
  experiment re-run. This bug raised no error, so the rule did not strictly apply. We applied it by extension, a
  deviation recorded in DEVIATIONS.md, and decided this before the re-runs existed: `e1-fix` and `e2-fix` are the
  primary runs." README:20, limitations:72, writeup:45 and abstract :39–40: "re-ran both experiments, extending the
  pre-registered rule for engine bugs (a recorded deviation)".

## SHOULD-FIX

### S1. The 0.5 runaway threshold was chosen after seeing the first grid, several runs sit near it, and the paper does not say so
- **Where:** docs/paper.md:346–348, tables.md:178, `scripts/mixer.py:79`, `scripts/analyze_stretch.py:43`.
- **Evidence:** DEVIATIONS describes the sequence (first grid, then trace, then twin and threshold), but neither
  the paper nor tables.md says the threshold is post hoc. In `mixer-twin`:
  - flagged runs with the deciding value just above 0.5: twin 0.51 (P30% 5013), 0.52 (P90% 5016), 0.59
    (P90% 5010), 0.65 (P50% 5018);
  - unflagged runs just below: pre/twin 0.35/0.40 (P70% 5010) and 0.35/0.26 (P80% 5003);
  - shock-only exceedances of 0.51–0.62 in 6 runs.
  The "no runaway" means depend on this cut. Example: P90% excludes 0.59 and 0.52 but keeps 0.54–0.62.
- **Fix:** paper :347: "…flags a run as a runaway (threshold 0.5, chosen after seeing the first grid; 6 runs lie
  within 0.5 ± 0.15) …". Say that medians do not depend on the threshold and are what the site leads with. Put the
  same sentence in tables.md.

### S2. One word, "runaway", has two definitions in tables.md, and the primary P pool has a >0.5 seed while the paper says none "ran away"
- **Where:** tables.md:178 (mixer: pre-shock or twin > 0.5) vs tables.md:233/237 ("runaway seeds (max > 0.5)", which
  lists **P seed 5041**). docs/paper.md:219–220 and :348–349 ("No P … market of the primary E2 runs ran away").
- **Evidence:** e2-fix P seed 5041 window max = 0.5057. In the mixer this run would count as a "shock-only runaway",
  like the 8 runs the paper does report.
- **Fix:** rename the stretch column to "seeds with post-shock max > 0.5" and add the pre/twin column (M1). Paper
  :349: "…ran away before the shock or in its twin; one primary P market (seed 5041) exceeded 0.5 after the shock."

### S3. E2 numbers for the 20-bot pools have no size-matched reference, and PS/PH look calm partly because their bid side empties
- **Where:** docs/paper.md:305–316 (E2 column), tables.md:239–244 ("minus C" for A1/A2/A3/PH/PS against the 40-bot
  C), README.md:55.
- **Evidence:**
  - The 20-bot pools run with max_position 200 and max_order 20 (`e2-stretch/e2_stats.json`), against 100/10 for the
    40-bot C, a different market composition. The paper's caveat at :320 covers only N_eff/n.
  - Mean shock shares filled: PH **1262**, PS **1410**, A2 1712. Compare C 1572, background-only 1873, P 1895, N 2000.
  - PH's 0.014 is below the background-only 0.015, the same mid-fallback artifact the paper flags for C at :252–254.
- **Fix:** add under the §5.6 table: "E2 values for the 20-bot pools (per-bot limits 200/20) have no size-matched
  reference and are not compared with C. PS and PH markets fill only 1410 and 1262 of 2000 shock shares, so their low
  max deviation partly reflects empty-bid steps, where the mid falls back to the ask." Drop or mark the "minus C"
  column for 20-bot pools in tables.md.

### S4. PH is compared on 15 bots against a 19-bot reference, after the paper says pools are size-matched to avoid this bias
- **Where:** docs/paper.md:320 and :330; README.md:55 ("Haiku's are about as diverse as Opus's").
- **Evidence:**
  - `stretch_summary.json`: `models.PH.n_included = 15`, `P[1-20] = 19`.
  - The paper says smaller pools score higher in N_eff/n, so the comparison favours PH.
  - PH − P[1–20] is −0.014 [−0.024, −0.001], which excludes 0.
- **Fix:** paper :330: "Haiku's 15 non-flat bots score slightly lower (−0.014 [−0.024, −0.001]) even though a
  smaller n favours them; 5 of 20 never change position in a 10-step bin." README: "Haiku's are slightly less
  diverse, and a quarter of them never trade."

### S5. `sensitivity-fix` reports thin-market values of 0.45–0.64 with no runaway or twin check, and README calls this "grows"
- **Where:** results/sensitivity-fix/tables.md (small/1000 P 0.642, P − C +0.619 [+0.096, +1.581]), docs/paper.md:286
  and :293, README.md:48–50.
- **Evidence:**
  - `scripts/sensitivity.py` records neither pre-shock max nor a twin, so the test that M1/S1 apply elsewhere cannot
    be applied here.
  - small/1000: window mean 0.011 but mean max 0.64, with a CI upper bound of 1.58. At least one seed has |mid−F|/F
    ≥ 10, which looks like a runaway.
  - small/2000: mean 0.496 with a tight CI, i.e. the mid sits halfway to a near-zero bid in most seeds, the P40
    deep-bid artifact. P-noP40 there is 0.042.
- **Fix:** add pre-shock max and a no-shock twin to `sensitivity.py`, re-run, and report runaway counts per cell. If
  that is not done, add to paper §5.5 and README: "the thin-market values come from P40's deep bids (P without P40:
  0.023–0.053) and were not checked for shock-independent runaways."

### S6. DEVIATIONS.md presents pre-fix numbers as findings with no "superseded" marker, and points to the wrong section
- **Where:**
  - DEVIATIONS.md:50–66: e2-loo "0.165 to 0.026", "+0.003 [0.0001, 0.0067]", "median over the other 39: 0.135",
    "Median steps above 5% per P seed: 1", "49 of 50 seeds", and the typical-seed replay "5012 … only bids … P40's".
  - DEVIATIONS.md:73: "`docs/paper.md` §6".
- **Evidence:** on the fixed runs these are −0.000 [−0.003, 0.003], median 0.116, median 0, 44/50. The median seed is
  5022 and its peak bid is P28's, which is the opposite of the 5012 claim. Sensitivity is §5.5 and the quoted run is
  `sensitivity-fix`.
- **Fix:** prefix the block with "(pre-fix runs e2-loo/e2-replay/e1-subsets, superseded by the -fix runs below;
  fixed values: …)". Change :73 to "§5.5; superseded by `sensitivity-fix`".

### S7. Launch copy claims things that are false today
- **Where:** linkedin_post.md:17, :30, :48 ("I also found a bug", "I found a sandbox bug", "I found and fixed a bug");
  video_script.md:19 ("the bug I found"); linkedin_post.md:19/:34 ("Code, raw model outputs … are public"),
  video_script.md:19 ("both runs are public"), writeup:45 ("kept both versions public").
- **Evidence:** DEVIATIONS.md:75 says the test engineer (a subagent) found the bug and the lead decided while the
  owner was asleep. Post B :24 itself says an agent ran the experiment while the owner slept, which contradicts "I
  found". There is no git remote, push is denied, and `meta.repo_url` is empty, so nothing is public yet. This copy
  has to survive an interview.
- **Fix:** "an automated test found a bug in my sandbox after I locked the plan". For "public": either post only
  after the push, or say "will be public at <link>". Add a pre-post checklist line to PROGRESS.

### S8. The "be original" instruction is quoted as if verbatim, but the wording differs from the prompt
- **Where:** docs/paper.md:313, :315, :331; README.md:55; PLAN wording carried into docs.
- **Evidence:** the prompts (`generation/prompts/persona_original.txt`, `neutral_original.txt`) say "Be original:
  avoid common, textbook strategies." The docs quote "be original, avoid common strategies".
- **Fix:** quote it exactly everywhere.

### S9. "barely moved" understates a +52% change
- **Where:** docs/paper.md:43 ("barely moved the neutral pool off its default"), linkedin_post.md:13 ("barely helped").
- **Evidence:** A3 vs N[1–20]: N_eff/n 0.269 vs 0.177 (+0.091 [0.086, 0.097]); N_eff 5.38 vs 3.55. The pool is still
  far below the persona pools, and 20/20 still mention inventory or skew. That is the defensible claim.
- **Fix:** abstract: "…raised the neutral pool's diversity from 0.18 to 0.27, still far below any persona pool, and
  every one of its bots still managed inventory."

### S10. `make reproduce` does not rebuild "every table and figure", yet PLAN Phase 11 is ticked
- **Where:** Makefile:44 (`reproduce: test verify e3 e2 compare`), PLAN.md:74 [x], README.md:84–87.
- **Evidence:** `reproduce` reruns and compares E1/E2/E3 only. None of aggregate, figures, e1-subsets-fix,
  e2-diag-fix, e2-loo-fix, e2-peaks-fix, sensitivity-fix, stretch or mixer-twin runs under it. "CI green" (PLAN:75)
  was never run on CI: there is no remote (PROGRESS says "passes in a clean clone").
- **Fix:** either add an `exploratory` target chained into `reproduce` (with -repro run IDs and compare) plus
  `aggregate figures`, or untick the item and record the gap. Say "CI config passes locally; not run on a CI
  service".

### S11. Writeup makes a claim nothing tested
- **Where:** writeup/one-mind.md:50 ("How you ask the model matters more than which persona you give it").
- **Evidence:** No analysis compares between-prompt variance with between-persona variance. The persona *is* what
  produces P's spread (same-persona corr 0.31 vs 0.01 across personas).
- **Fix:** "Whether you give the model a persona at all matters a lot; the homogeneity sits in the default answer."

## NIT
- N1. `onemind/sandbox.py:209–211` imports any `numpy.*` module for real (e.g. `numpy.f2py`, `numpy.testing`).
  Bots cannot reach it from source and get no module object back, but restricting it to `numpy._core.` /
  `numpy.linalg` / `numpy.random` / `numpy.fft` prefixes would narrow the side-effect surface. The first lazy
  import's time also counts against the bot's tick budget (microseconds; harmless at 0.25 s).
- N2. `scripts/generate.py:216` checks the served model only when the pool names one. P2 and A1–A3 used the alias
  `opus` (calls.jsonl `model_alias`), although D9 says "full model names, not aliases". Every one reported
  `claude-opus-5-5`, so there was no effect. Note it in D9.
- N3. paper.md:337–338 ("within 2% … within 4%") and the 11×F figure come from the gitignored `e2_A1.npz` and are
  not in any committed JSON. Add per-seed `pre_max`/`twin_max` for runaway seeds to `stretch_summary.json`.
- N4. Persona reproducibility (0.31 mean) is lifted by buy-and-hold personas: P33 1.00, P25 0.98. Report the median
  (0.18, already given) first, or exclude buy-and-hold bots in a footnote.
- N5. README.md:49 "in a deeper market it disappears": the large-market CIs at 1000 and 2000 are below 0. Use the
  paper's "disappears or reverses slightly".
- N6. limitations.md:23 "22 of 220 mixed … markets": the 220 includes the 0% and 100% cells, which are not mixed.
- N7. The mixer's recovery time uses a 5-step-median series and pre-window 1000–1499, not the pre-registered E2
  recovery. paper §5.7 should say "recovery (mixer definition, see scripts/mixer.py)".
- N8. Figure numbering: PDF Figure 4 is `fig5_stretch.svg` and Figure 5 is `fig4_mixer.svg`. Rename the files to
  match.
- N9. The `scripts/analyze_e3.py:3` and `scripts/compare_runs.py:9` docstrings still show e1-main. `mixer.py`'s
  default `--run-id mixer` is the superseded ID and has no overwrite guard.
- N10. PLAN Phase 7 model comparison asks for 40-bot pools; 20-bot pools were run (D9, cap) and Fable was retired
  (D10). It is ticked [x] with no pointer to the deviation.

## Verdict: **pass with fixes**

No bug that fakes an effect was found. The fix is minimal and correct, it changed only P04/P35, it was decided
before its results existed, and both runs are reported. Every generated bot is byte-identical to the raw output, the
stretch runs share tapes, seeds and configuration with the primary runs, and the numbers in the docs trace to
tables.md or the named runs. The three MUST-FIX items are about disclosure and wording, but each one makes the write-up
say more than the data does:
- M1: results computed and then left out (A1 runaways without P40);
- M2: a CI-contradicting "did not replicate";
- M3: a deviation described as compliance with the pre-registration.

## PLAN.md acceptance criteria (Phases 7–13)
| item | status |
|---|---|
| 7 Replication batch P2 (40 sessions, same personas/template), N_eff next to P | met (wording fix M2) |
| 7 Model comparison, exact model names from output | met with documented deviation: 20-bot pools, not 40 (D9); Fable retired (D10); names recorded. Size caveat S4 |
| 7 Prompt ablations (20 each) | met (S8 quote, S9 framing) |
| 7 Sensitivity: regimes, 3 shock sizes, 2+ market sizes, one honest table | met, but the thin-market cells lack a runaway check (S5) |
| 8 Page per bot / find-your-twin | not verifiable (site out of scope; `site/data/explorer.json` exists from e1-fix/e2-fix) |
| 9 Mixer grid 0–100% × seeds, precomputed, with CIs | grid met (`mixer-twin`, 440 runs, CIs and medians); site slider not verifiable; S1 threshold disclosure |
| 10 Three designer → critic rounds; OG image/favicon; accessibility | not met (unticked, in progress) / not verifiable |
| 11 Paper PDF with script-built figures | met |
| 11 `make reproduce` rebuilds every table and figure; test confirms match | not met as written (S10): E1/E2/E3 only |
| 11 Coverage on engine/sandbox/metrics; CI green | coverage met (onemind 100%); CI green not verifiable (no remote) |
| 12 Three LinkedIn variants ≤ 1,300 chars, honest | length met (1094/1209/772); honesty not met until S7 and M2 are fixed |
| 12 60-s video script + shot list | met (M2, S7 wording) |
| 12 customer_discovery.md labelled hypotheses | met |
| 12 Personal-site write-up folder | met (`writeup/`; S11, M3 wording) |
| 13 Skeptic pass; fix findings; update "Read this first" | review done (this file); fixes and the PROGRESS update pending |
