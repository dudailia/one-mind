// Part 2, "the diversity engine" (v2): its own route, #v2, loaded on demand like the mixer.
// Data: site/data/v2.json, written by v2/scripts/aggregate_v2.py (phase15, search, final, scanner_summary).
// Context numbers from part 1 come from e1.json / e2.json. Nothing in this file is a result: every number is read from
// those files, and a section whose data is missing (final is null until the held-out test runs) says so.
//
// Mark rule (site-wide, iteration 7): filled ink dot = pre-registered primary estimate; hollow = exploratory or not a
// test; tick = reference value. On this page only the held-out test draws filled dots.

import { scaleLinear } from 'd3-scale';
import { cap1, dataLink, esc, fmt, modelPhrase, pct, signed, tag, tagEnd, words } from './copy';
import { isCI, isNum, load, type CI, type E1, type E2, type Meta, type Persona } from './data';
import { intervalChart, type Row } from './results';
import { finalHeading, mechanism, recipeName, storyOutcome } from './outcome';

// ---------------------------------------------------------------- v2.json types (contract: aggregate_v2.py)

interface Est {
  point?: number;
  ci95?: CI;
}
interface P15Pool {
  max_dev_mean?: number;
  max_dev_median?: number;
  excess_max_dev_mean?: number;
  shock_filled_mean?: number;
  n_bots?: number;
  [k: string]: unknown;
}
interface P15Run {
  label?: string;
  aggregate?: Record<string, P15Pool>;
  vs_C?: Record<string, { max_dev?: Est; excess_max_dev?: Est }>;
  v1?: Record<string, { max_dev_mean?: number; excess_max_dev_mean?: number }>;
}
interface Recipe {
  recipe: string;
  round?: number;
  parents?: string[];
  description?: string;
  score?: number;
  score_jackknife_se?: number;
  score_ci95_tapes?: CI;
  neff_w?: number;
  kish?: number;
  median_activity?: number;
  floor_met?: boolean;
  n_valid?: number;
  n_slots?: number;
  idle_by_reason?: Record<string, number>;
  neff_w_100step_bins?: number;
  neff_w_gross_weights?: number;
}
interface RefPool {
  neff_w?: number;
  kish?: number;
  ratio?: number;
  median_activity?: number;
  n_slots?: number;
  n_valid?: number;
  idle_by_reason?: Record<string, number>;
  neff_w_per_slot?: number;
}
interface Winner {
  winner?: string;
  score?: number;
  [k: string]: unknown;
}
interface Search {
  run_id?: string;
  tapes?: string;
  models_reported?: string[];
  n_search_calls?: number;
  n_usage_limit?: number;
  reference?: Record<string, RefPool>;
  winner?: Winner | null;
  recipes?: Recipe[];
}
interface Test {
  point?: number;
  ci95?: CI;
  label?: string;
  [k: string]: unknown;
}
interface Rob {
  gross_change_weights?: Test;
  final_label?: string;
  [k: string]: unknown;
}
interface FinalPool {
  neff_w?: number;
  kish?: number;
  ratio?: number;
  median_activity?: number;
  neff_w_ci95?: CI;
  n_slots?: number;
  n_valid?: number;
  idle_by_reason?: Record<string, number>;
}
interface CLBlock {
  run_id?: string;
  /** True when W2 was added to the closed loop after the pre-registration (an exploratory row). */
  w2_exploratory?: boolean;
  tapes?: string;
  label?: string;
  aggregate?: Record<string, { max_dev_mean?: number; max_dev_median?: number; excess_max_dev_mean?: number; recovery_mean?: number; shock_filled_mean?: number; init_failed_total?: number }>;
  vs_C?: Record<string, Est>;
  neff_w?: Record<string, { neff_w?: number; kish?: number; median_activity_per_3000_steps?: number; [k: string]: unknown }>;
}
interface Final {
  run_id?: string;
  tapes?: string;
  guards?: { winner?: string; head?: string; binding_changed_since_lock?: string[] };
  pools?: Record<string, FinalPool>;
  primary?: {
    activity_floor?: { W?: number; C?: number; met?: boolean };
    H4_W_vs_C?: Test;
    H5_W_vs_P?: Test;
    W_beats_both?: boolean;
  };
  robustness?: {
    H4_W_vs_C?: Rob;
    H5_W_vs_P?: Rob;
    ratio_W_minus_C?: { point?: number; ci95?: CI; qualifier_required?: boolean };
  };
  secondary?: {
    W_vs_N?: Test | null;
    unweighted_neff_norm_v1_metric?: Record<string, { neff?: number; n_included?: number; neff_norm?: number }>;
    volume_weighted_neff?: Record<string, number>;
    guards_off?: Record<string, { neff_w?: number; median_activity?: number }>;
    strict_guards?: Record<string, { neff_w?: number; median_activity?: number }>;
    disattenuated?: Record<string, number>;
    overfitting_check?: { winner_search_score?: number; W_heldout_score?: number };
    W2_vs_C?: Test;
    W2_vs_P?: Test;
  };
  [run: string]: unknown;
}
export interface V2Data {
  /** Optional, forward-compatible: the model and month that wrote the v2 bots. */
  model?: string;
  models_reported?: string[];
  generated_month?: string;
  phase15?: Record<string, P15Run> | null;
  search?: Search | null;
  final?: Final | null;
  explore_search?: ExploreSearch | null;
  scanner_summary?: { run_id?: string; built_at?: string | null; git_head?: string | null; scan_tapes?: number[]; n_bots?: number; median_crowding_by_pool?: Record<string, number> } | null;
}
/** Exploratory, after the primary results (run final-explore-search): the top search batches replayed on the held-out
 *  tapes, and 16-bot references cut from the fresh pools and from the classic designs. */
interface ExploreScore {
  neff_w?: number;
  kish?: number;
  median_activity?: number;
  score?: number;
  n_idle?: number;
}
interface ExploreSearch {
  run_id?: string;
  exploratory?: boolean;
  heldout_tapes?: number[];
  c_heldout_median_activity?: number;
  recipes?: Record<string, { search_score?: number; search_neff_w?: number; heldout?: ExploreScore; n_bots?: number }>;
  references?: Record<string, ExploreScore | CI | undefined>;
}

export interface V2Context {
  personas: Persona[];
  e1: E1 | null;
  e2: E2 | null;
  meta: Meta | null;
}

// The two Phase 15 runs and the directory the aggregate reads the final test from. These are run names, not results.
const RUN_LOCKED = 'e2-v1fixed';
const RUN_BAND = 'e2-v1band';
const RUN_FINAL = 'final';
const CL_RUNS = ['final-cl', 'final-cl-band'];

const FINAL_POOL: Record<string, string> = {
  W: 'W, winning recipe (fresh bots)',
  W2: 'W2, second fresh draw',
  C: 'C, classic designs',
  P: 'P, persona bots (part 1)',
  N: 'N, plain prompt (part 1)',
  none: 'Background only',
};
const SHORT_POOL: Record<string, string> = {
  W: 'the fresh pool',
  W2: 'the second fresh pool',
  C: 'classic designs',
  P: 'persona bots',
  N: 'plain-prompt bots',
  none: 'background only',
};

const pts = (v: number | undefined, d = 2): string => (isNum(v) ? `${signed(v * 100, d)} points` : 'n/a');
const ciPts = (c: CI | undefined, d = 2): string => (isCI(c) ? `95% CI ${fmt(c[0] * 100, d)} to ${fmt(c[1] * 100, d)}` : 'no interval');
const ciRaw = (c: CI | undefined, d = 2): string => (isCI(c) ? `${fmt(c[0], d)} to ${fmt(c[1], d)}` : 'n/a');
const side = (c: CI | undefined): 'above' | 'below' | 'spans' | null => (!isCI(c) ? null : c[0] > 0 ? 'above' : c[1] < 0 ? 'below' : 'spans');
/** A threshold written into a field name by the aggregate ("seeds_over_0.05" -> 0.05). */
const keyNum = (o: object | undefined, re: RegExp): { key: string; value: number } | null => {
  for (const k of Object.keys(o ?? {})) {
    const m = re.exec(k);
    if (m && isNum(Number(m[1]))) return { key: k, value: Number(m[1]) };
  }
  return null;
};

function nav(): string {
  return `<nav class="ex-nav" aria-label="Part 2"><a href="#part-2">Back to part 1</a><a href="#scanner">Pick a bot, see its crowd</a></nav>`;
}

/** Model phrase for v2 bots. PREREGISTRATION_v2.md fixes the generating model to the one that wrote part 1's pools
 *  (meta.json); v2.json may carry its own model/month fields, which take precedence. */
