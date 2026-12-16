# ONE MIND: are forty AI-written trading bots forty minds? A pre-registered simulation study

Ilia Duda (Northeastern University). Draft, December 2026. Code, bots, raw generation log and results:
this repository. All numbers below come from saved results files, named with their run ids next to each number.

> This is a simulation. Nothing was traded live, with real money, or on real exchange data. Findings are about bots
> written by one Claude model (`claude-opus-5-5`) in December 2026, in this simulator.

## Abstract
We asked one model (`claude-opus-5-5`, December 2026) to write trading bots in 80 fresh, independent headless sessions
(plus one automated retry), and compared them with a benchmark we coded ourselves:
- **P:** 40 bots for 40 deliberately varied trader personas;
- **N:** 40 bots from the same neutral request;
- **C:** 40 classic-design bots we coded from eight literature families × five parameter settings, as a benchmark.

We measured how many effectively independent behaviors each pool contains. The measure is the participation ratio of the
correlation matrix of binned position changes, replayed on 30 shared tapes. We also measured how far a market traded by
each pool dislocates after an identical exogenous sell order, over 50 paired seeds. Hypotheses, measures and decision
rules were pre-registered before any behavior of the generated pools was computed.

The pre-registered "one mind" hypothesis came out **opposite**:
- The persona bots behave like 27.9 effectively independent minds out of 37 with nonzero binned behavior (N_eff/n 0.75).
  The classic designs behave like 14.6 out of 40 (0.36).
- The collapse appears where we did not pre-register it, in the neutral pool: 40 independent sessions given the same
  plain request produced 3.6 effective minds out of 40, or 6.4 when the bots trade together in a closed market. Most of
  these bots implement the same idea, a passive inventory-skewed market maker. Markets traded by this homogeneous pool
  did not dislocate more after the shock than classic-design markets (no shock-attributable difference detected).

Personas buy diversity (H2 contradicted), but much of it comes from persona bots that rarely trade. Among bots that trade
most of the time, persona bots are not more diverse than classic designs. In an exploratory robustness check, removing
rarely trading bots leaves the persona-vs-neutral gap per bot intact, but weighting each bot by how often it trades
shrinks it a lot: 5.4 effective minds for the persona bots, 3.6 for the neutral ones and 6.7 for the classic designs.

The pre-registered crash-amplification hypothesis was **supported**: mean max |mid − F|/F was 0.113 in persona markets
against 0.023 in classic ones. Exploratory analyses show what it measured, though:
- the effect is almost entirely one persona bot, a 1970s exchange specialist. When the shock empties the bid
  side, its deep "stabilizing" bids become the best bid; they set the peak in 35 of 50 seeds;
- without that bot, no difference is detected (P − C goes from +0.090 to −0.000, 95% CI [−0.003, 0.003]);
- averaged over the window, persona markets are slightly *closer* to the fundamental.

A sandbox bug found after the lock silenced two persona bots in the first primary runs. We fixed it and re-ran both
experiments, extending the pre-registered rule for engine bugs (a recorded deviation), and report both runs (§5.0). No
verdict changed.

In exploratory follow-ups, a second persona pool from the same model replicated the diversity ordering, but the large
crash effect did not recur (a gap about 4% of the size, CI just above 0). Adding "Be original" to the neutral prompt
raised its diversity from 0.18 to 0.27, still far below any persona pool, and every one of its bots still managed
inventory.

In this simulator, what a model writes depends strongly on how it is asked. The homogeneity risk sits in the default
answer, and a single unusual bot can dominate a market-level metric.

## 1. Question
Retail and professional traders increasingly ask the same large language models to write their trading code. If thousands
of traders with different backgrounds get their strategies from one model, the market may contain fewer independent
decision rules than it has traders. Crowded quantitative strategies have unwound together before (Khandani and Lo
2007), and algorithmic monoculture can lower overall decision quality even when the shared algorithm is more accurate
(Kleinberg and Raghavan 2021). We test a narrow, measurable version of this worry: when one model writes forty bots
for forty very different trader personas, in forty independent sessions, how many effectively independent behaviors do
those bots produce, compared with forty bots written with no persona at all and with forty bots coded from classic,
human-designed strategy families? And does a market traded by the persona bots dislocate more after an identical
exogenous sell order than a market traded by the classic-design bots?

Prior work has already found homogeneous behavior among LLM *agents* that decide at every step, including a finding that
personas do not restore diversity (Tabasi et al. 2026) and capability-linked correlation in a simulated market (Ross et
al. 2026); see `docs/related_work.md`. Our setting differs: the model writes a bot's code once, and the code then trades
deterministically, which is how most people use these models for trading today. We measure similarity on executed
position changes in a price-time-priority limit order book, against a classic-design benchmark, with a pre-registered
analysis.

## 2. Simulator
- **Order book.** Own implementation, integer ticks (0.01), price-time priority, trades at the resting price; property
  tests for share and cash conservation, no crossed book, FIFO, and engine-enforced limits (368 tests in the full suite, including sandbox, tape and determinism tests; 3 slow reproduction tests run with
  `--runslow`).
