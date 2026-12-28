# ONE MIND

**Site:** https://one-mind-lac.vercel.app · **Paper:** [docs/paper.pdf](docs/paper.pdf)

**Are forty AI-written trading bots forty minds?** We asked one Claude model, in 80 fresh, independent sessions, to write
the trading strategy of 40 very different trader personas, and 40 more times with a plain prompt and no persona. Then we
put every bot in a simulated limit-order-book market and measured how many *effectively independent* behaviors they
produce, against a benchmark of 40 classic-design bots we coded ourselves (8 literature designs × 5 parameter settings).

**In short:** 40 bots written from the same plain prompt behave like **3.6** independent traders. Persona prompts make
the bots unlike each other (27.9 effective minds of 37 by count), but most persona bots barely trade: weighted by how
much each bot trades, the persona bots count as about **5.4** minds, against 3.6 for the plain prompt and 6.7 for the
classic designs (exploratory). The pre-registered crash result (H3) was driven by one bot and a weakness of this
simulator; we do not read it as evidence that persona bots herd into crashes.

> This is a simulation. Nothing was traded live, with real money or on real exchange data. Findings are about bots written
> by `claude-opus-5-5` in December 2026, in this simulator, on the synthetic ticker FLSH.

![The ONE MIND site: forty grey badges from one plain request standing in five stacks, next to forty persona badges, most of which rarely trade](site/screenshots/readme-hero.png)

## Findings
All numbers come from saved results (primary runs `e1-fix`, `e2-fix`; exploratory runs named inline), collected in
`results/aggregate/tables.md`. The pre-registration was locked at commit `0a1b797` before any behavior of the generated
pools was computed. 95% CIs are paired bootstraps over market tapes or seeds; they are conditional on these 40 bots per
pool.

> **A bug found after the lock.** A sandbox bug silenced two persona bots (P04, P35) in the first primary runs
> (`e1-main`, `e2-main`). We fixed it and re-ran both experiments, extending the pre-registered rule for engine bugs
> (that rule covers errors, and this bug raised none: a recorded deviation). No verdict changed; the persona crash depth fell from 16.5% to 11.3%. Both runs are kept and compared in `DEVIATIONS.md` and
> `docs/paper.md` §5.0.

| effective number of minds | persona bots (P) | plain-prompt bots (N) | classic designs (C) |
|---|---|---|---|
| open loop (pre-registered) | **27.9** [26.7, 27.9] of 37 (3 flat bots excluded) | **3.6** [3.5, 3.7] of 40 | **14.6** [14.3, 14.8] of 40 |
| closed loop (pre-registered sensitivity) | 24.1 of 38 | 6.4 of 40 | 11.1 of 40 |
| weighted by how often each bot trades (exploratory, run `e1-activity`) | **5.4** [5.3, 5.4]; ceiling 8.8 | **3.6** [3.5, 3.7]; ceiling 39.5 | **6.7** [6.5, 7.0]; ceiling 24.3 |

1. **The one mind showed up in the default answer.** Asked the same plain question in 40 fresh sessions, the model wrote
   40 bots that mostly implement the same idea, a passive inventory-skewed market maker. Together they behave like 3.6
   independent traders [3.5, 3.7], or 6.4 when they trade against each other. All 40 trade constantly, so no activity
   filter or weighting changes this number. Markets full of these near-identical bots did not dislocate more after the
   shock than classic-design markets: no shock-attributable difference was detected (N − C excess +0.001 [−0.000, 0.003]).
