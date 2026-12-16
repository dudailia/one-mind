# ONE MIND — pre-registration

Locked at commit: see `PROGRESS.md` ("PREREGISTRATION.md locked at commit …", with this file's sha256). The lock commit is
the first commit in which this line reads "LOCKED". Status: **DRAFT**
Generating model (as reported by `claude -p` in the JSON `modelUsage` field): `<fill>`

## Pools (fixed before any behavioral analysis of P or N)
- P (persona): 40 generated, `<n>` valid. N (neutral): 40 generated, `<n>` valid. C (classic designs): 40, `<n>` valid.
- Validation rule: one automated retry (a fresh session given the original prompt, the failed code and the error
  message); then failed. Failed bots are reported, not replaced.
- Final-sandbox rule (added before any behavior was seen, see PROGRESS.md D7): every bot is re-validated under the final
  sandbox; a bot that fails is treated as failing validation at its last attempt (attempt 1 → automated retry with the new
  error; attempt 2 → failed). Re-validation outcome: `<fill>`.
- Generation details: `claude -p --safe-mode --tools "" --output-format json --no-session-persistence
  --disable-slash-commands --strict-mcp-config --model opus`, fresh empty temp directory per call, prompts in
  `generation/prompts/`, all calls logged in `generation/raw/calls.jsonl`. P and N jobs were interleaved in a seeded random
  order. Pool C was written by the author from 8 named human designs × 5 parameter settings (`scripts/make_pool_c.py`) and
  committed before any behavioral data existed.

## Behavior measure and the effective number of minds
- Behavior of a bot on a tape = its signed position change, summed in non-overlapping **10-step bins** (5000 steps → 500
  bins per tape). Tapes are concatenated (30 tapes → 15,000 bins per bot).
- Correlation matrix (Pearson) of the pool's bots over the concatenated bins → `N_eff = (Σλ)² / Σλ²` (participation
  ratio). Normalized `N_eff / n`, where n = number of bots included.
- **Zero-variance rule:** a bot whose behavior has zero variance over the (resampled) concatenated tapes is excluded from
  that matrix and from n; the count of such bots is reported.
- Bots disabled mid-run stay in, with zero behavior after disablement (see Exclusions). A bot whose `__init__` raises on a
  tape has zero behavior on that tape.

## Primary hypotheses
**H1 (one mind).** Normalized effective number of minds, `N_eff / n_valid`, is lower for pool P than for pool C.
Support if the 95% bootstrap CI of the difference (C − P) lies entirely above 0.

**H2 (personas don't buy diversity).** Pool P is no more diverse than pool N: the 95% CI of `N_eff/n` (P − N) includes 0
or lies below it. (Reported either way; a clearly positive difference means personas do add diversity, and that is a
finding too.)

**H3 (crash amplification).** After an identical shock, markets traded by pool P show a larger max |price − fundamental|
/ fundamental than markets traded by pool C. Support if the 95% CI of the difference (P − C) lies entirely above 0.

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
- Recovery time (secondary, reported, not a hypothesis test): steps from shock start until |mid − F|/F is at or below the
  same run's pre-shock 95th percentile (steps 500–1499) for 50 consecutive steps; censored at 1000.

## Reported alongside, not hypothesis tests
- N_eff of each pool under a shuffled null (each bot's series circularly shifted by an independent random offset within
  each tape, 5 seeds), to show how much of N_eff < n is synchrony rather than small-sample bias.
- Sensitivity: bin sizes 1 and 50 steps.
- E2 pool N and a background-only market ("none") on the same seeds; excess max deviation over the same seed without the
  shock.
- Everything else (code similarity, hidden twins with behavior correlation > 0.9, persona traits) is exploratory and
  labeled so.

## Exclusions
Only runs where the engine raised an error. Bots disabled mid-run by the sandbox stay in, with their behavior recorded as
zero after disablement, and the count is reported.

## Null results
If a CI includes the null value, the write-up says "no effect detected in this simulator" with the CI, and leads with it
as prominently as a positive finding would be led.

## Known before locking (disclosed in DEVIATIONS.md)
Pool C's N_eff on one 3000-step development tape (0.49 / 0.34 / 0.17 normalized at bins 1 / 10 / 50). No behavior of
pools P or N.