- **Fundamental.** Geometric Brownian motion with Poisson jumps (per-step σ = 0.0003, jump rate 0.0005, jump s.d. 1%).
  Bots never observe it.
- **Background liquidity.** Zero-intelligence traders (Gode and Sunder 1993; Poisson, 8 arrivals per step; 15% market orders; limit prices
  around a noisy belief anchored 30% to the fundamental and 70% to the mid; orders expire after a geometric lifetime of
  mean 40 steps) and an Avellaneda–Stoikov (2008) market maker with a known σ, quoting 20 shares a side every step.
- **One step.** Fundamental update → expiries, and every bot's resting orders from the previous step are cancelled →
  market maker requotes → snapshot → every bot decides on the same snapshot (5-level depth, best quotes, mid, spread,
  last 50 trades with signed volumes, own position and cash), orders executed in a fresh random permutation → background
  arrivals and shock orders.
- **Limits** (identical for all bots): position ±100 shares, 10 shares per order, 10 orders per step; enforced by the
  engine counting resting exposure. Cash is unconstrained.
- **Sandbox.** AST allow-list; only `math` and a numpy namespace with no module objects; restricted builtins; a 0.25 s
  per-step wall-clock budget; an exception or timeout disables the bot for the rest of the run (counted).
- **Determinism.** Every run is seeded; same seed → byte-identical outputs (tested), including bots that use `np.random`.
- **Calibration** used only the background market (Appendix A; `results/bg-facts/facts.json`).

## 3. Bots
- **Personas.** 40 archetype cards (era 1923–2026, ~25 countries/regions, horizons from microseconds to years, risk
  appetites from capital preservation to reckless, beliefs from efficient markets to superstition), written and
  committed before any generation (`generation/personas.yaml`).
- **Pool P.** For each persona, one fresh headless session: `claude -p --safe-mode --tools "" --output-format json
  --no-session-persistence --model opus`, in an empty temporary directory, no tools, no project or user context. The
  prompt (`generation/prompts/persona.txt`) is identical except for the card and contains the interface specification
  (`interface.txt`).
- **Pool N.** 40 fresh sessions with one neutral prompt: "Write a profitable intraday trading strategy for this
  interface." plus the same interface text. P and N jobs were interleaved in a seeded random order.
- **Pool C.** 40 bots coded by the author from eight named literature families × five parameter settings: time-series
  momentum, moving-average crossover, Donchian breakout, Bollinger mean reversion, RSI contrarian, a fundamentalist with a
  slow-EMA value anchor, an inventory-skewed market maker, and order-flow imbalance (`scripts/make_pool_c.py`, sources in
  its docstring). Their *designs* are human; the code is ours. C was committed before any behavioral data existed.
- **Validation** (pre-registered): extract the code block; static sandbox check; instantiate; run 300 steps alone in a
  background-only market without exception or timeout, with at least one well-formed order if any are sent. One automated
  retry in a fresh session given the error and the failed code; then failed. Generated code is never edited.

## 4. Measures
- **Effective number of minds (E1, open loop).** Each valid bot is replayed alone on the same 30 background-only tapes of
  5000 steps. A bot's behavior is its signed position change in 10-step bins, concatenated over tapes. For each pool,
  `N_eff = (Σλ)²/Σλ²` of the bots' correlation matrix, normalized by the number of bots included. Paired bootstrap over
  tapes (10,000 resamples). A shuffled null (independent circular shifts per bot and tape) shows the floor set by finite
  samples and autocorrelation.
- **Crash amplification (E2, closed loop).** For each pool, 50 markets (seeds shared across pools) in which that pool's
  valid bots trade alongside identical background liquidity, with equal total position capacity. At step 1500 an
  exogenous seller sends 2000 shares of market sells over 100 steps. Metric: max |mid − F|/F over the next 1000 steps;
  secondary: recovery time. Paired bootstrap over seeds.
- **Exploratory (E3).** Code similarity (token and AST 4-gram Jaccard) vs behavior correlation; "hidden twins" (persona
  pairs with behavior correlation > 0.9); persona horizon and risk appetite vs behavior features.

## 5. Results
All numbers come from `results/aggregate/tables.md` (primary run ids `e1-fix`, `e2-fix`; see §5.0) or from the
exploratory runs named next to them. 95% CIs are paired percentile bootstraps over tapes (E1) or seeds (E2). Every verdict also holds under the
Bonferroni-adjusted 98.75% CIs. Re-runs of both experiments are identical to the primary runs file for file
(`results/determinism/`). Bots are not resampled: every CI is conditional on these 40 bots per pool and does not cover
what another draw of 40 bots from the same model would give. A single bot moves the E2 mean from 0.023 to 0.113.

