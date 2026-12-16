# ONE MIND

**Are forty AI-written trading bots forty minds?** We asked one Claude model, in 80 fresh, independent sessions, to write
the trading strategy of 40 very different trader personas, and 40 more times with a plain prompt and no persona. Then we
put every bot in a simulated limit-order-book market and measured how many *effectively independent* behaviors they
produce, against a benchmark of 40 classic-design bots we coded ourselves (8 literature designs × 5 parameter settings).

> This is a simulation. Nothing was traded live, with real money or on real exchange data. Findings are about bots written
> by `claude-opus-5-5` in December 2026, in this simulator, on the synthetic ticker FLSH.

![The ONE MIND site: forty persona badges next to forty grey neutral-prompt badges that pile into a few stacks](site/screenshots/readme-hero.png)

## Findings
All numbers come from saved results (primary runs `e1-fix`, `e2-fix`; exploratory runs named inline), collected in
`results/aggregate/tables.md`. The pre-registration was locked at commit `0a1b797` before any behavior of the generated
pools was computed. 95% CIs are paired bootstraps over market tapes or seeds; they are conditional on these 40 bots per
pool.

> **A bug found after the lock.** A sandbox bug silenced two persona bots (P04, P35) in the first primary runs
> (`e1-main`, `e2-main`). We fixed it and re-ran both experiments, extending the pre-registered rule for engine bugs
> (that rule covers errors, and this bug raised none: a recorded deviation). No verdict changed; the persona crash depth fell from 16.5% to 11.3%. Both runs are kept and compared in `DEVIATIONS.md` and
> `docs/paper.md` §5.0.

| | persona bots (P) | neutral-prompt bots (N) | classic designs (C) |
|---|---|---|---|
| effective number of minds, open loop (pre-registered) | **27.9** [26.7, 27.9] of 37 (3 flat bots excluded) | **3.6** [3.5, 3.7] of 40 | **14.6** [14.3, 14.8] of 40 |
| same, closed loop (pre-registered sensitivity) | 24.1 of 38 | 6.4 of 40 | 11.1 of 40 |
| mean max price gap after the shock (pre-registered) | 11.3% | 2.9% | 2.3% |

1. **The one mind showed up in the default answer.** Asked the same plain question in 40 fresh sessions, the model wrote
   40 bots that mostly implement the same idea, a passive inventory-skewed market maker. Together they behave like 3.6
   independent traders [3.5, 3.7], or 6.4 when they trade against each other. Markets full of these near-identical bots
   did not dislocate more after the shock than classic-design markets: no shock-attributable difference was detected
   (N − C excess +0.001 [−0.000, 0.003]).
2. **Personas spread the bots out, partly by making many of them trade rarely.** Pre-registered H1 ("persona bots are
   less diverse than classic designs") came out **opposite** (C − P in N_eff/n −0.388 [−0.392, −0.376]). H2 ("personas
   don't buy diversity") was **contradicted** (P − N +0.662 [0.650, 0.665]). The median persona bot trades in only 5% of
   10-step bins. Among bots that trade at least half the time (only 6 persona bots qualify), no difference from classic
   designs was detected (exploratory, run `e1-subsets-fix`).
3. **The crash result is mostly one bot.** Pre-registered H3 and H3b ("persona markets dislocate more after the same
   shock") were **supported on both** (P − C +0.090 [0.055, 0.128]). Exploratory analyses (runs `e2-loo-fix`,
   `e2-peaks-fix`, `e2-replay-fix`) show what that measured. Most of the effect comes from P40, a 1970s "exchange floor
   specialist obligated to keep an orderly market". When the shock empties the bid side, its deep stabilizing bids become
   the best bid and pull the quoted mid down. P40 owns the best bid at the peak in 35 of 50 seeds, which carry 89% of
   the summed deviation. Without P40, no difference is detected (P − C −0.000 [−0.003, 0.003]). Over the whole
   post-shock window, persona markets were slightly closer to the fundamental than classic ones (mean deviation P − C
   −0.002 [−0.003, −0.001]).
   The gap also depends on the setting (exploratory, run `sensitivity-twin`, 20 seeds per cell). With a smaller shock no
   difference is detected, in a deeper market it disappears or reverses slightly, and in a thinner market it grows (P − C +0.471
   [0.418, 0.521] at half the background liquidity), where the persona bots other than P40 also add a small excess
   (+0.016 [0.009, 0.025]). In that thin market, 5 of 20 persona markets run away even without the shock (none do once
   P40 is removed), so part of that gap is not a shock response.
4. **Replication (exploratory, run `stretch`).** A second persona pool from the same model, same cards, 40 new sessions
   (P2), is a little less diverse than P (N_eff/n 0.686 vs 0.753) but far above the classic designs. The large
   crash effect did **not** recur: P2 − C was +0.003 [0.001, 0.006], about 4% of P's +0.090 (the CI is above 0, so the
   locked sign rule would still read "supported"). Sonnet-written persona bots trade more and are less diverse;
   Haiku's are slightly less diverse, and a quarter of them never trade. Adding "Be original: avoid common, textbook
   strategies." to the neutral prompt raised its diversity from 0.18 to 0.27 (20 bots each), still far below any persona
   pool; all 20 bots still manage inventory.

What this does and does not show: see `docs/paper.md` ([PDF](docs/paper.pdf)) and `docs/limitations.md`.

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