function v2Model(v2: V2Data | null, meta: Meta | null): string {
  const reported = (v2?.models_reported ?? []).filter((m) => typeof m === 'string' && m);
  const models = reported.length ? reported : v2?.model ? [v2.model] : [];
  if (models.length && v2?.generated_month) return `bots written by ${esc(models.join(' and '))} in ${esc(v2.generated_month)}`;
  return modelPhrase(meta);
}

/** Data-driven status line under the page heading (critique v2-1, fix 3): present only while the held-out test has
 *  not run (v2.json `final` is null). Once `final` exists the verdict itself is the status. */
export function pendingLine(v2: V2Data | null): string | null {
  if (!v2 || v2.final) return null;
  const n = (v2.search?.recipes ?? []).filter((r) => isNum(r.score)).length;
  return `The held-out test has not run yet. Below: the simulator check, and the search so far${n ? ` (${words(n)} recipes, not a test)` : ' (not a test)'}.`;
}

export async function renderV2Page(el: HTMLElement, ctx: V2Context): Promise<void> {
  document.title = 'ONE MIND, part 2: can we fix it?';
  el.innerHTML = `${nav()}<p class="missing loading">Loading the part 2 data.</p>`;
  const v2 = await load<V2Data>('v2');
  const renders: (() => void)[] = [];
  const badgeOf = (id: string): string => ctx.personas.find((p) => p.id === id)?.badge ?? id;

  el.innerHTML = `${nav()}<div class="ex-body v2-page">
    <h1 tabindex="-1">Part 2: can we fix it?</h1>
    ${pendingLine(v2) ? `<p class="v2-status">${esc(pendingLine(v2))}</p>` : storyOutcome(v2) ? `<p class="v2-status v2-outcome">${storyOutcome(v2)} The held-out test, with what this does and does not show, is the last section below.</p>` : ''}
    <div class="v2-intro">${introHtml(v2, ctx)}</div>
    <section class="v2-sec" id="v2-sim" aria-labelledby="v2-sim-h"></section>
    <section class="v2-sec" id="v2-search" aria-labelledby="v2-search-h"></section>
    <section class="v2-sec" id="v2-final" aria-labelledby="v2-final-h"></section>
  </div>`;

  phase15Section(el.querySelector('#v2-sim')!, v2, ctx, badgeOf, renders);
  searchSection(el.querySelector('#v2-search')!, v2, renders);
  finalSection(el.querySelector('#v2-final')!, v2, ctx, renders);

  const body = el.querySelector<HTMLElement>('.v2-page')!;
  const all = (): void => renders.forEach((f) => f());
  all();
  let lastW = body.clientWidth;
  const ro = new ResizeObserver(() => {
    if (!body.isConnected) return ro.disconnect();
    if (body.clientWidth === lastW) return;
    lastW = body.clientWidth;
    all();
  });
  ro.observe(body);
}

// ---------------------------------------------------------------- (a) the question and the test

function introHtml(v2: V2Data | null, ctx: V2Context): string {
  const N = ctx.e1?.pools?.N;
  const nW = v2?.final?.pools?.W?.n_slots;
  const part1 =
    isNum(N?.neff) && isNum(N?.n_bots)
      ? `Part 1 found that ${words(N!.n_bots!)} plain-prompt bots behaved like ${fmt(N!.neff!, 1)} independent traders on its unweighted measure, and that the persona bots looked diverse mostly because most of them barely traded.`
      : 'Part 1 found that plain-prompt bots behaved like a few independent traders, and that the persona bots looked diverse mostly because most of them barely traded.';
  // W's size is known only once the final block exists; until then, the pre-registered rule in words.
  const pool = isNum(nW) ? `a fresh ${nW}-bot pool` : 'a fresh pool the size of part 1’s';
  const lede = `<p class="ex-lede">${part1} Part 2 lets an automated search try different ways of prompting the same model, then writes ${pool} with the best recipe and tests it on held-out market paths that no recipe ever saw, in this simulator, with ${v2Model(v2, ctx.meta)}.</p>`;
  const hyp = `<dl class="v2-hyp">
    <div><dt>H4</dt><dd>The fresh pool from the winning recipe (W) behaves like more independent traders than the classic designs (C), counting each bot by how much it trades.</dd></div>
    <div><dt>H5</dt><dd>W also beats the persona bots from part 1 (P) on the same measure.</dd></div>
    <div><dt>Activity floor</dt><dd>A win counts only if W’s median bot trades at least as often as C’s median bot. Bots that never trade, or trade on random numbers or on the step counter, count as idle.</dd></div>
  </dl>
  <p class="cap v2-prereg">Both tests, the floor, the search rules and the held-out market paths were fixed in v2/PREREGISTRATION_v2.md before any part 2 bot was written. The measure is activity-weighted N<sub>eff</sub>: the effective number of independent minds, where each bot’s weight is its share of the pool’s trading steps.</p>`;
  return lede + hyp;
}

// ---------------------------------------------------------------- (b) first, change the simulator (Phase 15)