### 5.0 A bug found after the lock, and the re-run
After the primary runs `e1-main` and `e2-main`, a new test found a sandbox bug. numpy imports some of its own modules
lazily from C code, the first time a bot calls a method such as `.max()` or `.mean()` on an array. In a fresh worker
process that import went through the bot's restricted `__import__`, which refused it. Two persona bots, P04 and P35,
caught the resulting exception and ran on as if nothing had happened, which silenced them:
- in E2, in every P market;
- in E1, P35 on every tape and P04 on the first tape of each worker process.

No N or C bot was affected. The bug was invisible in validation and in tests, because there numpy's modules were already
imported. The fix (commit `201fa62`) lets numpy's own submodules load and still refuses every import a bot writes. A
regression test fails before the fix and passes after it. The pre-registered exclusions rule covers engine errors: the bug
is fixed and the full experiment re-run. This bug raised no error, so the rule did not strictly apply. We applied it by
extension, a deviation recorded in `DEVIATIONS.md`, and decided this before the re-runs existed: `e1-fix` and `e2-fix`
are the primary runs. Their re-runs with a different
worker count are identical file for file. `e1-main` and `e2-main` stay in the repository, and the table below compares
the two (`DEVIATIONS.md`; `scripts/aggregate.py`):

| quantity | before the fix (`e1-main`, `e2-main`) | after the fix (`e1-fix`, `e2-fix`, primary) |
|---|---|---|
| E1 N_eff/n: P, N, C | 0.750, 0.091, 0.365 | 0.753, 0.091, 0.365 |
| E2 mean max deviation: P, C | 0.165, 0.023 | 0.113, 0.023 |
| E2 P − C | +0.142 [0.097, 0.190] | +0.090 [0.055, 0.128] |
| H1, H2, H3, H3b | opposite, contradicted, supported, supported | unchanged |

Unsilencing P04 and P35 lowered P's mean crash depth by about a third. We did not run a separate analysis of why; the
leave-one-out and peak-owner analyses below are all on the fixed runs.

### 5.1 Pools
All 120 bots (80 generated, 40 coded by us) passed validation: P 40/40, N 40/40 (one on the automated retry), and C
40/40. Generation used 82 calls, and every call reported `claude-opus-5-5`. No bot timed out, raised an exception or
failed `__init__` in either primary run. Three P bots had zero position change in every 10-step bin (P10 and P29 never
traded; P28 traded but was flat at every bin edge) and are excluded under the pre-registered zero-variance rule. No N or
C bot was.

### 5.2 E1: effective number of minds (pre-registered)

| pool | bots in matrix | N_eff [95% CI] | N_eff / n [95% CI] | mean pairwise corr. | passive share of fills |
|---|---|---|---|---|---|
| P (persona) | 37 | 27.9 [26.7, 27.9] | 0.753 [0.741, 0.755] | 0.012 | 0.71 |
| N (neutral) | 40 | 3.6 [3.5, 3.7] | 0.091 [0.088, 0.093] | 0.490 | 0.995 |
| C (classic designs) | 40 | 14.6 [14.3, 14.8] | 0.365 [0.358, 0.371] | 0.018 | 0.22 |

<!-- figure: fig1_neff.svg | Effective number of minds per pool, normalized by the number of bots included (run e1-fix). -->

The shuffled null gives N_eff/n ≈ 0.997 for every pool. Almost all of each pool's shortfall from n is therefore
synchrony, not finite-sample bias.

- **H1 ("one mind": P less diverse than C): opposite.** C − P = −0.388 [−0.392, −0.376]. The persona bots are *more*
  diverse than our classic-design benchmark.
- **H2 ("personas don't buy diversity"): contradicted.** P − N = +0.662 [0.650, 0.665], far above the 0.05 margin.
  The pool that collapses is the neutral one: 40 independent sessions given the same plain request wrote bots that mostly
  implement the same idea. All 40 N bots mention inventory or skew in their code, 33 a microprice, 22 a regression
  (keyword counts, exploratory, run `code-keywords`); their code is not identical (mean token 4-gram Jaccard 0.12, against
  0.51 within C). 99.5% of their open-loop fills are passive (53% in the closed loop, where they compete for fills;
  P 56%, C 39%; `e2-fix` closed_loop_neff.passive_mix).
- **Pre-registered sensitivity analyses** all keep the signs and verdicts (`tables.md`): 1-step bins (P 0.914, N 0.062,
  C 0.503), 50-step bins (0.551, 0.102, 0.213), active bots only (0.708, 0.091, 0.340), and dropping mostly-disabled
  bots (none were). Closed-loop N_eff/n from the E2 runs without the shock gives P 0.635, C 0.278, N 0.160 (N_eff 24.1
  of 38, 11.1, 6.4).

