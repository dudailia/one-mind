# Skeptic review: Phases 0 and 1 (plus the bias-relevant parts of the Phase 2 design)

Reviewed at HEAD `2f7805b` (2026-12-16 01:13 EST) while P/N generation was still running. I did not run or analyze any bot in `bots/P` or `bots/N`.

## What I checked myself
- `uv run pytest -q`: 180 passed in 3.3 s. `ruff check .` is clean.
- Speed, 10k steps: background-only 0.53–0.54 s (3 seeds). With the 40 pool-C bots in `run_market`: 4.55–4.63 s (2 seeds, 0 disabled).
- Byte identity: all 10 valid P/N bots so far match their `generation/raw/*.code.py` exactly, and also match a fresh `extract_code` of the stdout JSON. No stray files. All 12 calls report `claude-opus-5-5`, with no rate limits.
- Moment bootstrap: `neff_from_moments` on a weighted resample equals `neff_of_behavior` on the stacked resample (5.928767501 in both).
- Look-ahead (Q1): I found none. Snapshots copy the trade deques (`market.py:274-275`), so a stored tape cannot see later trades. F enters only through the ZI anchor, after the bot turn (`market.py:410`). Shadow fills use `arrivals[t]`, which come after the decision. Bots can infer F indirectly from ZI order placement, but that is legitimate price discovery and is the same for every pool.
- Related work: **not verified**. No web tool was available and curl is denied. The classic citations ([7], [13], [14], [12]) match what I know. I cannot check [1]–[5] (2026).

## Findings

**M1 (major): the pre-registration contradicts itself and the code on the normalizer.** `PREREGISTRATION.md` H1/H2 say `N_eff / n_valid`. The "Behavior measure" section says n = bots included after the zero-variance rule, which is what `metrics.py:26-35` and `analyze_e1.py:44` compute. "Exclusions" says only engine-error runs are excluded. The choice between these changes the comparison whenever pools have different numbers of inert bots. Fix it before the lock: pick one normalizer, write it identically in H1, H2 and Exclusions, and report the other as a sensitivity.

**M2 (major): sparse bots inflate N_eff mechanically, and this probably favors P.** A bot that trades in a handful of 15,000 bins has near-zero correlation with everything, so it adds about one full "mind". Personas include "trades very rarely" archetypes (`personas.yaml:207, 306, 416`). N is told "intraday" (`neutral.txt:1`), and C bots are always in the market. So H2 (P − N), and H1 in C's favor being *rejected*, can be produced by inactivity rather than independent thinking. Fix: pre-register a sensitivity that restricts to bots active in ≥ X% of bins (fix X now), and report activity next to N_eff. `analyze_e1.py:116` already computes `frac_active_bins`.

**M3 (major): open-loop shadow fills inflate correlation among passive quoters (Q4).** Each bot is replayed alone (`tape.py:71-168`), so every quoter gets filled by the same ZI arrival with no competition. Reproducer (`/private/tmp/claude-501/s/434676776399/scratchpad/mmcorr.py`): four dummy quoters (half-spread 1/2/3 and at-touch), tape seed 1000, 10-step bins. Open-loop pairwise correlations were 0.37–0.73. Closed loop on the same seed gave 0.16–0.62. The at-touch quoter fell from 0.41–0.48 to 0.16–0.20. A pool with more market makers therefore gets a lower N_eff purely from the fill model. Fix: pre-register a closed-loop sensitivity (single-pool N_eff from the E2 no-shock positions), report the share of each pool's bots that are passive vs taking, and label H1/H2 "under open-loop shadow fills".

**M4 (major): the H3 primary metric is confounded by baseline dislocation.** `analyze_e2.py:83-86` tests raw `max_dev`. A pool of 40 bots sending up to 400 shares a step of market orders can dislocate the price with no shock at all, which would "support" H3. The code already computes `excess_max_dev` (shock minus the no-shock twin). Make it primary or co-primary before the lock.

**M5 (major): the P and N prompts differ in more than the persona card.** `neutral.txt:1` asks for a "profitable intraday" strategy. `persona.txt:1` asks for what "this trader would actually run… true to how they think". The prompts cannot change mid-generation. Instead, state in the pre-registration that H2 compares "persona card + authenticity framing" against "profit + intraday framing", not the persona card alone. Neither prompt leaks the hypothesis.

