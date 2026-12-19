# LinkedIn posts (each ≤ 1,300 characters)

Three variants, each leading with the plain-prompt finding. Every number is in `results/aggregate/tables.md` (primary
runs `e1-fix`, `e2-fix`; the activity-weighted counts are exploratory, run `e1-activity`); `scripts/check_numbers.py`
checks this. Character counts of the text between each pair of markers are computed by
`scripts/check_posts.py`.

**Before posting:** push the repository and deploy the site first; every variant points readers to them. Put the
repository link in the first comment or below the text.

## A. Finding first
<!-- post A -->
I asked Claude for a trading bot 40 times, in fresh sessions, with the same plain request. The 40 bots behaved like 3.6 independent traders.

That is the clearest result of a pre-registered experiment I ran in a simulated market. claude-opus-5-5 (December 2026) wrote those 40 bots and 40 more for very different trader personas. As a benchmark I coded 40 classic strategy designs.

1. The plain request gave near-copies: mostly the same inventory-skewed market maker.
2. Personas made the bots unlike each other: 27.9 effective minds of 37 by count. But most persona bots barely trade. Weighted by how often each bot trades, they count as 5.4 minds: more than the plain request (3.6), fewer than the classic designs (6.7).
3. Persona markets showed a bigger price gap after the same shock, as pre-registered. It was driven by one bot and a weakness of my simulator: that bot's deep bids became the best bid once the shock emptied the book, and the quoted price fell toward that single order. A second batch of persona bots didn't repeat it.

An automated test found a sandbox bug after I locked the plan. I fixed it, re-ran, and kept both runs.

Simulation only, no real money or market data. Code and raw model outputs are in the repo.
<!-- /post -->

## B. Story first
<!-- post B -->
Last night an AI coding agent ran a pre-registered experiment for me while I slept: are forty Claude-written trading bots forty different minds?

Not if they all get the same request. One model, 40 fresh sessions, one plain prompt: the bots behaved like 3.6 independent traders, mostly the same inventory-skewed market maker.

Giving each session a different invented trader (a 1929 margin speculator reading the tape, a pension-fund risk officer, a crypto market maker...) spread the bots out: 27.9 effective minds of 37. A robustness check took some air out of that. Most persona bots barely trade, and weighted by trading they count as 5.4 minds, below the 40 classic designs I coded as a benchmark (6.7).

The crash test was the humbling part. Persona markets fell further after the same sell shock, as pre-registered. The replays showed one bot, a 1970s floor specialist whose deep "stabilizing" bids became the best bid, plus a weakness of my simulator that let the quoted price fall toward that single order. A second batch of persona bots didn't repeat it. And after I locked the plan, an automated test found a sandbox bug. Fixed, re-ran, kept both.

The lesson I'm keeping: a market-level number can be one bot.

Simulation only. Code and every raw model output are in the repo.
<!-- /post -->

## C. Visual first (to go with the site's hero image)
<!-- post C -->
Forty badges on the left, forty on the right. Same Claude model, same simulator, December 2026.

Left: bots written from one plain request. They collapse into a few stacks, 3.6 independent minds out of 40. Most are the same inventory-skewed market maker.
Right: bots written for 40 different trader personas. By count, 27.9 independent minds out of 37. But most of them barely trade: weighted by how often each bot trades, 5.4. For scale, 40 classic strategy designs I coded score 6.7 on that measure.

The crash test has a twist. Persona markets dropped further after the same shock, as I had pre-registered, but that came from one bot and a weakness of my simulator, and a second batch of persona bots didn't repeat it.

Pre-registered, simulation only, no real money or market data. A test found a bug after I locked the plan; I fixed it, and both runs are in the repo, with every raw model output.
<!-- /post -->

## Character counts
Run `uv run python scripts/check_posts.py`.