**What the H1 result rests on (exploratory, post-hoc; `scripts/e1_subsets.py`, run `e1-subsets-fix`).** P's diversity
comes largely from bots that rarely trade. The median P bot changes position in 5% of 10-step bins, against 45% for C
and 97% for N. Four P bots behave like buy-once-and-hold strategies. The "hidden twin" pair P25 × P33 (correlation
0.98) consists of two such bots: both buy (nearly) their full 100-share limit within the first 20 steps of every tape and then hold. These personas are a retail investor fleeing a collapsing currency and a speculator during hyperinflation; the token 4-gram Jaccard similarity of their code is 0.13. When P is
restricted to bots above an activity threshold and compared with random size-matched subsets of C above the same
threshold, the outcome depends on the threshold:
- **5% activity:** P is clearly more diverse (0.708 vs a C median of 0.486; no C subset reaches P).
- **20%:** the gap narrows (0.621 vs 0.543; 14% of C subsets reach P).
- **50%:** no difference is detected (6 P bots, 0.584 vs 0.636; 69% of C subsets reach P).

Among bots that trade most of the time, the persona bots are not more diverse than the classic designs. N stays far
below both at every threshold.

**Activity filters and activity weighting (exploratory, post-hoc, added after all other results; `scripts/e1_activity.py`,
run `e1-activity`; all pools, including the stretch pools of §5.6, on the same 30 tapes).** Activity here is the number of
steps in which a bot's position changed, per 5000-step tape: median 64.4 for P, 4001.9 for N, 1466.8 for C.
- *Filters.* Dropping the least active 25% of each pool, or keeping only bots averaging at least 10, 50 or 100 such
  steps per tape, keeps P − N in N_eff/n between +0.608 and +0.665 (all CIs far above 0) and P − C between +0.348 and
  +0.448. The fixed thresholds remove 11, 19 and 24 P bots and no N bot; P's N_eff falls with its bot count, to 11.2
  of 16 at 100 steps per tape.
- *Weighting.* With w_i a bot's share of its pool's activity and C the correlation matrix, we use
  N_eff_w = 1 / Σ_ij w_i w_j C_ij², the participation ratio of diag(√w) C diag(√w). It is 1 for identical bots and
  1 / Σ w_i² (the Kish effective number, the ceiling) for independent ones. Weighted by trade-steps: P 5.4 [5.3, 5.4]
  (ceiling 8.8), N 3.6 [3.5, 3.7] (ceiling 39.5), C 6.7 [6.5, 7.0] (ceiling 24.3); P − N +1.8 [1.7, 1.9], P − C −1.4
  [−1.7, −1.2]. Weighted by traded volume: P 6.0, N 3.4, C 8.1; P − C −2.0.

So the persona bots that trade are mostly unlike one another (N_eff_w at 0.608 of its ceiling, against 0.090 for N and
0.277 for C), but P's trading is concentrated in a few bots, worth about 8.8 equally busy ones. Counted by bots, personas
buy a lot of diversity; counted by trading, they buy a little over the neutral prompt, and fall below the classic
designs, the direction H1 predicted. The primary verdicts are unchanged; this weighting was not pre-registered. On the C side, its diversity is partly an artefact of how we built it: the five VAL bots
correlate at 0.91 with one another, so that family is nearly one bot.

**The size of N's collapse depends on the fill model.** In the open loop, every passive quote at a price is filled by
the same incoming order, which inflates the correlation among market makers. In the closed loop, where bots compete for
fills, N's mean pairwise correlation falls from 0.49 to 0.08, and N_eff rises from 3.6 to 6.4 of 40. The ordering
P > C > N and the direction of H2 hold in both.

### 5.3 E2: crash amplification (pre-registered)

| market | mean max abs(mid−F)/F | median | mean excess over no-shock twin | median recovery (steps; censored) |
|---|---|---|---|---|
| P | 0.113 | 0.040 | 0.099 | 186 (1 of 50) |
| C | 0.023 | 0.022 | 0.006 | 153 (1) |
| N | 0.029 | 0.031 | 0.007 | 139 (16) |
| background only | 0.015 | 0.014 | 0.007 | 184 (3) |

<!-- figure: fig2_e2.svg | Max |mid − F|/F after the shock per seed and pool, with P without P40 from the leave-one-out run (runs e2-fix, e2-loo-fix). -->

- **H3: supported.** P − C = +0.090 [0.055, 0.128].
- **H3b: supported.** Excess over the no-shock twin, P − C = +0.094 [0.058, 0.133]. Summary: "supported on both".
- Recovery time does not differ between P and C (+16 steps [−38, 66]). 16 of 50 N markets are censored at 1000 steps
  (C: 1); median recovery is similar (139 vs 153 steps).
- Reported alongside, not a pre-registered test: markets traded by the homogeneous N pool show no detectable
  shock-attributable excess dislocation over C (N − C excess +0.001 [−0.000, 0.003]); their raw max is slightly higher
  (+0.006 [0.005, 0.008]).
- No P, C, N or background-only market moved more than 50% from the fundamental before the shock or in its no-shock
  twin, so the deviations measured here need the shock. One P market (seed 5041) exceeded 50% after the shock (0.506).

