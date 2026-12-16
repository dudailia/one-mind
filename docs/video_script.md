# Video script (60 seconds, vertical 9:16, screen recording of the site at 390 px + voice-over)

Every number comes from `results/aggregate/tables.md` (primary runs e1-main, e2-main; exploratory runs e1-subsets,
e2-loo, e2-replay). On-screen captions carry the run id of each number in small type. The badge piles come from
`e1_embedding.json` (average-linkage clusters of the bots' behavior, cut at correlation 0.5).

| time | on screen (vertical) | voice-over |
|---|---|---|
| 0:00–0:06 | Hero: 40 coloured persona badges above 40 grey badges | "If everyone asks the same AI to write their trading bot, is the market turning into one mind?" |
| 0:06–0:15 | Generation log scrolling; caption "in this simulator" | "I asked one model, claude-opus-5-5, to write 80 bots in fresh sessions: forty for different trader personas, forty from one plain request. As a benchmark, I coded forty classic strategies myself." |
| 0:15–0:27 | Grey badges collapse into piles (24, 10, 4) | "The plain-request bots mostly behave alike: forty of them act like 3.6 independent traders, about six when they trade against each other." |
| 0:27–0:38 | Persona badges barely move; caption "27 of 36 vs classic 15 of 40" | "Personas spread them out: 27 minds out of 36, more than the classic designs, which is the opposite of what I predicted. But many persona bots barely trade, and a bot that rarely trades looks independent." |
| 0:38–0:52 | Crash replay, seed 5012, peak step; best bid labelled SPQ; then leave-one-out bar | "After the same shock, persona markets showed a much bigger price gap, as I predicted. But it was mostly one bot: a 1970s exchange specialist whose deep backup bids briefly set the price. Remove it, and the gap shrinks from fourteen points to a fraction of one." |
| 0:52–1:00 | Disclaimer card: "Simulation only. No real money. Bots written by claude-opus-5-5, December 2026." | "So in this simulator, the one mind showed up in the model's default answer. Everything, including the raw model outputs, is in the repo." |
