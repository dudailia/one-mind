// Writes dev-only layout fixtures to site/fixtures/. Values are deliberately synthetic and every
// label says FIXTURE. Never copied to dist. Layout values are 0 or 1 (or an index); the verdict CIs
// are small made-up numbers chosen so that each outcome label of onemind/verdicts.py renders, and the
// labels are computed here with the same rules so a fixture is never internally inconsistent.
// Variants (load with ?fixtures=<name>; only e1/e2 differ): see VARIANTS below.
import { mkdirSync, writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { resolve } from 'node:path';

const out = resolve(fileURLToPath(new URL('.', import.meta.url)), '../fixtures');
mkdirSync(out, { recursive: true });
const stamp = { run_id: 'FIXTURE', generated_at: '2000-01-01T00:00:00Z' };
const w = (name, obj) => writeFileSync(resolve(out, `${name}.json`), JSON.stringify({ ...stamp, ...obj }, null, 1));
const jackets = ['mustard', 'oxblood', 'pine', 'cobalt', 'plum'];
const A = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ';
const ids = Array.from({ length: 40 }, (_, i) => `P${String(i + 1).padStart(2, '0')}`);

const personas = ids.map((id, i) => {
  const invalid = i === 13 || i === 31;
  return {
    id,
    badge: (i < 26 ? 'FX' : 'FY') + A[i % 26],
    jacket: jackets[i % 5],
    archetype: 'FIXTURE archetype line, about as long as a real persona card archetype',
    era: 'FIXTURE',
    venue: 'FIXTURE venue name of typical length',
    horizon: 'FIXTURE horizon',
    risk_appetite: 'FIXTURE risk appetite, one clause long',
    beliefs: 'FIXTURE beliefs. Two sentences of filler text so the card wraps the way a real card will wrap on a phone.',
    voice: 'FIXTURE voice line, roughly one spoken sentence.',
    valid: !invalid,
    cluster: invalid ? null : i % 4,
    x: invalid ? null : i % 2,
    y: invalid ? null : Math.floor(i / 2) % 2,
  };
});
w('personas', { personas });

w('meta', {
  model: 'FIXTURE-MODEL', generated_month: 'FIXTURE month', calls_used: 0, call_cap: 1,
  prereg_commit: 'FIXTURE', prereg_locked_at: '2000-01-01T00:00:00Z',
  pools: { P: { generated: 1, valid: 1, failed: 0 }, N: { generated: 1, valid: 1, failed: 0 }, C: { generated: 1, valid: 1, failed: 0 } },
  repo_url: null, e1_run_id: 'FIXTURE', e2_run_id: 'FIXTURE',
});

const code = ['# FIXTURE: placeholder code for layout only, not a generated bot', 'import math', '', 'def on_tick(state):', ...Array.from({ length: 56 }, (_, i) => `    fixture_value_${i} = 0  # FIXTURE line of a typical length for layout testing`), '    return []'].join('\n');
const bots = {};
for (const id of ids) bots[`P/${id}`] = { pool: 'P', id, badge: 'FIXTURE', valid: true, code, prompt: 'FIXTURE prompt text.\n'.repeat(12), family: null };
w('bots', { bots });

// ---- verdict rules, mirrored from onemind/verdicts.py (fixtures only; the site never re-derives)
const MARGIN = 0.05;
const directional = (ci, bonf) => {
  const outcome = ci[0] > 0 ? 'supported' : ci[1] < 0 ? 'opposite' : 'no difference detected';
  return { ci95: ci, outcome, supported: outcome === 'supported', ci_bonferroni: bonf, supported_bonferroni: bonf[0] > 0 };
};
const h2eq = (ci, bonf) => {
  const outcome = ci[1] < MARGIN ? 'supported' : ci[0] >= MARGIN ? 'contradicted' : 'inconclusive';
  return {
    ci95: ci, margin: MARGIN, outcome, supported: outcome === 'supported', ci_excludes_0: ci[0] > 0 || ci[1] < 0,
    direction: ci[0] > 0 ? 'P more diverse than N' : ci[1] < 0 ? 'P less diverse than N' : 'none detected',
    ci_bonferroni: bonf, supported_bonferroni: bonf[1] < MARGIN,
  };
};
const widen = (ci, k = 0.4) => [+(ci[0] - (ci[1] - ci[0]) * k).toFixed(5), +(ci[1] + (ci[1] - ci[0]) * k).toFixed(5)];
const mid = (ci) => +((ci[0] + ci[1]) / 2).toFixed(5);
const diff = (ci) => ({ point: mid(ci), ci95: ci, ci_bonferroni: widen(ci) });

// Each variant: CIs of C-P (H1), P-N (H2), P-C max_dev (H3), P-C excess_max_dev (H3b).
const VARIANTS = {
  // base: H1 supported (not surviving Bonferroni), H2 supported with a small positive difference,
  // H3 supported, H3b no difference -> "supported on one (H3)"
  base: { h1: [0.02, 0.3], h2: [0.01, 0.03], h3: [0.001, 0.004], h3b: [-0.001, 0.002], sens: 'full' },
  // nulls: H1 no difference detected, H2 inconclusive, H3 and H3b no difference -> "supported on neither"
  nulls: { h1: [-0.05, 0.1], h2: [0.0, 0.12], h3: [-0.002, 0.003], h3b: [-0.001, 0.002], sens: 'partial' },
  // reverse: H1 opposite, H2 contradicted, H3 opposite, H3b supported -> "supported on one (H3b)"
  reverse: { h1: [-0.3, -0.1], h2: [0.06, 0.2], h3: [-0.004, -0.001], h3b: [0.001, 0.003], sens: 'full' },
  // both: H1 supported, H2 supported with P less diverse, H3 and H3b supported -> "supported on both"
  both: { h1: [0.1, 0.3], h2: [-0.1, -0.02], h3: [0.001, 0.004], h3b: [0.0005, 0.003], sens: 'none' },
};

function e1For(v) {
  const pool = { n_bots: 1, n_included: 1, neff: 1, neff_ci95: [0, 1], mean_corr: 0, null_neff_norm: 1, n_boot_nan: 0 };
  const P = 0.4;
  const C = +(P + mid(v.h1)).toFixed(5);
  const N = +(P - mid(v.h2)).toFixed(5);
  const pools = {
    P: { ...pool, neff_norm: P, neff_norm_ci95: [P - 0.05, P + 0.05] },
    N: { ...pool, neff_norm: N, neff_norm_ci95: [N - 0.05, N + 0.05] },
    C: { ...pool, neff_norm: C, neff_norm_ci95: [C - 0.05, C + 0.05] },
  };
  const diffs = { 'C-P': diff(v.h1), 'P-N': diff(v.h2), 'C-N': diff([0, 1]) };
  const shifted = (k) => ({ pools, diffs: { 'C-P': diff(v.h1.map((x) => +(x + k).toFixed(5))), 'P-N': diff(v.h2.map((x) => +(x - k).toFixed(5))) } });
  const sensitivity =
    v.sens === 'none'
      ? undefined
      : {
          bin1: shifted(0.01),
          bin50: shifted(-0.01),
          active_only: { ...shifted(0.02), threshold_frac_bins: 0.05, kept: { P: ['P01'], N: ['N01'], C: ['C01'] } },
          ...(v.sens === 'full'
            ? { drop_mostly_disabled: { ...shifted(0), threshold_frac_tapes: 0.5, dropped: { P: [], N: [], C: [] } } }
            : {}),
        };
  const act = { n_bots: 1, zero_variance_bots: [], bots_disabled_on_any_tape: [], timeouts_total: 0, exceptions_total: 1, init_failures_total: 0, passive_share: 0 };
  return {
    bin_size: 1, n_tapes: 1, steps: 1, n_boot: 1,
    pools, diffs,
    verdicts: {
      H1: { rule: 'FIXTURE rule (H1)', ...directional(v.h1, widen(v.h1)) },
      H2: { rule: 'FIXTURE rule (H2, equivalence form)', ...h2eq(v.h2, widen(v.h2)) },
    },
    ...(sensitivity ? { sensitivity } : {}),
    activity: { P: act, N: act, C: act },
    points: [], corr_P: { ids: [], matrix: [] },
  };
}

function e2For(v) {
  const seeds = Array.from({ length: 20 }, (_, i) => i % 2);
  const p2 = {
    max_dev_mean: 0.01, max_dev_median: 1, excess_max_dev_mean: 0.005, recovery_median: 1, recovery_censored: 0,
    per_seed_max_dev: seeds, bots_disabled_total: 0, bot_timeouts_total: 0, bot_exceptions_total: 1, bots_init_failed_total: 0,
  };
  const P = { ...p2, max_dev_mean: +(0.01 + mid(v.h3)).toFixed(5), excess_max_dev_mean: +(0.005 + mid(v.h3b)).toFixed(5) };
  const H3 = { rule: 'FIXTURE rule (H3)', ...directional(v.h3, widen(v.h3)) };
  const H3b = { rule: 'FIXTURE rule (H3b, co-primary)', ...directional(v.h3b, widen(v.h3b)) };
  const both = [['H3', H3], ['H3b', H3b]].filter(([, x]) => x.supported).map(([k]) => k);
  const H3_summary = both.length === 2 ? 'supported on both' : both.length ? `supported on one (${both[0]})` : 'supported on neither';
  return {
    n_seeds: 1, shock: { step: 150, total_qty: 1, duration: 20 }, window: 1,
    pools: { P, C: { ...p2, max_dev_median: 0 }, N: p2, none: { ...p2, max_dev_median: 0, per_seed_max_dev: seeds.map(() => 0), bot_exceptions_total: 0 } },
    comparisons: { 'P-C': { max_dev: diff(v.h3), recovery_steps: diff([0, 1]), excess_max_dev: diff(v.h3b) } },
    verdicts: { H3, H3b, H3_summary },
  };
}

w('e1', e1For(VARIANTS.base));
w('e2', e2For(VARIANTS.base));
for (const [name, v] of Object.entries(VARIANTS)) {
  if (name === 'base') continue;
  mkdirSync(resolve(out, name), { recursive: true });
  w(`${name}/e1`, e1For(v));
  w(`${name}/e2`, e2For(v));
}

function replay(poolName, botIds) {
  const T = 400;
  const t = Array.from({ length: T }, (_, i) => i);
  const mid = t.map((i) => (i >= 150 && i < 260 ? 0 : 1));
  const f = t.map(() => 1);
  const level = (p) => Array.from({ length: 8 }, () => [p, 1]);
  return {
    seed: 0, pool: poolName, shock_step: 150, shock_end: 170, tick: 1, t, mid, f,
    bids: t.map(() => level(0)), asks: t.map(() => level(1)),
    bot_ids: botIds,
    bot_dq: t.map((i) => (i >= 150 && i < 200 && i % 3 === 0 ? botIds.map((_, b) => [b, (b + i) % 4 === 0 ? -1 : 0]).filter((d) => d[1]) : [])),
  };
}
w('replay_P', replay('P', ids));
w('replay_C', replay('C', ids.map((_, i) => `C${String(i + 1).padStart(2, '0')}`)));

w('e3', {
  exploratory: true,
  twins: [{ a: 'P01', b: 'P02', corr: 1, code_similarity: 0 }, { a: 'P03', b: 'P04', corr: 1, code_similarity: 1 }],
  twin_threshold: 1,
  code_vs_behavior: { spearman: 0, n_pairs: 1, pairs: [[0, 0], [0, 1], [1, 0], [1, 1]] },
  traits: [{ trait: 'horizon', feature: 'FIXTURE feature', spearman: 0, n: 1 }],
});
console.log('fixtures written to', out);

// ---- ?mock=mixer,fix_comparison (dev only): sections whose data does not exist yet, on top of real data.
// Values are synthetic ramps chosen only to exercise the layout; run_id says FIXTURE.
{
  const mock = resolve(out, 'mock');
  mkdirSync(mock, { recursive: true });
  const shares = Array.from({ length: 11 }, (_, i) => i / 10);
  const cells = ['P', 'N'].flatMap((pool) =>
    shares.map((share) => {
      const k = pool === 'P' ? 1 : 0.5;
      const m = 0.02 + share * 0.05 * k;
      const cell = {
        ai_pool: pool, share, n_ai: Math.round(share * 40), n_seeds: 20, censored: share > 0.7 ? 1 : 0,
        max: { mean: m, ci95: [m * 0.8, m * 1.25] },
        max_median5: { mean: m * 0.5, ci95: [m * 0.4, m * 0.6] },
        recovery: { mean: 40 + share * 100 * k, ci95: [30 + share * 80 * k, 55 + share * 130 * k] },
      };
      if (pool === 'P') Object.assign(cell, { runs_with_P40: Math.round(share * 20), max_without_P40_runs: share > 0 && share < 1 ? m * 0.6 : null });
      return cell;
    }),
  );
  writeFileSync(resolve(mock, 'mixer.json'), JSON.stringify({ run_id: 'FIXTURE-mixer', exploratory: true, seeds: Array.from({ length: 20 }, (_, i) => 9000 + i), cells }, null, 1));
  writeFileSync(
    resolve(mock, 'fix_comparison.json'),
    JSON.stringify(
      {
        runs: { before: ['FIXTURE-e1-before', 'FIXTURE-e2-before'], after: ['FIXTURE-e1-after', 'FIXTURE-e2-after'] },
        e1: { P: { before: 0.5, after: 0.6, before_neff: 20, after_neff: 24 }, C: { before: 0.3, after: 0.3, before_neff: 12, after_neff: 12 }, N: { before: 0.1, after: 0.1, before_neff: 4, after_neff: 4 } },
        e2: { P: { before: 0.1, after: 0.08 }, C: { before: 0.02, after: 0.02 }, N: { before: 0.03, after: 0.03 }, none: { before: 0.02, after: 0.02 }, 'P-C': { before: { point: 0.1, ci95: [0.05, 0.15] }, after: { point: 0.06, ci95: [0.03, 0.09] } } },
        verdicts: { H1: { before: 'opposite', after: 'opposite' }, H2: { before: 'contradicted', after: 'contradicted' }, H3: { before: 'supported', after: 'supported' }, H3b: { before: 'supported', after: 'supported' } },
        silenced: ['P04', 'P35'],
      },
      null,
      1,
    ),
  );
}
