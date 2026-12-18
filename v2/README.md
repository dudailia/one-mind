# ONE MIND v2: "the diversity engine"

Can an automated search over ways of prompting one model find a recipe whose trading bots are both active and
behaviorally different, beating the classic designs on activity-weighted N_eff on held-out tapes? In this simulator,
bots written by claude-opus-5-5 in December 2026. v1 (repository root) is frozen.

- `PREREGISTRATION_v2.md`: the locked plan (read first). `DEVIATIONS_v2.md`: departures from it.
- `engine.py`, `tape.py`: the v2 engine (v1 plus a price band and a market maker anchored on trades).
- `metrics.py`: activity, market-driven guards, activity-weighted N_eff, search score.
- `experiments/`: seeds (search, critic, held-out). `recipes/`: generation recipes. `generation/raw/`: every model call.
- `bots/<pool>/`: generated bots, byte-identical to the raw output. `results/<run_id>/`: every run.

## Result (in this simulator; details in `../docs/paper_addendum_v2.md`, numbers in `results/aggregate/tables_v2.md`)
Selected by the search: `R17_critic_tight` (sequential prompt plus a correlation critic with one revision); a resume bug (DV3) means R13_critic_strict might have been picked instead, and a fresh R13 pool (X13, exploratory) also beats C. On the held-out
tapes its fresh 40-bot pool W is far more diverse than the classic designs and the persona pool. Both pre-registered
tests are supported and robust, and a second fresh draw W2 is higher still. The pre-registered closed-loop crash test on
the locked engine detected no difference from the classic designs. Diversity here means uncorrelated position changes;
profitability was not measured. Exploratory noise baseline (run `noise-baseline`): 40 random traders matched to W's
activity score higher than W on the same measure, while W's bots respond to prices far more than noise but about half
as much as the classic designs. In short: uncorrelated on paper, not more resilient in the crash test.

## Reproduce (no model calls)
```bash
uv run python v2/scripts/score_search.py reference && uv run python v2/scripts/score_search.py score <recipes>  # search scores
uv run python v2/scripts/final_eval.py --run-id <new id> --pools W C P N W2      # held-out test (guards: winner committed)
uv run python v2/scripts/final_closed_loop.py --run-id <new id> [--variant band_only]
uv run python v2/scripts/final_explore_search.py --run-id <new id>               # exploratory
uv run python v2/scripts/final_x13.py --run-id <new id>; uv run python v2/scripts/price_response.py  # exploratory (DV3, M3)
uv run python v2/scripts/noise_baseline.py --run-id <new id>                     # exploratory noise baseline
uv run python v2/scripts/build_scan_archive.py && uv run python v2/scripts/aggregate_v2.py
uv run python v2/scripts/check_v2_copy.py                                        # numbers in posts/docs vs tables
uv run onemind scan path/to/strategy.py                                          # crowding scanner (prototype)
```
Regenerating bots needs a logged-in Claude Code subscription (`python -m v2.gen`); new bots would differ.
