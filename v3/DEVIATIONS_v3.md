# Part 3: deviations from `v3/DECLARATION.md`

1. **Stacks (after the first scoring, 2026-12-28).** The declaration says stacks are cut as in v1 (average linkage at
   correlation 0.5). v1 clusters the persona, plain and classic pools together; the evaluator committed before generation
   clustered each pool alone, which gave v1's plain pool 22/10/4/2/1/1 instead of the published 24/10/4/1/1. It now follows v1
   and stops if it does not reproduce v1's stack sizes. The new plain pool is 39 + 1 both ways. Stacks are descriptive: no
   N_eff, interval, relabeling test or reading rule uses them, and none of those numbers changed. The first, uncommitted
   `summary.json` was replaced. The mismatch was already visible in the stand-in run on v1's bots that validated the
   evaluator just before the first call; it was only noticed at the first real scoring.
2. **Added after seeing the result, labelled post-hoc:** count N_eff of the two plain pools at v1's two sensitivity bin
   sizes (1 and 50 steps).

## Notes on the declaration (not deviations)
- The declaration states v1's CLI version (2.1.348) and effort (`high`). v1's own call log records neither. Both were read
  from the Claude Code session files on the owner's machine for the session that generated v1; they cannot be checked
  from this repository. Part 3 logs both for every call.
- The price-response measure does not separate reading prices from being filled by them. The random traders of
  `noise-baseline` send only market orders, so they are a floor for chance, not for passive quoting.
- After the independent review (`reviews/part-3.md`) the code was committed and the scoring re-run, so that `summary.json`
  cites the commit that produced it.
