# ONE MIND v2, "the diversity engine": pre-registration

Status: **LOCKED** (2026-12-16). The lock commit is the first commit in which this line reads "LOCKED"; its hash and this
file's sha256 are recorded in `PROGRESS.md` ("v2" section). Written before any v2 bot was generated and before any v2 search,
critic or held-out tape was made, and before any v1 bot was run on the v2 engine. The v2 engine, metrics, replay code,
generator, recipe builder, shared lists and the ten round-1 recipes are committed in the lock commit and frozen with it
(skeptic pre-lock review: `reviews/phase-14.md`; every blocker and major finding was addressed before the lock).
Deviations go in `v2/DEVIATIONS_v2.md`.

v1 (pools P, N, C; `PREREGISTRATION.md`; runs e1-fix, e2-fix and the exploratory runs) is frozen and is not changed by
anything below. Everything in v2 is in this simulator, with bots written by claude-opus-5-5 in December 2026.

## Question
v1 found that 40 plain-prompt bots behave like 3.6 independent traders, and that persona bots only look diverse
because most of them barely trade (exploratory, run `e1-activity`: activity-weighted N_eff 5.4 for P vs 6.7 for the
classic designs C). Can an automated search over ways of prompting one model find a recipe whose bots are both active
and behaviorally different, so that a **fresh** 40-bot pool beats C, and P, on activity-weighted N_eff **on held-out
tapes**?

## Engine (v2)
The v2 engine (`v2/engine.py`, `v2/tape.py`) is built on v1's `onemind/market.py` and `onemind/tape.py` (subclass and
copy; v1 files untouched) with exactly two changes, both aimed at the weakness v1 disclosed (the market maker quoted around a
midpoint that a single deep resting order could drag far away, and nothing bounded the move):
1. **Price band (limit up / limit down).** Reference price = volume-weighted average trade price over the previous 300
   steps (the previous reference if there were no trades; F0 at the start). Band = reference × (1 ± 0.05), rounded inward
   to ticks, updated at the start of each step. An incoming buy may not execute above the upper band and an incoming sell
   may not execute below the lower band: a market order becomes a limit order at the band whose unfilled part is
   cancelled, and a limit order priced beyond the band is repriced to the band. This applies to every participant
   (background, market maker, bots, the shock seller). The quoted midpoint used by the engine, the snapshot and the crash
   metric is computed from the best bid and ask clamped into the band (a resting order outside the band is not
   executable, so it does not set the price): if only one side has orders, the midpoint is that side's clamped best
   price; if the book is empty, the previous midpoint, clamped. The observation's `mid` is this clamped midpoint, while
   `best_bid`, `best_ask` and the depth show the raw book, so `mid` can differ from (best_bid + best_ask)/2 when a quote
   lies outside the band. Resting orders are not repriced when the band moves; an incoming order can still trade with a
   resting order that now lies outside the band on the incoming order's favorable side (for example a buy filling a
   stale sell below the lower band). No trading halts (a simplification, disclosed).
2. **Market maker anchor.** The Avellaneda–Stoikov market maker centers its quotes on the clamped midpoint, as in v1,
   but never more than 20 ticks from the median of the last 20 trade prices, and never outside the band (the midpoint
   if fewer than 20 trades exist). In normal conditions this is v1's anchor; a single far-away order that sets the best
   quote cannot drag it away from where trading happens. Everything else about the market maker is unchanged.
   *How these parameters were chosen (before this lock, with no v2 bot, no v1 bot and no v2 or held-out seed):* on
   seeds 0–5 with a synthetic deep-bid test bot and a 2000-share shock, anchoring on the trade median alone made the
   background-only dislocation worse than v1 (about 3.3% vs 1.4%), because the market maker followed the shock's own
   fills down; the clamp at 20 ticks kept the background-only case near v1 (1.6%) and cut the deep-bid case from 5.8%
   (v1) to 3.4%. Band width 5% and window 300 steps follow the shape of US limit-up/limit-down bands, rescaled.
