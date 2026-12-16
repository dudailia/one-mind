# site/data — contract between `scripts/aggregate.py` (writer) and the site (reader)

Every file is written by `scripts/aggregate.py` from saved results. The site never hard-codes a number.
Every file has a top-level `"run_id"` (string) and `"generated_at"` (ISO time). If a file or a field is
missing or `null`, the site renders an honest "not available yet" state for that piece.

## meta.json
```json
{ "run_id": "...", "generated_at": "...",
  "model": "claude-opus-5-5",              // as reported by `claude -p`
  "generated_month": "December 2026",
  "calls_used": 87, "call_cap": 120,
  "prereg_commit": "abc1234", "prereg_locked_at": "2026-12-16T..Z",
  "pools": { "P": {"generated": 40, "valid": 39, "failed": 1}, "N": {...}, "C": {"generated": 40, "valid": 40, "failed": 0} },
  "repo_url": "https://github.com/...", "e1_run_id": "...", "e2_run_id": "..." }
```

## personas.json — 40 entries, order P01..P40
```json
{ "run_id": "...", "personas": [
  { "id": "P01", "badge": "PZK", "jacket": "mustard",          // jacket ∈ mustard|oxblood|pine|cobalt|plum
    "archetype": "...", "era": "1998", "venue": "...", "horizon": "...", "risk_appetite": "...",
    "beliefs": "...", "voice": "...",
    "valid": true,                                             // false: failed validation (still shown, greyed)
    "cluster": 3,                                              // E1 behavior cluster id, null if no behavior
    "x": 0.12, "y": -0.4 }                                     // E1 2D embedding (MDS), null if no behavior
] }
```
Bots of pools N and C get synthetic badges in `bots.json` (N01..N40 → "N01", C01..C40 → family code e.g. "MOM").

## bots.json — code, loaded lazily (large)
```json
{ "run_id": "...", "bots": { "P/P01": { "pool": "P", "id": "P01", "badge": "PZK", "valid": true,
    "code": "...raw generated code, unedited...", "prompt": "...full prompt...",
    "family": null } , "C/C01": { "pool": "C", "family": "MOM", ... } } }
```

## e1.json — effective number of minds (open loop)
```json
{ "run_id": "...", "bin_size": 10, "n_tapes": 30, "steps": 5000, "n_boot": 10000,
  "pools": { "P": { "n_bots": 39, "n_included": 38, "neff": 6.1, "neff_ci95": [5.2, 7.0],
                    "neff_norm": 0.16, "neff_norm_ci95": [0.14, 0.18], "mean_corr": 0.21,
                    "null_neff_norm": 0.93 }, "N": {...}, "C": {...} },
  "diffs": { "C-P": {"point": 0.17, "ci95": [0.1, 0.24]}, "P-N": {...}, "C-N": {...} },
  "verdicts": { "H1": {"supported": true, "ci95": [..], "rule": "..."},
                "H2": {"supported": true, "personas_add_diversity": false, "ci95": [..], "rule": "..."} },
  "sensitivity": { "bin1": {...same shape as pools/diffs...}, "bin50": {...} },
  "points": [ {"id": "P/P01", "pool": "P", "x": 0.1, "y": 0.2, "cluster": 3} ],   // all bots, MDS
  "corr_P": { "ids": ["P01", ...], "matrix": [[1, 0.3, ...], ...] }               // rounded to 3 dp
}
```

## e2.json — crash amplification (closed loop)
```json
{ "run_id": "...", "n_seeds": 50, "shock": {"step": 1500, "total_qty": 2000, "duration": 100}, "window": 1000,
  "pools": { "P": {"max_dev_mean": 0.031, "max_dev_median": ..., "recovery_median": 210, "recovery_censored": 2,
                   "per_seed_max_dev": [0.03, ...]}, "C": {...}, "N": {...}, "none": {...} },
  "comparisons": { "P-C": { "max_dev": {"point": .., "ci95": [..]}, "recovery_steps": {...} }, ... },
  "verdicts": { "H3": {"supported": false, "ci95": [..], "rule": "..."} } }
```

## replay_P.json, replay_C.json, replay_N.json — one seed of E2, for the canvas crash replay
```json
{ "run_id": "...", "seed": 5000, "pool": "P", "shock_step": 1500, "shock_end": 1600, "tick": 0.01,
  "t": [1200, ...], "mid": [...], "f": [...],                   // per step
  "bids": [[[price, qty], ... up to 8], ...], "asks": [...],    // per step depth ladder
  "bot_ids": ["P01", ...],
  "bot_dq": [[[bot_index, signed_qty], ...], ...] }            // per step: bots whose position changed
```

## e3.json — exploratory (labelled exploratory on the site)
```json
{ "run_id": "...", "exploratory": true,
  "twins": [ {"a": "P07", "b": "P21", "corr": 0.94, "code_similarity": 0.41} ],   // P pairs with corr > 0.9
  "twin_threshold": 0.9,
  "code_vs_behavior": { "spearman": 0.32, "n_pairs": 741, "pairs": [[code_sim, behav_corr], ...] },
  "traits": [ {"trait": "horizon", "feature": "turnover", "spearman": -0.1, "n": 39} ] }
```