**What the H3 result rests on (exploratory, post-hoc).** The effect is mostly one bot and one measurement rule:
- **Leave-one-out** (`scripts/e2_robustness.py`, run `e2-loo-fix`). We rebuilt every shock market with one bot removed and
  capacity unchanged; a drop-nothing job reproduces `e2-fix` exactly.
  - Removing **P40**, the 1970s exchange floor specialist, brings P's mean max deviation from 0.113 to 0.023 (C: 0.023),
    and P − C becomes −0.000 [−0.003, 0.003].
  - Removing any other single P bot leaves P's mean max deviation at a median of 0.116 (range 0.066–0.153). Single
    removals re-draw the call order, and the max is path-sensitive. The second-largest drop comes from removing P28, a
    retiree persona that almost never trades (0.066; P − C +0.043 [0.016, 0.075]). So single-removal numbers are noisy
    attributions. P40 is the only removal that brings P to C's level.
  - No single C or N bot moves its pool's value by more than 0.002.
- **Who sets the peak** (`scripts/e2_peak_owners.py`, run `e2-peaks-fix`, which re-runs every P market recording who
  owns each resting order and reproduces the saved prices exactly). P40 owns the best bid at the peak step in 35 of 50
  seeds, and those seeds carry 89% of P's summed max deviation. The market maker owns it in 3 seeds, P28 in 3, and other
  bots in the rest.
- **Mechanism** (`scripts/e2_replay.py`, run `e2-replay-fix`). P40 does what its persona says, keeping two-sided quotes
  and laddering "stabilizing" bids behind them, but it spaces that ladder by its own estimate of recent volatility. When
  the shock clears the bid side, P40's deep bids become the best bid, and the mid falls halfway to them. The median seed
  (5022) is one of the exceptions: at its peak step the only bid is P28's 2-share bid at 94.04, against an ask of 99.10
  (P40 and the market maker), with F at 100.64. In 44 of 50 P seeds the peak falls inside the 100-step shock period.
- **Spike-robust measures** shrink the gap:
  - the max of the 5-step rolling median, P − C = +0.021 [0.004, 0.042];
  - the 99th percentile over the window, +0.012 [−0.001, 0.028] (no difference detected).

  Over the whole window, persona markets were slightly *closer* to the fundamental than classic ones: mean deviation
  −0.002 [−0.003, −0.001]. P markets spend a median of 0 and a mean of 7.8 steps above 5% deviation per seed; C and N
  markets never reach 5%.
- **Price-measure diagnostics** (`scripts/e2_diagnostics.py`, run `e2-diag-fix`). Counting only steps with a two-sided
  book changes P's mean max deviation by less than 0.001. P − C stays positive under the per-step VWAP (+0.037
  [0.019, 0.058]) and the last trade price (+0.31). The last-trade number comes from a few small prints against deep
  bids, and we do not lean on it.
- **The pre-registered metric also understates distress in C.** C markets have no bid on 75 of the 1000 window steps per
  seed on average and fill only 1572 of the 2000 shock shares. On those steps the mid falls back to the best ask, so they
  count as calm.

So H3 is supported as pre-registered, but what it measured is not herding. A single persona bot, through its quoting
rule and the way we defined the price, produced brief gaps in the quoted mid. Across the window, persona markets were
not further from the fundamental than classic ones.

### 5.4 E3: exploratory
- **Hidden twins.** One pair of persona bots has behavior correlation above 0.9: P25 × P33 (0.98), described above.
- **Code vs behavior.** Code similarity barely predicts behavior similarity. Spearman correlation between pairwise code
  similarity and pairwise behavior correlation:

  | pool | token 4-gram | AST 4-gram |
  |---|---|---|
  | P | 0.08 | 0.12 |
  | N | 0.16 | 0.12 |
  | C | 0.14 | 0.16 |

  The N bots share more code with one another (mean token Jaccard 0.12 vs 0.09 in P) and far more behavior.
- **Persona traits.** A persona's stated horizon predicts how often its bot trades. Spearman with activity is −0.55 and
  with turnover −0.62 (horizons coded from short to long). Risk appetite predicts little (|ρ| ≤ 0.22).

### 5.5 Sensitivity (exploratory, post-hoc; runs `sensitivity-fix`, `sensitivity-twin`)
Not pre-registered. Full tables: `results/sensitivity-twin/tables.md` (from `scripts/sensitivity.py` and
`scripts/sensitivity_tables.py`). `sensitivity-twin` repeats `sensitivity-fix` (same means, to every digit) and adds a
no-shock twin per run, so that runaway prices that do not need the shock can be counted (§5.7).

- **E1 ordering holds in every regime tried.** On 10 tapes each in five regimes (base, calm, high volatility, trending,
  jumpy), N_eff/n ranks P (0.70–0.80) > C (0.33–0.44) > N (0.09–0.10). C − P stays negative (−0.34 to −0.47) and P − N
  positive (+0.60 to +0.70), all 95% CIs away from 0. The two E1 readings do not depend on the base tape.
