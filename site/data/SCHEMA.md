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
                    "null_neff_norm": 0.93, "n_boot_nan": 0 }, "N": {...}, "C": {...} },
  "diffs": { "C-P": {"point": 0.17, "ci95": [0.1, 0.24], "ci_bonferroni": [0.08, 0.26]}, "P-N": {...}, "C-N": {...} },
  "verdicts": {
    "H1": { "rule": "...", "ci95": [lo, hi],
            "outcome": "supported" | "opposite" | "no difference detected",
            "supported": true, "ci_bonferroni": [lo, hi], "supported_bonferroni": true },
    "H2": { "rule": "...", "ci95": [lo, hi], "margin": 0.05,
            "outcome": "supported" | "contradicted" | "inconclusive",
            "supported": true, "ci_excludes_0": false,
            "direction": "P more diverse than N" | "P less diverse than N" | "none detected",
            "ci_bonferroni": [lo, hi], "supported_bonferroni": true } },
  "sensitivity": {                       // all pre-registered; shown next to H1/H2, never called exploratory
    "bin1": { "pools": {...same shape as pools...}, "diffs": {...same shape as diffs...} },
    "bin50": {...},
    "active_only": { "pools": {...}, "diffs": {...}, "threshold_frac_bins": 0.05, "kept": {"P": ["P01", ...]} },
    "drop_mostly_disabled": { "pools": {...}, "diffs": {...}, "threshold_frac_tapes": 0.5, "dropped": {"P": [...]} } },
  "activity": { "P": { "n_bots": 40, "timeouts_total": 0, "exceptions_total": 3, "init_failures_total": 0,
                       "zero_variance_bots": [...], "bots_disabled_on_any_tape": [...], "passive_share": 0.4, ... },
                "N": {...}, "C": {...} },
  "points": [ {"id": "P/P01", "pool": "P", "x": 0.1, "y": 0.2, "cluster": 3} ],   // all bots, MDS
  "corr_P": { "ids": ["P01", ...], "matrix": [[1, 0.3, ...], ...] }               // rounded to 3 dp
}
```

### How the site uses the verdicts
- Labels come from `onemind/verdicts.py`. The site shows `outcome` (and `H3_summary`) **verbatim** with `ci95`, and
  picks its sentence from the label. It never re-derives a verdict from a CI. A missing or unknown `outcome` renders the
  hypothesis as "not available yet".
- H2 only: the sentence also reads `direction` (or, if absent, `ci95[0] > 0`) to say "a small positive difference,
  below the margin" when `outcome` is "supported". `margin` is printed in the rule sentence and drawn on the chart.
- `ci_bonferroni` is shown as the 98.75% interval (four primary tests); "survives / does not survive" is printed only
  when `outcome` is "supported", from `supported_bonferroni`.
- The chart intervals come from `diffs` (`comparisons` for E2); the verdict line uses `verdicts.*.ci95`, falling
  back to the matching diff. The two are expected to be identical.

## e2.json — crash amplification (closed loop)
```json
{ "run_id": "...", "n_seeds": 50, "shock": {"step": 1500, "total_qty": 2000, "duration": 100}, "window": 1000,
  "pools": { "P": {"max_dev_mean": 0.031, "max_dev_median": ..., "excess_max_dev_mean": 0.012,
                   "recovery_median": 210, "recovery_censored": 2,
                   "bots_disabled_total": 4, "bot_timeouts_total": 0, "bot_exceptions_total": 4, "bots_init_failed_total": 0,
                   "per_seed_max_dev": [0.03, ...]}, "C": {...}, "N": {...}, "none": {...} },
  "comparisons": { "P-C": { "max_dev": {"point": .., "ci95": [..], "ci_bonferroni": [..]},
                            "excess_max_dev": {...},              // H3b: shock run minus same seed without the shock
                            "recovery_steps": {...} }, ... },
  "verdicts": {
    "H3":  { "rule": "...", "ci95": [..], "outcome": "supported" | "opposite" | "no difference detected",
             "supported": false, "ci_bonferroni": [..], "supported_bonferroni": false },
    "H3b": { ...same shape as H3... },
    "H3_summary": "supported on both" | "supported on one (H3)" | "supported on one (H3b)" | "supported on neither" } }
