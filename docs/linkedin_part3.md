# LinkedIn post, part 3 (draft, ≤ 1,300 characters)

Every number is in `v3/results/aggregate/tables_v3.md` (exploratory runs `e1-opus56`, `opus56`); `uv run python -m
v3.check_copy` checks the numbers and the length. Post it after part 1.

<!-- post A -->
I asked a newer Claude for the same trading bot, 40 times. Still one mind. More so, actually.

In part 1, 40 fresh sessions of Claude Opus 5.5 got one plain request. In my simulated market their bots behaved like 3.6 independent traders.

I sent Opus 5.6 the same request, byte for byte. Same market tapes, same scoring. Its 40 bots behave like 2.1, and 39 of them trade alike. Almost all their volume is passive: market makers again.

They aren't random. All 40 bots' trades line up with price moves, about twice as strongly as the older model's. Part of that comes with being a market maker: price moves fill your quotes.

Is it a new habit? Partly. A 5.6 bot correlates with a 5.5 bot at 0.48, as two 5.5 bots do (0.49). Two 5.6 bots: 0.67.

A different trader persona per session still spreads them out: 30.8 effective minds of 39 by count. Weighted by how often each bot trades, that drops to 6.8, about the same as 40 classic designs I coded (6.7). No clear change from the older model.

Limits: exploratory, rules committed before the first call. One draw of 40 bots per request; the tool running the sessions had updated too. Simulation only, no real money or market data.

See the two pools side by side: https://one-mind-lac.vercel.app/#v3
<!-- /post -->