- **E2 depends on market depth and shock size.** With 20 seeds per cell, P − C in mean max deviation:

  | market | shock 1000 | shock 2000 | shock 4000 |
  |---|---|---|---|
  | small (half the background liquidity) | +0.619 [+0.096, +1.581] | +0.471 [+0.418, +0.521] | +0.424 [+0.374, +0.476] |
  | base | +0.026 [−0.006, +0.073] | +0.071 [+0.027, +0.121] | +0.484 [+0.451, +0.513] |
  | large (double the background liquidity) | −0.002 [−0.003, −0.001] | −0.002 [−0.004, −0.001] | +0.005 [−0.001, +0.011] |

<!-- figure: fig3_sensitivity.svg | P − C in mean max deviation by market size and shock size (exploratory, run sensitivity-twin). -->

  The pre-registered setting (base, 2000) is near the edge. With a smaller shock no difference is detected, and in a
  deeper market the gap disappears or reverses slightly. A thinner market or a larger shock makes it much bigger.
- **Without P40, a small excess appears in thin markets and at the largest shock.** P without P40 minus C: no difference
  detected in the base market at the 2000 shock (+0.000 [−0.005, +0.005]); slightly negative at 1000 (−0.006); small but
  positive in the small market at 2000 and 4000 (+0.016, +0.027) and in the base market at 4000 (+0.010). So the "one
  bot" reading of §5.3 holds in the pre-registered setting. In thinner markets the other persona bots add a small
  excess of their own, an order of magnitude below P40's.
- **The thin-market P values are partly runaways.** In the small market, 5 of 20 P seeds run away (|mid − F|/F above
  0.5) before the shock or in their no-shock twin, in every shock size, and up to 9 more exceed 0.5 only after the
  shock. At the base market's 4000 shock, 13 of 20 exceed 0.5 after the shock and none before it. P without P40 never
  exceeds 0.5 in any cell, and neither do C, N or the background-only market. So the large thin-market P − C values
  mix P40's deep bids with prices that run away without the shock; the median P max (0.09 to 0.53 in the small market)
  is the better summary there.

### 5.6 Replication, other models and prompt ablations (exploratory)
Made after the primary analysis with the same template, runners and settings (`scripts/analyze_stretch.py`, runs
`e1-stretch`, `e2-stretch`, `stretch`; 146 more generation calls, all 140 kept bots valid on the first or second attempt).
None of this changes a pre-registered verdict.

| pool (bots) | what changed | N_eff/n open loop [95% CI] | median activity | E2 mean max dev (median) |
|---|---|---|---|---|
| P (40) | primary persona pool, `claude-opus-5-5` | 0.753 [0.741, 0.755] | 0.05 | 0.113 (0.040) |
| P2 (40) | same personas and prompt, 40 new sessions | 0.686 [0.674, 0.694] | 0.09 | 0.026 (0.024) |
| P, personas 1–20 | reference for the 20-bot pools | 0.950 [0.944, 0.952] | | |
| PS (20) | `claude-sonnet-5-5` | 0.754 [0.746, 0.760] | 0.42 | 0.022 (0.022) |
| PH (20; 15 non-flat) | `claude-haiku-5-5` | 0.937 [0.925, 0.946] | 0.09 | 0.014 (0.014) |
| A1 (20) | persona as one line instead of the card | 0.716 [0.702, 0.721] | 0.46 | 0.232 (0.022) |
| A2 (20) | card + "Be original: avoid common, textbook strategies." | 0.983 [0.978, 0.984] | 0.03 | 0.021 (0.021) |
| N, bots 1–20 | reference for A3 | 0.177 [0.173, 0.182] | | |
| A3 (20) | neutral + the same sentence | 0.269 [0.262, 0.276] | 0.96 | 0.030 (0.031) |
| C (40) / N (40) | primary benchmarks | 0.365 / 0.091 | 0.45 / 0.97 | 0.023 / 0.029 |

<!-- figure: fig4_stretch.svg | N_eff/n for the replication, model and ablation pools (exploratory, run stretch). -->

N_eff/n is not comparable across pool sizes (20-bot pools score higher), so each 20-bot pool is compared with the first
20 bots of its reference pool.
- **The E1 reading replicates.** A second persona pool from the same model is a little less diverse than the first
  (P2 − P −0.067 [−0.076, −0.053]) but stays far above the classic designs (C − P2 −0.321) and the neutral pool. The same
  persona's two bots correlate at a median of 0.18 (mean 0.31, lifted by two buy-and-hold personas at 0.98 and 1.00),
  against 0.01 for bots of different personas. The persona
  steers the bot, but two sessions with the same card often write different strategies.
- **The size of the E2 effect does not replicate.** P2 − C is +0.003 [0.001, 0.006] (excess over the no-shock twin
  +0.003 [0.0005, 0.006]). Under the locked rule that would still read "supported on both", but at about 4% of P's
  size. P2's bot for the same P40 card did not reproduce the spike. In this one replication, the large effect looks like
  a property of one generated bot rather than of persona prompting in general.