```
H3 and H3b are rendered side by side under one heading chosen by `H3_summary`; the H3b line uses
`comparisons["P-C"].excess_max_dev` and `pools.*.excess_max_dev_mean`. Percent values are fractions (0.031 = 3.1%).

## Dev fixtures
`npm run fixtures` writes `site/fixtures/` (dev only; `?fixtures` in the dev server). Verdict-outcome variants swap in
`e1.json`/`e2.json` from a subfolder: `?fixtures` (H1 supported but not after Bonferroni, H2 supported with a small
positive difference, H3 supported / H3b no difference), `?fixtures=nulls` (H1 no difference detected, H2 inconclusive,
H3/H3b no difference, one sensitivity analysis missing), `?fixtures=reverse` (H1 opposite, H2 contradicted, H3 opposite,
H3b supported), `?fixtures=both` (H2 supported with P less diverse, H3 and H3b supported, no sensitivity block).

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

## Fields the site reads since iteration 2 (all present in the e1-main / e2-main aggregate)
- `e1.json` `points[]` (pool N rows drive the plain-prompt badge field; P rows override `personas.json` cluster),
  `embedding_method` (the clustering threshold is parsed from "corr 0.5" for the caption),
  `activity.P.zero_variance_bots` (those badges are dimmed and piled as "never traded").
- `e2.json` `closed_loop_neff.pools.*.{neff, neff_norm, neff_norm_ci95, n_included}` (pre-registered sensitivity chart),
  `per_seed_max_dev_by_seed.<pool>` (rank of the replayed seed among all seeds),
  `diagnostics` (`run_id`, `comparisons_P_C.{max_dev_mid, max_dev_vwap, max_dev_last_trade}`,
  `per_pool.*.{top5_share_of_taker_selling, one_sided_steps_mean}`), shown only as "exploratory, post-hoc".
- `replay_*.json` `bot_badges`, `bot_jackets` (null jacket = grey "no persona" badge); `replay_none.json` is the
  "Background only" market.
- `e3.json` `code_vs_behavior.<pool>.{spearman_token_vs_behavior, spearman_ast_vs_behavior, mean_token_jaccard, pairs}`
  (`pairs` rows are `[token_jaccard, ast_jaccard, behavior_corr]`), `twins[].token_jaccard`.

## Fields the site reads since iteration 3 (all labelled "Exploratory, post-hoc" on the page)
- `meta.json` `model`: the site needs **one** model name for the persona and plain-prompt pools. If `model` is a list
  (e.g. replication pools added another model), the page says "bots written in December 2026 by A or B (meta.json does
  not yet say which)". Preferred fix in the aggregate: keep `model` = the model of the primary P/N pools, and/or add
  `models_by_pool: {"P": "...", "N": "...", "P2": "...", "PH": "..."}` (the site reads `models_by_pool.P`/`.N` first).
- `e1.json` `activity.P.frac_active_bins` (per-bot share of active 10-step bins; drives the persona field's three
  activity bands in the hero), `subsets` (run e1-subsets): `median_activity`, `thresholds.<t>.{n_P, P_neff_norm,
  C_sizematched_median, C_sizematched_95, C_frac_subsets_at_or_above_P}`, `buy_and_hold_like.P` (twins sentence),
  `C_within_family_mean_corr` (its key count gives "eight designs at five settings each").
- `e2.json` `robustness` (run e2-loo): `leave_one_out_P.<bot>.P_minus_C_max` (leave-one-out chart),
  `largest_drop_when_removed.P[0]` (the bot named in the H3 heading, only if removing it erases at least 80% of P − C),
  `robust_measures.comparisons["P-C"].{max_median5, mean}`, `robust_measures.per_pool_median.P.steps_above_5pct`.
  `diagnostics.per_pool.C.{no_bid_steps_mean, shock_filled_mean}` (run e2-diag), `closed_loop_neff.diffs["P-N"]`.
- `replay_*.json` `replay_run_id`, `selection`, `bid_owners` / `ask_owners` (owner per level; "MM" shown as "maker",
  "ZI" as "background"), `owner_badges`.
- `public/og.svg` / `public/og.png` are written by `npm run og` (scripts/make-og.mjs) from personas/e1/e2/meta and then
  rasterized with a 1200x630 browser screenshot; rerun both when the data change.

## Fields the site reads since iteration 4

### meta.json `fix_comparison` (optional; the note renders only when present)
```json
"fix_comparison": {
  "runs": { "before": ["e1-main", "e2-main"], "after": ["e1-fix", "e2-fix"] },
  "e1": { "P": { "before": 0.75, "after": 0.77, "before_neff": 26.99, "after_neff": 27.85 }, "N": {...}, "C": {...} },
  "e2": { "P": { "before": 0.165, "after": 0.113 }, "C": {...}, "N": {...}, "none": {...},
          "P-C": { "before": { "point": 0.142, "ci95": [lo, hi] }, "after": { "point": 0.090, "ci95": [lo, hi] } } },
  "verdicts": { "H1": { "before": "opposite", "after": "opposite" }, "H2": {...}, "H3": {...}, "H3b": {...} },
  "silenced": ["P04", "P35"]          // OPTIONAL, requested: lets the note say "two persona bots (MKZ, POQ)";
}                                    // without it the note says "some persona bots" (no number is typed in the site)
```
e1 `before/after` are minds per bot (N_eff/n); e2 pool `before/after` are mean largest gaps (fractions); `P-C` points
are fractions (the site prints percentage points). Rendered as one small paragraph in Method, linking DEVIATIONS.md.
The clause "the primary numbers on this page come from the re-runs" is printed only when `meta.e1_run_id` and
`meta.e2_run_id` are both in `runs.after`.

### meta.json `repo_url`
Still empty. Every repository path in Method and the footer becomes a link (`<repo_url>/blob/main/<path>`) once set.
Captions link their data file to `data/<file>.json` next to the page, which works on any deploy origin.
The deploy origin for `og:image` / `og:url` is `SITE_ORIGIN` in `site/src/config.ts` (build-time), not a data field.

### explorer.json (scripts/explorer_data.py; read its docstring for definitions)
`{ e1_run_id, e2_run_id, generated_at, descriptive, fingerprint: {tapes, every, mids[tape][sample]},
crash: {seed, from, to, every, shock: [start, end]}, bots: { "P/P01": { activity, mean_abs_position, turnover,
fingerprint[tape][sample], nearest: {id, corr, token_jaccard} | null, nearest_same_pool: {...} | null,
crash: {positions[], mean_shock_dq, share_seeds_bought_into_shock} } } }`.
A bot with `nearest: null` is shown as never having changed position at the bin edges (dashed badge, no twin).
The compare view takes a pair's correlation from (1) `nearest`/`nearest_same_pool` when one bot is the other's twin,
(2) `e1.json corr_P` for two persona bots, (3) otherwise a rough correlation of the plotted 50-step position changes,
computed in the browser and labelled "on these four tapes only, not the study's measure". Token Jaccard is shown only
when it comes from the data. Badges and family names of classic bots come from `bots.json` (`badge`, `family`, and the
first docstring line of the hand-written code).

### mixer.json (iteration 4 contract; superseded by the iteration 5 section below)
```json
{ "run_id": "...", "exploratory": true, "seeds": [...],
  "cells": [ { "ai_pool": "P" | "N", "share": 0.0..1.0, "n_ai": 12, "n_seeds": 20, "censored": 0,
               "runs_with_P40": 7, "max": {"mean": .., "ci95": [..]}, "max_median5": {"mean": .., "ci95": [..]},
               "recovery": {"mean": .., "ci95": [..]}, "max_without_P40_runs": 0.031 | null } ] }
