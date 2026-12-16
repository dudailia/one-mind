# ONE MIND

**Are forty AI-written trading bots forty minds?** We asked one Claude model, in 40 fresh, independent sessions, to write
the trading strategy of 40 very different trader personas, and 40 more times with a plain prompt and no persona. Then we
put every bot in a simulated limit-order-book market and measured how many *effectively independent* behaviors they
produce, against 40 bots coded from classic, human-designed strategy families.

> This is a simulation. Nothing was traded live, with real money or on real exchange data. Findings are about bots written
> by `claude-opus-5-5` in December 2026, in this simulator, on the synthetic ticker FLSH.

## Findings
All numbers come from `results/aggregate/tables.md` (run ids `e1-main`, `e2-main`; exploratory runs named inline). The
pre-registration was locked at commit `0a1b797` before any behavior of the generated pools was computed.

| | persona bots (P) | neutral-prompt bots (N) | classic designs (C) |
|---|---|---|---|
| effective number of minds, open loop (pre-registered) | **27.0** of 36 trading | **3.6** of 40 | **14.6** of 40 |
| same, closed loop (pre-registered sensitivity) | 22.7 of 37 | 6.4 of 40 | 11.1 of 40 |
| mean max price gap after the shock (pre-registered) | 16.5% | 2.9% | 2.3% |

1. **The one mind is the default answer.** Asked the same plain question in 40 fresh sessions, the model wrote nearly the
   same bot 40 times. Most are a passive market maker; together they behave like 3.6 independent traders (6.4 when they
   trade together).
2. **Personas spread the bots out, but mostly by making many of them trade rarely.** Pre-registered H1 ("persona bots are
   less diverse than classic designs") came out **opposite**, and H2 ("personas don't buy diversity") was
   **contradicted**. Among bots that trade at least half the time, though, persona bots are not more diverse than classic
   ones (exploratory, `scripts/e1_subsets.py`).
3. **The crash result is one bot.** Pre-registered H3 and H3b ("persona markets dislocate more after the same shock") were
   **supported on both**. In exploratory analyses, almost the entire effect comes from P40, a "1970s NYSE specialist"
   bot: when the shock empties the bid side, its deep stabilizing bids become the best bid and the quoted mid gaps down
   for about one step. Without P40 the difference disappears (P − C +0.003). Over the whole post-shock window, persona
   markets were no further from the fundamental than classic ones (`scripts/e2_robustness.py`).

What this does and does not show: `docs/paper.md` (results and discussion) and `docs/limitations.md`. CIs are
conditional on these 40 bots per pool. A different draw of bots from the same model could differ, and the stretch phase
tests exactly that.

## What is in the repository
| Path | What |
|---|---|
| `PREREGISTRATION.md` | Hypotheses, design and decision rules, locked before any analysis of the generated pools (lock commit and hash in `PROGRESS.md`) |
| `DEVIATIONS.md` | Everything that departed from the plan or that a reader should know about the order of events |
| `generation/personas.yaml` | The 40 persona cards (fictional archetypes) |
| `generation/prompts/` | Prompt templates, verbatim |
| `generation/raw/` | Every `claude -p` call: prompt, raw JSON output, stderr, model name, timing (`calls.jsonl`), validation status (`status.json`) |
| `bots/P`, `bots/N` | Validated generated bots, byte-identical to the code in the raw output (`scripts/verify_bots.py` proves it) |
| `bots/C` | 40 classic-design bots coded from named literature designs (`scripts/make_pool_c.py`) |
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
the primary runs `e1-main` / `e2-main` (`scripts/compare_runs.py`). The primary run IDs are guarded: they refuse to run
unless the pre-registration is locked and the binding code is clean, and never overwrite an existing run. A full
reproduction takes about 6 minutes on an 8-core laptop.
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