- **Other models.** Sonnet's persona bots trade far more often and are less diverse than Opus's (PS − P[1–20] −0.196).
  Haiku's 15 non-flat bots score slightly lower (−0.014 [−0.024, −0.001]), even though the smaller n favours them;
  5 of 20 never change position in a 10-step bin.
- **Instructing originality.** Adding "Be original: avoid common, textbook strategies." to the persona card raised N_eff/n a little
  (A2 − P[1–20] +0.033 [0.029, 0.037]), and its bots trade even less. Added to the neutral prompt, it raised diversity
  from 0.177 to 0.269 (+0.091 [0.086, 0.097]). All 20 of those bots still mention inventory or skew in their code
  (run `code-keywords-stretch`), and the pool stays far below every persona pool. A one-line persona bought much less diversity than the full card (A1 − P[1–20] −0.235).
- **Activity again.** Across these pools, the ones that trade less score as more diverse (A2, PH, P) and the ones that
  trade more score lower (PS, A1). The activity confound of §5.2 applies to every comparison in this table.
- **A1's E2 mean is one seed.** In seed 5003 the A1 market's mid ran to 11 times F after the shock (it stayed within
  2% of F before the shock, and within 4% in the no-shock twin). Without that seed A1's mean is 0.028. Two other A1
  markets ran away without the shock's help: seed 5044 reached 0.66 before the shock, and seed 5005's no-shock twin
  reached 0.90. A1 contains no P40 (personas P01–P20 only).
- **E2 for the 20-bot pools is not compared with C.** They run with per-bot limits of 200 shares and 20 per order and
  have no size-matched reference. PS and PH markets fill only 1410 and 1262 of the 2000 shock shares (C: 1572), so
  their low max deviation partly reflects steps with no bid, where the mid falls back to the ask.

### 5.7 Market mixer (exploratory; runs `mixer`, `mixer-twin`)
Forty-bot markets in which a share of the bots (0–100% in steps of 10%) is drawn from P or N and the rest from C, 20
seeds per cell, the E2 shock (`scripts/mixer.py`). The first grid (run `mixer`) produced mids up to 50,000 times F in
P cells. We traced them before using the grid. In the run we traced, P40 had sell orders resting at about 60 and 90 times F. When every other
order on one side of the book is gone, one of those orders becomes the best quote. The market maker quotes around the
mid, so it follows, and the price runs away. In most of those runs this happened before the shock, and it also happened
in the same seed without any shock, so it is not a crash response. The second grid (run `mixer-twin`) adds a no-shock
twin per run and flags a run as a runaway if |mid − F|/F exceeds 0.5 before the shock or in the twin. We chose the 0.5
threshold after seeing the first grid, and several runs lie near it (flagged runs as low as 0.51, unflagged runs up to 0.40), so the means
without runaway runs depend on it; the medians do not, and they are what we report first. All 22 flagged mixer runs
contain P40, and eight more runs, all with P40, exceeded 0.5 only after the shock. The same shock-independent runaway
also occurred in 2 of 50 A1 markets, which contain no P40 (§5.6). So it is a property of the mid-following market maker
plus far-away resting orders, not of one bot. No P, C, N or background-only market of the primary E2 runs ran away
before the shock or in its twin; one primary P market exceeded 0.5 after the shock (§5.3).

<!-- figure: fig5_mixer.svg | Market mixer: median crash depth and recovery time by AI share (exploratory, run mixer-twin). -->

- With N bots, the median crash depth rises slowly from 0.022 (all classic) to 0.031 (all N), with no runaways; the mean
  recovery time (mixer definition, see `scripts/mixer.py`) grows and more runs are censored at high N shares (4 of 20 at 100%).
- With P bots, the median is flat (0.021–0.029) up to 40% AI share and then irregular (0.040 at 50%, 0.147 at 90%,
  0.042 at 100%). The means are dominated by the runs with P40, which is drawn in more runs as the share grows.

The mixer shows what a single unusual bot can do to a market built on a mid-anchored market maker. It does not show a
smooth dose-response from AI share to crash depth.

## 6. Discussion
**The one mind is the default answer.** Forty independent sessions given the same neutral request wrote forty variations
of one strategy. Most of them are passive market makers with inventory skew, and most quote around a microprice
(keyword counts, run `code-keywords`). Their open-loop behavior is nearly one-dimensional: N_eff of 3.6 out of 40, with a mean pairwise correlation of 0.49.
Even when they compete for fills in a closed market, the pool is worth about six independent traders. This resembles
the concentration that the FSB (2024) and the Bank of England (2025) warn about, and that earlier work found among LLM
agents (Tabasi et al. 2026; Ross et al. 2026). In our setting it comes from code written once and run deterministically.
In this simulator it did not produce a larger shock: markets traded by the homogeneous N pool showed no detectable
excess dislocation over classic-design markets (N − C excess +0.001 [−0.000, 0.003]; reported alongside, not a
pre-registered test). Sixteen of 50 N markets had not recovered within 1000 steps (C: 1). Telling the model to "Be original" did not
remove the default: all 20 bots of the A3 pool still manage inventory, and the pool scores 0.27 against the persona
pools' 0.69–0.98 (§5.6, exploratory).

