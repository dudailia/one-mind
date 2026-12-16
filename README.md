# ONE MIND

**Are forty AI-written trading bots forty minds?** We asked one Claude model, in 40 fresh, independent sessions, to write
the trading strategy of 40 very different trader personas, and 40 more times with a plain prompt and no persona. Then we
put every bot in a simulated limit-order-book market and measured how many *effectively independent* behaviors they
produce, against 40 bots coded from classic, human-designed strategy families.

> This is a simulation. Nothing was traded live, with real money or on real exchange data. Findings are about bots written
> by `claude-opus-5-5` in December 2026, in this simulator, on the synthetic ticker FLSH.

## Findings
<!-- RESULTS: filled from results/aggregate/tables.md after the pre-registered analysis -->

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
