# ONE MIND v2: deviations from PREREGISTRATION_v2.md

Every departure from the locked v2 pre-registration, with the reason and the results it affects. None yet.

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
