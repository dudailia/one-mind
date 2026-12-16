# ONE MIND v2: "the diversity engine"

Can an automated search over ways of prompting one model find a recipe whose trading bots are both active and
behaviorally different, beating the classic designs on activity-weighted N_eff on held-out tapes? In this simulator,
bots written by claude-opus-5-5 in December 2026. v1 (repository root) is frozen.

- `PREREGISTRATION_v2.md`: the locked plan (read first). `DEVIATIONS_v2.md`: departures from it.
- `engine.py`, `tape.py`: the v2 engine (v1 plus a price band and a market maker anchored on trades).
- `metrics.py`: activity, market-driven guards, activity-weighted N_eff, search score.
- `experiments/`: seeds (search, critic, held-out). `recipes/`: generation recipes. `generation/raw/`: every model call.
- `bots/<pool>/`: generated bots, byte-identical to the raw output. `results/<run_id>/`: every run.