function phase15Section(sec: HTMLElement, v2: V2Data | null, ctx: V2Context, badgeOf: (id: string) => string, renders: (() => void)[]): void {
  // Iteration 9 (critique v2-1, misleads 4): the title no longer claims a fix; the engine changed, and the copy says
  // what got better and what got worse.
  const head = `<h2 id="v2-sim-h">First, change the simulator${tagEnd(false)}</h2>`;
  const p15 = v2?.phase15;
  const A = p15?.[RUN_LOCKED];
  const B = p15?.[RUN_BAND];
  if (!p15 || (!A && !B)) {
    sec.innerHTML = `<div class="col">${head}${missingV2('the simulator check', 'phase15')}</div>`;
    return;
  }
  const v1 = (A ?? B)!.v1 ?? {};
  const a = A?.aggregate ?? {};
  const b = B?.aggregate ?? {};
  // "P-noP40" = persona pool without bot P40; its badge letters come from personas.json.
  const dropKey = Object.keys(a).concat(Object.keys(b)).find((k) => /^P-no(P\d+)$/.test(k));
  const dropId = dropKey ? /^P-no(P\d+)$/.exec(dropKey)![1] : null;
  const dropBadge = dropId ? badgeOf(dropId) : null;
  const dropPersona = dropId ? ctx.personas.find((p) => p.id === dropId) : undefined;

  const lead = `<p>In part 1, almost all of the persona markets’ larger price gap after the sell shock came from bids resting far below the price${dropBadge ? `, above all ${esc(dropBadge)}’s` : ''}, which the simulated market maker followed down. Part 2’s engine, locked before any part 2 bot existed, adds a price band around recent trade prices and keeps the market maker near them. Re-running part 1’s sell-shock test on it:</p>`;
  const paras: string[] = [];

  // Locked engine: persona minus classic. Part 1's figure is e2.json's pre-registered H3 estimate, printed at the
  // story page's precision (one decimal) with its interval.
  const pc = A?.vs_C?.['P-C']?.max_dev;
  const h3 = ctx.e2?.comparisons?.['P-C']?.max_dev;
  const s: string[] = [];
  if (pc && isNum(pc.point)) {
    const where = side(pc.ci95);
    const verb = where === 'spans' ? 'were no further from value than classic ones' : where === 'above' ? 'were still further from value than classic ones' : where === 'below' ? 'were closer to value than classic ones' : 'compared with classic ones as follows';
    const part1 = h3 && isNum(h3.point) ? `, against ${pts(h3.point, 1)}${isCI(h3.ci95) ? ` (${ciPts(h3.ci95, 1)})` : ''} in part 1` : '';
    s.push(`On the locked engine, persona markets ${verb}: persona minus classic, ${pts(pc.point, 1)} (${ciPts(pc.ci95, 1)})${part1}.`);
    // Part of the gap closed from below: classic markets also moved further from value.
    const aC = a.C?.max_dev_mean;
    const v1C = v1.C?.max_dev_mean;
    if (isNum(aC) && isNum(v1C) && aC > v1C) {
      const overK = keyNum(a.C, /^seeds_over_([0-9.]+)$/);
      const nOver = overK ? a.C![overK.key] : undefined;
      const nS = ctx.e2?.n_seeds;
      s.push(`Part of that gap closed from below: classic markets were also further from value than in part 1 (${pct(v1C, 1)} to ${pct(aC, 1)}${overK && isNum(nOver) ? `; more than ${pct(overK.value, 0)} off value in ${nOver}${isNum(nS) ? ` of ${nS}` : ''} seeds` : ''}).`);
    }
  }
  // Plain-prompt market on the locked engine.
  const nc = A?.vs_C?.['N-C']?.max_dev;
  const aN = a.N?.max_dev_mean;
  const v1N = v1.N?.max_dev_mean;
  const over = keyNum(a.N, /^seeds_over_([0-9.]+)$/);
  const nSeeds = ctx.e2?.n_seeds; // Phase 15 re-runs part 1's sell-shock seeds (PREREGISTRATION_v2.md)
  const volatile = isNum(aN) && isNum(v1N) && aN > v1N && side(nc?.ci95) === 'above';
  if (isNum(aN)) {
    const overTxt = over && isNum(a.N![over.key])
      ? ` It was more than ${pct(over.value, 0)} off value in ${a.N![over.key]}${isNum(nSeeds) ? ` of ${nSeeds}` : ''} seeds.`
      : '';
    s.push(
      volatile
        ? `And the plain-prompt market became volatile: its mean largest gap rose from ${pct(v1N, 1)} to ${pct(aN, 1)} (minus classic, ${pts(nc!.point, 1)}, ${ciPts(nc!.ci95, 1)}).${overTxt}`
        : `The plain-prompt market’s mean largest gap went from ${pct(v1N, 1)} in part 1 to ${pct(aN, 1)}.${overTxt}`,
    );
  }
  if (s.length) paras.push(`<p>${s.join(' ')}</p>`);
  const aNone = a.none?.max_dev_mean;
  const v1None = v1.none?.max_dev_mean;
  const nN = a.N?.n_bots;
  // Mechanism: v2/DEVIATIONS_v2.md ("band-only engine variant"), a decomposition on no-shock plain-prompt markets.
  const cause = volatile
    ? `The cause is the new market-maker anchor: held close to recent trade prices, the market maker lags genuine fast moves, which ${isNum(nN) ? words(nN) : 'the'} very active, highly correlated plain-prompt bots exploit, mostly without any shock. It never binds in a market with no bots, which is why the checks before the lock missed it (v2/DEVIATIONS_v2.md). `
    : '';
  paras.push(
    `<p>${cause}Every pre-registered part 2 test still uses the locked engine. Its primary test replays bots on recorded background markets, where the anchor hardly matters${isNum(aNone) && isNum(v1None) ? ` (with no bots at all, ${pct(aNone, 1)} against ${pct(v1None, 1)} in part 1)` : ''}; the closed-loop check, where bots move the price, ${v2?.final?.['final-cl-band'] ? 'is also reported with the anchor switched off (at the end of the held-out test below)' : 'will also be reported with the anchor switched off'}.</p>`,
  );
  // Band-only variant (exploratory, added after seeing the problem).
  if (B) {
    const bp = B.vs_C?.['P-C']?.max_dev;
    const bpd = dropKey ? B.vs_C?.[`${dropKey}-C`]?.max_dev : undefined;
    const bits: string[] = [];
    if (isNum(b.N?.max_dev_mean)) bits.push(`the plain-prompt market is back near part 1 (${pct(b.N!.max_dev_mean, 1)}${isNum(v1N) ? ` against ${pct(v1N, 1)}` : ''})`);
    if (bp && isNum(bp.point)) {
      const w = side(bp.ci95);
      const rel = w === 'above' ? 'further from value than classic ones again' : w === 'below' ? 'closer to value than classic ones' : 'no further from value than classic ones';
      const drop = bpd && isNum(bpd.point) && dropBadge ? `; without ${esc(dropBadge)}, ${pts(bpd.point, 1)} (${ciPts(bpd.ci95, 1)})` : '';
      bits.push(`persona markets are ${rel}: ${pts(bp.point, 1)} (${ciPts(bp.ci95, 1)})${drop}`);
    }
    if (bits.length) paras.push(`<p>${tag()}. In the ${esc(B.label ?? 'band-only variant')}, with the anchor switched off, ${bits.join(', but ')}. Neither engine is right in every respect; the locked one stays the pre-registered one.</p>`);
  }

  sec.innerHTML = `<div class="col">${head}${lead}</div>`;

  // Chart: one row per pool; part 1 tick, locked engine hollow circle, band-only hollow grey square.
  const order = ['P', ...(dropKey ? [dropKey] : []), 'C', 'N', 'none'];
  const name = (k: string): string => (k === dropKey ? `Persona bots without ${dropBadge ?? dropId}` : ({ P: 'Persona bots', C: 'Classic designs', N: 'Plain-prompt bots', none: 'Background only' } as Record<string, string>)[k] ?? k);
  const rows = order
    .map((k) => ({
      label: name(k),
      v1: v1[k]?.max_dev_mean,
      a: a[k]?.max_dev_mean,
      b: b[k]?.max_dev_mean,
      // The site's one device where it is earned (critique v2-1, fix 8): the dropped bot's pit badge, linked to its page.
      badge: k === dropKey && dropPersona && dropId ? { letters: dropPersona.badge, jacket: dropPersona.jacket, href: `#bot/P/${dropId}` } : undefined,
    }))
    .filter((r) => isNum(r.v1) || isNum(r.a) || isNum(r.b));
  const wrap = document.createElement('div');
  wrap.className = 'result v2-p15';
  const labA = A?.label ?? RUN_LOCKED;
  const labB = B?.label ?? RUN_BAND;
  wrap.innerHTML = `<div class="v2-key" aria-hidden="true"><span><svg width="14" height="16"><line class="reftick" x1="7" x2="7" y1="1" y2="15"/></svg>part 1 engine</span>${A ? `<span><svg width="14" height="16"><circle class="pt open" cx="7" cy="8" r="4.5"/></svg>${esc(labA)}</span>` : ''}${B ? `<span><svg width="14" height="16"><rect class="pt open sec" x="3" y="4" width="8" height="8"/></svg>${esc(labB)}</span>` : ''}</div><div class="chart"></div><p class="cap">Mean over seeds of the largest gap between price and value after the sell shock. Everything in this figure is exploratory: part 1’s pre-registered sell-shock design re-run on part 2’s engine. Part 1 values are run ${esc(ctx.e2?.run_id ?? 'e2-fix')}. From ${dataLink('v2.json')} (phase15), runs ${esc(RUN_LOCKED)}${B ? ` and ${esc(RUN_BAND)}` : ''}.</p>`;
  sec.appendChild(wrap);
  sec.insertAdjacentHTML('beforeend', `<div class="col v2-after">${paras.join('')}</div>`);
  const host = wrap.querySelector<HTMLElement>('.chart')!;
  renders.push(() => phase15Chart(host, rows, labA, labB));
}

interface P15Row {
  label: string;
  v1?: number;
  a?: number;
  b?: number;
  badge?: { letters: string; jacket?: string; href: string };
}

/** A 34 x 22 pit badge inside a chart, linked to the bot's page (same drawing as intervalChart's row badge). */
function rowBadge(bd: { letters: string; jacket?: string; href: string }, bx: number, by: number): string {
  const bw = 34;
  const bh = 22;
  const fill = bd.jacket ? `var(--${bd.jacket})` : 'var(--plain)';
  return `<a href="${esc(bd.href)}" aria-label="Open ${esc(bd.letters)}’s page"><g class="row-badge" transform="translate(${bx},${by})"><rect class="focus-ring" x="-3" y="-3" width="${bw + 6}" height="${bh + 6}" rx="3"/><rect width="${bw}" height="${bh}" rx="2" fill="${fill}"/><rect x="2.5" y="5" width="${bw - 5}" height="${bh - 7.5}" rx="1" fill="var(--plate)"/><text class="loo-badge" x="${bw / 2}" y="${5 + (bh - 7.5) / 2 + 0.5}" text-anchor="middle" dominant-baseline="middle">${esc(bd.letters)}</text></g></a>`;
}

/** Text anchor for an axis tick label so the first and last labels never run past the drawing (critique v2-1, fix 6). */
export const edgeAnchor = (xv: number, W: number, pad = 18): string => (xv < pad ? 'start' : xv > W - pad ? 'end' : 'middle');