2. **Personas made the bots unlike each other, but most persona bots barely trade.** Pre-registered H1 ("persona bots
   are less diverse than classic designs") came out **opposite** (C − P in N_eff/n −0.388 [−0.392, −0.376]). H2
   ("personas don't buy diversity") was **contradicted** (P − N +0.662 [0.650, 0.665]). How much of that is activity
   (exploratory, run `e1-activity`; activity = steps in which a bot's position changed): the median persona bot does so
   in 64.4 steps per 5,000-step tape, the median plain-prompt bot in 4001.9.
   - *Dropping rare traders keeps the gap per bot.* Removing the least active 25% of each pool, or keeping only bots
     that average at least 10, 50 or 100 such steps per tape, leaves P − N in N_eff/n between +0.608 and +0.665. But
     the persona count itself shrinks with every bot removed: 11.2 minds of the 16 persona bots left at 100 steps per
     tape (24 removed), against 3.6 of 40 plain-prompt bots (none removed).
   - *Weighting by activity shrinks the gap a lot.* Counting each bot by how often it trades, the persona bots are 5.4
     minds and the plain-prompt bots 3.6 (P − N +1.8 [1.7, 1.9]); by traded volume, 6.0 and 3.4. Weighted this way,
     persona bots are **less** diverse than the classic designs (P − C −1.4 [−1.7, −1.2]; by volume −2.0), the
     direction H1 predicted. The persona bots that trade are mostly unlike each other (0.608 of the weighted ceiling,
     against 0.090 for the plain prompt), but their trading is concentrated in few bots: it is worth about 8.8 equally
     busy bots.
3. **The pre-registered crash result was driven by one bot and a weakness of this simulator.** H3 and H3b ("persona
   markets dislocate more after the same shock") were **supported on both** (mean largest price gap 11.3% vs 2.3% for
   classic designs; P − C +0.090 [0.055, 0.128]). Exploratory analyses (runs `e2-loo-fix`, `e2-peaks-fix`,
   `e2-replay-fix`) show what that measured. The bot is P40, a 1970s "exchange floor specialist obligated to keep an
   orderly market". When the shock empties the bid side, its deep stabilizing bids become the best bid, and the quoted
   mid falls halfway to that one order. That is the simulator weakness: nothing like an exchange price band or
   reference price stops a single resting order from setting the price, and the background market maker quotes around
   that mid. P40 owns the best bid at the peak in 35 of 50 seeds, which carry 89% of the summed deviation. Without P40,
   no difference is detected (P − C −0.000 [−0.003, 0.003]). Over the whole post-shock window, persona markets were
   slightly closer to the fundamental than classic ones (mean deviation P − C −0.002 [−0.003, −0.001]). The same weakness
   lets far-away orders run prices away in thin markets even without a shock (runs `mixer-twin`, `sensitivity-twin`, and
   2 of 50 markets of a prompt-variant pool without P40; `docs/limitations.md`).
4. **Replication (exploratory, run `stretch`).** A second persona pool from the same model, same cards, 40 new sessions
   (P2), is a little less diverse than P (N_eff/n 0.686 vs 0.753) but far above the classic designs; weighted by
   activity it is 6.5 minds. The large crash effect did **not** recur: P2 − C was +0.003 [0.001, 0.006], about 4% of P's
   +0.090 (the CI is above 0, so the locked sign rule would still read "supported"). Sonnet-written persona bots trade
   more and are less diverse; Haiku's are slightly less diverse, and a quarter of them never trade. Adding "Be original:
   avoid common, textbook strategies." to the neutral prompt raised its diversity from 0.18 to 0.27 (20 bots each), still
   far below any persona pool; all 20 bots still manage inventory.

What this does and does not show: see `docs/paper.md` ([PDF](docs/paper.pdf)) and `docs/limitations.md`.

## Part 2: uncorrelated on paper, not more resilient in the crash test (v2, "the diversity engine")
Can an automated search over ways of prompting the same model find bots that are both active and behaviorally different?
On paper, yes; in substance, much less. Pure noise matched to the bots scores higher, and their markets were not more
resilient in the crash test.
Pre-registered in `v2/PREREGISTRATION_v2.md`; every number is in `v2/results/aggregate/tables_v2.md`.
- An automated search tried 20 prompting recipes on search tapes, three rounds of 16 bots each. The top three were
  feedback loops: each new bot hears what the earlier bots do, and a critic replays it on separate test markets and
  asks for one revision if it correlates too much with an earlier bot.
- On 30 held-out tapes, 40 fresh bots from the selected recipe behaved like **25.5** activity-weighted effective minds.
  The classic designs reached **6.8**, the persona pool **5.3** (run `final`; both pre-registered tests supported and
  robust). A second fresh draw reached 32.5.
- **A generator bug (DV3, found by the independent review)** means the search's choice between the two leading
  recipes is not established. A fresh pool from the runner-up, declared in advance, reached 23.6 (run `final-x13`), so
  the conclusion does not depend on the choice.
- **Noise baseline (exploratory, run `noise-baseline`):** 40 random traders that never look at prices, each matched to
  one W bot's activity and trade sizes, reach **39.0** on the same tapes and measure; W is at 65% of pure noise. W is
  not noise on price response (85% of its bots respond detectably, against 2.5% of the random traders), but its median
  response after a price move is about half the classic designs' (49%, above the noise level).
- Caveats:
  - "different" means uncorrelated position changes, the quantity the critic pushed on;
  - their profitability was not measured;
  - the intervals are over tapes, not draws of bots;
  - in the pre-registered closed-loop crash test on the locked engine, their markets were no better than the classic
    designs' (run `final-cl`).
- A crowding scanner (research prototype): `uv run onemind scan path/to/strategy.py`.

Details: `docs/paper_addendum_v2.md`, `v2/README.md`, `reviews/phase-21.md`, the site's Part 2 and scanner pages.

## Part 3: a newer model, still one mind, and closer to it
Does a newer model still write one trader? We sent part 1's requests, byte for byte, to `claude-opus-5-6` and scored its
bots on the same market tapes with the same code. It is an **exploratory** replication: the design, the measures and the
rule for the answer were committed in `v3/DECLARATION.md` before the first call. Every number is in
`v3/results/aggregate/tables_v3.md` (runs `e1-opus56`, `opus56`).

| effective number of minds | plain request, Opus 5.5 | plain request, Opus 5.6 | personas, Opus 5.5 | personas, Opus 5.6 | classic designs |
|---|---|---|---|---|---|
| by count | 3.6 of 40 | **2.1** [2.07, 2.17] of 40 | 27.9 of 37 | 30.8 of 39 | 14.6 of 40 |
| weighted by how often each bot trades | 3.6 | **2.1** [2.06, 2.15] | 5.4 | 6.8 | 6.7 |
| median correlation of trades with the previous price move (random traders: 0.007) | 0.174 | 0.347 | 0.053 | 0.070 | 0.182 |

- **The plain request: still one mind.** By the declared rule (below the classic designs on both measures) the answer is
  yes. Of the 40 new bots, 39 stand in one stack of bots that trade alike. The new pool is *less* diverse than Opus 5.5's
  on both measures, and a random split of the same 80 bots almost never differs this much (relabeling p < 0.001).
- **A related trader, written more uniformly.** A new bot correlates with Opus 5.5's bots at 0.48 on average, as Opus 5.5's
  bots do with each other (0.49). The new bots are closer still to one another (0.67).
- **Not random trading.** All 40 new bots' trades line up detectably with price moves, about twice as strongly as Opus 5.5's.
  Part of that comes with being a market maker: 98.9% of their volume is passive, and price moves fill resting quotes. The
  random traders send only market orders, so they do not measure that part.
- **Personas: no clear change** from Opus 5.5 on either measure. By the declared rule the persona bots are not one mind: far
  above the classic designs by count, about the same when weighted by trading (6.8 and 6.7).
- Caveats: one draw of 40 bots per request; the Claude Code version that ran the sessions also changed (2.1.348 to
  2.1.358; v1 did not log its version, it was read from the owner's session files), so the difference is between model plus harness; the crash test was not repeated; profit was not measured. Two
  deviations are logged in `v3/DEVIATIONS_v3.md`.
- 88 of at most 100 calls were used, and every output reported `claude-opus-5-6`. Eight were automatic second attempts after
  a bot broke a sandbox rule (7 plain, 1 persona); all 80 bots then passed.

## What is in the repository
| Path | What |
|---|---|
| `PREREGISTRATION.md` | Hypotheses, design and decision rules, locked before any analysis of the generated pools (lock commit and hash in `PROGRESS.md`) |
| `DEVIATIONS.md` | Everything that departed from the plan or that a reader should know about the order of events |
| `generation/personas.yaml` | The 40 persona cards (fictional archetypes) |
| `generation/prompts/` | Prompt templates, verbatim |
| `generation/raw/` | Every `claude -p` call: prompt, raw JSON output, stderr, model name, timing (`calls.jsonl`), validation status (`status.json`) |
| `bots/P`, `bots/N` | Validated generated bots, byte-identical to the code in the raw output (`scripts/verify_bots.py` proves it) |
| `bots/P2`, `PS`, `PH`, `A1`–`A3` | Exploratory stretch pools: replication, other models, prompt ablations (`bots/PF`: 3 bots requested from Fable but served by Opus, retired) |
| `bots/C` | 40 classic-design bots, 8 literature designs × 5 parameter settings, coded by the author (`scripts/make_pool_c.py`) |
| `v3/` | Part 3: declaration, generator, raw outputs, bots, scores for `claude-opus-5-6` |
| `onemind/` | Simulator: order book, market, sandbox, open-loop tapes, metrics |
| `experiments/*.yaml` | Experiment configurations |
| `scripts/` | Generation, experiments, analysis, aggregation |
| `results/<run_id>/` | Saved outputs of every run, with metadata (git commit, pool hashes, config) |
| `site/` | The interactive site (Vite + TypeScript + D3); data in `site/data/*.json` |
| `docs/` | Paper, limitations, related work, launch materials |
| `tests/` | Property-based tests (pytest + hypothesis) |

## Reproduce
Requirements: Python 3.11+, [uv](https://docs.astral.sh/uv/). The analysis needs no model calls; it reruns from the saved bots.

```bash
uv sync
make reproduce        # tests, byte-identity of the bots, E1+E3, E2, then compares the new runs with the primary runs
make aggregate        # tables (results/aggregate/tables.md) + site/data/*.json from the primary runs
```
`make reproduce` reruns every experiment under the run IDs `e1-repro` / `e2-repro` and checks them file by file against
the primary runs `e1-fix` / `e2-fix` (`scripts/compare_runs.py`). The primary run IDs are guarded: they refuse to run
unless the pre-registration is locked and the binding code is clean, and never overwrite an existing run. A full
reproduction takes about 6 minutes on an 8-core laptop.
`make aggregate paper` rebuilds every table, figure and `docs/paper.pdf` from saved results. The exploratory runs
are rerun with the commands in each script's docstring; they are not chained into `make reproduce`.
Same seed → byte-identical outputs. Regenerating the bots themselves requires a logged-in Claude Code subscription
(`scripts/generate.py`); the new bots would differ, because model sampling is not seeded.

Site: `cd site && npm install && npm run build` (output in `site/dist`, static).

## How it works (short)
- **Market:** own price-time-priority order book on integer ticks; a jump-diffusion fundamental that bots never see;
  zero-intelligence background flow and an Avellaneda–Stoikov market maker as a liquidity floor.
- **Bots:** `class Strategy` with `on_tick(obs) -> orders`; sandboxed (AST allow-list, numpy namespace, time budget);
  position and order-size limits enforced by the engine.
- **Effective number of minds:** participation ratio `N_eff = (Σλ)²/Σλ²` of the correlation matrix of bots' binned
  position changes on 30 shared market tapes. 40 independent bots → close to 40; one bot copied 40 times → 1.
- **Crash test:** markets traded by one pool each, same seeds, identical exogenous sell order; dislocation from the
  fundamental and recovery time.

See `docs/paper.md` for the full method and `docs/limitations.md` for what this cannot show.
