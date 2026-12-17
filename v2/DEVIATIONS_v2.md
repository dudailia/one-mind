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