3. **Seeded randomness inside bot code (sandbox, `v2/sandbox2.py`).** Every explicit seed a bot passes to numpy's random
   API is mixed with the replay's seed, so a hard-coded `default_rng(42)` cannot repeat its draws across the two
   replays of the noise guard. Bots that do not seed explicitly are unaffected (no C or N bot seeds; this can only change
   bots that hard-code seeds).
The bot observation is identical to v1. The v2 interface text (`v2/recipes/_shared/interface.txt`) is v1's plus one
sentence describing the band and a required first-line comment `# Strategy: <one sentence>`. Tests (`tests/v2/`):
aggressive orders never execute beyond the band; share and cash conservation, limits and determinism hold; a single
far-away resting order moves neither the market maker's anchor nor the midpoint; hard-coded seeds are caught by the
noise guard. **The engine, sandbox change, replay code and `v2/metrics.py` are frozen at this lock**, before v1's pools
are run on the v2 engine and before any generation; later changes only for bugs, each logged in `v2/DEVIATIONS_v2.md`
with every affected result re-run. Phase 15 then re-runs v1's E2 design under the v2 engine as an exploratory comparison;
v1's primary results stay exactly as they are.

## Tapes and seeds (all new; disjoint; `v2/experiments/*.yaml`)
| use | seeds | size | who may read it |
|---|---|---|---|
| search tapes (open loop) | 7000–7019 | 20 tapes × 5000 steps | search scoring |
| critic tapes (open loop) | 7900–7902 | 3 tapes × 2000 steps | recipes, during generation only |
| **held-out tapes** (open loop) | **9000–9029** | 30 tapes × 5000 steps | final evaluation only |
| **held-out closed-loop markets** | **9500–9549** | 50 markets × 3000 steps | final evaluation only |
| Phase 15 comparison (v1 E2 seeds) | 5000–5049 | as v1 E2 | exploratory only |

**Held-out isolation.** The held-out tapes and markets are not generated, and no bot is run on them, until the winning
recipe is committed (`v2/results/search/winner.json`). Only the final evaluation scripts read `heldout.yaml`; a test
fails if any other v2 code, recipe, template, configuration or search output mentions the held-out design or its seed
range (prose documents excepted). The recipe-designer subagent sees only recipes and search-tape scores. The final
pool is generated fresh after the search ends; no search bot is in it or counts toward the final result.

## Measures (binding; implemented in `v2/metrics.py`, tested in `tests/v2/test_v2_metrics.py`)
- **Behavior:** as v1, the signed position change per 10-step bin, concatenated over tapes. Open-loop replay with v1's
  shadow-fill model (v2 tape module), identical limits for every bot (max position 100, max order 10, 10 orders/step).
- **Activity** of a bot = mean number of steps per tape in which its position changed (trade-steps).
- **Market-driven guards** (a search would otherwise reward bots that trade on random numbers or on the step counter,
  which look active and independent without being different strategies). Each bot is replayed twice on every tape, with
  its random number generator seeded from (tape seed, bot id) and from (tape seed, bot id + "#B"):
  - *noise-driven*: correlation between its two replays (concatenated bins) below **0.5**;
  - *clock-driven*: mean correlation of its behavior between pairs of different tapes, aligned by bin, above **0.5**.
- **Idle** = failed validation, zero variance, noise-driven or clock-driven. Idle bots get weight 0 and activity 0.
  Guards are applied identically to every pool (W, P, N, C and every search pool), on the tapes being evaluated. On v1
  data (already public) the clock guard flags no C or N bot and three persona bots that trade 2–19 steps per tape; only
  two persona bots use randomness at all. Closed-loop measures use the idle set from the held-out open-loop tapes.
- **Activity-weighted N_eff** (primary metric): N_eff_w = 1 / Σ_ij w_i w_j C_ij², with w_i = bot i's share of the pool's
  trade-steps over the tapes (non-idle bots) and C their Pearson correlation matrix over the concatenated bins. 40
  independent equally active bots → 40; identical bots → 1; ceiling = Kish count 1/Σw_i². No active bot → 0.
