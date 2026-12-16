// Writes dev-only layout fixtures to site/fixtures/. Values are deliberately synthetic:
// every number is 0 or 1 (or an index), every label says FIXTURE. Never copied to dist.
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

const pool = { n_bots: 1, n_included: 1, neff: 1, neff_ci95: [0, 1], neff_norm: 1, neff_norm_ci95: [0, 1], mean_corr: 0, null_neff_norm: 1 };
w('e1', {
  bin_size: 1, n_tapes: 1, steps: 1, n_boot: 1,
  pools: { P: { ...pool, neff_norm: 0 }, N: pool, C: pool },
  diffs: { 'C-P': { point: 1, ci95: [1, 1] }, 'P-N': { point: 0, ci95: [0, 1] }, 'C-N': { point: 0, ci95: [0, 1] } },
  verdicts: { H1: { supported: true, ci95: [1, 1], rule: 'FIXTURE rule' }, H2: { supported: true, personas_add_diversity: false, ci95: [0, 1], rule: 'FIXTURE rule' } },
  points: [], corr_P: { ids: [], matrix: [] },
});

const seeds = Array.from({ length: 20 }, (_, i) => i % 2);
const p2 = { max_dev_mean: 1, max_dev_median: 1, recovery_median: 1, recovery_censored: 0, per_seed_max_dev: seeds };
w('e2', {
  n_seeds: 1, shock: { step: 150, total_qty: 1, duration: 20 }, window: 1,
  pools: { P: p2, C: { ...p2, max_dev_median: 0 }, N: p2, none: { ...p2, max_dev_median: 0, per_seed_max_dev: seeds.map(() => 0) } },
  comparisons: { 'P-C': { max_dev: { point: 0, ci95: [0, 1] }, recovery_steps: { point: 0, ci95: [0, 1] } } },
  verdicts: { H3: { supported: false, ci95: [0, 1], rule: 'FIXTURE rule' } },
});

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
