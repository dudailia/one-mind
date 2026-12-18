// Dev only: writes site/fixtures/mock/v2.json = the real site/data/v2.json plus a SYNTHETIC `final` block, so the
// held-out-test rendering in src/v2.ts can be laid out before v2/scripts/final_eval.py has run.
// Load it on the dev server with ?mock=v2 (a banner says so). Every number in `final` below is layout filler
// (round values, FIXTURE run id), not a result; site/fixtures never reaches site/dist (scripts/check-dist.mjs).
//   node scripts/make-v2-mock.mjs [null|win]
import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { resolve } from 'node:path';

const root = resolve(fileURLToPath(new URL('.', import.meta.url)), '..');
const variant = process.argv[2] ?? 'null';
const real = JSON.parse(readFileSync(resolve(root, 'data/v2.json'), 'utf8').replace(/:\s*-?(?:NaN|Infinity)\b/g, ': null'));
const t = (point, lo, hi, label) => ({ point, ci95: [lo, hi], ci_bonferroni_97_5: [lo - 0.5, hi + 0.5], label });
const win = variant === 'win';
const pool = (neff_w, kish, act) => ({ neff_w, kish, ratio: neff_w / kish, median_activity: act, neff_w_ci95: [neff_w - 1, neff_w + 1], n_slots: 40, n_valid: 40, idle_by_reason: { clock: 1 } });
real.final = {
  run_id: 'FIXTURE',
  tapes: 'FIXTURE held-out tapes',
  guards: { winner: 'R07_critic', head: 'FIXTURE', binding_changed_since_lock: [] },
  pools: { W: pool(win ? 12 : 8, 20, 3000), C: pool(8, 24, 1500), P: pool(5, 9, 60), N: pool(3, 39, 4000) },
  primary: {
    activity_floor: { W: 3000, C: 1500, met: true },
    H4_W_vs_C: t(win ? 4 : 0, win ? 2 : -2, win ? 6 : 2, win ? 'supported' : 'no difference detected'),
    H5_W_vs_P: t(win ? 7 : 3, win ? 5 : 1, win ? 9 : 5, 'supported'),
    W_beats_both: win,
  },
  robustness: {
    H4_W_vs_C: { gross_change_weights: t(1, -1, 3, 'no difference detected'), bins_100: t(2, 0.5, 3.5, 'supported'), final_label: win ? 'supported but fragile (gross-change weights)' : 'no difference detected' },
    H5_W_vs_P: { gross_change_weights: t(3, 1, 5, 'supported'), bins_100: t(3, 1, 5, 'supported'), final_label: 'supported' },
    ratio_W_minus_C: { point: -0.1, ci95: [-0.2, -0.05], qualifier_required: win },
  },
  secondary: {
    W_vs_N: t(5, 3, 7, 'supported'),
    unweighted_neff_norm_v1_metric: { W: { neff: 20, n_included: 40, neff_norm: 0.5 }, C: { neff: 15, n_included: 40, neff_norm: 0.375 }, P: { neff: 28, n_included: 37, neff_norm: 0.75 }, N: { neff: 4, n_included: 40, neff_norm: 0.1 } },
    volume_weighted_neff: { W: 10, C: 8, P: 4, N: 3 },
    guards_off: { W: { neff_w: 9 }, C: { neff_w: 8 }, P: { neff_w: 6 }, N: { neff_w: 3 } },
    strict_guards: { W: { neff_w: 7 }, C: { neff_w: 8 }, P: { neff_w: 4 }, N: { neff_w: 3 } },
    disattenuated: { W: 9, C: 8, P: 5, N: 3 },
    overfitting_check: { winner_search_score: 0.7, W_heldout_score: 0.5 },
  },
  'final-cl': {
    run_id: 'FIXTURE-cl',
    label: 'locked v2 engine',
    aggregate: { W: { max_dev_mean: 0.04 }, C: { max_dev_mean: 0.03 }, P: { max_dev_mean: 0.04 }, N: { max_dev_mean: 0.07 }, none: { max_dev_mean: 0.015 } },
    vs_C: { 'W-C': { point: 0.01, ci95: [0, 0.02] }, 'P-C': { point: 0.01, ci95: [-0.01, 0.02] }, 'N-C': { point: 0.04, ci95: [0.03, 0.05] }, 'none-C': { point: -0.02, ci95: [-0.03, -0.01] } },
    neff_w: { W: { neff_w: 9 }, C: { neff_w: 7 }, P: { neff_w: 4 }, N: { neff_w: 3 } },
  },
  'final-cl-band': {
    run_id: 'FIXTURE-cl-band',
    label: 'band-only variant (exploratory)',
    aggregate: { W: { max_dev_mean: 0.03 }, C: { max_dev_mean: 0.02 }, P: { max_dev_mean: 0.035 }, N: { max_dev_mean: 0.03 }, none: { max_dev_mean: 0.015 } },
    vs_C: { 'W-C': { point: 0.01, ci95: [0, 0.02] }, 'P-C': { point: 0.015, ci95: [0.01, 0.02] }, 'N-C': { point: 0.01, ci95: [0, 0.02] }, 'none-C': { point: -0.005, ci95: [-0.01, 0] } },
    neff_w: { W: { neff_w: 9 }, C: { neff_w: 7 }, P: { neff_w: 4 }, N: { neff_w: 3 } },
  },
};
mkdirSync(resolve(root, 'fixtures/mock'), { recursive: true });
// Iteration 12: the mock has no noise baseline, so the page is checked without it (every block that reads it renders nothing).
real.noise_baseline = null;
writeFileSync(resolve(root, 'fixtures/mock/v2.json'), JSON.stringify(real));
console.log(`wrote fixtures/mock/v2.json (final: ${variant}, FIXTURE values)`);
