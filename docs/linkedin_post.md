# LinkedIn post (≤ 1300 characters)

Character count of the text between the markers: see the line at the end (computed with Python `len`).

<!-- post -->
If everyone asks the same AI to write their trading bot, is the market turning into one mind?

I tested it in a simulator. One model (claude-opus-5-5) wrote 120 bots in fresh, independent sessions: 40 for very different trader personas, 40 from one plain request, 40 classic designs as a benchmark. Hypotheses were pre-registered before I looked at any behavior.

What I found:

1. The one mind is real, but it is the default answer. Forty sessions with the same plain request wrote nearly the same bot: 3.6 effective independent traders out of 40.

2. Personas spread the bots out (27 of 36), the opposite of what I pre-registered. Much of that spread, though, is persona bots that rarely trade.

3. Persona markets showed a much bigger price gap after the same shock, as pre-registered. Then I dug in: it was one bot, a "1970s exchange specialist" whose deep bids briefly set the price. Remove it and the gap disappears.

Simulation only, no real money or market data. Code, every raw model output and the messy parts are in the repo.
<!-- /post -->

Characters: 1036
