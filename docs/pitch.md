# Pitch (one page) — measuring strategy monoculture

**Every claim on this page is a hypothesis to test in customer interviews, not a finding.** The ONE MIND study is a
simulation; it shows how to measure behavioral overlap between strategies, not that a market problem of a given size exists.

## The problem (hypothesis)
More trading code is being written by a handful of large language models. If many "different" bots on one platform come
from the same model, they may share entry rules, exits and risk logic, and move together under stress. Platforms that host
or route bots currently have no standard measure of how many independent strategies they actually carry.

## The product (hypothesis)
A "monoculture meter": submit a set of strategies (code or fills), get back the effective number of independent behaviors
(participation ratio of the behavior-correlation matrix on shared market replays), the clusters, the near-duplicates
("hidden twins"), and a stress replay of what the cluster does after a shock. ONE MIND is a working prototype of the
measurement on synthetic data.

## What the prototype showed (in this simulator; bots written by claude-opus-5-5 in December 2026)
- The measurement separates pools sharply: 40 bots from one neutral prompt behaved like 3.6 independent traders (6.4 when
  trading together); 40 persona-prompted bots like 27.9 of 37; 40 classic designs like 14.6 (primary runs e1-fix,
  e2-fix). A second persona pool from the same model replicated the ordering (exploratory). Weighted by how often each
  bot trades, the persona bots count as only 5.4 (plain 3.6, classic 6.7; exploratory, run e1-activity).
- How the model is asked matters a lot: the monoculture appeared with the default request (primary results from one model; small exploratory pools from two more models differ in how often their bots trade). A platform whose users all type similar requests may carry far fewer strategies than it has users (hypothesis).
- Inactivity looks like diversity, and one unusual bot can dominate a market-level stress number. A useful meter needs
  activity-matched comparisons and a per-strategy influence (leave-one-out) view, not just one headline number. The
  crash result came from one bot and did not replicate in a second pool, so a stress number needs replication too.

## Who might pay (hypotheses, ranked by how directly they would feel the problem)
1. **Bot and copy-trading platforms** — concentration risk when thousands of users run near-identical bots; marketing claims
   of "diverse strategies".
2. **Brokers with algo / API access** — crowding in order flow from customers' AI-written bots; margin calls clustering.
3. **Prop firms and funded-trader programs** — they evaluate many traders' strategies and may be funding the same strategy
   many times.
4. **Exchanges and market-quality teams** — liquidity withdrawal by correlated bots during stress.
5. **Risk and compliance teams at funds using AI coding tools internally** — model-risk review of AI-written strategies.

## Wedge (hypothesis)
Start with platforms that already store user strategy code or fills (bot marketplaces, copy-trading apps): an offline
report on their existing strategies, no integration into order flow. The first deliverable is a number and a cluster map,
which is cheap to produce and easy to judge.

## Why now (hypothesis)
Code-writing models became good enough in 2025–2026 that non-programmers can ship working bots; regulators and
international bodies (FSB 2024, Bank of England 2025, IMF 2024) have publicly named AI-driven herding and model concentration as a financial-stability concern (see
`docs/related_work.md` for what we actually read). The measurement itself is cheap.

## What would kill it
- Platforms report that their users' strategies are already visibly diverse, or that they do not care.
- Real fills show little overlap even when the code came from one model (the effect may not survive real execution).
- The buyer exists but only as a one-off research report, not a recurring purchase.
- Regulation or exchanges provide this measurement for free.

## Next step
Ten interviews across the five groups above (`docs/customer_discovery.md`), before building anything else.
