# LinkedIn posts (each ≤ 1,300 characters)

Three variants. Every number is from `results/aggregate/tables.md` (primary runs `e1-fix`, `e2-fix`) or the
exploratory run named in `docs/paper.md`. Character counts of the text between each pair of markers are computed by
`scripts/check_posts.py`.

**Before posting:** push the repository and deploy the site first; every variant points readers to them. Put the
repository link in the first comment or below the text.

## A. Finding first
<!-- post A -->
I asked one AI model to write 80 trading bots in 80 fresh sessions. Given the same plain request, 40 of them behaved like 3.6 independent traders.

The setup, in a simulator: claude-opus-5-5 (December 2026) wrote 40 bots for very different trader personas and 40 from one plain request. As a benchmark I coded 40 classic strategy designs. Hypotheses were pre-registered first.

1. The plain request gave near-copies: mostly the same inventory-skewed market maker. Adding "Be original" to the request helped a little; every bot still managed inventory.
2. Personas spread the bots out (27.9 effective minds of 37, vs 14.6 of 40 for classic designs), the opposite of what I predicted. Much of that spread is bots that rarely trade.
3. Persona markets showed a bigger price gap after the same shock, as pre-registered. Digging in: it was mostly one bot. In a second batch of persona bots the effect shrank to a sliver.

An automated test found a bug in my sandbox after I locked the plan. I fixed it, re-ran everything, and kept both runs in the repo.

Simulation only, no real money or market data. Code, raw model outputs and the messy parts are in the repo.
<!-- /post -->

## B. Story first
<!-- post B -->
Last night an AI coding agent ran a pre-registered experiment for me while I slept: can forty AI-written trading bots be forty different minds?

One model wrote 40 bots for 40 invented traders (a 1929 margin speculator reading the tape, a pension-fund risk officer, a crypto market maker...) and 40 more from one plain request, each in a fresh session. I coded 40 classic designs as a benchmark and put everything in a simulated order book.

The plain request produced near-copies: 3.6 effective independent traders out of 40. The personas did the opposite of what I predicted and beat the classic designs on diversity, though partly by writing bots that barely trade.

The crash test was the humbling part. Persona markets fell further after the same sell shock, exactly as pre-registered. Then the replays showed it was mostly one bot: a 1970s floor specialist whose deep "stabilizing" bids became the best bid. In a second batch from the same personas the effect shrank to a sliver. And after I locked the plan, an automated test found a sandbox bug that had silenced two bots. Fixed, re-ran, kept both versions.

The lesson I'm keeping: a market-level number can be one bot.

Simulation only. Code and every raw model output are in the repo.
<!-- /post -->

## C. Visual first (to go with the site's hero image)
<!-- post C -->
Forty badges on the left, forty on the right. Same AI model, same simulator, December 2026.

Left: bots written for 40 different trader personas. They behave like 27.9 independent minds out of 37.
Right: bots written from one plain request. They collapse into a few stacks, 3.6 independent minds out of 40. Most are the same inventory-skewed market maker.

For scale, 40 classic strategy designs I coded score 14.6.

The crash test has a twist. Persona markets dropped further after the same shock, as I had pre-registered, but one bot did most of it, and in a second batch of persona bots it shrank to a sliver.

Pre-registered, simulation only, no real money or market data. A test found a bug after I locked the plan; I fixed it, and both runs are in the repo, with every raw model output.
<!-- /post -->

## Character counts
Run `uv run python scripts/check_posts.py`.
