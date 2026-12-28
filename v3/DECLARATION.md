# ONE MIND part 3: does a newer model still think as one mind?

Exploratory replication. **Declared, committed and pushed before any call to `claude-opus-5-6` was made for it.** It is
not a pre-registered confirmatory test and has no hypotheses with verdicts; this file fixes the design, the measures and
how the result will be read, so that none of them can be chosen after seeing the bots. Departures go in
`v3/DEVIATIONS_v3.md`. v1 and v2 results, bots, runs and registrations are frozen and are not changed by this.

## Question
In v1, 40 bots written by `claude-opus-5-5` from one plain request behaved like 3.6 independent traders, and 40 persona
bots like 27.9 by count but 5.4 when weighted by how often each bot trades. If the same requests go to `claude-opus-5-6`,
do its bots still behave like a handful?

## Bots
- **N56**: 40 bots from v1's neutral prompt. **P56**: 40 bots from v1's persona prompt, one per v1 persona card
  (P01–P40). The prompts are built by v1's own code (`scripts/generate.py`) from v1's templates; the generator refuses to
  start unless every first-attempt prompt has the same sha256 as the v1 call for the same bot id.
- One fresh headless session per bot, same command line as v1 except `--model claude-opus-5-6` (v1 used the alias `opus`,
  served by `claude-opus-5-5`). Same validation, same rule: one automated retry with the error message, then the bot is
  marked failed and stays in the counts. Jobs are shuffled with v1's seed so the two pools are interleaved.
- **Cap: 100 calls**, every call counted, including retries, usage-limit replies and errors. If the cap is reached, the
  missing bots are reported as not generated; the cap is not raised. A usage-limit reply or empty error is not an attempt
  by the bot: the generator stops, and the slot is redone later.
- **Model check on every output:** the model names in the JSON output must be exactly `["claude-opus-5-6"]`. Any other
  value stops the run, and that output is not used as a bot (it stays in the raw log).
- Bots are never edited. No bot is dropped for what it does.

## Tapes and measures (all from v1 and the v2 noise baseline, code unchanged)
1. **Count N_eff**: v1's E1. Same runner (`scripts/run_e1.py`), 30 tapes (seeds 1000–1029), 5,000 steps, 10-step bins,
   zero-variance bots excluded; paired bootstrap over tapes with v1's settings (10,000 resamples, seed 7). Reported as
   N_eff and N_eff/n.
2. **Activity-weighted N_eff**: as run `e1-activity` (trade-step weights, same tapes, 2,000 resamples, seed 310).
3. **Price response**: as run `noise-baseline`: the 30 held-out v2 tapes, two replays per bot, the same guards, and the
   correlation of each active bot's 10-step position change with the previous bin's return (also same bin, next bin, and
   the share of bots with a detectable response). Shown beside the saved noise pool Z (random traders), N, P and C. N was
   not in that run's price-response table; it is computed here from its saved positions with the same function.
   The held-out tapes were already used in v2, so they are not fresh; no choice here depends on them.
4. The evaluator must reproduce the saved v1 and v2 numbers for P, N, C and Z exactly, or it stops.

Secondary: P2 (v1's second persona pool) as the scale of draw-to-draw variation for persona pools; activity; share of
passive fills; behavior stacks (average linkage, cut at correlation 0.5); activity-weighted N_eff on the held-out tapes;
and a **merged pool**: N and N56 together (80 bots), with the mean correlation within and between the two models, to see
whether the two models write the same bot or two different ones. The crash test (E2) is not repeated.

## How it will be read (fixed now)
- **"Still one mind", plain prompt.** Benchmark: the classic designs C on the same measure.
  *Yes* if N56 is below C on both count N_eff/n and activity-weighted N_eff (both paired 95% intervals of N56 − C below 0).
  *No* if it is below C on neither. *Mixed* otherwise. The same rule is applied to P56 and reported next to it.
- **Change from Opus 5.5** (N56 − N, and P56 − P), count N_eff/n and activity-weighted N_eff. The tape intervals hold the
  bots fixed, so they understate how much a new draw of 40 bots would differ. The comparison therefore also uses a
  relabeling test: the 80 bots of the two pools are relabeled at random into two groups of 40 (10,000 times, seed 56) and
  the difference recomputed. We say the newer model is *more* or *less* diverse only if the tape interval excludes 0
  **and** the two-sided relabeling p is below 0.05; otherwise "no clear change". Two measures and two pools are four
  comparisons; no correction is made, and they are read as exploratory.
- **Price response** is descriptive: medians and detectable shares beside Z. No threshold decides anything.
- The headline is the plain-prompt answer, whatever it is, with the N_eff numbers of both models beside it. A null or an
  unwelcome result gets the same place on the page.

## Known differences from v1 (cannot be removed)
- The Claude Code CLI is 2.1.358; v1 used 2.1.348. The harness's own system prompt may differ. Session effort is `high` in
  both. A difference between the pools is therefore a difference between model plus harness, not the model alone.
- v1 ran its calls one at a time; this runs four at a time. Sessions are independent either way.
- One draw of 40 bots per prompt, in this simulator, in December 2026. Nothing here transfers to real markets.