**M6 (major): the primary measurement code has no tests.** No test imports `onemind/tape.py` or `onemind/metrics.py`. Add tests for:
- the participation ratio on the identity and on all-ones;
- moments == stacked;
- shadow fills: marketable vs depth, queue-ahead, limits;
- a no-look-ahead test: perturb `arrivals[t+1:]` and assert that the observations and positions up to t are unchanged.

**M7 (major): inference scope (Q3).** The bootstrap is paired and correct: one weight vector is applied to every pool (`metrics.py:94-98`, `analyze_e2.py:23-30`). But it resamples tapes only, so the CIs are conditional on these 40 specific bots. That does not support claims about "bots Claude writes" in general. Say "conditional on the generated bots" in the pre-registration. Optionally add a bot-subsampling (m-out-of-n) sensitivity.

**m1: the C pool is not built to look diverse; if anything the opposite.** It has 8 families × 5 settings, one shared execution template (`make_pool_c.py:46-51`), and trend vs contrarian families that are anti-correlated. The participation ratio counts anti-correlation as redundancy, so C's N_eff is pushed down and the design leans against H1. Disclose this. Also report mean signed correlation and mean |correlation|. The bin size was chosen after seeing C's N_eff; that is disclosed in `DEVIATIONS.md` and acceptable.

**m2: background market (PROGRESS.md:56-59).** Return autocorrelation is +0.31 at 50-step sampling (min 0.21 across seeds). This is now disclosed, but it belongs in `PREREGISTRATION.md` and the limitations doc as well: it hands a common trend signal to every trend follower. The kurtosis "10–35" figure is a mean dominated by one seed (1-step: median 3.0, max 159). Report medians.

**m3: common random numbers break in E2.** `market.py:426-428` draws the ZI lifetime only if the order rests, so `rng_zi` diverges across pools after the first full fill. The pairing then holds only for the F path. Draw the lifetime unconditionally.

**m4: E2 capacity scaling.** `run_e2.py:31-36` uses the file count, not the number of bots that actually instantiated. Rounding also leaves total capacity unequal (for example, 38 × 11 = 418 vs 400). Cash is unconstrained, so "equal capital" means equal position capacity. Say that.

**m5: the sandbox rejects benign code.** `sandbox.py:32-42` bans names like `info`, `source`, `core`, `io` and `lib` on *any* object: `self.info = 1` fails. `global`/`nonlocal` and `type()` are banned without being mentioned in `interface.txt`, and N11 failed attempt 1 on `nonlocal`. The rules apply to every pool equally, but validity partly depends on naming luck. Report first-attempt failure causes per pool.

**m6: shadow fills under-fill laddered quotes.** `tape.py:144, 158`: the queue ahead of a deeper order double-counts depth already consumed for the shallower order. This biases against bots that quote several levels.

**m7: traceability.** `results/bg-facts/facts.json` meta shows `git_dirty: true` at `18bccb0`, but `background_facts.py` was first committed in `3876a03`. Rerun from a clean tree. All Phase 0–2 commits fall within 00:49–01:13, so git order cannot show that C was "written before any behavioral data". Phrase it as the commit order plus the author's statement.

**m8: other small items.**
- `validate.py:24-30`: the docstring says "first" block, the code takes the longest.
- Timeouts are wall-clock under 10 parallel workers. Report timeouts per pool.
- CI has never run (no remote).

## Verdict: **pass with fixes**

The Phase 0/1 engineering is sound, and I found no fundamental leak or look-ahead. M1, M2, M3 (sensitivity only), M4, M5 (disclosure) and M7 must be resolved in `PREREGISTRATION.md` **before the lock**. M6 should land before the primary runs.

### PLAN.md acceptance checklist
| Item | Status |
|---|---|
| P0 skeleton, uv, ruff, pytest, .gitignore | met |
| P0 CI (lint + tests) | met as a file; not verifiable as a run (no remote) |
| P0 related work, 8–15 sources | met (15) |
| P0 sources actually opened | not verifiable (no web access) |
| P0 five-sentence novelty statement that acknowledges prior work | met |
| P1 GBM + jumps fundamental, ZI flow, A–S market maker | met |
| P1 LOB, matching, event log, engine-enforced limits | met |
| P1 bot interface as specified | met (with D6 leniency) |
| P1 sandbox per CLAUDE.md | met (over-blocks, m5) |
| P1 property tests pass | met (180/180) |
| P1 background stylized facts reported honestly | met as of `2f7805b` in `PROGRESS.md`; not yet in the limitations doc or the pre-registration |
| P1 10k steps < 60 s | met (0.54 s background-only; 4.6 s with 40 bots) |
