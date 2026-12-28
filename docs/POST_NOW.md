Ask Claude for a trading bot 40 times. You get about four.

I did exactly that: 40 fresh sessions, one plain request. In my simulated market the 40 bots behaved like 3.6 independent traders. Most were the same inventory-skewed market maker.

Then 40 more sessions each got a different trader persona, and I coded 40 classic strategy designs as a benchmark. The plan was pre-registered; claude-opus-5-5 wrote the bots in December 2026.

1. By count, personas look like a cure: 27.9 effective minds of 37.
2. But most persona bots barely trade. Weighted by how often each bot trades, they count as 5.4 minds: more than the plain request (3.6), fewer than the classic designs (6.7).
3. Persona markets showed a bigger price gap after the same shock, as pre-registered. It was driven by one bot and a weakness of my simulator, and a second batch of persona bots didn't repeat it.

An automated test also found a sandbox bug after I locked the plan. I fixed it, re-ran, and kept both runs.

Simulation only: no real money, no real market data. The generated bots are published exactly as the model wrote them.

Play with it: https://one-mind-lac.vercel.app
Code and raw outputs: https://github.com/dudailia/one-mind