function phase15Chart(host: HTMLElement, rows: P15Row[], labA: string, labB: string): void {
  const W = host.clientWidth || 640;
  const stacked = W < 560;
  const labW = stacked ? 0 : Math.min(230, W * 0.3);
  const valW = stacked ? 0 : 200;
  // Phones: label on one line, values on the next, marks below (at 360 px one line ran past the edge).
  const rowH = stacked ? 68 : 36;
  const top = 6;
  const H = top + rows.length * rowH + 28;
  const vals = rows.flatMap((r) => [r.v1, r.a, r.b]).filter(isNum);
  const x = scaleLinear().domain([0, Math.max(...vals)]).nice().range([labW + 10, W - valW - 10]);
  const ticks = x.ticks(stacked ? 4 : 6);
  const value = (r: P15Row): string =>
    [isNum(r.v1) && isNum(r.a) ? `${pct(r.v1, 1)} → ${pct(r.a, 1)}` : isNum(r.a) ? pct(r.a, 1) : '', isNum(r.b) ? `band only ${pct(r.b, 1)}` : ''].filter(Boolean).join(', ');
  const aria = `Mean largest gap after the shock by pool. ${rows.map((r) => `${r.label}: part 1 ${pct(r.v1, 1)}, ${labA} ${pct(r.a, 1)}, ${labB} ${pct(r.b, 1)}`).join('; ')}.`;
  let s = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="${esc(aria)}">`;
  const plotTop = top;
  const plotBot = H - 22;
  // Phones: grid lines only inside each row's plot band, so none runs through a row label (as in intervalChart).
  for (const t of ticks) {
    if (!stacked) s += `<line class="grid" x1="${x(t)}" x2="${x(t)}" y1="${plotTop}" y2="${plotBot}"/>`;
    else rows.forEach((_, i) => (s += `<line class="grid" x1="${x(t)}" x2="${x(t)}" y1="${top + i * rowH + 38}" y2="${top + (i + 1) * rowH - 3}"/>`));
  }
  rows.forEach((r, i) => {
    const y0 = top + i * rowH;
    const cy = stacked ? y0 + 52 : y0 + rowH / 2;
    const lx = r.badge ? 42 : 0;
    if (r.badge) s += rowBadge(r.badge, stacked ? x.range()[0] : 0, stacked ? y0 - 1 : cy - 11);
    if (stacked) s += `<text class="row-label" x="${x.range()[0] + lx}" y="${y0 + 15}">${esc(r.label)}</text><text class="val" x="${x.range()[0]}" y="${y0 + 33}">${esc(value(r))}</text>`;
    else s += `<text class="row-label" x="${lx}" y="${cy}" dominant-baseline="middle">${esc(r.label)}</text>`;
    if (isNum(r.v1) && isNum(r.a)) s += `<line class="conn" x1="${x(r.v1)}" x2="${x(r.a)}" y1="${cy}" y2="${cy}"/>`;
    if (isNum(r.v1)) s += `<line class="reftick" x1="${x(r.v1)}" x2="${x(r.v1)}" y1="${cy - 8}" y2="${cy + 8}"/>`;
    if (isNum(r.b)) s += `<rect class="pt open sec" x="${x(r.b) - 4}" y="${cy - 4}" width="8" height="8"/>`;
    if (isNum(r.a)) s += `<circle class="pt open" cx="${x(r.a)}" cy="${cy}" r="4.5"/>`;
    if (!stacked) s += `<text class="val" x="${x.range()[1] + 16}" y="${cy}" dominant-baseline="middle">${esc(value(r))}</text>`;
  });
  s += `<line class="axis" x1="${x.range()[0]}" x2="${x.range()[1]}" y1="${plotBot}" y2="${plotBot}"/>`;
  for (const t of ticks) s += `<text x="${x(t)}" y="${plotBot + 16}" text-anchor="${edgeAnchor(x(t), W)}">${esc(`${fmt(t * 100, 0)}%`)}</text>`;
  host.innerHTML = `${s}</svg>`;
}

// ---------------------------------------------------------------- (c) the search

function searchSection(sec: HTMLElement, v2: V2Data | null, renders: (() => void)[]): void {
  const head = `<h2 id="v2-search-h">The search <span class="tag">(not a test)</span></h2>`;
  const se = v2?.search;
  const recipes = (se?.recipes ?? []).filter((r) => isNum(r.score)).sort((p, q) => q.score! - p.score!);
  if (!se || !recipes.length) {
    sec.innerHTML = `<div class="col">${head}${missingV2('the search scores', 'search')}</div>`;
    return;
  }
  const ref = se.reference ?? {};
  const cAct = ref.C?.median_activity;
  const nSlots = [...new Set(recipes.map((r) => r.n_slots).filter(isNum))];
  const slots = nSlots.length === 1 ? nSlots[0] : null;
  const rounds = [...new Set(recipes.map((r) => r.round).filter(isNum))].sort((p, q) => p - q);
  const roundTxt = rounds.length === 1 ? `round ${rounds[0]}` : `rounds ${rounds.slice(0, -1).join(', ')} and ${rounds[rounds.length - 1]}`;
  const top = recipes[0];
  // Within noise: recipes whose ±1 jackknife-SE bar reaches the leader's bar (what the chart draws).
  const lo = isNum(top.score_jackknife_se) ? top.score! - top.score_jackknife_se : null;
  const near = lo === null ? [] : recipes.filter((r) => isNum(r.score_jackknife_se) && r.score! + r.score_jackknife_se >= lo);
  const winner = se.winner && typeof se.winner.winner === 'string' ? se.winner : null;
  const done = !!winner; // the search is over once a winner is recorded

  const p: string[] = [];
  p.push(
    `<p>${cap1(words(recipes.length))} recipes, ${slots ? `${words(slots)} bots each` : 'each with its own batch of bots'}, written in fresh sessions and scored on the search tapes (${roundTxt}${done ? '' : ' so far'}). The score S is the batch’s activity-weighted minds per bot, scaled down when its median bot trades less often than the classic designs’ median bot. Each recipe is a prompt template that may not contain code or numbers, so the recipe author cannot write the bots through the model. ${isNum(se.n_search_calls) ? `The search ${done ? 'used' : 'has used'} ${se.n_search_calls} model calls${isNum(se.n_usage_limit) && se.n_usage_limit > 0 ? `, including ${se.n_usage_limit} usage-limit replies in which no model ran; they count against the budget (v2/DEVIATIONS_v2.md, DV1)` : ''}.` : ''}</p>`,
  );
  const s2: string[] = [];
  if (near.length > 1) {
    s2.push(
      `${recipeName(top.recipe)} scored highest, but the error bars of the top ${words(near.length)} recipes overlap${slots ? `: with ${words(slots)} bots per recipe, which bots a recipe happened to get moves the score more than the recipe does` : ''}. Their order is within noise, so the search ranks them, it does not separate them.${luckLower(v2) ? ' The held-out test below bears this out: fresh bots from the winning recipe scored lower than its search batch did.' : ''}`,
    );
  } else {
    s2.push(`${recipeName(top.recipe)} scored highest, and no other recipe’s error bar reaches its bar.`);
  }
  const crowd = recipes.findIndex((r) => /crowd/i.test(r.recipe));
  if (crowd >= 0) {
    const r = recipes[crowd];
    const last = crowd === recipes.length - 1;
    const active = isNum(cAct) && isNum(r.median_activity) && r.median_activity >= cAct;
    s2.push(
      `Telling the model that the market is crowded with AI-written bots and asking it not to behave like them (${recipeName(r.recipe)}) came ${last ? 'last' : `${ordinal(crowd + 1)} of ${recipes.length}`}, at ${fmt(r.score, 2)}. ${active ? 'Its bots traded a lot, but alike' : 'Its bots were alike'}: ${fmt(r.neff_w, 1)} minds, where uncorrelated bots trading as evenly would score ${fmt(r.kish, 1)}.`,
    );
  }
  p.push(`<p>${s2.join(' ')}</p>`);
  p.push(
    winner
      ? `<p>Winner: ${esc(recipeName(winner.winner!))}${isNum(winner.score) ? `, S ${fmt(winner.score, 3)}` : ''}, the highest score over all rounds among recipes the remaining budget could run at full size. It was committed before any held-out market path existed.</p>`
      : `<p>No winner yet. The winner is the highest score over all rounds, picked after the last round and committed before any held-out market path exists. The search score of a winner picked from many noisy scores is biased upward; only the held-out test below is unbiased.</p>`,
  );
  sec.innerHTML = `<div class="col">${head}${p[0]}</div>`;

  // Leaderboard: recipes hollow (not a test) with a ±1 SE bar. Iteration 9 (critique v2-1, fix 1; lead decision):
  // part 1's 40-bot pools are no longer drawn on this 16-bot axis, and the per-row "round N" tags are gone.
  const rows: Row[] = recipes.map((r) => ({
    label: recipeName(r.recipe),
    point: r.score,
    ci: isNum(r.score_jackknife_se) ? [r.score! - r.score_jackknife_se, r.score! + r.score_jackknife_se] : undefined,
    explo: true,
    value: `${fmt(r.score, 2)}${isNum(r.score_jackknife_se) ? ` ± ${fmt(r.score_jackknife_se, 2)}` : ''}`,
    tag: winner && winner.winner === r.recipe ? 'winner' : undefined,
  }));
  const wrap = document.createElement('div');
  wrap.className = 'result v2-board';
  const ciT = top.score_ci95_tapes;
  const floorKnown = recipes.filter((r) => typeof r.floor_met === 'boolean');
  const nFloor = floorKnown.filter((r) => r.floor_met).length;
  const floorTxt = !floorKnown.length
    ? ''
    : nFloor === recipes.length
      ? ` All ${words(recipes.length)} recipes met the activity floor.`
      : ` ${cap1(words(nFloor))} of the ${words(recipes.length)} recipes met the activity floor.`;
  const nC = ref.C?.n_slots;
  const notDrawn = ` Part 1’s pools are not drawn: they have ${isNum(nC) ? nC : 'more'} bots${slots ? ` against ${slots}` : ''}, and this score falls as a pool grows, so the only like-for-like comparison with the classic designs is the held-out test, which uses pools of equal size.`;
  const srcRun = `${se.run_id ? `, run ${esc(se.run_id)}` : ''}${se.tapes ? `; ${esc(se.tapes)}` : ''}`;
  wrap.innerHTML = `<div class="chart"></div><p class="cap">Hollow dot: a recipe’s score on the search tapes (not a test). Bar: ± one leave-one-bot-out jackknife standard error.${isCI(ciT) ? ` A bootstrap over tapes is far narrower (${esc(recipeName(top.recipe))}: ${ciRaw(ciT, 3)}) because it keeps the same bots.` : ''}${floorTxt}${notDrawn} From ${dataLink('v2.json')} (search${srcRun}).</p>`;
  sec.appendChild(wrap);
  sec.insertAdjacentHTML('beforeend', `<div class="col v2-after">${p.slice(1).join('')}</div>`);
  const host = wrap.querySelector<HTMLElement>('.chart')!;
  const maxV = Math.max(...rows.flatMap((r) => [r.point, r.ci?.[1]]).filter(isNum));
  renders.push(() =>
    intervalChart(host, rows, {
      domain: [0, maxV],
      tick: (v) => fmt(v, 1),
      compact: 26,
      labelWidth: 270,
      axis: 'Search score S.',
      aria: `Search scores by recipe, highest first. ${recipes.map((r) => `${recipeName(r.recipe)} ${fmt(r.score, 2)}`).join(', ')}.`,
    }),
  );

  // What each recipe asked for (descriptions come from the recipe files via the score records).
  const det = document.createElement('details');
  det.className = 'v2-recipes';
  det.innerHTML = `<summary>What each recipe asked for</summary><dl>${recipes
    .map((r) => `<div><dt>${esc(recipeName(r.recipe))}${r.parents?.length ? ` <span class="tag">(from ${esc(r.parents.map(recipeName).join(' and '))})</span>` : ''}</dt><dd>${esc(r.description ?? '')}</dd></div>`)
    .join('')}</dl>`;
  sec.appendChild(det);
}

/** True when a fresh 16-bot cut of W scored below the winner's own search batch (explore_search). */
function luckLower(v2: V2Data | null): boolean {
  const ex = v2?.explore_search;
  const win = v2?.final?.guards?.winner ?? v2?.search?.winner?.winner;
  const ss = win ? ex?.recipes?.[win]?.search_score : undefined;
  const wf = firstCut(ex, 'W');
  return isNum(ss) && isNum(wf?.score) && wf!.score! < ss;
}
/** The "first n slots" reference cut from a fresh pool ("W_first16"), with n parsed from the key. */
function firstCut(ex: ExploreSearch | null | undefined, pool: string): (ExploreScore & { n: number | null }) | null {
  for (const [k, v] of Object.entries(ex?.references ?? {})) {
    const m = new RegExp(`^${pool}_first(\\d+)$`).exec(k);
    if (m && v && !Array.isArray(v)) return { ...(v as ExploreScore), n: Number(m[1]) };
  }
  return null;
}

const ordinal = (n: number): string => {
  const w = ['zeroth', 'first', 'second', 'third', 'fourth', 'fifth', 'sixth', 'seventh', 'eighth', 'ninth', 'tenth', 'eleventh', 'twelfth'];
  return n < w.length ? w[n] : `number ${n}`;
};

// ---------------------------------------------------------------- (d) the held-out test

// The verdict heading is chosen from the H4 x H5 label table in outcome.ts (finalHeading), shared with the story page.

function finalSection(sec: HTMLElement, v2: V2Data | null, ctx: V2Context, renders: (() => void)[]): void {
  const head = `<h2 id="v2-final-h">The held-out test</h2>`;
  const f = v2?.final;
  if (!f || !f.primary) {
    const pending = !!v2; // the file exists and final is null: the test has not run yet
    sec.innerHTML = `<div class="col">${head}<div class="verdict v2-pending">
      <h3>${pending ? 'Pending: the final test runs after the search.' : 'Not available yet: the held-out test.'}</h3>
      <p class="lede">No held-out market path exists yet. Once the search picks a winner, the winning recipe writes a fresh pool, and that pool, the classic designs and both part 1 pools are replayed on market paths none of them has seen. This section then shows the pre-registered labels for H4 and H5 word for word, with their intervals and the two robustness checks.</p>
      <p class="lede">A null result will appear here, in the same place and type as a win.</p>
      <p class="cap">This part fills in when the final block of ${dataLink('v2.json')} is written by the aggregate script from the final run. Nothing here is filled in by hand.</p>
    </div></div>`;
    return;
  }
  const run = f.run_id ?? RUN_FINAL; // the aggregate writes run_id; the directory name is only a fallback
  const pr = f.primary;
  const rb = f.robustness ?? {};
  const h4 = pr.H4_W_vs_C;
  const h5 = pr.H5_W_vs_P;
  const winner = f.guards?.winner;
  const pools = f.pools ?? {};

  // Heading: from the H4 and H5 labels, plus the binding qualifier and the robustness outcome (finalHeading).
  const q = rb.ratio_W_minus_C;
  const fragile = /^supported but fragile/.test(rb.H4_W_vs_C?.final_label ?? '');
  const heading = finalHeading(h4?.label ?? '', h5?.label ?? '', !!q?.qualifier_required, fragile);

  // Iteration 10: the numbers under the heading carry the context that has to travel with them (simulator, model,
  // how the diversity was produced, what the intervals cover, the search's luck, what was not measured). Every
  // clause is built from v2.json and is printed for a null exactly as for a win.
  const nums = headNumbers(v2, ctx);
  const context = contextList(v2);

  const fl = pr.activity_floor;
  const floor = fl && isNum(fl.W) && isNum(fl.C)
    ? `Activity floor: W’s median bot changed its position on ${fmt(fl.W, 0)} steps per tape, C’s on ${fmt(fl.C, 0)}; the floor was ${fl.met ? 'met' : 'not met'}.`
    : '';
  const tapes = f.tapes ? ` Market tapes: ${esc(f.tapes)}.` : '';
  const bonfKey = (t: Test | undefined): { key: string; level: string } | null => {
    const k = Object.keys(t ?? {}).find((x) => /^ci_bonferroni_(\d+)_(\d+)$/.test(x));
    if (!k) return null;
    const m = /^ci_bonferroni_(\d+)_(\d+)$/.exec(k)!;
    return { key: k, level: `${m[1]}.${m[2]}%` };
  };
  const checks = (r: Rob | undefined): string => {
    if (!r) return '';
    const parts: string[] = [];
    for (const [k, v] of Object.entries(r)) {
      if (k === 'final_label' || !v || typeof v !== 'object') continue;
      const t = v as Test;
      const name = k === 'gross_change_weights' ? 'weights by gross position change' : /^bins_(\d+)$/.test(k) ? `${/^bins_(\d+)$/.exec(k)![1]}-step bins` : k.replace(/_/g, ' ');
      parts.push(`${name}, ${isNum(t.point) ? signed(t.point, 2) : 'n/a'} (${ciRaw(t.ci95)}), ${esc(t.label ?? 'label missing')}`);
    }
    return parts.length ? ` Checks: ${parts.join('; ')}.` : '';
  };
  const verdict = (name: string, rule: string, t: Test | undefined, r: Rob | undefined): string => {
    if (!t) return `<p><strong class="outcome">${esc(name)}: not available yet.</strong></p>`;
    const bk = bonfKey(t);
    const bci = bk ? (t[bk.key] as CI | undefined) : undefined;
    return `<p><strong class="outcome">${esc(name)}: ${esc(t.label ?? 'label missing')}</strong>. ${rule} ${isNum(t.point) ? signed(t.point, 2) : 'n/a'} minds (95% CI ${ciRaw(t.ci95)}${bk && isCI(bci) ? `; Bonferroni ${bk.level} CI ${ciRaw(bci)}` : ''}). After the robustness checks: <strong class="outcome">${esc(r?.final_label ?? 'not available')}</strong>.${checks(r)}</p>`;
  };
  const both = typeof pr.W_beats_both === 'boolean' ? `<p>W beats both C and P: <strong class="outcome">${pr.W_beats_both ? 'yes' : 'no'}</strong> (this needs H4 and H5 both supported).</p>` : '';
  const qual = q && isNum(q.point)
    ? `<p>Correlation-only check: minds as a share of the ceiling set by how evenly each pool trades, W minus C, ${signed(q.point, 3)} (95% CI ${ciRaw(q.ci95, 3)}). ${q.qualifier_required ? 'The pre-registered qualifier applies: W’s active bots were more correlated than C’s.' : `The pre-registered qualifier is not required${h4?.label === 'supported' ? ': W’s lead does not come only from spreading its trading more evenly' : ''}.`}</p>`
    : '';
  sec.innerHTML = `<div class="col">${head}<div class="verdict"><h3>${esc(heading)}</h3>
    ${nums}${context}
    <div class="v2-tests"><p>${winner ? `Winning recipe: ${esc(recipeName(winner))}. ` : ''}${floor}${tapes}</p>
    ${verdict('H4, W beats C', 'W minus C,', h4, rb.H4_W_vs_C)}
    ${verdict('H5, W beats P', 'W minus P,', h5, rb.H5_W_vs_P)}
    ${both}${qual}</div></div></div>`;

  // Pools chart: filled = the pre-registered pools of H4 and H5; N is secondary (hollow); tick = the ceiling.
  const pk = ['W', 'W2', 'C', 'P', 'N'].filter((k) => pools[k]).concat(Object.keys(pools).filter((k) => !['W', 'W2', 'C', 'P', 'N'].includes(k)));
  const poolRows: Row[] = pk.map((k) => {
    const p = pools[k];
    const primary = k === 'W' || k === 'C' || k === 'P';
    return {
      label: FINAL_POOL[k] ?? k,
      point: p.neff_w,
      ci: p.neff_w_ci95,
      ref: p.kish,
      explo: !primary,
      value: `${fmt(p.neff_w, 1)}${isNum(p.kish) ? ` of ${fmt(p.kish, 1)}` : ''}`,
    };
  });
  // Kept short so the margin caption does not run into the next figure's (iteration 10): validity once for all pools
  // when it is the same, then only the pools with idle bots. Median activity for W and C is in the floor sentence above.
  const validAll = pk.every((k) => isNum(pools[k].n_valid) && pools[k].n_valid === pools[k].n_slots);
  const validTxt = validAll ? 'Every bot in every pool passed validation.' : `Valid bots: ${pk.map((k) => `${SHORT_POOL[k] ?? k} ${pools[k].n_valid ?? '–'} of ${pools[k].n_slots ?? '–'}`).join(', ')}.`;
  const idleParts = pk
    .map((k) => {
      const idle = Object.entries(pools[k].idle_by_reason ?? {}).filter(([, n]) => n > 0);
      return idle.length ? `${SHORT_POOL[k] ?? k}, ${idle.map(([r, n]) => `${n} ${r.replace(/_/g, ' ')}`).join(', ')}` : null;
    })
    .filter(Boolean);
  const idleTxt = `${validTxt} ${idleParts.length ? `Idle: ${idleParts.join('; ')}.` : 'No pool has idle bots.'}`;
  const changed = (f.guards?.binding_changed_since_lock ?? []).filter((x) => typeof x === 'string');
  const changedTxt = changed.length ? ` Pre-registered files changed after the lock: ${esc(changed.join(', '))} (logged in v2/DEVIATIONS_v2.md).` : '';
  const w1 = document.createElement('div');
  w1.className = 'result';
  w1.innerHTML = `<div class="chart"></div><p class="cap">Dot: the pool’s activity-weighted minds, 95% CI over held-out market tapes, not over draws of bots (filled: the pools in H4 and H5; hollow: secondary). Tick: the ceiling, what the pool would score if its bots were uncorrelated, set by how evenly they trade. ${esc(idleTxt)}${changedTxt} From ${dataLink('v2.json')} (final), run ${esc(run)}.</p>`;
  sec.appendChild(w1);
  const c1 = w1.querySelector<HTMLElement>('.chart')!;
  const max1 = Math.max(...poolRows.flatMap((r) => [r.point, r.ci?.[1], r.ref]).filter(isNum), 1);
  renders.push(() =>
    intervalChart(c1, poolRows, {
      domain: [0, max1],
      tick: (v) => fmt(v, 0),
      labelWidth: 250,
      axis: 'Activity-weighted N<sub>eff</sub> on the held-out tapes.',
      aria: `Activity-weighted minds by pool. ${poolRows.map((r) => `${r.label} ${r.value}`).join(', ')}.`,
    }),
  );

  // Differences chart: H4 and H5 filled; their robustness checks hollow, at reference weight.
  const diffRows: Row[] = [];
  const addTest = (name: string, t: Test | undefined, r: Rob | undefined): void => {
    if (!t) return;
    diffRows.push({ label: name, point: t.point, ci: t.ci95, value: isNum(t.point) ? signed(t.point, 2) : 'n/a' });
    for (const [k, v] of Object.entries(r ?? {})) {
      if (k === 'final_label' || !v || typeof v !== 'object') continue;
      const c = v as Test;
      const lab = k === 'gross_change_weights' ? 'gross-change weights' : /^bins_(\d+)$/.test(k) ? `${/^bins_(\d+)$/.exec(k)![1]}-step bins` : k.replace(/_/g, ' ');
      diffRows.push({ label: `${name.split(':')[0]} check: ${lab}`, point: c.point, ci: c.ci95, secondary: true, value: isNum(c.point) ? signed(c.point, 2) : 'n/a' });
    }
  };
  addTest('H4: W minus C', h4, rb.H4_W_vs_C);
  addTest('H5: W minus P', h5, rb.H5_W_vs_P);
  const wn = f.secondary?.W_vs_N;
  if (wn) diffRows.push({ label: 'W minus N (secondary)', point: wn.point, ci: wn.ci95, secondary: true, value: isNum(wn.point) ? signed(wn.point, 2) : 'n/a' });
  for (const k of ['W2_vs_C', 'W2_vs_P'] as const) {
    const t = f.secondary?.[k];
    if (t) diffRows.push({ label: `${k.replace('_vs_', ' minus ')} (replication)`, point: t.point, ci: t.ci95, secondary: true, value: isNum(t.point) ? signed(t.point, 2) : 'n/a' });
  }
  if (diffRows.length) {
    const w2 = document.createElement('div');
    w2.className = 'result';
    w2.innerHTML = `<div class="chart"></div><p class="cap">Paired bootstrap over held-out market tapes, 95% CI. Filled: the two pre-registered tests. Hollow grey: the robustness checks and secondary comparisons. A label is printed only as the data gives it. From ${dataLink('v2.json')} (final), run ${esc(run)}.</p>`;
    sec.appendChild(w2);
    const c2 = w2.querySelector<HTMLElement>('.chart')!;
    const ext = diffRows.flatMap((r) => [r.point, r.ci?.[0], r.ci?.[1]]).filter(isNum);
    renders.push(() =>
      intervalChart(c2, diffRows, {
        domain: [Math.min(0, ...ext), Math.max(0, ...ext)],
        zero: true,
        tick: (v) => fmt(v, 0),
        compact: 28,
        labelWidth: 250,
        axis: 'Difference in activity-weighted N<sub>eff</sub>.',
        aria: `Differences on the held-out tapes. ${diffRows.map((r) => `${r.label.trim()} ${r.value}`).join(', ')}.`,
      }),
    );
  }

  exploreBlock(sec, v2, renders);
  closedLoop(sec, f);

  // Pre-specified secondary measures behind <details>.
  const sd = f.secondary;
  if (sd) {
    const pk2 = Object.keys(sd.unweighted_neff_norm_v1_metric ?? sd.volume_weighted_neff ?? {});
    if (pk2.length) {
      const cell = (v: number | undefined, d = 2): string => (isNum(v) ? fmt(v, d) : '–');
      const det = document.createElement('details');
      det.className = 'v2-secondary';
      det.innerHTML = `<summary>Show the pre-specified secondary measures</summary><div class="table-scroll"><table class="sens-table v2-table"><thead><tr><th scope="col">Pool</th><th scope="col">Unweighted minds per bot (part 1’s measure)</th><th scope="col">Volume-weighted</th><th scope="col">Guards off</th><th scope="col">Strict guards</th><th scope="col">Reliability-corrected</th></tr></thead><tbody>${pk2
        .map((p) => {
          const u = sd.unweighted_neff_norm_v1_metric?.[p];
          return `<tr><th scope="row">${esc(FINAL_POOL[p] ?? p)}</th><td class="num">${u ? `${cell(u.neff_norm, 3)} <span class="ci-cell">(${cell(u.neff, 1)} of ${isNum(u.n_included) ? u.n_included : '–'})</span>` : '–'}</td><td class="num">${cell(sd.volume_weighted_neff?.[p])}</td><td class="num">${cell(sd.guards_off?.[p]?.neff_w)}</td><td class="num">${cell(sd.strict_guards?.[p]?.neff_w)}</td><td class="num">${cell(sd.disattenuated?.[p])}</td></tr>`;
        })
        .join('')}</tbody></table></div><p class="cap">Reported, not tested. From ${dataLink('v2.json')} (final.secondary), run ${esc(run)}.</p>`;
      sec.appendChild(det);
    }
  }
}

/** The numbers under the verdict heading, with "in this simulator" and the model attached. */
function headNumbers(v2: V2Data | null, ctx: V2Context): string {
  const pools = v2?.final?.pools ?? {};
  const { W, C, P } = pools;
  if (!isNum(W?.neff_w)) return '';
  const count = (p: FinalPool | undefined): string => (isNum(p?.n_slots) ? `${words(p!.n_slots!)} ` : '');
  const others: string[] = [];
  if (isNum(C?.neff_w)) others.push(`the ${count(C)}classic designs like ${fmt(C!.neff_w, 1)}`);
  if (isNum(P?.neff_w)) others.push(`the ${count(P)}persona bots from part 1 like ${fmt(P!.neff_w, 1)}`);
  return `<p class="lede v2-head-nums">In this simulator, with ${v2Model(v2, ctx.meta)}: the winning recipe’s ${count(W)}fresh bots behaved like ${fmt(W!.neff_w, 1)} independent traders${others.length ? `, ${others.join(' and ')}` : ''}, counting each bot by how much it trades.</p>`;
}

/** The context that must sit next to the headline (iteration 10). Each item is generated, or left out when its data is
 *  missing; none depends on whether the test was won. */
function contextList(v2: V2Data | null): string {
  const f = v2?.final;
  const pools = f?.pools ?? {};
  const items: [string, string][] = [];

  // 1. How the diversity was produced: from the recipe descriptions (outcome.ts mechanism()).
  const m = mechanism(v2);
  const N = pools.N;
  const plain = isNum(N?.neff_w)
    ? ` Left to itself, the model still writes a monoculture: ${isNum(N!.n_slots) ? words(N!.n_slots!) : 'the'} plain-prompt bots behaved like ${fmt(N!.neff_w, 1)}.`
    : '';
  if (m && (m.critic || m.sequential)) {
    const s: string[] = [`The winning recipe, ${esc(recipeName(m.winner))}, is a feedback loop, not a better prompt.`];
    if (m.sequential) s.push('Each new bot was told what the earlier bots in its pool do and asked to behave unlike them.');
    if (m.critic) {
      const corr = isNum(m.maxCorr) ? `correlated above ${fmt(m.maxCorr, 1)}` : 'moved too closely';
      const act = isNum(m.minActivityPct) ? `traded on fewer than ${m.minActivityPct}% of steps` : 'traded too little';
      s.push(`An automated critic then replayed it on separate test markets and, if it ${corr} with an earlier bot or ${act}, asked the model for ${m.oneRevision ? 'one revision' : 'a revision'}.`);
    }
    items.push(['How the diversity was made', `${s.join(' ')}${plain}`]);
  } else if (m) {
    items.push(['How the diversity was made', `The winning recipe is ${esc(recipeName(m.winner))}.${plain}`]);
  }

  // 2. What the intervals cover, and the second draw.
  const W2 = pools.W2;
  const C = pools.C;
  if (pools.W) {
    const w2 = isNum(W2?.neff_w)
      ? ` A second, independent draw of ${isNum(W2!.n_slots) ? words(W2!.n_slots!) : 'fresh'} bots from the same recipe (W2) is the evidence on that: it behaved like ${fmt(W2!.neff_w, 1)}${isNum(C?.neff_w) ? (W2!.neff_w! > C!.neff_w! ? ', also above the classic designs' : ', not above the classic designs') : ''}. Two draws are still only two.`
      : ' No second draw of bots was tested.';
    items.push(['What the intervals cover', `The 95% intervals are over market tapes: the same bots replayed on different held-out market conditions. They do not cover which bots the model happened to write.${w2}`]);
  }

  // 3. The winner's search score and bot-sample luck (explore_search, exploratory).
  const luck = luckText(v2);
  if (luck) items.push(['How lucky the search was', luck]);

  // 4. What the measure is and is not.
  items.push(['What was not measured', 'Diversity here means bots whose position changes are uncorrelated. Whether the bots make money, or trade in an economically sensible way, was not measured.']);

  return `<dl class="v2-hyp v2-context">${items.map(([t, d]) => `<div><dt>${esc(t)}</dt><dd>${d}</dd></div>`).join('')}</dl>`;
}

/** One paragraph on the winner's search score: same bots on new tapes, then new bots from the same recipe. */
function luckText(v2: V2Data | null): string | null {
  const ex = v2?.explore_search;
  const win = v2?.final?.guards?.winner ?? v2?.search?.winner?.winner;
  const r = win ? ex?.recipes?.[win] : undefined;
  if (!ex || !r || !isNum(r.search_score) || !isNum(r.heldout?.score)) return null;
  const se = (v2?.search?.recipes ?? []).find((x) => x.recipe === win)?.score_jackknife_se;
  const n = r.n_bots;
  const same = isNum(se) && Math.abs(r.heldout!.score! - r.search_score) < se
    ? 'so the score did not overfit the search tapes'
    : isNum(se) && r.heldout!.score! < r.search_score - se
      ? 'lower, so part of the score was specific to the search tapes'
      : 'a change of more than one standard error';
  const cuts = [firstCut(ex, 'W'), firstCut(ex, 'W2')].map((c, i) => (c && isNum(c.score) ? { c, name: i === 0 ? 'W' : 'W2' } : null)).filter((x) => x !== null);
  let fresh = '';
  if (cuts.length) {
    const lower = isNum(se) && cuts.every((x) => x!.c.score! < r.search_score! - se);
    const list = cuts.map((x) => `${fmt(x!.c.score, 3)} (${x!.name}’s first ${x!.c.n ?? '?'} slots)`).join(' and ');
    fresh = ` Fresh ${isNum(n) ? `${n}-bot ` : ''}batches from the same recipe scored ${list}${lower ? ': the winning batch was a lucky draw of bots, and fresh bots from the same recipe score lower' : ''}.`;
  }
  return `The winner’s search batch scored ${fmt(r.search_score, 3)}. The same ${isNum(n) ? `${n} ` : ''}bots scored ${fmt(r.heldout!.score, 3)} on the held-out tapes, ${same}.${fresh} Exploratory, run after the primary results; figure below.`;
}

/** Figure for explore_search: same search bots on held-out tapes (tick = their search score), fresh cuts, C subsets. */
function exploreBlock(sec: HTMLElement, v2: V2Data | null, renders: (() => void)[]): void {
  const ex = v2?.explore_search;
  if (!ex || !ex.recipes) return;
  const win = v2?.final?.guards?.winner ?? v2?.search?.winner?.winner;
  const recs = Object.entries(ex.recipes).filter(([, r]) => isNum(r.heldout?.score)).sort((a, b) => (b[1].search_score ?? 0) - (a[1].search_score ?? 0));
  const ns = [...new Set(recs.map(([, r]) => r.n_bots).filter(isNum))];
  const n = ns.length === 1 ? ns[0] : null;
  const rows: Row[] = [];
  if (recs.length) {
    rows.push({ label: `Same ${n ? `${n} ` : ''}search bots, held-out tapes`, header: true });
    for (const [id, r] of recs)
      rows.push({ label: recipeName(id), point: r.heldout!.score, ref: r.search_score, explo: true, tag: id === win ? 'winner' : undefined, value: `${fmt(r.search_score, 3)} → ${fmt(r.heldout!.score, 3)}` });
  }
  const cuts = [['W', 'W, first'], ['W2', 'W2, first']].map(([k, lab]) => ({ c: firstCut(ex, k), lab })).filter((x) => x.c && isNum(x.c.score));
  if (cuts.length) {
    rows.push({ label: 'Fresh bots from the winning recipe, held-out tapes', header: true });
    for (const { c, lab } of cuts) rows.push({ label: `${lab} ${c!.n ?? ''} slots`, point: c!.score, explo: true, value: fmt(c!.score, 3) });
  }
  const cm = ex.references?.C_random16_mean as ExploreScore | undefined;
  const cr = ex.references?.C_random16_range as CI | undefined;
  const cn = Object.keys(ex.references ?? {}).map((k) => /^C_random(\d+)_mean$/.exec(k)?.[1]).find(Boolean);
  if (cm && isNum(cm.score)) {
    rows.push({ label: `Classic designs, random ${cn ?? ''}-bot subsets`, header: true });
    rows.push({ label: 'C, mean and range', point: cm.score, ci: isCI(cr) ? cr : undefined, explo: true, value: `${fmt(cm.score, 3)}${isCI(cr) ? ` (${fmt(cr[0], 3)} to ${fmt(cr[1], 3)})` : ''}` });
  }
  if (!rows.length) return;
  const o = v2?.final?.secondary?.overfitting_check;
  const pre = o && isNum(o.winner_search_score) && isNum(o.W_heldout_score)
    ? ` The pre-registered overfitting check makes the same comparison: the winner’s search score ${fmt(o.winner_search_score, 3)}, W’s held-out score ${fmt(o.W_heldout_score, 3)} (final.secondary, run ${esc(v2?.final?.run_id ?? RUN_FINAL)}).`
    : '';
  const floor = isNum(ex.c_heldout_median_activity) ? ` Scored with the search formula; activity floor: the classic designs’ held-out median, ${fmt(ex.c_heldout_median_activity, 0)} steps.` : '';
  const wrap = document.createElement('div');
  wrap.className = 'result v2-explore';
  wrap.innerHTML = `<div class="col"><h3 class="minor">The search score, re-checked on held-out tapes${tagEnd(true)}</h3></div><div class="chart"></div><p class="cap">Hollow dot: score S on the held-out tapes. Tick: the same bots’ score on the search tapes. For the classic designs the bar is the full range over the random subsets, not a confidence interval.${floor}${pre} From ${dataLink('v2.json')} (explore_search), run ${esc(ex.run_id ?? 'not recorded')}.</p>`;
  sec.appendChild(wrap);
  const host = wrap.querySelector<HTMLElement>('.chart')!;
  const max = Math.max(...rows.flatMap((r) => [r.point, r.ref, r.ci?.[1]]).filter(isNum), 0.1);
  renders.push(() =>
    intervalChart(host, rows, {
      domain: [0, max],
      tick: (v) => fmt(v, 1),
      compact: 26,
      labelWidth: 270,
      axis: 'Search score S.',
      aria: `Search score S on held-out tapes. ${rows.filter((r) => !r.header).map((r) => `${r.label} ${r.value}`).join(', ')}.`,
    }),
  );
}

/** Closed loop (secondary; band-only variant exploratory): a generated reading, then one compact table per run. */
function closedLoop(sec: HTMLElement, f: Final): void {
  const cl = CL_RUNS.map((k) => [k, f[k] as CLBlock | undefined] as const).filter(([, b]) => b && b.aggregate);
  if (!cl.length) return;
  const d2 = (v: number): string => fmt(v * 100, 2);
  const reading = (b: CLBlock, k: string, primary: boolean): string => {
    const d = b.vs_C?.['W-C'];
    const aW = b.aggregate?.W?.max_dev_mean;
    const aC = b.aggregate?.C?.max_dev_mean;
    if (!d || !isNum(d.point) || !isCI(d.ci95)) return '';
    const where = side(d.ci95);
    const read = where === 'spans' ? 'The interval includes zero: no difference detected.' : where === 'below' ? 'The fresh pool’s markets stayed closer to value than the classic ones.' : 'The fresh pool’s markets moved further from value than the classic ones.';
    const lab = `${esc(b.label ?? k)}, run ${esc(b.run_id ?? k)}`;
    return `${primary ? 'On the' : 'In the'} ${lab}${isNum(aW) && isNum(aC) ? `, the fresh pool’s mean largest gap was ${pct(aW, 1)} against ${pct(aC, 1)} for the classic designs` : ''}: W minus C, ${signed(d.point * 100, 2)} points (95% CI ${d2(d.ci95[0])} to ${d2(d.ci95[1])}). ${read}`;
  };
  const locked = cl.find(([k]) => k === 'final-cl');
  const band = cl.find(([k]) => k === 'final-cl-band');
  const lockedSide = locked ? side(locked[1]!.vs_C?.['W-C']?.ci95) : null;
  const paras: string[] = [];
  const r1 = locked ? reading(locked[1]!, locked[0], true) : '';
  const r2 = band ? reading(band[1]!, band[0], false) : '';
  if (r1 || r2) paras.push(`<p>${[r1, r2].filter(Boolean).join(' ')}</p>`);
  if (lockedSide === 'spans') paras.push('<p>So this is not evidence that diverse bots prevent crashes: on the pre-registered engine, the fresh pool’s markets were not distinguishable from the classic ones after the shock.</p>');
  if (cl.some(([, b]) => b!.w2_exploratory && b!.aggregate?.W2)) paras.push('<p>W2 was added to the closed loop after the pre-registration, so its rows are exploratory.</p>');

  const w3 = document.createElement('div');
  w3.className = 'v2-cl';
  w3.innerHTML = `<div class="col"><h3 class="minor">Closed loop: markets where the bots move the price (secondary)</h3><p>The same sell shock as part 1, on held-out market seeds. Not a hypothesis test.</p>${paras.join('')}</div>${cl
    .map(([k, b]) => {
      const rowsH = Object.entries(b!.aggregate!)
        .map(([p, v]) => {
          const d = b!.vs_C?.[`${p}-C`];
          const ne = b!.neff_w?.[p];
          // Two decimals (iteration 10): at one decimal the locked W − C interval printed as "−1.1 to 0.0", which hid
          // that it reaches zero.
          const ci = d && isCI(d.ci95) ? `<span class="ci-cell">${d2(d.ci95[0])} to ${d2(d.ci95[1])}</span>` : '';
          const name = `${SHORT_POOL[p] ? cap1(SHORT_POOL[p]) : p}${p === 'W2' && b!.w2_exploratory ? ' (exploratory)' : ''}`;
          return `<tr><th scope="row">${esc(name)}</th><td class="num">${pct(v.max_dev_mean, 1)}</td><td class="num">${d && isNum(d.point) ? `${signed(d.point * 100, 2)} ${ci}` : '–'}</td><td class="num">${ne && isNum(ne.neff_w) ? fmt(ne.neff_w, 1) : '–'}</td></tr>`;
        })
        .join('');
      const id = `cl-${k}`;
      return `<p class="v2-table-title" id="${esc(id)}">${esc(cap1(b!.label ?? k))}, run ${esc(b!.run_id ?? k)}</p><div class="table-scroll"><table class="sens-table v2-table" aria-labelledby="${esc(id)}"><thead><tr><th scope="col">Pool</th><th scope="col">Mean largest gap</th><th scope="col">Minus classic, points (95% CI)</th><th scope="col">Closed-loop minds</th></tr></thead><tbody>${rowsH}</tbody></table></div>`;
    })
    .join('')}<p class="cap">Largest gap between price and value after the shock, mean over seeds; minds are activity-weighted N<sub>eff</sub> from the matching runs without the shock.${cl[0][1]!.tapes ? ` ${esc(cap1(cl[0][1]!.tapes!))}.` : ''} From ${dataLink('v2.json')} (${cl.map(([k, b]) => esc(b!.run_id ?? k)).join(', ')}).</p>`;
  sec.appendChild(w3);
}

function missingV2(what: string, block: string): string {
  return `<p class="missing"><strong>Not available yet: ${esc(what)}.</strong> This part fills in once v2/scripts/aggregate_v2.py writes the ${esc(block)} block of site/data/v2.json. Nothing on this page is filled in by hand.</p>`;
}
