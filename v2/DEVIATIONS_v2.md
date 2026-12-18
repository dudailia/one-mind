# ONE MIND v2: deviations from PREREGISTRATION_v2.md

Every departure from the locked v2 pre-registration, with the reason and the results it affects.

## Added exploratory analysis (not a deviation from any locked rule): band-only engine variant (2026-12-16, Phase 15)
The Phase 15 re-run of v1's E2 design on the locked v2 engine (run `e2-v1fixed`) removed the persona pool's crash
effect, but the plain-prompt pool N's market became much more volatile than in v1, mostly without any shock. A
decomposition on 4 seeds (no shock, pool N) showed the cause: the market-maker anchor clamp (quotes held within 20 ticks
of the median recent trade price). With the clamp the market maker lags genuine fast moves, which 40 very active and
highly correlated bots exploit; the price band contains the resulting swings. The clamp never binds in background-only
markets, which is why the pre-lock synthetic checks missed it. This is a design weakness, not a code bug, so the
locked engine is **not** changed: every pre-registered v2 analysis uses it. The open-loop primary test replays bots on
background-only tapes, where the v2 engine matches v1 to four decimals (`none` pool), so it is essentially unaffected;
the closed-loop secondary is affected. Added, labelled exploratory: the same E2 re-run with the clamp switched off
(band only, run `e2-v1band`), and the final closed-loop test will also be reported under this band-only variant.

## DV1. Generator bug: usage-limit replies counted as failed validations (bug fix in `v2/gen.py`, 2026-12-16, round 1)
During round 1 the subscription hit its 5-hour usage limit. Calls 154–200 (47 calls) returned the CLI's limit reply
("You've hit your 5-hour limit · resets …", JSON `api_error_status` 429, `api_error` "usage_limit_reached"); no model
ran. The generator's limit check looked only at the reply text with a pattern that missed the "5-hour" wording, so these
replies were recorded as attempts without a code block, and 23 slots were marked failed (R10_crowd_aware all 16, R07
s12–s16, R06 s16, R09 s16; R09 s14's retry). CLAUDE.md requires backing off and retrying on a usage limit, never
failing, so this is a bug. Fix: limit replies are detected from the JSON fields (`is_limit_reply`, tested); `repair-limits`
removes only attempts whose reply was a limit reply (kept in the slot's `discarded_usage_limit_attempts` and listed in
`v2/generation/raw/usage_limit_calls.json`), reopens those slots, and the generator resumes each at the attempt it had
reached (R09 s14 keeps its genuine first attempt, which failed a sandbox rule, and gets its real retry). The 47 calls stay
in `calls.jsonl` and count toward both caps. No valid bot was affected, and no score had been used for any decision
(round-1 scores of the affected recipes were discarded and recomputed after regeneration).

## DV2. Replication pool W2 recipe seed implemented after the lock (`v2/gen.py`, 2026-12-17, before any final generation)
The pre-registration fixes W2's recipe seed as crc32(recipe id + ":final2"), but the locked generator derived the seed
from the phase name only, so a `--phase final --pool W2` batch would have reused W's seed (same per-slot assignments as
W). Fix: `Batch.seed_phase` is "final2" for pool W2 in the final phase, "final" for W and "search" for search batches;
nothing else changes. Made after the search finished and before any final-phase call; no search or W result is affected.
Usage-limit replies in round 3 (23, calls 386–408) were handled by the DV1 detector (backoff, not counted as attempts)
and count toward both caps, as designed.
Note on the winner: R17_critic_tight is sequential with a critic and makes no per-slot assignment, so its recipe seed
does not change any prompt; W2 differs from W only through fresh model sampling and its own sequence of earlier bots.
W2 was generated after W and before any held-out evaluation; its slots are named W201–W240.

## Added exploratory analysis: W2 in the closed-loop runs (2026-12-17)
The pre-registered closed-loop pools are W, C, P, N and background-only. W2 (the replication pool) was added to both
closed-loop runs (`final-cl`, `final-cl-band`) as an exploratory comparison; it is reported with that label and is not
part of any pre-registered secondary measure.

## DV3. Resume bug redrew two search slots; the winner cannot be shown to be the locked rule's winner (found by the Phase 21 skeptic review, 2026-12-17, after the final results)
**What happened.**
- During round 3 a usage-limit stop hit two critic slots after their first attempt had returned valid code but before
  the slot was saved:
  - call 384, R17_critic_tight_s08: the critic found correlation 0.60 with an earlier bot;
  - call 385, R16_critic_structured_s10.
- The generator saved a slot's state only when the slot finished. Both first attempts were therefore never recorded, and
  the run printed "State saved".
- On resume both slots were drawn again from scratch: calls 409 and 414 for R17 s08. Under the intended procedure each
  slot would have kept its first attempt and received one critic revision.
- No other slot lost a call: calls 384 and 385 are the only genuine calls no slot references. W and W2 lost none.

**Effect.** The intended outcome cannot be reconstructed, because the revisions never ran. The one computable bound is
each recipe's search score with the lost first attempt, unrevised, in place of the redrawn slot (run `dv3-sensitivity`,
`v2/scripts/dv3_sensitivity.py`):
- R17 0.8443 → 0.7904;
- R16 0.6842 → 0.6708.

On that bound R13_critic_strict (0.842) would have been the winner. A revision is chosen only when it lowers the
critic's penalty, so the bug-free R17 score lies somewhere around or above that bound; whether it would still have
been above R13's 0.842 is unknown.

The pre-registered test therefore remains a valid test of R17's fresh pool on held-out tapes, but **R17 cannot be shown
to be the winner the locked rule would have picked.** The three critic recipes were statistically tied at the top in
any case, and their search bots score the same on held-out tapes (run `final-explore-search`).

**Fix.** `v2/gen.py` now checkpoints a slot after every attempt and resumes from the recorded attempts, reusing a
recorded revision instead of drawing again (test: `test_stop_during_revision_keeps_the_first_attempt`, which fails on
the old code).

**Added sensitivity analysis, declared here before any of its bots exist.** A fresh 40-slot pool from R13_critic_strict
(the winner on the computable bound), pool `X13`. It is generated with the fixed generator from the remaining budget
(worst case 120 of the 122 calls left; the cap stops it at 700 if usage-limit replies consume calls). It is evaluated on
the held-out tapes the same way as W, against the saved C and P runs (run `final-x13`), and reported as exploratory.

## Exploratory addition (owner request after the final results): noise baseline (run `noise-baseline`)
Not pre-registered; changes no label. 40 random traders that never read market data, each copying one W bot's per-step
trade probability and trade-size distribution (`v2/scripts/noise_baseline.py`), replayed on the held-out tapes and
scored like W, plus price response on the same tapes for W, W2, X13, C, P and the noise pool. The script reads the
held-out configuration and is listed in `tests/v2/test_v2_isolation.py`'s allowed set with the other exploratory
held-out scripts.
