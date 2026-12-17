# LinkedIn posts, part 2 (each ≤ 1,300 characters)

Three variants about ONE MIND part 2. Every number is in `v2/results/aggregate/tables_v2.md` (pre-registered run
`final`; closed loop `final-cl`; exploratory runs labelled there) or part 1's `results/aggregate/tables.md`.
`v2/scripts/check_v2_copy.py` checks the numbers and the character counts.

**Before posting:** push the repository and deploy the site first; every variant points readers to them. Put the
repository link in the first comment.

## A. Result first
<!-- post A -->
Part 2 of my AI-trading-bot experiment: can you prompt one model into writing genuinely different bots?

In part 1, 40 fresh sessions with the same plain request gave bots that behaved like 3.6 independent traders.

This time an automated search tried 20 ways of asking, scored on practice markets. The winner was a feedback loop, not a clever persona. Each new bot hears what the earlier bots do. A critic then replays it, and if it trades too much like one of them, the model gets one revision.

On 30 held-out markets, as pre-registered, 40 fresh bots from that recipe behaved like 25.5 independent traders. The 40 classic designs I coded as a benchmark: 6.8. A second fresh batch: 32.5.

What it doesn't show:
- "Different" means uncorrelated trades, which is exactly what the critic pushed for. I didn't measure whether these bots make money.
- In the pre-registered crash test, their markets were not detectably calmer than the classic ones.
- The winning recipe's search score was partly luck; fresh batches scored lower.

Simulation only: bots written by claude-opus-5-5 in December 2026, no real money or market data. Code and raw outputs are in the repo.
<!-- /post -->

## B. Lesson first
<!-- post B -->
Telling an AI model "don't write what everyone else writes" made its trading bots less diverse. Measuring them and telling it what was wrong made them diverse.

That's part 2 of ONE MIND, a pre-registered simulation. Part 1: one model, 40 sessions, one plain prompt → bots that behaved like 3.6 independent traders.

An automated search tried 20 prompting recipes. The one that warned the model about the typical AI strategy came last. The top three all had a critic: replay each new bot on test markets and, if it trades too much like an earlier bot, send the finding back for one revision.

On held-out markets, 40 fresh bots from the best recipe counted as 25.5 independent traders against 6.8 for 40 classic designs. Both pre-registered tests passed, including the robustness checks.

The honest fine print: the critic optimized the very thing I measured, so this is diversity by construction. I didn't test whether the bots are any good. And the crash test on my locked simulator showed no difference.

Simulation only, claude-opus-5-5, December 2026. Code, prompts and every raw model output are in the repo.
<!-- /post -->

## C. Tool first
<!-- post C -->
If everyone asks the same AI model for a trading strategy, how would you know your bot is crowded?

I built a research prototype: `onemind scan strategy.py`. It replays a strategy in my simulator and compares its behavior with 660 archived bots. It names the nearest neighbours and gives a crowding score: the share of the archive's trading done by bots that buy when yours buys.

It came out of ONE MIND part 2. The question was whether a search over prompts could make one model write genuinely different bots. Asked plainly, the model wrote near-copies: 3.6 independent traders out of 40. The winning recipe measured each new bot against the earlier ones and asked for a revision when it was too similar. On held-out markets, 40 fresh bots from it behaved like 25.5 independent traders, against 6.8 for 40 classic designs.

Measurement was the difference, and that is also what the scanner does.

Caveats: simulation only (bots by claude-opus-5-5, December 2026). "Different" means uncorrelated trades, not profitable ones. The scores are relative to my archive, not to any real market. The crash test showed no difference on my locked engine.

Code and raw outputs are in the repo.
<!-- /post -->
