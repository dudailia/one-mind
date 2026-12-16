# Video script (60 seconds, vertical 9:16, screen recording of the site at 390 px + voice-over)

Every number comes from `results/aggregate/tables.md`: primary runs `e1-fix` and `e2-fix`, and the exploratory runs
`e1-subsets-fix`, `e2-loo-fix`, `e2-peaks-fix`, `e2-replay-fix` and `stretch`. On-screen captions carry the run id of
each number in small type. The badge piles come from `e1_embedding.json` (average-linkage clusters of the bots'
behavior, cut at correlation 0.5). Site states are named by section anchor (`#hero`, `#crash`, …) on the built site
(`cd site && npm run build && npx vite preview`), light theme, 390 px wide.

## Script

| time | on screen (vertical) | voice-over |
|---|---|---|
| 0:00–0:06 | `#hero`, first paint: 40 coloured persona badges above 40 grey neutral badges | "If everyone asks the same AI to write their trading bot, is the market turning into one mind?" |
| 0:06–0:15 | `#made`: the generation-log grid scrolling; caption "in this simulator · bots written by claude-opus-5-5, December 2026" | "I had one model write 80 bots in fresh sessions: forty for very different trader personas, forty from one plain request. As a benchmark, forty classic strategy designs." |
| 0:15–0:27 | `#hero` after the field settles: the grey badges collapse into piles; readout shows N 3.6 of 40 | "The plain-request bots mostly behave alike. Forty of them act like three and a half independent traders, about six when they trade against each other." |
| 0:27–0:37 | `#hero` readout P 27.9 of 37, then the field summary's weighted line (5.4 vs 3.6) | "Personas spread them out by count: the opposite of what I predicted. But most persona bots barely trade. Count each bot by how often it trades, and they're about five minds, barely more than the plain request." |
| 0:37–0:50 | `#crash`: scrub the replay to the largest gap; then `#results`, the H3 chart's hollow leave-one-out row for SPQ (P40) | "After the same sell shock, persona markets showed a bigger price gap, as pre-registered. But in 35 of 50 markets, one bot's deep backup bids set the price at the worst moment: a 1970s floor specialist, plus a simulator that let one order set the price. Remove it, and the gap disappears." |
| 0:50–0:55 | Replication module `#results-replicate` ("Does it replicate?", exploratory) | "A second batch of persona bots kept the diversity, and the crash effect shrank to a sliver." (caption: P2 − C +0.003 [0.001, 0.006], run stretch) |
| 0:55–1:00 | Disclaimer card: "Simulation only. No real money. Pre-registered. A post-lock bug was fixed; both runs are in the repo." | "In this simulator, the one mind lives in the default answer. Everything is in the repo, including the bug a test caught after I locked the plan." |

## Shot list
1. **Hero, cold load** (`#hero`): record from page load for 3 s so the badges animate in. Reduced motion off.
2. **Generation grid** (`#made`): slow scroll, 4 s, until the first persona card and its bot badge are both visible.
3. **Hero, settled** (`#hero`): return to the top, wait for the neutral piles to form, hold 3 s on the readout.
4. **Hero readout close-up**: crop to the readout line with both effective-minds numbers.
5. **Crash replay** (`#crash`): press play, let it run to the shock; drag the scrubber to the step of the largest gap
   (the caption names it), hold 2 s on the order-book panel. The replayed seed is the persona market with the median
   largest gap (5022). In that seed the best bid at the peak belongs to RTQ (P28), not SPQ, so the voice-over's 35-of-50
   line refers to all seeds (`e2-peaks-fix`), not to the replayed one. Keep the on-screen caption that says so.
6. **Leave-one-out** (`#results`, H3 chart): hold on the hollow SPQ row, 2 s.
7. **Replication module** (`#results-replicate`): hold 3 s on the P / P2 rows.
8. **End card**: static, white on the page background colour, 5 s.

Anchors checked against site iteration 6. The market mixer is on its own page (`#mixer`) and is not in the video.
