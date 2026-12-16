# ONE MIND: are forty AI-written trading bots forty minds? A pre-registered simulation study

Ilia Duda (Northeastern University). Draft, December 2026. Code, bots, raw generation log and results:
this repository. All numbers below are produced by `scripts/aggregate.py` from saved results and carry run ids.

> This is a simulation. Nothing was traded live, with real money, or on real exchange data. Findings are about bots
> written by one Claude model (`claude-opus-5-5`) in December 2026, in this simulator.

## Abstract
<!-- RESULTS: written after the analysis, from results/aggregate/tables.md -->

## 1. Question
Retail and professional traders increasingly ask the same large language models to write their trading code. If thousands
of traders with different backgrounds get their strategies from one model, the market may contain fewer independent
decision rules than it has traders. We test a narrow, measurable version of this worry: when one model writes forty bots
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
  tests for share and cash conservation, no crossed book, FIFO, and engine-enforced limits (273 tests in the full suite, including sandbox, tape and determinism tests).
- **Fundamental.** Geometric Brownian motion with Poisson jumps (per-step σ = 0.0003, jump rate 0.0005, jump s.d. 1%).
  Bots never observe it.
- **Background liquidity.** Zero-intelligence traders (Poisson, 8 arrivals per step; 15% market orders; limit prices
  around a noisy belief anchored 30% to the fundamental and 70% to the mid; orders expire after a geometric lifetime of
  mean 40 steps) and an Avellaneda–Stoikov market maker with a known σ, quoting 20 shares a side every step.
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
<!-- RESULTS: written after the analysis, from results/aggregate/tables.md -->

## 6. Discussion
<!-- written after the analysis -->

## 7. Limitations
See `docs/limitations.md`.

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
