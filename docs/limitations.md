# Limitations

ONE MIND is a simulation study. Everything below limits what its numbers can mean. Findings are about bots written by one
Claude model (`claude-opus-5-5`, via `claude -p`) in December 2026, trading one synthetic stock (FLSH) in this simulator.
Nothing here was traded live, with real money, or on real exchange data, and nothing here shows that findings transfer to
real markets.

## The market
- **Not a real market.** One synthetic asset, a jump-diffusion fundamental, zero-intelligence background flow anchored
  partly to the fundamental, and one Avellaneda–Stoikov market maker with a known volatility parameter. Parameters were
  calibrated on the background-only market so that it is stable and roughly two-sided; they were not fitted to data.
- **Stylized facts are partial** (`results/bg-facts/facts.json`, 10 seeds): fat tails yes but uneven across seeds (median
  excess kurtosis 2.7 / 4.4 / 12.8 at 1 / 10 / 50-step sampling; means are higher, driven by seeds with large fundamental
  jumps); volatility clustering only at short lags; returns are *positively* autocorrelated (median +0.10 / +0.08 / +0.30)
  and more so at longer horizons,
  because prices lag the diffusing fundamental. Real equity returns are close to uncorrelated. Trend-following is
  therefore easier to profit from here than in most real markets, which can shape what bots do in the closed loop.
- **Large shocks empty the book.** At 2000 shares over 100 steps, about 6% of the shock goes unfilled with background
  liquidity alone (e2-fix, background-only market: 1873 of 2000 filled); larger shocks saturate (the dislocation stops growing because the bid side is empty).
- **The background market maker follows the mid.** It quotes around the current mid, so a bot's far-away resting order
  that becomes the best quote in a thin book can drag the market maker, and the price, with it. This never happened in
  the primary E2 markets (no market moved more than 50% from F before the shock or in its no-shock twin), but it did in
  22 of the 180 mixed persona/classic markets (10–90% persona share) of the exploratory mixer, all with bot P40 present (run `mixer-twin`), and in
  2 of 50 markets of the A1 ablation pool, which has no P40 (plus one A1 market that ran away after the shock). It is a
  property of the mid-following market maker plus far-away resting orders, not of one bot. The 0.5 threshold that
  defines a runaway was chosen after seeing the first mixer grid. Real exchanges use price bands and reference prices that would stop it.
- **Bots dominate the closed-loop market by design.** 40 bots with 100-share limits are large relative to the background flow
  (8 zero-intelligence orders per step plus one market maker quoting 20 shares a side). E2 asks what happens when the active traders are mostly one kind of bot; it is not a realistic
  market-share scenario.

