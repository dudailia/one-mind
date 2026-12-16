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
Code-writing models became good enough in 2025–2026 that non-programmers can ship working bots; regulators (SEC, FSB,
Bank of England, IMF) have publicly named AI-driven herding and model concentration as a financial-stability concern (see
`docs/related_work.md` for what we actually read). The measurement itself is cheap.

## What would kill it
- Platforms report that their users' strategies are already visibly diverse, or that they do not care.
- Real fills show little overlap even when the code came from one model (the effect may not survive real execution).
- The buyer exists but only as a one-off research report, not a recurring purchase.
- Regulation or exchanges provide this measurement for free.

## Next step
Ten interviews across the five groups above (`docs/customer_discovery.md`, stretch phase), before building anything else.
