# Video script (~90 seconds, screen recording of the site + voice-over)

Every number below comes from `results/aggregate/tables.md` (run ids e1-main, e2-main; exploratory runs e1-subsets,
e2-loo, e2-replay). Say "in this simulator" on screen at least once; keep the disclaimer card at the end.

| time | on screen | voice-over |
|---|---|---|
| 0:00–0:08 | Hero: 40 coloured persona badges, 40 grey badges | "Everyone is asking AI to write their trading bots. If thousands of traders get their code from the same model, are they still thousands of traders?" |
| 0:08–0:20 | Generation log scrolling: fresh `claude -p` sessions | "I asked one model, claude-opus-5-5, to write 120 bots in fresh, independent sessions. Forty for very different trader personas. Forty from one plain request. And forty classic strategies as a benchmark. I locked the hypotheses before looking at any behavior." |
| 0:20–0:35 | Grey badges collapse into piles (24, 10, 4) | "Here's the plain-request pool. Forty sessions, and the model wrote nearly the same bot each time: a passive market maker. Measured by the effective number of minds, forty bots behave like 3.6 independent traders. About six when they trade against each other." |
| 0:35–0:50 | Persona badges barely move; activity strip | "Persona prompts spread them out: 27 minds out of 36. That's the opposite of what I predicted. But look closer: many persona bots barely trade, and a bot that never trades looks independent. Among bots that trade most of the time, the personas are not more diverse than the classic designs." |
| 0:50–1:10 | Crash replay, seed 5012, peak step; bid labelled SPQ | "Then the crash test. Same shock, fifty markets each. Persona markets showed a gap of 16 percent on average, versus 2 for classic bots. My pre-registered test says: supported. But it's one bot. A 1970s exchange specialist, written to keep the market orderly. Its deep backup bids become the best bid when the shock empties the book, and the price gaps for about one step." |
| 1:10–1:20 | Leave-one-out chart: P40 vs the other 39 | "Remove that one bot and the gap disappears. Averaged over the whole window, persona markets were no further from fair value than classic ones." |
| 1:20–1:30 | Disclaimer card + repo path | "So the one mind is real: it's the model's default answer. Personas help, partly by making bots trade less. And one odd bot can dominate a market-level number. Simulation only, no real money. Everything, including the raw model outputs, is in the repo." |