## The open-loop measurement (E1)
- **Shadow fills.** Bots are replayed alone against a recorded tape, and their orders do not move the market. Fills come
  from a queue-position-aware model against recorded depth and arrivals; it is an approximation (it ignores, for example,
  that a bot's resting order changes who trades with whom). Every pool sees the same tapes and the same fill model.
- **Passive quoters look more alike in the open loop.** Every bot is replayed alone, so every resting quote at a price is
  filled by the same incoming order, which inflates correlation among market-makers (skeptic review M3). The pre-registered
  closed-loop N_eff (from E2 runs without the shock, where bots compete for fills) and each pool's passive share are
  reported next to the open-loop result.
- **What "behavior" means.** Signed position changes in 10-step bins. Two bots that trade the same direction at different
  moments within a bin look alike; two bots that do the same thing a few bins apart look different. Bins of 1 and 50 steps
  are reported as sensitivity analyses.
- **The participation ratio is biased** in small samples and treats anti-correlated bots as redundant (a momentum bot and
  its exact contrarian count as one dimension). We use 15,000 bins per bot and report a shuffled null to show the bias
  floor. Our N_eff is not the N_eff = N/[1+(N−1)ρ] of Tabasi et al. (2026), and the numbers must not be compared.
- **Zero-variance bots** (bots whose position never changes across a 10-step bin edge on any tape; in `e1-fix` P10 and
  P29 never traded and P28 was flat at every bin edge) are excluded from N_eff (pre-registered); their count is
  reported, because a pool with many idle bots is less diverse in a way N_eff does not see.

## The pools
- **Pool C is a benchmark we built, not ground truth about human diversity.** Its diversity depends on our choice of eight
  families with five parameter settings each. A different choice (more families, wider parameter ranges) would change
  C's N_eff. The comparison P vs C asks whether persona-prompted LLM bots are more or less diverse than *this* reasonably
  spread set of classic designs.
- **One model, one month, one prompt template, for the primary results.** Results may differ for other models, other
  prompts, temperature or effort settings, and later model versions. Exploratory pools from Sonnet and Haiku (20 bots
  each) and prompt ablations are reported in the paper (§5.6); they are small and were not pre-registered. A Fable pool
  was planned, but every Fable request was served by Opus, so it was retired. `claude -p` was run with its default sampling settings; we did not control
  temperature.
- **Personas are archetypes we wrote** (with a subagent). Different persona sets could produce different diversity.
- **Validation selects.** Failed bots are excluded from behavior (and reported). If failures are not random, the valid
  pool is a selected sample.

- **H2 compares framings, not only cards.** The neutral prompt asks for "a profitable intraday trading strategy"; the persona
  prompt asks what the trader "would actually run". Both contain the same interface text.

## The sandbox
- The sandbox (AST allow-list, a numpy namespace without module objects, restricted builtins, a wall-clock budget) is a
  defence against accidental misuse by generated code, not a security boundary against a determined adversary. Bots ran
  on the author's machine.
- Timeouts are the one wall-clock-dependent path; every timeout is counted and reported per run. Under heavy parallel load a
  borderline bot could time out in one run and not another.
- **A sandbox bug silenced two bots in the first primary runs.** numpy's own lazy imports went through the bots'
  restricted import hook in fresh worker processes and were refused; P04 and P35 swallowed the error. It was found
  after the lock, fixed, and both experiments were re-run (`e1-fix`, `e2-fix`), extending the pre-registered exclusions rule, which covers engine errors, to a bug
  that raised none (a recorded deviation); the old runs
  are kept and compared (`DEVIATIONS.md`). Validation and tests had missed it because numpy was already warm there; a
  test now checks that bot behavior does not depend on that.
- The static rules over-block some harmless code (`global`/`nonlocal`, the name `type`, attribute names such as `.info` or
  `.load` even on the bot's own object) and the prompt did not list every rule. They were applied identically to every
  pool at generation and at final validation; failures they caused are counted.

## What the results depend on (found after the analysis; see DEVIATIONS.md)
- **One bot drives most of the crash result.** H3/H3b are supported as pre-registered, but removing a single persona bot
  (P40) takes P − C from +0.090 to −0.000 [−0.003, 0.003] (exploratory leave-one-out, run `e2-loo-fix`). Single-removal
  attributions are noisy: removing a near-silent bot (P28) also cuts it to +0.043, because a removal re-draws the call
  order and the max is path-sensitive. P40 owns the best bid at the peak in 35 of 50 seeds (run `e2-peaks-fix`).
  Market-level metrics over 40 bots can be dominated by one quoting rule.
- **The large crash effect did not recur.** A second persona pool from the same model and cards (P2, exploratory)
  showed a tiny excess (P2 − C +0.003 [0.001, 0.006], about 4% of P's; the locked sign rule would still read
  "supported"). The E1 ordering did replicate.
- **The crash gap depends on market depth and shock size** (exploratory sensitivity, runs `sensitivity-fix` / `sensitivity-twin`). At the
  pre-registered setting it is near an edge. With a 1000-share shock or double the background liquidity, no P − C gap is
  detected (or it is slightly negative). With half the liquidity or a 4000-share shock it is several times larger. The E1 ordering
  (P > C > N in N_eff/n) held in all five tape regimes tried.
- **Homogeneity did not mean a bigger shock here.** The most homogeneous pool (N) showed no detectable shock-attributable
  excess dislocation over C (+0.001 [−0.000, 0.003]); this simulator does not show that behavioral monoculture amplifies
  shocks.
- **The mid-price rule.** The pre-registered dislocation uses the mid; with an empty bid side the mid falls back to the
  best ask (calm-looking), and with a thin, deep bid it falls halfway to that bid (spiky). Both happen in our data, in
  different pools. A spike-robust measure (5-step rolling median) shrinks the P − C gap from 0.090 to 0.021; over the
  whole window, persona markets are slightly closer to F (−0.002 [−0.003, −0.001]).
- **Sparse bots look independent.** The median persona bot trades in 5% of 10-step bins. Rarely-moving series are
  mechanically uncorrelated, so N_eff rewards inactivity. Activity-matched comparisons (exploratory) remove P's
  advantage over C among bots active at least half the time. Weighting each bot by how often it trades (exploratory,
  run `e1-activity`) brings the persona bots from 27.9 minds to 5.4, against 3.6 for the neutral bots and 6.7 for the
  classic designs: the persona-vs-neutral gap shrinks a lot, and the persona bots fall below the classic designs.
  Dropping rare traders by count, by contrast, leaves N_eff/n of the remaining persona bots near 0.7.
- **Open-loop fills inflate the similarity of market makers.** The neutral pool's N_eff is 3.6 of 40 open loop and 6.4
  closed loop.
- **Intraday horizon.** 5000-step tapes favour short-horizon strategies; persona bots with multi-day or multi-year
  horizons mostly sit flat, which is part of why they look diverse.

## Statistics
- Bootstrap CIs are percentile intervals over tapes (E1) or seeds (E2). Tapes and seeds are the resampling units; bots are
  not resampled, so CIs describe uncertainty about market conditions for *these* bots, not about what a different draw of
  40 bots from the same model would give. (The exploratory replication pool P2 speaks to that question: E1 replicated; the E2 effect recurred only at about 4% of its size.)
- Four primary tests (H1, H2, H3, H3b). Verdicts use uncorrected 95% CIs (pre-registered); Bonferroni-adjusted 98.75% CIs
  are reported next to each, and every verdict survives them.
