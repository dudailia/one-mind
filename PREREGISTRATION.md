# ONE MIND — pre-registration (DRAFT until committed in Phase 3)

Locked at commit: `<fill>`   Date: `<fill>`
Generating model (as reported by `claude -p`): `<fill>`

## Pools (fixed before any behavioral analysis)
- P (persona): 40 generated, `<n>` valid. N (neutral): 40 generated, `<n>` valid. C (classic designs): 40, `<n>` valid.
- Validation rule: one automated retry with the error message; then failed. Failed bots are reported, not replaced.

## Primary hypotheses
**H1 (one mind).** Normalized effective number of minds, `N_eff / n_valid`, is lower for pool P than for pool C.
Support if the 95% bootstrap CI of the difference (C − P) lies entirely above 0.

**H2 (personas don't buy diversity).** Pool P is no more diverse than pool N: the 95% CI of `N_eff/n` (P − N) includes 0 or lies below it.
(Reported either way; a clearly positive difference means personas do add diversity, and that is a finding too.)

**H3 (crash amplification).** After an identical shock, markets traded by pool P show a larger max |price − fundamental| / fundamental than markets traded by pool C.
Support if the 95% CI of the difference (P − C) lies entirely above 0.

## Design
- Open-loop tapes for H1/H2: `<n>` tapes, seeds `<list>`, `<steps>` steps each. Bootstrap over tapes, 10,000 resamples.
- Closed-loop markets for H3: `<n>` seeds per pool, seeds `<list>`; shock size and step `<fill>`.
- Everything else (code similarity, hidden twins, persona traits) is exploratory and labeled so.

## Exclusions
Only runs where the engine raised an error. Bots disabled mid-run by the sandbox stay in, with their behavior recorded as zero after disablement, and the count is reported.

## Null results
If a CI includes the null value, the write-up says "no effect detected in this simulator" with the CI, and leads with it as prominently as a positive finding would be led.
