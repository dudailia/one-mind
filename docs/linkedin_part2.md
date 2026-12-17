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

This time an automated search tried 20 ways of asking. The best ones were feedback loops. Each new bot hears what the earlier bots do; a critic replays it, and if it trades too much like one of them, the model gets one revision.

On 30 held-out markets, as pre-registered, 40 fresh bots from the selected recipe behaved like 25.5 independent traders. My 40 classic designs: 6.8.

Then a reviewer agent found a bug in my generator that could have changed which recipe won. I declared a check, generated 40 fresh bots from the runner-up, and they scored 23.6.

What it doesn't show:
- "Different" means uncorrelated trades, the very thing the critic pushed on. These bots respond weakly to prices, and I didn't measure profit.
- In the crash test their markets absorbed a forced sale no better than the classic ones.

Simulation only: bots written by claude-opus-5-5 in December 2026. Code and raw outputs are in the repo.
<!-- /post -->

## B. Process first
<!-- post B -->
The most useful thing in part 2 of my AI-trading-bot experiment wasn't the headline. It was the bug.

The question: can a search over prompts make one model write bots that trade actively and differently? 20 recipes, scored on practice markets. The top three all fed back measurements: list what the earlier bots do, replay each new bot, ask for a revision if it's too similar.

On held-out markets, 40 fresh bots from the selected recipe behaved like 25.5 independent traders, against 6.8 for 40 classic designs. Both pre-registered tests passed.

Then an independent review agent found that a usage-limit pause had made my generator redraw one search bot. With the lost bot restored, the winner's score fell below the runner-up's. I logged it, fixed it with a test, declared a check in advance, and generated 40 fresh bots from the runner-up: 23.6. The conclusion held, but only because I checked.

The fine print: the critic optimized what I measured, so this is diversity by construction. The bots respond weakly to prices, profit wasn't measured, and the crash test showed no advantage.

Simulation only, claude-opus-5-5, December 2026. Code and raw outputs are in the repo.
<!-- /post -->

## C. Tool first
<!-- post C -->
If everyone asks the same AI model for a trading strategy, how would you know your bot is crowded?

I built a research prototype: `onemind scan strategy.py`. It replays a strategy in my simulator and compares its behavior with 660 archived bots. It names the nearest neighbours and gives a crowding score: the share of the archive's trading done by bots that buy when yours buys.

It came out of ONE MIND part 2. Asked plainly, one model wrote near-copies: 3.6 independent traders out of 40. In an automated search over prompts, the recipes that fed measurements back scored highest: show the model what earlier bots do, check each new bot's similarity, ask for a revision. On held-out markets, 40 fresh bots from such a recipe behaved like 25.5 independent traders, against 6.8 for 40 classic designs.

Even those bots are different from each other, not from everything: one of them is among the most crowded bots in the archive.

Caveats: simulation only (bots by claude-opus-5-5, December 2026). "Different" means uncorrelated trades, not profitable ones. Scores are relative to my archive, not to any real market.

Code and raw outputs are in the repo.
<!-- /post -->
