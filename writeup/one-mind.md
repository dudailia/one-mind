---
title: "ONE MIND: are forty AI-written trading bots forty minds?"
date: 2026-12
summary: "A pre-registered simulation of what happens when one language model writes everyone's trading bot."
tags: [market microstructure, LLMs, agent-based simulation, pre-registration]
---

<!-- Adaptable write-up for a personal site. Every number is from results/aggregate/tables.md (primary runs e1-fix,
e2-fix) or the exploratory run named next to it. Keep the "in this simulator" framing if you shorten it. -->

**The question.** More and more people ask the same few AI models to write their trading code. If thousands of traders
with different backgrounds get their strategies from one model, does the market still contain thousands of independent
decision rules, or is it quietly turning into one mind?

**What I built.** A small exchange simulator: a price-time-priority limit order book on integer ticks, a hidden
jump-diffusion fundamental, zero-intelligence background flow and an Avellaneda–Stoikov market maker. Bots implement one
`on_tick` interface and run in a sandbox (AST allow-list, time budget, limits enforced by the engine). Every run is
seeded and byte-reproducible.

**The bots.** One model, `claude-opus-5-5`, wrote 80 bots in 80 fresh, independent headless sessions: 40 for
deliberately varied trader personas (a 1929 margin speculator, a pension-fund risk officer, a crypto market maker, ...)
and 40 from one plain request with no persona. As a benchmark, 40 classic designs from eight literature families. The
generated code is published exactly as the model wrote it.

**The measure.** The effective number of minds: the participation ratio of the eigenvalues of the bots'
behavior-correlation matrix, N_eff = (Σλ)²/Σλ², on 30 shared market tapes. Forty independent bots score close to 40,
one bot copied forty times scores 1. A second experiment hits markets traded by each pool with the same sell shock.

**Pre-registration.** Hypotheses, measures and decision rules were committed before any behavior of the generated bots
was computed.

## What came out (in this simulator)
- **The one mind is the default answer.** Forty sessions with the same plain request behaved like 3.6 independent
  traders out of 40 (6.4 when they trade against each other). Most wrote the same inventory-skewed market maker.
- **Personas bought diversity, the opposite of my prediction.** 27.9 effective minds out of 37, against 14.6 out of 40
  for the classic designs. Much of it, though, comes from persona bots that rarely trade, and rarely-trading bots look
  independent by construction. Among bots that trade most of the time, no difference was detected. A later check
  weighted each bot by how often it trades: the persona bots then count as 5.4 minds, against 3.6 for the plain request
  and 6.7 for the classic designs (exploratory). Dropping rare traders by count keeps the gap per bot; weighting by
  trading shrinks it a lot.
- **The crash result was one bot and a simulator weakness.** Persona markets dislocated more after the shock, as pre-registered. But one persona
  bot, a 1970s floor specialist laddering "stabilizing" bids, set the price at the worst moment in 35 of 50 markets.
  Its deep bids became the best bid once the shock emptied the book, and nothing in my simulator (no price band, no
  reference price) stopped one resting order from setting the price. Without it, no difference. In a second batch of persona bots from the same model the diversity held, and the crash effect shrank to about 4% of
  its size.

## What went wrong, and what I did about it
After I locked the plan, a new automated test found that my sandbox had silently disabled two persona bots: numpy's own lazy
imports were refused by the bots' restricted import hook in fresh worker processes. I fixed it, re-ran both experiments
by extending the pre-registered rule for engine bugs (it covers errors, and this bug raised none: a recorded
deviation), and kept both versions in the repository. No verdict changed; the crash gap shrank
by a third. An exploratory "market mixer" also exposed a weakness of the simulator: a bot's far-away orders could
become the best quote in a thin book, and the market maker followed them. Both are written up rather than tuned away.

## What I took from it
- Whether you give the model a persona at all matters a lot; the homogeneity sits in the default answer.
- A market-level number over forty bots can be one bot. Leave-one-out and replication are not optional.
- Pre-registering made the surprising results usable: the opposite-of-predicted outcome and the one-bot crash are
  findings, not things I could have argued myself into afterwards.

Simulation only: nothing was traded live, with real money or on real exchange data. Bots written by claude-opus-5-5 in
December 2026. Code, bots, raw model outputs, pre-registration, paper (PDF) and interactive
site: https://github.com/dudailia/one-mind and https://one-mind-lac.vercel.app.
