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

## Wedge (hypothesis): the crowding scanner
Start with one strategy, not a whole platform. A developer or a platform's review queue submits a strategy file, and gets
back its behavior fingerprint, its nearest neighbours among known strategies, and a crowding score: how much of the known
trading moves on the same side as it. The ONE MIND prototype does this in its simulator (`onemind scan`,
research prototype; see "Part 2" below). It needs no access to order flow and no integration. It gives a per-strategy
answer someone can act on: revise the strategy, or accept the crowding knowingly.

The platform-wide "monoculture meter" is the second product, sold to the same buyers once the per-strategy check is in
use. Both are hypotheses until interviews say otherwise.

## Why now (hypothesis)
Code-writing models became good enough in 2025–2026 that non-programmers can ship working bots; regulators and
international bodies (FSB 2024, Bank of England 2025, IMF 2024) have publicly named AI-driven herding and model concentration as a financial-stability concern (see
`docs/related_work.md` for what we actually read). The measurement itself is cheap.

## What would kill it
- Platforms report that their users' strategies are already visibly diverse, or that they do not care.
- Real fills show little overlap even when the code came from one model (the effect may not survive real execution).
- The buyer exists but only as a one-off research report, not a recurring purchase.
- Regulation or exchanges provide this measurement for free.

## Part 2: what the diversity search adds (in this simulator; bots written by claude-opus-5-5 in December 2026)
- How the model is asked changes how alike its bots are, and showing it what already exists helps most:
  - recipes that list the earlier bots' strategies did well;
  - recipes that add an automated correlation check with one revision scored highest in the search, though within
    noise of each other.
  - On held-out tapes, 40 fresh bots from the selected critic recipe behaved like 25.5 activity-weighted independent
    traders, against 6.8 for 40 classic designs and 5.3 for the persona pool (pre-registered, run final; replication
    draw 32.5).
  - A bug in the generator means the search's choice among the top critic recipes is not established
    (`v2/DEVIATIONS_v2.md`, DV3).
- This is the scanner's core loop working inside generation. The commercial hypothesis is that the same check is useful
  outside it: at review time on a platform, or inside a coding assistant before a strategy ships.
- Limits that matter for a buyer:
  - the critic optimizes exactly the correlation the test measures, so "different" means behaviorally uncorrelated, not
    better;
  - random traders matched to these bots' activity score higher still (39.0 against 25.5; exploratory, run
    `noise-baseline`), so low correlation alone is no evidence of different ideas;
  - these bots' trades respond to prices about half as much as the classic designs', and their profitability was not
    measured;
  - in the crash test their markets absorbed a forced sale no better than the classic designs' did;
  - crowding scores are relative to the archive they are computed against, so a real product needs a real, growing
    archive of strategies or fills.
- Details: `docs/paper_addendum_v2.md`.

## Next step
Ten interviews across the five groups above (`docs/customer_discovery.md`), before building anything else. Add one
question for each: would a per-strategy crowding check at review time change a decision you make today?