- **Median activity** of a pool = median over all its slots, idle and failed slots counting as 0.
- **Activity floor:** a pool meets the floor if its median activity is at least pool C's median activity on the same
  tapes (point estimates).

## Search (Phases 16–17)
- **Recipes:** ten round-1 recipes (`v2/recipes/R01`–`R10`, committed in the lock commit): persona card + activity
  requirement; plain prompt + activity (control); taxonomy family; observation channel; holding-period bucket;
  sequential "unlike these"; critic loop; factorial channel × horizon × follow/fade; persona + channel + horizon;
  "crowd-aware". Each is a template plus params for one shared builder (`v2/recipe_lib.py`, `v2/gen.py`).
- **Content rule (so the author cannot hand-write the pool through the model):** outside its placeholders a template
  contains no digits, no code and no code fences (`lint_template`, tested); strategy content enters only through the
  shared lists (24 one-line taxonomy families, 12 observation channels, 4 horizon buckets, v1's 40 persona cards), all
  committed in the lock commit and never changed during the search. No list item contains code or a parameter value
  apart from the holding-period ranges of the horizon buckets. The taxonomy is a generic textbook list that includes the
  eight families of pool C among its 24 (disclosed). Every rendered prompt is saved with its call. A recipe is a deterministic function of (slot index, recipe seed, and, for sequential recipes, the earlier bots of
  the same batch and their critic-tape behavior). Search batches use recipe seed crc32(recipe id + ":search"); the final
  pool uses crc32(recipe id + ":final") and 40 slots, otherwise the recipe is run exactly as committed.
- **Generation:** each model call is a fresh `claude -p` session with v1's isolation flags, `--model claude-opus-5-5`,
  in an empty temporary directory, `ANTHROPIC_API_KEY` removed; the served model is recorded and a mismatch stops the
  run. Validation rule as v1: one automated retry with the error message, then failed (an idle slot). Generated code is
  never edited. Every call is logged in `v2/generation/raw/calls.jsonl`; every bot is saved byte-for-byte.
- **Round 1:** every recipe, 16 slots each, scored on the search tapes.
- **Score:** S = (N_eff_w / 16) × min(1, median activity / C's median activity), both on the search tapes (16 slots;
  failed slots count as idle). Reported with each score, not used in selection: a bootstrap CI over search tapes (2,000
  resamples, seed 1717) and a leave-one-bot-out jackknife standard error (the bootstrap ignores bot-sampling noise,
  which dominates at 16 bots).
- **Rounds 2 and 3:** the top 4 recipes by S so far are kept; the `recipe-designer` subagent writes exactly **5** new
  recipes per round (mutations or combinations of the kept recipes, same content rule), seeing only recipes and
  search-tape scores; each new recipe is run with 16 slots and scored the same way.
- **Winner** = among recipes whose worst-case cost for 40 slots (40 × maximum calls per slot) fits the v2 budget left
  after the search, the one with the highest S over all three rounds (tie: fewer model calls per slot). Recorded with all
  scores in `v2/results/search/winner.json` and committed before any held-out data exists.
- **Budget:** at most 520 calls for the search and 700 in total for v2. A batch is started only if the remaining budget
  covers its worst case (16 slots × maximum calls per slot); a recipe that cannot be run is reported as not run. Every
  recipe run, score and bot is reported, including the losers.

## Final evaluation (Phase 18)
- **Pool W:** the winning recipe, 40 fresh slots (W01–W40), generated after `winner.json` is committed.
- **Open loop:** W, C, P, N (v1 bot files, unchanged) replayed on the 30 held-out tapes under the v2 engine (two replays
  per bot for the noise guard).
- **H4 (primary):** N_eff_w(W) > N_eff_w(C). **H5 (primary):** N_eff_w(W) > N_eff_w(P). Paired bootstrap over held-out
  tapes (the same resampled tapes for all pools), 10,000 resamples, seed 2027, percentile 95% CI of the difference. Labels
  (v1's rule plus the floor): **supported** if the CI is entirely above 0 *and* W meets the activity floor; **opposite**
  if the CI is entirely below 0; **not supported (activity floor failed)** if the CI is not entirely below 0 but W's
  median activity is below C's; otherwise **no difference detected**. The claim "W beats both C and P" requires H4 and H5
  both supported (an intersection test, so no multiplicity correction is needed for it); Bonferroni 97.5% CIs are
  reported alongside for each test on its own.
- **Robustness labels (binding, M3).** Activity weighting by trade-steps rewards churning small trades, and 10-step bins
  reward copies of one signal at different lags. H4 and H5 are recomputed (same bootstrap) with (a) weights = gross
  binned position change instead of trade-steps and (b) 100-step bins. A "supported" verdict that is not also
  "supported" under both checks is reported as **"supported but fragile"**, naming the check that failed.
- **Correlation-only check (binding qualifier, M2).** A pool can beat C partly by spreading its trading evenly (a
  higher Kish ceiling) while its bots are more correlated. N_eff_w / ceiling is reported for W and C with a bootstrap CI
  of the difference. If H4 is supported but this difference has a CI entirely below 0, the headline must say that W beat
  C by spreading activity more evenly, while its active bots were more correlated than C's.
- **If W does not beat C, that is the headline**, reported with the same prominence as a positive result.

## Secondary (pre-specified, reported, not hypothesis tests)
- W vs N on N_eff_w; unweighted N_eff/n (v1's metric) for all four pools; volume-weighted N_eff; N_eff_w with the guards
  off; with stricter guards (noise threshold 0.8, clock threshold 0.2); a reliability-corrected N_eff_w (off-diagonal
  correlations divided by the square root of the two bots' self-agreements); the number of idle bots per pool by reason.
- **Overfitting check:** the winner's search score S vs W's score computed the same way on held-out tapes
  (N_eff_w / 40 × floor multiplier against C's held-out median).
- **Closed loop on the v2 engine:** W, C, P, N and a background-only market on the 50 held-out market seeds, v1's E2
  design (3000 steps; 2000 shares sold over 100 steps from step 1500; max |mid − F|/F over steps 1500–2499; equal total
  capacity 4000 / 400). Mean max deviation per pool and paired bootstrap differences vs C (10,000 resamples, seed 13);
  closed-loop N_eff_w from the no-shock twin runs.
- **Replication draw:** if the budget left after W covers W2's worst case (40 × maximum calls per slot), a second fresh
  40-slot pool W2 from the winning recipe (recipe seed crc32(recipe id + ":final2")) is generated and evaluated the
  same way (bootstrap over tapes describes market conditions, not another draw of bots).
- **Exploratory, after the primary results are written:** the search bots of the top 4 recipes on the held-out tapes
  (separates tape overfitting from bot-sample luck).

## Exclusions
As v1: only runs where the engine raised an error; an engine exception aborts the whole run, the bug is fixed, the run
is repeated, and the fix is logged. Bots disabled mid-run stay in with zero behavior after disablement.

## Scope of inference
CIs resample tapes, not bots or recipes. The held-out tapes are new draws from the same background-market generator as
the search tapes, so "held-out" means unseen market paths, not a different market. The search picks the best of many
noisy recipe scores, so the winner's search score is biased upward; the fresh pool on held-out tapes is the unbiased
test. Sequential and critic recipes behave differently at 40 slots than at the 16 the search measured (longer lists of
earlier bots; lists cycle after their length); that scale-up is part of what the final test measures. W's prompt
describes the price band; P, N and C were written for v1 without it. A win would show that one prompting recipe
produced one diverse, active 40-bot pool in this simulator, not that real AI-written strategies are diverse.

## Binding files
This file; `v2/metrics.py`, `v2/engine.py`, `v2/tape.py`, `v2/sandbox2.py`, `v2/evalpool.py`, `v2/recipe_lib.py`,
`v2/gen.py`; `v2/experiments/`; `v2/recipes/_shared/`; v1's `bots/P`, `bots/N`, `bots/C` (`BINDING_V2` in
`v2/binding.py`). The final evaluation refuses to run unless these are unchanged since the lock commit (bug fixes
logged in `v2/DEVIATIONS_v2.md` excepted) and `winner.json` is committed.
