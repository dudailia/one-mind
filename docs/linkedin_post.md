# LinkedIn post (≤ 1300 characters)

Character count of the text between the markers: see the line at the end (computed with Python `len`).

<!-- post -->
If everyone asks the same AI to write their trading bot, is the market turning into one mind?

I tested it in a simulator. One model (claude-opus-5-5, December 2026) wrote 80 bots in fresh, independent sessions: 40 for very different trader personas, 40 from one plain request. As a benchmark I coded 40 classic strategy designs (8 families x 5 settings). Hypotheses were pre-registered before any behavior of the generated bots was computed.

What I found:

1. The one mind showed up in the default answer. Forty sessions with the same plain request wrote bots that mostly behave alike: 3.6 effective independent traders out of 40 in a replay test, 6.4 when they trade against each other.

2. Personas spread the bots out (27 of 36, vs 14.6 of 40 for the classic designs), the opposite of what I pre-registered. Much of that spread, though, is persona bots that rarely trade.

3. Persona markets showed a much bigger price gap after the same shock, as pre-registered. Then I dug in: it was mostly one bot, a 1970s exchange specialist whose deep bids briefly set the price. Remove it and the gap shrinks from 14 to 0.3 percentage points.

Simulation only, no real money or market data. Code, every raw model output and the messy parts are in the repo.
<!-- /post -->

Characters: 1251
