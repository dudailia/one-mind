# ONE MIND — pre-registration

Locked at commit: see `PROGRESS.md` ("PREREGISTRATION.md locked at commit …", with this file's sha256). The lock commit is
the first commit in which this line reads "LOCKED". Status: **LOCKED** (2026-12-16)
Generating model (as reported by `claude -p` in the JSON `modelUsage` field): `claude-opus-5-5` (all 82 calls; alias `opus`)

## Pools (fixed before any behavioral analysis of P or N)
- P (persona): 40 generated, 40 valid. N (neutral): 40 generated, 40 valid (N11 valid on the automated retry). C (classic
  designs): 40, 40 valid. Generation used 82 calls (1 smoke, 80 first attempts, 1 retry).
- Validation rule: one automated retry (a fresh session given the original prompt, the failed code and the error
  message); then failed. Failed bots are reported, not replaced.
- Final-sandbox rule (added before any behavior was seen, see PROGRESS.md D7): every bot is re-validated under the final
  sandbox; a bot that fails is treated as failing validation at its last attempt (attempt 1 → automated retry with the new
  error; attempt 2 → failed). Re-validation outcome: P 40/40, N 40/40, C 40/40 valid
  (`scripts/revalidate.py` → `generation/revalidation.json`); no bot changed status. Byte identity of all 80 generated
  bot files with the raw output: `scripts/verify_bots.py`, 80/80.
- Generation details: `claude -p --safe-mode --tools "" --output-format json --no-session-persistence
  --disable-slash-commands --strict-mcp-config --model opus`, fresh empty temp directory per call, prompts in
  `generation/prompts/`, all calls logged in `generation/raw/calls.jsonl`. P and N jobs were interleaved in a seeded random
  order. Pool C was written by the author from 8 named human designs × 5 parameter settings (`scripts/make_pool_c.py`) and
  committed before any behavioral data existed.

## Behavior measure and the effective number of minds
- Behavior of a bot on a tape = its signed position change, summed in non-overlapping **10-step bins** (5000 steps → 500
  bins per tape). Tapes are concatenated (30 tapes → 15,000 bins per bot).
- Correlation matrix (Pearson) of the pool's bots over the concatenated bins → `N_eff = (Σλ)² / Σλ²` (participation
  ratio). **Normalizer (used everywhere, including H1/H2): `N_eff / n`, where n = the number of valid bots of the pool
  whose behavior has nonzero variance** over the (resampled) concatenated tapes.
- **Zero-variance rule:** a valid bot whose behavior has zero variance (it never changes position) is excluded from that
  matrix and from n, because its correlation is undefined. The count of such bots per pool is reported next to every
  N_eff, together with n_valid.
- Bots disabled mid-run stay in, with zero behavior after disablement (see Exclusions). A bot whose `__init__` raises on a
  tape has zero behavior on that tape.

## Primary hypotheses
**Outcome labels (all four tests; implemented in `onemind/verdicts.py`).** A wide CI is never reported as support.
Directional tests (H1, H3, H3b) report one of: **supported** (95% CI entirely above 0), **opposite** (entirely below 0),
**no difference detected** (CI includes 0). H2 uses the equivalence form below.

**H1 (one mind).** Normalized effective number of minds, `N_eff / n` (n as defined above), is lower for pool P than for pool C.
Supported if the 95% bootstrap CI of the difference (C − P) lies entirely above 0.