**Personas move the model off its default, partly by making it trade less.** Persona prompts produced a pool more
diverse than our classic-design benchmark, which reverses our pre-registered expectation. Much of that diversity, though,
is bots that trade rarely or buy once and hold, as patient pension managers or dynasty investors would. In a 5000-step
intraday session such bots are mostly flat, and flat bots are mechanically uncorrelated. Restricted to bots that trade
at least half the time, the persona bots are not more diverse than the classic designs. The honest reading is that a
persona changes *what kind* of trader the model writes, including whether it trades at all. It does not obviously make
active strategies more independent of each other. The E1 ordering replicated in a second persona pool from the same
model (§5.6), and the same activity pattern shows up across models and prompt variants: pools that trade less score as
more diverse.

**A market-level metric can be one bot.** The crash result met its pre-registered criterion and survives Bonferroni, yet
it comes from one bot. P40's quoting rule, applied faithfully to its persona ("when nobody else will take the other side,
I have to"), puts thin, deep bids behind its quotes. When the shock clears the bid side, those bids become the best bid and
pull the mid down (35 of 50 peaks). The mid-price rule we pre-registered amplifies that spike. The same rule hides the distress of classic markets,
whose bid side was empty for many steps, because then the mid falls back to the ask. We report H3 as supported, because
that is what the locked rule says. We do not read it as evidence that persona bots herd into crashes. Averaged over the post-shock
window, persona markets were slightly closer to the fundamental. In a second persona pool from the same model and the same
cards the large effect did not recur (P2 − C +0.003 [0.001, 0.006], about 4% of the size). And a sandbox bug that silenced two other persona bots had made the
effect look larger (§5.0). P40, and at least one A1 bot, also expose a weakness of our simulator: far-away resting orders can
become the best quote in a thin book, and the background market maker, which quotes around the mid, follows them
(§5.6, §5.7).

**What we would change.** We would pre-register a spike-robust dislocation measure and a rule for one-sided books. We
would use activity-matched diversity comparisons. We would give the background market maker a reference price that a single resting order cannot move, the way
exchanges use price bands. We would plan replication pools from the start, so that CIs cover the draw of bots and not
only market conditions; the one we added afterwards (§5.6) changed the reading of E2. And we would test the sandbox in
cold worker processes, which would have caught the bug of §5.0 before the lock.

## 7. Limitations
See `docs/limitations.md`.

## References
Only sources we opened are cited; notes on each are in `docs/related_work.md`.

- Avellaneda, M., Stoikov, S. (2008). High-frequency trading in a limit order book. *Quantitative Finance* 8(3), 217–224.
- Bank of England, Financial Policy Committee (2025). Financial Stability in Focus: Artificial intelligence in the
  financial system. April 2025.
- Financial Stability Board (2024). The Financial Stability Implications of Artificial Intelligence. 14 November 2024.
- Gode, D. K., Sunder, S. (1993). Allocative efficiency of markets with zero-intelligence traders. *Journal of Political
  Economy* 101(1), 119–137.
- Khandani, A. E., Lo, A. W. (2007). What happened to the quants in August 2007? Working paper, MIT / SSRN 1015987.
- Kleinberg, J., Raghavan, M. (2021). Algorithmic monoculture and social welfare. *PNAS* 118(22). arXiv:2101.05853.
- Ross, So, De Simone, Pozniak, Lo (2026). Why better models can create riskier systems: evidence from LLM agents in
  financial markets. arXiv:2609.04373.
- Tabasi, Gupta, Vaidya, Rana (2026). A thousand agents, one opinion: effective population collapse in LLM-based
  artificial markets. SSRN preprint, doi:10.2139/ssrn.7416358.

## Appendix A — background market
Background-only market (ZI flow + market maker, no pool bots), 10 seeds × 10,000 steps, run id `bg-facts`
(`scripts/background_facts.py`; the run's metadata flags an uncommitted change elsewhere in the tree at run time).
Median over seeds (mean in parentheses):

| sampling | excess kurtosis of returns | lag-1 autocorr. of returns | lag-1 autocorr. of abs. returns |
|---|---|---|---|
| every step | 2.7 (12.2) | +0.10 (+0.09) | +0.01 (+0.06) |
| every 10 steps | 4.4 (18.0) | +0.08 (+0.12) | +0.20 (+0.24) |
| every 50 steps | 12.8 (20.0) | +0.30 (+0.29) | +0.19 (+0.18) |

Mean |mid − F|/F: 0.0014. Returns are fat-tailed and show volatility clustering at 10-step sampling. Returns are
positively autocorrelated, because the background traders anchor only 30% to the fundamental, so prices drift toward it
with a lag. We chose this calibration for a stable book, not for realism, and we disclose it rather than tune it away.
Speed: 10,000 steps take 0.56 s with background only and 4.7 s with the 40 bots of pool C.