```
Market size is computed as `n_ai / share`. Any key of the form `runs_with_<bot id>` / `max_without_<bot id>_runs` is read
generically (the bot is named from the key and linked to its explorer page). Open question for the lead: how censored
runs (no recovery inside the window) enter `recovery.mean`; the site says only how many runs were censored.

### e2.json `robustness` (re-run as e2-loo-fix)
`leave_one_out_P.<bot>.{P_minus_C_max, P_minus_C_max_median5, mean_max}`: every bot whose removal moves P − C by more
than half of the full effect is drawn as a pit badge on the leave-one-out strip, named in the H3 heading, and listed with
its CI. `robust_measures.per_pool_median.P.steps_above_5pct` and `per_pool_mean.P.steps_above_5pct` are both printed.

### Dev-only mocks
`npm run fixtures` also writes `site/fixtures/mock/{mixer,fix_comparison}.json` (synthetic, run_id FIXTURE).
`?mock=mixer,fix_comparison` on the dev server loads just those on top of the real data. Production ignores it.

## Fields the site reads since iteration 5

### mixer.json (run mixer-twin)
Per cell the site reads `ai_pool`, `share`, `n_ai`, `n_seeds`, `max.median` (plotted: median largest gap over all runs,
runaway runs included), `runaway` and `shock_runaway` (their sum is the count drawn above each mix with a Signal mark),
`runaway_with_<id>` / `shock_runaway_with_<id>` (the sentence says "every one of them contained <badge>" only when both
equal `runaway` / `shock_runaway` in every cell with share > 0), `recovery_no_runaway.{mean, ci95}` (the recovery chart)
and `censored`. Top level: `runaway_threshold`, `seeds`. `max.mean` is no longer shown (runaway runs make it meaningless).
The caption says censored runs count as the window length (`e2.json window`), per the lead.
Confirmed by the lead (scripts/mixer.py): `recovery_no_runaway` leaves out the `runaway` runs and keeps the `shock_runaway` runs.
Runaway counts in the sentence use the mixed cells only (0 < share < 1). The A1 sentence reads `stretch.json e2.pools.A1.runaway.seeds_pre_or_twin_above`.

### e2.json `peak_owners_P` (run e2-peaks-fix)
`{ run_id, n_seeds, all_identical_to_source, main_best_bid_owner_at_peak: { <id | "MM" | "none">: { seeds, share_of_summed_max_dev } } }`.
Used only in the persona replay paragraph: the replayed seed's own peak owner comes from `replay_P.json`
(`bid_owners` at the largest gap); this field adds "across all N persona seeds the best bid at the largest gap was X's
in k (those seeds hold s% of the summed largest gaps); Y, as in this seed, in j".

### stretch.json (run stretch; exploratory replication, not pre-registered)
Read by `src/stretch.ts`: `model_names`, `pools_present`, `replication.pools.{P,P2,C,N}.{neff, n_included, neff_norm,
neff_norm_ci95}`, `replication.diffs["C - P2"|"P2 - N"].ci95` (the "ordering replicated" sentence needs both CIs clear
of 0), `ablations.pools.{"P[1-20]","N[1-20]",A1,A2,A3}`, `models.pools.{PS,PH}`, `persona_reproducibility.{same_persona_corr_mean,
same_persona_corr_median, different_persona_corr_mean}`, `e2.minus_C.{P,P2}.max.{point, ci95}` ("did not replicate" only
when the P2 interval lies entirely below the P interval), `source_runs`. Twenty-bot pools are drawn in their own group.
Row labels and the quoted prompt sentence come from `pool_labels` (iteration 5b). The module renders nothing if the file is missing.

### meta.json `fix_comparison`
Unchanged shape. A pool is printed as "unchanged" only when both minds per bot (2 dp) and minds (1 dp) print the same.

## v2.json and scanner.json (iteration 8; written by v2/scripts/aggregate_v2.py)
Read only on the `#v2` and `#scanner` routes (lazy). The site reads:
- `phase15["e2-v1fixed" | "e2-v1band"]`: `label` (printed verbatim in the chart key), `aggregate.<pool>.max_dev_mean` for
  P, `P-no<id>`, C, N, none (the dropped bot's id is parsed from the key; its badge comes from personas.json),
  `aggregate.N["seeds_over_<thr>"]` (the threshold is parsed from the key), `aggregate.N.n_bots`,
  `vs_C["P-C" | "N-C" | "P-no<id>-C"].max_dev.{point, ci95}`, `v1.<pool>.max_dev_mean`. The seed count is
  `e2.json n_seeds` (Phase 15 re-runs part 1's sell-shock seeds).
- `search`: `n_search_calls`, `n_usage_limit`, `reference.<C|P|N>.{neff_w_per_slot, median_activity, n_slots}` (reference
  ticks = neff_w_per_slot × min(1, median_activity / C's)), `winner.{winner, score}` or null, and per recipe `recipe`,
  `round`, `parents`, `description`, `score`, `score_jackknife_se`, `score_ci95_tapes`, `neff_w`, `kish`,
  `median_activity`, `n_slots`. Any number of recipes and rounds.
- `final` (null = "pending"): `run_id` (optional; falls back to the directory name "final"), `guards.winner`,
  `pools.<W|W2|C|P|N>.{neff_w, neff_w_ci95, kish, ratio, median_activity, n_valid, n_slots, idle_by_reason}`,
  `primary.{activity_floor.{W, C, met}, H4_W_vs_C, H5_W_vs_P, W_beats_both}` with each test `{point, ci95,
  ci_bonferroni_<a>_<b>, label}` (the Bonferroni level is parsed from the key), `robustness.<H4_W_vs_C|H5_W_vs_P>.
  {final_label, gross_change_weights, bins_<n>}`, `robustness.ratio_W_minus_C.{point, ci95, qualifier_required}`,
  `secondary.*` as written by final_eval.py, and `final["final-cl" | "final-cl-band"].{label, aggregate, vs_C, neff_w}`.
  Labels are printed word for word; the heading is chosen from the H4 label (supported / opposite / no difference
  detected / not supported (activity floor failed)), with the M2 qualifier when `qualifier_required` and a fragility
  clause when the H4 final label starts "supported but fragile".
- `scanner.json`: `scan_tapes`, `median_crowding_by_pool`, and per bot `key`, `pool`, `label`, `summary`, `idle`,
  `exposures`, `crowding`, `n_similar`, `neighbours[{key, corr}]`, `explanation` (verbatim), `trace`. The correlation
  cut is parsed from the explanation text ("|correlation| > 0.5").

Requests for the aggregate:
1. v2.json is not strict JSON: `search.reference.P.bots.P10/P29.self_agreement` and `clock_agreement` are bare `NaN`.
   The site's loader maps bare NaN/Infinity to null, but other consumers (jq, browsers' `response.json()`) fail. Write
   `null` (e.g. `json.dumps(..., allow_nan=False)` after replacing non-finite values).
2. Copy `run_id` (and `heldout_tapes`) into `final`, and add a run id for the search block; the site names the run
   "final" and "v2/results/search" from the directory names.
3. Add `model` and `generated_month` at the top of v2.json (the site uses meta.json's model, which the v2
   pre-registration fixes to the same model).
4. scanner.json explanations still use the old holding-time wording ("holding positions for about 1 steps"); v2/scan.py
   now writes "keeping a nonzero position unchanged for N steps on average". Regenerate scans.json and the aggregate.

### Iteration 9 changes (v2.json and scanner.json)
- `v2.json` top level: `model`, `models_reported` (preferred; joined with "and"), `generated_month`. `search.run_id` and
  `search.tapes` are printed in the leaderboard caption; `final.run_id`, `final.tapes` and `final["final-cl" |
  "final-cl-band"].{run_id, tapes}` likewise (directory names are only a fallback). The leaderboard no longer reads
  `search.reference` for ticks; it reads `reference.C.n_slots` (part 1's pool size, for the "not drawn" sentence) and
  each recipe's `floor_met`. `final === null` drives the "has not run yet" status line on `#v2` and on the story page's
  part 2 entry. The held-out heading is chosen from the H4 x H5 label pair (`finalHeading` in src/v2.ts); qualifier and
  fragility clauses are added to a supported H4 only.
- `scanner.json` top level: `run_id` (printed), `built_at` and `git_head` (null = "provisional archive" note), `pools`
  (list of pool ids; null = derived from the bots). Per bot: `crowding` and `n_similar` count SAME-SIDE bots only;
  `mirror` and `n_mirror` count bots below the negative cut and are shown separately. The cut is parsed from the
  explanation ("correlation above 0.5"). The explanation's sentences before "Crowding score" are printed with bot keys
  shown as display names; its crowding sentences are replaced by a caption built from the four fields above. Pools whose
  label starts "v2 search: <recipe>" or "v2 final: <recipe>" are named "Part 2 search batch <recipe>" / "Part 2 held-out
  pool, recipe <recipe>"; the archive line lists `v2.json` search recipes that the archive has not scanned.

Requests for the aggregate (iteration 9):
5. The explanation still ends with the crowding sentences; the site drops them for display. If they are kept, keep the
   "Crowding score" lead so the split still works.
6. Neighbours are ranked by |correlation|, so a bot's "closest archived bot" in the explanation can be a counterparty in
   principle; the site labels each neighbour "trades with it" / "trades against it" by sign.

### Iteration 11 (v2.json fields the site now reads)
- `generated_at`: footer date for part 2 (all routes, once v2.json has loaded).
- `dv3.dv3.recipes[<winner>]`: `recorded_score`, `score_with_lost_first_attempt`, `slot`; `dv3.dv3.run_id`.
- `dv3.x13`: `run_id`, `recipe`, `activity_floor_met`, `pools.X13` (`neff_w`, `neff_w_ci95`, `kish`, `n_valid`,
  `n_idle`), `pools.C`, `tests.X13_vs_C` (with `gross_change_weights`, `bins_100` labels), `tests.X13_vs_W`.
- `price_response`: `run_id`, `scan_tapes`, `pools.<id>.median_max_abs_price_corr`, `noise_floor_median`,
  `median_abs_next_bin_corr`, `noise_floor_next_bin` (the next-bin sentence renders only when this exists).
- `final["final-cl" | "final-cl-band"].aggregate.<pool>`: `excess_max_dev_mean`, `shock_filled_mean`, `recovery_mean`.
- `final_diagnostics.<pool>`: `disabled_bot_tapes`, `timeouts`, `exceptions` (caption: "none was disabled ...").
- `budget.total`, `budget.by_phase.<phase>.calls`. Request: add the authorized cap (e.g. `budget.cap`) if the page
  should print "of 700".
- scanner.json: summaries cut at 240 characters get "…" on the page; a `summary_truncated` flag (or full summaries)
  would make this exact.
- Iteration 11b: both requests above are met and read: `budget.cap`, `budget.search_cap`, and scanner.json
  `bots[].summary_truncated`.

### Iteration 12 (v2.json `noise_baseline`, exploratory, run noise-baseline)
Written by v2/scripts/aggregate_v2.py from v2/results/noise-baseline/. Null or absent: every block that reads it
renders nothing (the dev mock `?mock=v2` sets it to null to check this).
- `run_id`, `exploratory`, `heldout_tapes` (caption range), `noise_design` (not printed; the caption paraphrases it).
- `pools.<Z|W|W2|X13|C|P>`: `neff_w`, `neff_w_ci95`, `kish`, `n_idle`. The pools chart draws `Z` as a hollow
  exploratory row with its ceiling tick (`kish`); its interval is drawn as given, even when it lies below the point.
- `pools.Z_fresh`: `neff_w`, `n_idle`, `idle_by_reason` (pools-chart caption: what the noise guard does to fresh
  random numbers).
- `vs_Z.W.share_of_Z`: printed as a whole percentage in the #v2 verdict lead.
- `price_response.<C|X13|W|W2|P|Z>`: `median_abs_r_after_move` (plotted value and lead), `share_detectable` and
  `n_active` (counts of detectable bots = round(share × n_active)), `threshold_abs_r`, `n_bins` (the 3/√n sentence).
  Z is drawn as a row, the empirical noise floor. The lead's "x% of the classic designs’" is
  (W − Z) / (C − Z) on `median_abs_r_after_move`.
- The scan-tape `price_response` block (run price-response) is no longer read by the site.
- The #v2 heading reads "uncorrelated on paper, not more resilient in the crash test" only while
  `final.primary.H4_W_vs_C.label` is "supported" and the `final["final-cl"].vs_C["W-C"].ci95` interval is not below
  zero; otherwise a neutral heading. The story page's h2 and the two nav links are static text.