**H2 (personas don't buy diversity).** Pool P is not meaningfully more diverse than pool N. Equivalence form with margin
**0.05 in `N_eff/n`** (2 effective minds out of 40; fixed before any P/N behavior was seen):
**supported** if the upper bound of the 95% CI of (P − N) is below 0.05; **contradicted** ("personas add diversity") if the
lower bound is at or above 0.05; otherwise **inconclusive** (the data cannot tell). Whether the CI excludes 0, and in which
direction, is reported next to the label (a CI entirely above 0 but below the margin is reported as "a small positive
difference, below the margin"). Note: the two prompts differ in framing as well as the card — N asks for "a profitable intraday trading
strategy", P asks for the strategy "this trader would actually run … translated to this market" — so H2 compares the
persona framing with the neutral framing, not the card alone.

**H3 (crash amplification).** After an identical shock, markets traded by pool P show a larger max |price − fundamental|
/ fundamental than markets traded by pool C. Supported if the 95% CI of the difference (P − C) lies entirely above 0.

**H3b (co-primary, shock-attributable dislocation).** Because a pool can move the price away from the fundamental without
any shock, the same test is run on the *excess* max deviation: the shock run's max deviation minus the max deviation over
the same window of the same seed run without the shock. Support if the 95% CI of the mean difference (P − C) lies entirely
above 0. H3 and H3b are reported together; the summary says "supported on both", "on one" (naming it) or "on neither".

**Multiple comparisons.** Four primary tests (H1, H2, H3, H3b). Verdicts use the 95% CIs with no correction; next to each,
the Bonferroni-adjusted 98.75% CI and whether the verdict survives it are reported.

## Design
- **Open-loop tapes for H1/H2:** 30 tapes, seeds 1000–1029, 5000 steps each, background-only market with default
  `MarketConfig` (commit of this file). Every valid bot of every pool is replayed alone on every tape with the shadow-fill
  model of `onemind/tape.py`, identical limits (max position 100, max order 10, 10 orders/step). Paired bootstrap over
  tapes (the same resampled tape indices for all pools), **10,000 resamples**, seed 7, percentile 95% CIs.
- **Closed-loop markets for H3:** 50 seeds per pool, seeds 5000–5049, identical across pools; 3000 steps; background
  liquidity identical (ZI flow + Avellaneda–Stoikov market maker). Shock: an exogenous seller sends market sell orders
  totalling **2000 shares over 100 steps starting at step 1500** (20 per step). Equal capital: per-bot max position =
  round(4000 / n_valid) and max order = max(1, round(400 / n_valid)) (100 and 10 when n = 40). Metric: max over steps
  1500–2499 of |mid − F| / F (mid at end of step, F the fundamental). Paired bootstrap over seeds of the mean difference
  (P − C), 10,000 resamples, seed 13.
- Recovery time (secondary, reported, not a hypothesis test): searching forward from the step of the post-shock peak
  deviation, the first step at which |mid − F|/F is at or below the same run's pre-shock 95th percentile (steps 500–1499)
  and stays there for 50 consecutive steps; reported as steps since the shock start; censored at 1000.
- Bot budgets (both experiments): 0.25 s wall-clock per `on_tick`, 2 s per `__init__`; a timeout disables the bot (E2,
  E1 `on_tick`) or counts as an init failure (zero behavior on that tape/seed; in E2 the bot stays a zero column and the
  capacity split by n is unchanged). Timeouts are the only wall-clock-dependent path; timeouts and other disablements are
  reported per pool.

## Pre-registered sensitivity analyses (reported next to H1/H2; they do not change the verdicts)
- **Active bots only** (skeptic M2: a bot that almost never trades looks independent and adds about one "mind"): N_eff/n
  and the paired differences recomputed using only bots with nonzero behavior in at least 5% of the 10-step bins (over all
  tapes). 2,000 resamples, seed 108.
- **Drop mostly-disabled bots** (skeptic m8: a disabled or limit-pinned bot looks independent): recomputed without bots
  that were disabled or failed `__init__` on more than half of the tapes. 2,000 resamples, seed 209.
- **Closed-loop N_eff** (skeptic M3: in the open-loop replay every passive quoter is filled by the same incoming order,
  which inflates correlation among market-makers): N_eff/n from the E2 runs *without* the shock (behavior in 10-step bins,
  50 seeds × 3000 steps), paired bootstrap over seeds (2,000 resamples, seed 14). Each pool's passive share (maker volume / total
  fill volume) is reported in both E1 and E2.
- Bin sizes 1 and 50 steps (2,000 resamples each, seeds 8 and 57).

## Reported alongside, not hypothesis tests
- N_eff of each pool under a shuffled null (each bot's series circularly shifted by an independent random offset within
  each tape, seeds 11–15), to show how much of N_eff < n is synchrony rather than small-sample bias.
- E2 pool N and a background-only market ("none") on the same seeds; excess max deviation over the same seed without the
  shock.
- Everything else (code similarity, hidden twins with behavior correlation > 0.9, persona traits) is exploratory and
  labeled so.

## Exclusions
Only runs where the engine raised an error. An engine exception aborts the whole experiment run (no partial results are
written); the bug would be fixed, the full experiment re-run under the same run ID's settings, and the fix recorded in
DEVIATIONS.md. Bots disabled mid-run by the sandbox stay in, with their behavior recorded as
zero after disablement, and the count is reported. The only bots left out of an N_eff matrix are zero-variance bots (see
above), counted and reported.

## Primary analysis (binding)
The files at the lock commit are binding (`BINDING_PATHS` in `onemind/runmeta.py`): this file, `onemind/`,
`scripts/run_e1.py`, `scripts/analyze_e1.py`, `scripts/run_e2.py`, `scripts/analyze_e2.py`, `experiments/e1.yaml`,
`experiments/e2.yaml`, and `bots/P`, `bots/N`, `bots/C`. Presentation code (`scripts/aggregate.py`, `scripts/analyze_e3.py`,
`site/`) is not binding, but it must show the outcome labels of `onemind/verdicts.py` verbatim with their CIs.
The primary runs are exactly:
```
uv run python scripts/run_e1.py --run-id e1-main && uv run python scripts/analyze_e1.py --run-id e1-main
uv run python scripts/run_e2.py --run-id e2-main && uv run python scripts/analyze_e2.py --run-id e2-main
```
Guards for run IDs `e1-main`, `e2-main` and the determinism re-runs `e1-rerun`, `e2-rerun` (`onemind/verdicts.py`):
the runner refuses command-line overrides, refuses to start unless this file reads LOCKED and the binding files are
clean, refuses to overwrite an existing run, and records the commit and tree state at the start and at the end (a run
during which binding files changed is marked dirty). The analysis refuses to run unless the configuration saved with the
run equals the committed yaml, the run was clean, the seed list is the pre-registered one, the binding files are clean
now and identical to those of the run's commit; it records the analysis commit. Each main run is repeated once under the
`-rerun` ID and compared with `scripts/compare_runs.py` (array contents of the position, mid and price arrays; bytes of the
stats, tape-facts and replay files; meta and summary files are not compared because they hold run IDs and wall-clock
times). Any difference (for example from a wall-clock timeout) is reported in DEVIATIONS.md with the bots affected, and the
`-main` run stays primary.
Bootstrap detail: the point estimate drops exact zero-variance columns; the bootstrap drops columns whose variance is
below 1e-12 × the largest variance in that resample (the difference only matters for numerically constant columns).
Bootstrap resamples with an undefined N_eff are dropped from the CI and counted (`n_boot_nan`).

## Scope of inference
Bootstrap resampling is over tapes (E1) and seeds (E2), not over bots. The CIs describe uncertainty about market
conditions for *these* bots; they do not describe what another draw of 40 bots from the same model would give.

## Design choices that a reader should weigh
- Pool C uses one execution template (market orders toward a target position) for its 35 directional bots and contains
  families that trade in opposite directions (trend vs contrarian), which the participation ratio counts as one dimension.
  Both push C's N_eff *down*, i.e. against H1.
- E2 equal capital: per-bot limits are rounded from 4000/n and 400/n, so pool totals can differ by a few shares when
  n ≠ 40; the exact totals are reported.
- The sandbox's static rules (including bans on `global`/`nonlocal`, the name `type`, and some attribute names such as
  `info` or `load` that are harmless on a bot's own object) were in force during generation and are kept unchanged for the
  final validation, so that both validations apply the same static rules. Failures they cause are counted and reported.
- The open-loop shadow-fill model: each side is one queue in price-time priority (displayed depth, then the bot's own
  quotes at each price), consumed once per recorded arrival. (An earlier version under-filled laddered quotes; found by
  the test suite and fixed before this lock.)

## Null results
If a CI includes the null value, the write-up says "no effect detected in this simulator" with the CI, and leads with it
as prominently as a positive finding would be led.

## Known before locking (disclosed in DEVIATIONS.md)
Pool C's N_eff on one 3000-step development tape (0.49 / 0.34 / 0.17 normalized at bins 1 / 10 / 50). No behavior of
pools P or N.
