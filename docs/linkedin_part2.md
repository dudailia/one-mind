# LinkedIn posts, part 2 (each ≤ 1,300 characters)

Three variants about ONE MIND part 2. Every number is in `v2/results/aggregate/tables_v2.md` (pre-registered run
`final`; closed loop `final-cl`; exploratory runs, including the noise baseline `noise-baseline`, labelled there) or part 1's `results/aggregate/tables.md`.
`v2/scripts/check_v2_copy.py` checks the numbers and the character counts.

**Before posting:** push the repository and deploy the site first; every variant points readers to them. Put the
repository link in the first comment.

## A. Result first (leads with: uncorrelated on paper, not more resilient)
<!-- post A -->
Part 2 of my AI-trading-bot experiment, in one line: uncorrelated on paper, not more resilient in the crash test.

In part 1, 40 fresh sessions of one model, given the same request, wrote bots that behaved like 3.6 independent traders.

In part 2 an automated search tried 20 ways of prompting. The best were feedback loops: each new bot hears what the earlier ones do, and a critic asks for a revision if it trades too much like one of them. On 30 held-out markets, as pre-registered, 40 fresh bots behaved like 25.5 independent traders. My 40 classic designs: 6.8.

Then I ran the check I should have planned. 40 random traders that never look at prices, matched to those bots' activity, score 39.0. On this measure the bots sit at 65% of pure noise. They aren't noise: 85% react measurably to price moves, against 1 in 40 random traders. But they react about half as much as the classic designs.

And in a crash test their markets absorbed a forced sale no better: the same shock-driven deviation, fewer shares bought, slower recovery.

Also disclosed: a reviewer agent found a generator bug; the runner-up recipe scored 23.6.

Simulation only: bots by claude-opus-5-5, December 2026. Code and raw outputs are in the repo.
<!-- /post -->

## B. Process first (same lead)
<!-- post B -->
Uncorrelated on paper, not more resilient in the crash test. That's where part 2 of my AI-trading-bot experiment landed, and how I got there matters more than the headline.

The question: can a search over prompts make one model write bots that trade actively and differently? 20 recipes, scored on practice markets. The winners fed measurements back: tell the model what earlier bots do, replay each new bot, ask for a revision if it's too similar.

On held-out markets, 40 fresh bots behaved like 25.5 independent traders, against 6.8 for 40 classic designs. Both pre-registered tests passed.

Then a reviewer agent found a generator bug that could have changed the winner. I declared a check and generated 40 bots from the runner-up: 23.6.

The check that changed the story came last. 40 random traders, matched to the bots' activity and never looking at prices, score 39.0. So the bots sit at 65% of pure noise. They do react to prices (85% detectably, against 1 in 40 random traders), but about half as much as the classic designs. And in a crash test their markets absorbed a forced sale no better.

Low correlation is easy to get and easy to overrate.

Simulation only, claude-opus-5-5, December 2026. Code and raw outputs are in the repo.
<!-- /post -->

## C. Tool first (same lead)
<!-- post C -->
Uncorrelated on paper, not more resilient in the crash test. That's part 2 of my AI-trading-bot experiment, and it's why I built a crowding scanner rather than a "diversity generator".

Asked plainly, one model wrote near-copies: 3.6 independent traders out of 40. A search over prompts found recipes that feed measurements back, and on held-out markets 40 fresh bots behaved like 25.5 independent traders, against 6.8 for 40 classic designs.

But 40 random traders, matched to those bots' activity, score 39.0. Being uncorrelated says little on its own: the bots react to prices about half as much as the classic designs, and in a crash test their markets were no more resilient.

What does help is knowing who trades like you. The prototype, `onemind scan strategy.py`, replays a strategy in my simulator, compares it with 700 archived bots, names the nearest neighbours and gives a crowding score: the share of the archive's trading done by bots that buy when yours buys. Even the diverse bots aren't different from everything: one of them is among the most crowded in the archive.

Caveats: simulation only (bots by claude-opus-5-5, December 2026). A low crowding score is not a good strategy. Scores are relative to my archive, not to any real market.

Code and raw outputs are in the repo.
<!-- /post -->
