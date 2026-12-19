// Part 2, "the diversity engine" (v2): its own route, #v2, loaded on demand like the mixer.
// Data: site/data/v2.json, written by v2/scripts/aggregate_v2.py (phase15, search, final, scanner_summary).
// Context numbers from part 1 come from e1.json / e2.json. Nothing in this file is a result: every number is read from
// those files, and a section whose data is missing (final is null until the held-out test runs) says so.
//
// Mark rule (site-wide, iteration 7): filled ink dot = pre-registered primary estimate; hollow = exploratory or not a
// test; tick = reference value. On this page only the held-out test draws filled dots.

import { scaleLinear } from 'd3-scale';
import { cap1, dataLink, esc, fmt, footDate as setFootDate, mname, modelPhrase, notLoadedNote, pct, signed, tag, tagEnd, words, rid } from './copy';
import { didNotLoad, isCI, isNum, load, type CI, type E1, type E2, type Meta, type Persona } from './data';
import { intervalChart, type Row } from './results';
import { crashFacts, finalHeading, labelsPhrase, mechanism, noiseFacts, recipeName } from './outcome';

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
  /** When aggregate_v2.py wrote this file (iteration 11: the footer date on #v2 and the scanner). */
  generated_at?: string;
  budget?: { total?: number; cap?: number; search_cap?: number; by_phase?: Record<string, { calls?: number; usage_limit_replies?: number }> } | null;
  final_diagnostics?: Record<string, { disabled_bot_tapes?: number; timeouts?: number; exceptions?: number; per_tape_neff_w_median?: number; per_tape_neff_w_min?: number; per_tape_neff_w_max?: number; median_abs_r?: number }> | null;
  /** DV3: the search's resume bug (dv3) and the sensitivity pool from the runner-up recipe (x13). Both exploratory. */
  dv3?: { dv3?: { run_id?: string; recipes?: Record<string, { slot?: string; lost_call?: number; recorded_score?: number; score_with_lost_first_attempt?: number }> }; x13?: X13Block } | null;
  /** Exploratory (run price-response): how strongly each pool's position changes follow mid-price returns. */
  price_response?: { run_id?: string; exploratory?: boolean; scan_tapes?: number[]; pools?: Record<string, { n_active?: number; median_max_abs_price_corr?: number; median_abs_next_bin_corr?: number; noise_floor_median?: number }> } | null;
  /** Exploratory, not pre-registered (run noise-baseline, iteration 12): random traders matched to W's activity (Z),
   *  and every pool's price response, on the held-out tapes. Null or absent: the blocks that use it render nothing. */
  noise_baseline?: NoiseBaseline | null;
}
interface NBPool {
  neff_w?: number;
  kish?: number;
  ratio?: number;
  median_activity?: number;
  neff_w_ci95?: CI;
  n_idle?: number;
  idle_by_reason?: Record<string, number>;
}
export interface NBResponse {
  n_active?: number;
  n_bins?: number;
  threshold_abs_r?: number;
  median_abs_r_after_move?: number;
  median_abs_r_same_bin?: number;
  median_abs_r_next_bin?: number;
  median_max_abs_r?: number;
  share_detectable?: number;
  share_detectable_after_move?: number;
  median_signed_r_after_move?: number;
}
export interface NoiseBaseline {
  run_id?: string;
  exploratory?: boolean;
  pre_registered?: boolean;
  git_head?: string;
  heldout_tapes?: number[];
  noise_design?: string;
  /** Z, Z_fresh, and W, W2, X13, C, P recomputed on the same tapes. */
  pools?: Record<string, NBPool>;
  vs_Z?: Record<string, { diff?: number; diff_ci95?: CI; share_of_Z?: number; share_of_Z_ci95?: CI }>;
  price_response?: Record<string, NBResponse>;
  activity_match?: { W_median?: number; Z_median?: number; corr_per_bot?: number; max_abs_rel_diff?: number };
}
interface X13Block {
  run_id?: string;
  exploratory?: boolean;
  recipe?: string;
  pools?: Record<string, FinalPool & { n_idle?: number }>;
  activity_floor_met?: boolean;
  tests?: Record<string, Test & { gross_change_weights?: Test; bins_100?: Test }>;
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
  W: 'W, selected recipe',
  W2: 'W2, second draw of it',
  C: 'C, classic designs',
  P: 'P, persona bots (part 1)',
  N: 'N, plain prompt (part 1)',
  none: 'Background only',
};
const SHORT_POOL: Record<string, string> = {
  W: 'fresh pool from the selected recipe',
  W2: 'second fresh pool from it',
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
  if (models.length && v2?.generated_month) return `bots written by ${models.map(mname).join(' and ')} in ${esc(v2.generated_month)}`;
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
  el.innerHTML = `${nav()}<p class="missing loading">Loading the part 2 data.</p>`;
  const v2 = await load<V2Data>('v2');
  const title = pageTitle(v2);
  document.title = `ONE MIND, part 2: ${title}`;
  const renders: (() => void)[] = [];
  const badgeOf = (id: string): string => ctx.personas.find((p) => p.id === id)?.badge ?? id;

  // Iteration 11 (critique v2-2, fix 2): the result comes straight after the intro, the pools chart directly under its
  // lede; the simulator check and the search follow as "how we got here". The top "Result, ..." line is gone.
  el.innerHTML = `${nav()}<div class="ex-body v2-page">
    <h1 tabindex="-1">Part 2: ${esc(title)}</h1>
    ${pendingLine(v2) ? `<p class="v2-status">${esc(pendingLine(v2))}</p>` : ''}
    ${verdictLead(v2, ctx)}
    <div class="v2-intro">${introHtml(v2, ctx)}</div>
    <section class="v2-sec v2-sec-first" id="v2-final" aria-labelledby="v2-final-h"></section>
    <section class="v2-sec" id="v2-sim" aria-labelledby="v2-sim-h"></section>
    <section class="v2-sec" id="v2-search" aria-labelledby="v2-search-h"></section>
  </div>`;

  finalSection(el.querySelector('#v2-final')!, v2, ctx, renders);
  phase15Section(el.querySelector('#v2-sim')!, v2, ctx, badgeOf, renders);
  searchSection(el.querySelector('#v2-search')!, v2, renders);
  setFootDate(v2?.generated_at);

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
  // Iteration 11 (critique v2-2, generic 1): the hypotheses in one paragraph, not a bold-label definition list.
  const hyp = `<p class="v2-prereg">Two tests were fixed in v2/PREREGISTRATION_v2.md before any part 2 bot was written. H4: the fresh pool (W) behaves like more independent traders than the classic designs (C). H5: W also beats the persona bots from part 1 (P). The measure is activity-weighted N<sub>eff</sub>, the effective number of independent minds with each bot weighted by its share of the pool’s trading steps; bots that never trade, or trade on random numbers or the step counter, count as idle. A win counts only if W’s median bot trades at least as often as C’s.</p>`;
  return lede + hyp;
}

/** Iteration 12 (owner): the page heading leads with "uncorrelated on paper, not more resilient in the crash test".
 *  It is printed only while the data say both halves (H4 supported; the closed-loop W minus C interval not below zero);
 *  otherwise a neutral heading, so the headline still comes from results (DESIGN.md). */
export function pageTitle(v2: V2Data | null): string {
  const paper = v2?.final?.primary?.H4_W_vs_C?.label === 'supported';
  const side = crashFacts(v2)?.side;
  if (paper && (side === 'spans' || side === 'above')) return 'uncorrelated on paper, not more resilient in the crash test';
  return 'a held-out test of a diversity recipe';
}

/** Iteration 12 (owner): the verdict lead under the heading, before the intro. Four sentences, each generated from
 *  v2.json and printed only when its data exist: the pre-registered result; the noise baseline (exploratory); price
 *  response against the noise floor; the closed-market crash test. Verbs follow the numbers, not the other way round. */
function verdictLead(v2: V2Data | null, ctx: V2Context): string {
  const f = v2?.final;
  const W = f?.pools?.W;
  const C = f?.pools?.C;
  if (!f || !f.primary || !isNum(W?.neff_w) || !isNum(C?.neff_w)) return '';
  const s: string[] = [];
  s.push(`In this simulator, with ${v2Model(v2, ctx.meta)}, the fresh pool W behaved like ${fmt(W!.neff_w, 1)} independent traders on held-out market paths, against ${fmt(C!.neff_w, 1)} for the classic designs (C); ${labelsPhrase(v2)} (run ${rid(f.run_id ?? RUN_FINAL)}).`);
  const nz = noiseFacts(v2);
  if (nz) {
    const share = isNum(nz.share) ? `: on this measure W is ${pct(nz.share, 0)} of pure noise, so low correlation alone is not evidence of different minds` : '';
    s.push(`But ${nz.nZ ? `${words(nz.nZ)} ` : ''}random traders that never read market data, matched to W’s trading activity, behaved like ${fmt(nz.zNeff, 1)}${share} (exploratory, run ${rid(nz.run)}).`);
  }
  const pr = v2?.noise_baseline?.price_response ?? {};
  const pW = pr.W;
  const pC = pr.C;
  const pZ = pr.Z;
  const cnt = (p: NBResponse | undefined): number | null => (p && isNum(p.share_detectable) && isNum(p.n_active) ? Math.round(p.share_detectable * p.n_active) : null);
  const aW = pW?.median_abs_r_after_move;
  const aC = pC?.median_abs_r_after_move;
  const aZ = pZ?.median_abs_r_after_move;
  let priced = false;
  if (cnt(pW) !== null && cnt(pZ) !== null && isNum(aW) && isNum(aC) && isNum(aZ) && aC > aZ) {
    priced = true;
    const notNoise = pW!.share_detectable! >= 0.5 && pZ!.share_detectable! < 0.1;
    const rel = (aW - aZ) / (aC - aZ);
    s.push(
      `${notNoise ? 'W is not noise in how it responds to prices' : 'On price response'}: ${cnt(pW)} of its ${pW!.n_active} bots respond detectably, against ${cnt(pZ)} of the ${pZ!.n_active} random traders; ${rel < 1 ? 'but' : 'and'} its median response after a price move is ${pct(rel, 0)} of the classic designs’, both measured above the random traders’ level.`,
    );
  }
  const cr = crashFacts(v2);
  if (cr && cr.side) {
    const qty = ctx.e2?.shock?.total_qty;
    const verb = cr.side === 'spans' ? 'absorbed the forced sale no better than C’s' : cr.side === 'below' ? 'stayed closer to value than C’s' : 'moved further from value than C’s';
    const bits: string[] = [];
    if (isNum(cr.eW) && isNum(cr.eC)) bits.push(`the part of the price gap the shock itself caused was ${pct(cr.eW, 2)} against ${pct(cr.eC, 2)}`);
    if (isNum(cr.fW) && isNum(cr.fC)) bits.push(`${cr.fW < cr.fC ? 'fewer' : 'more'} of the seller’s ${isNum(qty) ? `${qty} ` : ''}shares were filled (${fmt(cr.fW, 0)} against ${fmt(cr.fC, 0)})`);
    if (isNum(cr.rW) && isNum(cr.rC)) bits.push(`recovery took ${cr.rW > cr.rC ? 'longer' : 'less time'} (${fmt(cr.rW, 0)} against ${fmt(cr.rC, 0)} steps)`);
    const list = bits.length > 1 ? `${bits.slice(0, -1).join(', ')} and ${bits[bits.length - 1]}` : bits.join('');
    const read = cr.side === 'spans' ? 'no difference detected' : cr.side === 'below' ? 'interval below zero' : 'interval above zero';
    s.push(`${priced ? 'And in' : 'In'} the closed-market crash test W’s markets ${verb}${list ? `: ${list}` : ''}; largest gap, W minus C, ${read} (pre-specified secondary comparison, run ${rid(cr.run)}).`);
  }
  // Two paragraphs (iteration 12 screenshot: four long sentences read as a wall): the measure, then what it misses.
  const cut = nz ? 2 : 1;
  return [s.slice(0, cut), s.slice(cut)].filter((x) => x.length).map((x) => `<p class="v2-lead">${x.join(' ')}</p>`).join('');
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
  wrap.innerHTML = `<div class="v2-key" aria-hidden="true"><span><svg width="14" height="16"><line class="reftick" x1="7" x2="7" y1="1" y2="15"/></svg>part 1 engine</span>${A ? `<span><svg width="14" height="16"><circle class="pt open" cx="7" cy="8" r="4.5"/></svg>${esc(labA)}</span>` : ''}${B ? `<span><svg width="14" height="16"><rect class="pt open sec" x="3" y="4" width="8" height="8"/></svg>${esc(labB)}</span>` : ''}</div><div class="chart"></div><p class="cap">Mean over seeds of the largest gap between price and value after the sell shock. Everything in this figure is exploratory: part 1’s pre-registered sell-shock design re-run on part 2’s engine. Part 1 values are run ${rid(ctx.e2?.run_id ?? 'e2-fix')}. From ${dataLink('v2.json')} (phase15), runs ${rid(RUN_LOCKED)}${B ? ` and ${esc(RUN_BAND)}` : ''}.</p>`;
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
  // Rows with badge links: a named group, not an image (axe nested-interactive, sprint r3).
  let s = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="${rows.some((r) => r.badge) ? 'group' : 'img'}" aria-label="${esc(aria)}">`;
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
      `${recipeName(top.recipe)} scored highest, but the error bars of the top ${words(near.length)} recipes overlap${slots ? `: with ${words(slots)} bots per recipe, which bots a recipe happened to get moves the score more than the recipe does` : ''}. Their order is within noise, so the search ranks them, it does not separate them.`,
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
      ? `<p>Winner: ${esc(recipeName(winner.winner!))}${isNum(winner.score) ? `, S ${fmt(winner.score, 3)}` : ''}, the highest score over all rounds among recipes the remaining budget could run at full size. It was committed before any held-out market path existed.${v2?.dv3?.dv3?.recipes?.[winner.winner!] ? ' A generator bug found later puts this pick in doubt (DV3, in the held-out test above).' : ''}${budgetTxt(v2)}</p>`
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
  const srcRun = `${se.run_id ? `, run ${rid(se.run_id)}` : ''}${se.tapes ? `; ${esc(se.tapes)}` : ''}`;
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

/** The "first n slots" reference cut from a fresh pool ("W_first16"), with n parsed from the key. */
function firstCut(ex: ExploreSearch | null | undefined, pool: string): (ExploreScore & { n: number | null }) | null {
  for (const [k, v] of Object.entries(ex?.references ?? {})) {
    const m = new RegExp(`^${pool}_first(\\d+)$`).exec(k);
    if (m && v && !Array.isArray(v)) return { ...(v as ExploreScore), n: Number(m[1]) };
  }
  return null;
}

/** Part 2's model calls against the authorized cap, from v2.json budget. */
function budgetTxt(v2: V2Data | null): string {
  const b = v2?.budget;
  if (!b || !isNum(b.total)) return '';
  const parts = Object.entries(b.by_phase ?? {}).filter(([, p]) => isNum(p.calls)).map(([k, p]) => `${esc(k)} ${p.calls}`);
  return ` Part 2 used ${b.total}${isNum(b.cap) ? ` of ${b.cap} authorized` : ''} model calls${parts.length ? ` (${parts.join(', ')}${isNum(b.search_cap) ? `; the search cap was ${b.search_cap}` : ''})` : ''}; the generated code was never edited.`;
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

  // Heading: from the H4 and H5 labels, plus the binding qualifier and the robustness outcome (finalHeading).
  const q = rb.ratio_W_minus_C;
  const fragile = /^supported but fragile/.test(rb.H4_W_vs_C?.final_label ?? '');
  const heading = finalHeading(h4?.label ?? '', h5?.label ?? '', !!q?.qualifier_required, fragile);

  // Iteration 11 (critique v2-2, fix 2): heading, the numbers with their qualifiers, then the pools chart at once.
  sec.innerHTML = `<div class="col">${head}<div class="verdict"><h3>${esc(heading)}</h3>${headNumbers(v2, ctx)}</div></div>`;
  poolsChart(sec, v2, run, renders);

  // What has to travel with the result, as prose (iteration 11: no second bold-label list). DV3 first: the brief
  // requires it next to the result. Each paragraph is generated from v2.json and printed for a null as for a win.
  const reading = [dv3Text(v2), diversityText(v2), intervalsText(v2)].filter(Boolean).join('');
  if (reading) sec.insertAdjacentHTML('beforeend', `<div class="col v2-after v2-reading">${reading}</div>`);

  // The two tests: label, main interval and Bonferroni interval in prose; the robustness numbers are in the figure.
  const fl = pr.activity_floor;
  const floor = fl && isNum(fl.W) && isNum(fl.C)
    ? `Activity floor: W’s median bot changed its position on ${fmt(fl.W, 0)} steps per tape, C’s on ${fmt(fl.C, 0)}; the floor was ${fl.met ? 'met' : 'not met'}.`
    : '';
  const bonfKey = (t: Test | undefined): { key: string; level: string } | null => {
    const k = Object.keys(t ?? {}).find((x) => /^ci_bonferroni_(\d+)_(\d+)$/.test(x));
    if (!k) return null;
    const m = /^ci_bonferroni_(\d+)_(\d+)$/.exec(k)!;
    return { key: k, level: `${m[1]}.${m[2]}%` };
  };
  const verdict = (name: string, rule: string, t: Test | undefined, r: Rob | undefined): string => {
    if (!t) return `<p><strong class="outcome">${esc(name)}: not available yet.</strong></p>`;
    const bk = bonfKey(t);
    const bci = bk ? (t[bk.key] as CI | undefined) : undefined;
    return `<p><strong class="outcome">${esc(name)}: ${esc(t.label ?? 'label missing')}</strong>. ${rule} ${isNum(t.point) ? signed(t.point, 2) : 'n/a'} minds (95% CI ${ciRaw(t.ci95)}${bk && isCI(bci) ? `; Bonferroni ${bk.level} CI ${ciRaw(bci)}` : ''}). After the robustness checks in the figure below: <strong class="outcome">${esc(r?.final_label ?? 'not available')}</strong>.</p>`;
  };
  const qual = q && isNum(q.point)
    ? `<p>Correlation-only check: minds as a share of the ceiling set by how evenly each pool trades, W minus C, ${signed(q.point, 3)} (95% CI ${ciRaw(q.ci95, 3)}). ${q.qualifier_required ? 'The pre-registered qualifier applies: W’s active bots were more correlated than C’s.' : `The pre-registered qualifier is not required${h4?.label === 'supported' ? ': W’s lead does not come only from spreading its trading more evenly' : ''}.`}</p>`
    : '';
  sec.insertAdjacentHTML(
    'beforeend',
    `<div class="col v2-tests">${floor ? `<p>${floor}</p>` : ''}
    ${verdict('H4, W beats C', 'W minus C,', h4, rb.H4_W_vs_C)}
    ${verdict('H5, W beats P', 'W minus P,', h5, rb.H5_W_vs_P)}
    ${measureNote(f)}${qual}</div>`,
  );

  // Differences chart: H4 and H5 filled; their robustness checks hollow, at reference weight.
  const diffRows: Row[] = [];
  const addTest = (name: string, t: Test | undefined, r: Rob | undefined): void => {
    if (!t) return;
    diffRows.push({ label: name, point: t.point, ci: t.ci95, value: isNum(t.point) ? signed(t.point, 2) : 'n/a' });
    for (const [k, v] of Object.entries(r ?? {})) {
      if (k === 'final_label' || !v || typeof v !== 'object') continue;
      const c = v as Test;
      const lab = k === 'gross_change_weights' ? 'gross-change weights' : /^bins_(\d+)$/.test(k) ? `${/^bins_(\d+)$/.exec(k)![1]}-step stretches` : k.replace(/_/g, ' ');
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
    w2.innerHTML = `<div class="chart"></div><p class="cap">Paired bootstrap over held-out market tapes, 95% CI. Filled: the two pre-registered tests. Hollow grey: the robustness checks and secondary comparisons. From ${dataLink('v2.json')} (final), run ${rid(run)}.</p>`;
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

  differentBlock(sec, v2, renders);
  exploreBlock(sec, v2, renders);
  closedLoop(sec, f, ctx);

  // Pre-specified secondary measures behind <details>.
  const sd = f.secondary;
  if (sd) {
    const pk2 = Object.keys(sd.unweighted_neff_norm_v1_metric ?? sd.volume_weighted_neff ?? {});
    if (pk2.length) {
      const cell = (v: number | undefined, d = 2): string => (isNum(v) ? fmt(v, d) : '–');
      const det = document.createElement('details');
      det.className = 'v2-secondary';
      det.innerHTML = `<summary>Show the pre-specified secondary measures</summary><div class="table-scroll"><table class="sens-table v2-table v2-cl-table v2-sec-table"><thead><tr><th scope="col">Pool</th><th scope="col">Unweighted, per bot (part 1)</th><th scope="col">Volume-weighted</th><th scope="col">Guards off</th><th scope="col">Strict guards</th><th scope="col">Reliability-corrected</th></tr></thead><tbody>${pk2
        .map((p) => {
          const u = sd.unweighted_neff_norm_v1_metric?.[p];
          return `<tr><th scope="row">${esc(p)}</th><td class="num">${u ? `${cell(u.neff_norm, 3)} <span class="ci-cell">${cell(u.neff, 1)} of ${isNum(u.n_included) ? u.n_included : '–'}</span>` : '–'}</td><td class="num">${cell(sd.volume_weighted_neff?.[p])}</td><td class="num">${cell(sd.guards_off?.[p]?.neff_w)}</td><td class="num">${cell(sd.strict_guards?.[p]?.neff_w)}</td><td class="num">${cell(sd.disattenuated?.[p])}</td></tr>`;
        })
        .join('')}</tbody></table></div><p class="cap">Reported, not tested. Unweighted, per bot: part 1’s measure, N<sub>eff</sub> divided by the bots included (in brackets: N<sub>eff</sub> of how many). The other columns are weighted N<sub>eff</sub> variants: by traded volume, then activity-weighted with the idle guards off, stricter, or corrected for reliability. Pools by letter: ${pk2.map((p) => `${esc(p)}, ${esc(SHORT_POOL[p] ?? p)}`).join('; ')}. From ${dataLink('v2.json')} (final.secondary), run ${rid(run)}.</p>`;
      sec.appendChild(det);
    }
  }
}

/** The pools chart, the page's picture (critique v2-2, fix 2). Filled: W, C, P (H4 and H5); hollow: W2 (replication,
 *  secondary) and X13 (DV3 sensitivity pool, exploratory, run final-x13, same held-out tapes); tick: the ceiling. */
function poolsChart(sec: HTMLElement, v2: V2Data | null, run: string, renders: (() => void)[]): void {
  const f = v2!.final!;
  const pools = f.pools ?? {};
  const x13 = v2?.dv3?.x13;
  const X = x13?.pools?.X13;
  const pk = ['W', 'W2', 'C', 'P', 'N'].filter((k) => pools[k]).concat(Object.keys(pools).filter((k) => !['W', 'W2', 'C', 'P', 'N'].includes(k)));
  const winS = f.guards?.winner ? recipeName(f.guards.winner).split(' ')[0] : '';
  const label = (k: string): string => (k === 'W' && winS ? `W, selected recipe ${winS}` : k === 'W2' && winS ? `W2, second draw of ${winS}` : (FINAL_POOL[k] ?? k));
  const xAfter = pools.W2 ? 'W2' : 'W';
  const poolRows: Row[] = [];
  // Iteration 12: the noise baseline (exploratory, run noise-baseline) on top, so the axis reads C ... W ... noise.
  const nb = v2?.noise_baseline;
  const Z = nb?.pools?.Z;
  const nz = noiseFacts(v2);
  if (Z && isNum(Z.neff_w))
    poolRows.push({ label: 'Z, random traders matched to W', short: 'Z, random traders', tag: 'exploratory', point: Z.neff_w, ci: Z.neff_w_ci95, ref: Z.kish, explo: true, value: `${fmt(Z.neff_w, 1)}${isNum(Z.kish) ? ` of ${fmt(Z.kish, 1)}` : ''}` });
  for (const k of pk) {
    const p = pools[k];
    const primary = k === 'W' || k === 'C' || k === 'P';
    poolRows.push({ label: label(k), point: p.neff_w, ci: p.neff_w_ci95, ref: p.kish, explo: !primary, value: `${fmt(p.neff_w, 1)}${isNum(p.kish) ? ` of ${fmt(p.kish, 1)}` : ''}` });
    // X13 sits under the other fresh pools: the critic pools in one glance.
    if (k === xAfter && X && isNum(X.neff_w))
      poolRows.push({ label: `X13, runner-up recipe${x13?.recipe ? ` ${recipeName(x13.recipe).split(' ')[0]}` : ''}`, tag: 'exploratory', point: X.neff_w, ci: X.neff_w_ci95, ref: X.kish, explo: true, value: `${fmt(X.neff_w, 1)}${isNum(X.kish) ? ` of ${fmt(X.kish, 1)}` : ''}` });
  }
  // Short, so the margin caption does not run into the next figure's.
  const validAll = pk.every((k) => isNum(pools[k].n_valid) && pools[k].n_valid === pools[k].n_slots);
  const diag = v2?.final_diagnostics ?? {};
  const clean = Object.keys(diag).length > 0 && Object.values(diag).every((d) => d.disabled_bot_tapes === 0 && d.timeouts === 0 && d.exceptions === 0);
  const validTxt = validAll ? `Every bot in the pre-registered pools passed validation${clean ? '; none was disabled, timed out or raised an exception' : ''}.` : `Valid bots: ${pk.map((k) => `${k} ${pools[k].n_valid ?? '–'} of ${pools[k].n_slots ?? '–'}`).join(', ')}.`;
  const xTxt = X && isNum(X.n_valid) ? ` X13: ${X.n_valid} valid, ${isNum(X.n_idle) ? X.n_idle : '–'} idle.` : '';
  const idleParts = pk
    .map((k) => {
      const idle = Object.entries(pools[k].idle_by_reason ?? {}).filter(([, n]) => n > 0);
      return idle.length ? `${k}, ${idle.map(([r, n]) => `${n} ${r.replace(/_/g, ' ')}`).join(', ')}` : null;
    })
    .filter(Boolean);
  const idleTxt = `${validTxt} ${idleParts.length ? `Idle: ${idleParts.join('; ')}.` : 'No pool has idle bots.'}${xTxt}`;
  const changed = (f.guards?.binding_changed_since_lock ?? []).filter((x) => typeof x === 'string');
  const changedTxt = changed.length ? ` Pre-registered files changed after the lock: ${esc(changed.join(', '))} (logged in v2/DEVIATIONS_v2.md).` : '';
  const hollow = [Z && isNum(Z.neff_w) ? `Z, exploratory (run ${rid(nb?.run_id ?? 'not recorded')})` : '', pools.W2 ? 'W2, the pre-registered second draw' : '', X && isNum(X.neff_w) ? `X13, exploratory (run ${rid(x13?.run_id ?? 'not recorded')})` : '', pools.N ? 'N, secondary' : ''].filter(Boolean);
  // What Z is, its interval (which sits just below its point), and what the noise guard does with fresh random numbers.
  let zTxt = '';
  if (Z && isNum(Z.neff_w)) {
    const zf = nb?.pools?.Z_fresh;
    const out = isCI(Z.neff_w_ci95) && Z.neff_w > Z.neff_w_ci95[1] ? ` Z’s interval, ${ciRaw(Z.neff_w_ci95)}, sits just below its point: resampling tapes inflates squared chance correlations near zero.` : '';
    const rs = Object.entries(zf?.idle_by_reason ?? {}).filter(([, n]) => n > 0);
    const why = rs.length === 1 && rs[0][1] === zf?.n_idle ? `, all for ${esc(rs[0][0].replace(/_/g, ' '))}` : rs.length ? ` (${esc(rs.map(([r, n]) => `${n} ${r.replace(/_/g, ' ')}`).join(', '))})` : '';
    const fresh = zf && isNum(zf.neff_w) ? ` The same traders with fresh random numbers in each replay score ${fmt(zf.neff_w, 1)}: the pre-registered guards mark ${isNum(zf.n_idle) ? `${zf.n_idle} of ${nz?.nZ ?? zf.n_idle}` : 'them'} idle${why}.` : '';
    zTxt = ` Z: ${nz?.nZ ? `${nz.nZ} ` : ''}random traders that never read market data, each copying one W bot’s trading frequency and trade sizes with a fair-coin side, and the same random numbers in both replays.${out}${fresh}`;
  }
  const w1 = document.createElement('div');
  w1.className = 'result v2-pools';
  w1.innerHTML = `<div class="chart"></div><p class="cap">Dot: activity-weighted minds, 95% CI over held-out market tapes, not over draws of bots. Filled: the pools in H4 and H5. ${hollow.length ? `Hollow: ${hollow.join('; ')}.` : ''} Tick: the ceiling if the bots were uncorrelated, set by how evenly they trade.${zTxt} ${esc(idleTxt)}${changedTxt} From ${dataLink('v2.json')} (final${X ? ', dv3.x13' : ''}), run ${rid(run)}${Z && isNum(Z.neff_w) ? `; noise_baseline, run ${rid(nb?.run_id ?? 'not recorded')}` : ''}.</p>`;
  sec.appendChild(w1);
  const c1 = w1.querySelector<HTMLElement>('.chart')!;
  const max1 = Math.max(...poolRows.flatMap((r) => [r.point, r.ci?.[1], r.ref]).filter(isNum), 1);
  renders.push(() =>
    intervalChart(c1, poolRows, {
      domain: [0, max1],
      tick: (v) => fmt(v, 0),
      labelWidth: Z ? 300 : 250,
      axis: 'Activity-weighted N<sub>eff</sub> on the held-out tapes.',
      aria: `Activity-weighted minds by pool. ${poolRows.map((r) => `${r.label}${r.tag ? ` (${r.tag})` : ''} ${r.value}`).join(', ')}.`,
    }),
  );
}

/** The numbers under the verdict heading, with "in this simulator", the model and the run attached. */
function headNumbers(v2: V2Data | null, ctx: V2Context): string {
  const pools = v2?.final?.pools ?? {};
  const { W, C, P } = pools;
  if (!isNum(W?.neff_w)) return '';
  const count = (p: FinalPool | undefined): string => (isNum(p?.n_slots) ? `${words(p!.n_slots!)} ` : '');
  const win = v2?.final?.guards?.winner;
  const others: string[] = [];
  if (isNum(C?.neff_w)) others.push(`the ${count(C)}classic designs like ${fmt(C!.neff_w, 1)}`);
  if (isNum(P?.neff_w)) others.push(`the ${count(P)}persona bots from part 1 like ${fmt(P!.neff_w, 1)}`);
  return `<p class="lede v2-head-nums">In this simulator, with ${v2Model(v2, ctx.meta)}: the ${count(W)}fresh bots from the selected recipe${win ? `, ${esc(recipeName(win))},` : ''} behaved like ${fmt(W!.neff_w, 1)} independent traders${others.length ? `, ${others.join(' and ')}` : ''}, counting each bot by how much it trades (run ${rid(v2?.final?.run_id ?? RUN_FINAL)}).</p>`;
}

/** DV3 (the brief: visible next to the result). The resume bug in the search, then the runner-up's fresh pool. */
function dv3Text(v2: V2Data | null): string {
  const win = v2?.final?.guards?.winner ?? v2?.search?.winner?.winner;
  const bug = win ? v2?.dv3?.dv3?.recipes?.[win] : undefined;
  const x = v2?.dv3?.x13;
  if (!win || !bug || !isNum(bug.recorded_score) || !isNum(bug.score_with_lost_first_attempt)) return '';
  const short = (id: string): string => esc(recipeName(id).split(' ')[0]);
  const recs = (v2?.search?.recipes ?? []).filter((r) => isNum(r.score) && r.recipe !== win).sort((a, b) => b.score! - a.score!);
  const ru = recs[0];
  const slots = (v2?.search?.recipes ?? []).find((r) => r.recipe === win)?.n_slots;
  const below = !!ru && bug.score_with_lost_first_attempt < ru.score!;
  const out: string[] = [];
  out.push(
    `<p><strong class="outcome">The search’s choice of ${short(win)} is not established.</strong> A resume bug in the generator, found by the independent review after these results (DV3 in v2/DEVIATIONS_v2.md), redrew one of the ${isNum(slots) ? `${words(slots)} ` : ''}slots in ${short(win)}’s search batch. With the lost attempt in its place, its search score falls from ${fmt(bug.recorded_score, 3)} to ${fmt(bug.score_with_lost_first_attempt, 3)}${ru ? `, ${below ? 'below' : 'still above'} the runner-up, ${esc(recipeName(ru.recipe))}, at ${fmt(ru.score, 3)}` : ''} (run ${rid(v2?.dv3?.dv3?.run_id ?? 'not recorded')}).${below ? ` On that computable bound, ${short(ru!.recipe)} would have been picked; what a bug-free search would have picked is unknowable.` : ''} The test above is a valid test of ${short(win)}’s fresh pool, not of the search’s choice.</p>`,
  );
  const X = x?.pools?.X13;
  const xc = x?.tests?.X13_vs_C;
  const xw = x?.tests?.X13_vs_W;
  if (x && X && isNum(X.neff_w) && xc && isNum(xc.point)) {
    const C = x.pools?.C;
    const fp = v2?.final?.pools;
    const gap = isNum(fp?.W2?.neff_w) && isNum(fp?.W?.neff_w) ? Math.abs(fp!.W2!.neff_w! - fp!.W!.neff_w!) : undefined;
    const robust = [xc.gross_change_weights, xc.bins_100].filter(Boolean) as Test[];
    const allRobust = robust.length > 0 && robust.every((t) => t.label === 'supported');
    const holds = xc.label === 'supported' && allRobust && x.activity_floor_met !== false;
    const nX = isNum(X.n_slots) ? X.n_slots : isNum(X.n_valid) ? X.n_valid : null;
    out.push(
      `<p>Exploratory, declared in DV3 before it was generated: a fresh ${nX ? `${words(nX)}-bot ` : ''}pool from ${x.recipe ? short(x.recipe) : 'the runner-up'} (X13, the hollow row marked exploratory in the chart) behaved like ${fmt(X.neff_w, 1)} on the same held-out tapes${C && isNum(C.neff_w) ? `, against ${fmt(C.neff_w, 1)} for C` : ''}. X13 minus C, ${signed(xc.point, 2)} (95% CI ${ciRaw(xc.ci95)}), ${esc(xc.label ?? 'label missing')}${robust.length ? `, ${allRobust ? 'and under both robustness checks' : `with ${robust.filter((t) => t.label === 'supported').length} of ${robust.length} robustness checks supported`}` : ''} (run ${rid(x.run_id ?? 'not recorded')}). X13 minus W, ${xw && isNum(xw.point) ? `${signed(xw.point, 2)} (95% CI ${ciRaw(xw.ci95)})` : 'not available'}${isNum(gap) ? `, small next to the ${fmt(gap, 2)} between W and W2, two draws of the same recipe` : ''}. ${holds ? 'So the conclusion does not depend on which of the two leading critic recipes was picked.' : 'So the conclusion may depend on which recipe was picked.'}</p>`,
    );
  }
  return out.join('');
}

/** How the diversity was made, and what that means for the test (critique v2-2, fix 3). */
function diversityText(v2: V2Data | null): string {
  const pools = v2?.final?.pools ?? {};
  const m = mechanism(v2);
  if (!m) return '';
  const N = pools.N;
  const plain = isNum(N?.neff_w)
    ? ` Left to itself, the model still writes a monoculture: ${isNum(N!.n_slots) ? words(N!.n_slots!) : 'the'} plain-prompt bots behaved like ${fmt(N!.neff_w, 1)}.`
    : '';
  const s: string[] = [];
  if (m.critic || m.sequential) {
    s.push('The selected recipe is a feedback loop, not a better prompt.');
    if (m.sequential) s.push('Each new bot was told what the earlier bots in its batch do and asked to behave unlike them.');
    if (m.critic) {
      const corr = isNum(m.maxCorr) ? `correlated above ${fmt(m.maxCorr, 1)}` : 'moved too closely';
      const act = isNum(m.minActivityPct) ? `traded on fewer than ${m.minActivityPct}% of steps` : 'traded too little';
      s.push(`An automated critic then replayed it on separate test markets and, if it ${corr} with an earlier bot or ${act}, asked the model for ${m.oneRevision ? 'one revision' : 'a revision'}.`);
      s.push('The critic screens for exactly what this measure counts, the correlation between bots. So the held-out test shows that the screen carries over to new market paths; it does not show that the model writes from more independent ideas, and the critic only checked each bot against earlier bots in its own batch.');
    }
  } else s.push(`The selected recipe is ${esc(recipeName(m.winner))}.`);
  return `<p>${s.join(' ')}${plain}</p>`;
}

/** What the intervals cover, the second draw, and what was not measured. */
function intervalsText(v2: V2Data | null): string {
  const f = v2?.final;
  const pools = f?.pools ?? {};
  if (!pools.W) return '';
  const W2 = pools.W2;
  const C = pools.C;
  const nT = f?.tapes ? /(\d+)\s*[–-]\s*(\d+)/.exec(f.tapes) : null;
  const nTapes = nT ? Number(nT[2]) - Number(nT[1]) + 1 : null;
  const w2 = isNum(W2?.neff_w)
    ? ` A second draw of ${isNum(W2!.n_slots) ? words(W2!.n_slots!) : 'fresh'} bots from the same recipe (W2) behaved like ${fmt(W2!.neff_w, 1)}${isNum(C?.neff_w) ? (W2!.neff_w! > C!.neff_w! ? ', also above C' : ', not above C') : ''}; two draws are still only two.`
    : ' No second draw of bots was tested.';
  return `<p>The intervals are over market tapes: the same bots replayed on ${nTapes && nTapes > 1 ? `${words(nTapes)} ` : ''}held-out market conditions. They do not cover which bots the model happened to write.${w2} Diversity here means uncorrelated position changes; whether the bots make money, or trade in an economically sensible way, was not measured.</p>`;
}

/** H5 depends on the measure (critique v2-2, fix 6), generated from final.secondary and the pools' activity. */
function measureNote(f: Final): string {
  const u = f.secondary?.unweighted_neff_norm_v1_metric;
  const W = u?.W;
  const P = u?.P;
  if (!W || !P || !isNum(W.neff_norm) || !isNum(P.neff_norm)) return '';
  const aP = f.pools?.P?.median_activity;
  const aW = f.pools?.W?.median_activity;
  const why = isNum(aP) && isNum(aW) ? `the median persona bot changed position on ${fmt(aP, 0)} steps per tape, against W’s ${fmt(aW, 0)}, and an idle bot should not count as an independent mind` : 'an idle bot should not count as an independent mind';
  const higher = P.neff_norm > W.neff_norm;
  return `<p>H5 depends on the measure. On part 1’s unweighted measure the persona bots score ${higher ? 'higher' : 'lower'} per bot than W (${fmt(P.neff_norm, 3)} of ${P.n_included ?? '–'} included bots, against ${fmt(W.neff_norm, 3)} of ${W.n_included ?? '–'}). H5 is pre-registered on the activity-weighted measure because ${why}.</p>`;
}

/** "What different means" (exploratory) plus the pointer to the crowding scanner. Iteration 12: held-out numbers from
 *  noise_baseline.price_response (run noise-baseline), with the random traders Z as the empirical noise floor; the
 *  scan-tape block (run price-response) is no longer read. Without noise_baseline only the scanner paragraph renders. */
function differentBlock(sec: HTMLElement, v2: V2Data | null, renders: (() => void)[]): void {
  const nArch = v2?.scanner_summary?.n_bots;
  const wMed = v2?.scanner_summary?.median_crowding_by_pool?.W;
  const scan = `<p>The critic compared each bot only with earlier bots of its own batch. The <a href="#scanner">crowding scanner</a> compares every bot with the whole ${isNum(nArch) ? `${nArch}-bot ` : ''}archive${isNum(wMed) ? `: W’s median crowding score there is ${fmt(wMed, 1)}, but` : ', and'} <a href="#scanner/W/W03">W03</a>, one of W’s bots, has its nearest neighbours in other pools.</p>`;
  const nb = v2?.noise_baseline;
  const ps = nb?.price_response ?? {};
  const v = (k: string): number | undefined => ps[k]?.median_abs_r_after_move;
  const show = ['C', 'X13', 'W', 'W2', 'P', 'Z'].filter((k) => isNum(v(k)));
  if (!nb || show.length < 2) {
    sec.insertAdjacentHTML('beforeend', `<div class="col v2-after">${scan}</div>`);
    return;
  }
  const winId = v2?.final?.guards?.winner ?? v2?.search?.winner?.winner;
  const xId = v2?.dv3?.x13?.recipe;
  const sh = (id: string | undefined): string => (id ? recipeName(id).split(' ')[0] : '');
  const NAMES: Record<string, string> = {
    C: 'C, classic designs',
    X13: `X13, fresh ${sh(xId) || 'runner-up'} pool`,
    P: 'P, persona bots',
    W: `W, fresh ${sh(winId) || 'selected'} pool`,
    W2: `W2, second ${sh(winId) || 'selected'} pool`,
    Z: 'Z, random traders matched to W',
  };
  // Z last whatever its value: it is the floor the other rows are read against, drawn at reference weight.
  const rows: Row[] = show
    .filter((k) => k !== 'Z')
    .sort((a, b) => v(b)! - v(a)!)
    .concat(show.includes('Z') ? ['Z'] : [])
    .map((k) => ({ label: NAMES[k] ?? k, point: v(k), explo: k !== 'Z', secondary: k === 'Z', tag: k === 'Z' ? 'noise floor' : undefined, short: k === 'Z' ? 'Z, random traders' : undefined, value: fmt(v(k), 3) }));
  const cnt = (k: string): string | null => {
    const p = ps[k];
    return p && isNum(p.share_detectable) && isNum(p.n_active) ? `${Math.round(p.share_detectable * p.n_active)} of ${p.n_active}` : null;
  };
  const s: string[] = [];
  const W = v('W');
  const W2 = v('W2');
  const C = v('C');
  const Z = v('Z');
  if (isNum(W) && isNum(C) && isNum(Z)) {
    const weaker = Math.max(W, isNum(W2) ? W2 : W) < C;
    s.push(
      `W’s trades respond to prices${weaker ? ', more weakly than the classic designs’' : ''}: median absolute correlation with the previous price move ${fmt(W, 3)}${isNum(W2) ? `, W2 ${fmt(W2, 3)}` : ''}, against ${fmt(C, 3)} for C and ${fmt(Z, 3)} for the random traders.`,
    );
  }
  const det = show.map((k) => (cnt(k) ? `${k === 'Z' ? 'random traders' : k} ${cnt(k)}` : null)).filter(Boolean);
  const thr = ps.W?.threshold_abs_r ?? ps.C?.threshold_abs_r;
  const nBins = ps.W?.n_bins ?? ps.C?.n_bins;
  if (det.length)
    s.push(`Bots with a detectable response, any of the three correlations above 3/√n${isNum(thr) ? ` = ${fmt(thr, 3)}` : ''}${isNum(nBins) ? ` (n = ${nBins.toLocaleString('en-US')} stretches)` : ''}: ${det.join(', ')}.`);
  const X = v('X13');
  const xN = nb.pools?.X13?.neff_w ?? v2?.dv3?.x13?.pools?.X13?.neff_w;
  if (isNum(X) && isNum(W))
    s.push(`The fresh ${esc(sh(xId) || 'runner-up')} pool X13 responds ${X > W ? 'more' : 'less'} strongly than W (${fmt(X, 3)})${isNum(xN) ? ` and reaches ${fmt(xN, 1)} minds` : ''}.`);
  s.push('The check covers mid-price moves only, not the order-book or trade-flow features many of these bots say they read.');

  const w = document.createElement('div');
  w.className = 'result v2-diff';
  w.innerHTML = `<div class="col"><h3 class="minor">What “different” means here${tagEnd(true)}</h3><p>Low correlation between bots can come from bots that read the market differently, or from trades that have little to do with prices. This check asks how much each active bot’s position changes after a price move, on the same held-out tapes, with the random traders as the floor: they never read prices, so whatever they score is chance.</p></div><div class="chart"></div><p class="cap">Hollow dot: median over the pool’s active bots of the absolute correlation between a bot’s position change over 10 steps and the mid-price move of the 10 steps before. Grey: Z, the random traders, the empirical noise floor. A bot counts as detectable if its correlation with the previous, same or next 10-step move exceeds 3/√n. Held-out tapes ${esc(fmtRange(nb.heldout_tapes))}. From ${dataLink('v2.json')} (noise_baseline.price_response), run ${rid(nb.run_id ?? 'not recorded')}.</p><div class="col v2-after"><p>${s.join(' ')}</p>${scan}</div>`;
  sec.appendChild(w);
  const host = w.querySelector<HTMLElement>('.chart')!;
  const max = Math.max(...rows.map((r) => r.point).filter(isNum), 0.05);
  renders.push(() =>
    intervalChart(host, rows, {
      domain: [0, max],
      tick: (x) => fmt(x, 2),
      compact: 26,
      labelWidth: 290,
      axis: 'Correlation of position change with the previous price move, median absolute value.',
      aria: `Price response by pool, held-out tapes. ${rows.map((r) => `${r.label} ${r.value}`).join(', ')}.`,
    }),
  );
}

const fmtRange = (a: number[] | undefined): string => (a && a.length ? (a.length > 1 ? `${a[0]}–${a[a.length - 1]}` : String(a[0])) : 'not recorded');

/** Re-check figure (exploratory): same search bots on held-out tapes, fresh 16-bot cuts, random C subsets. One lead
 *  paragraph carries the luck reading and keeps the two 0.637s apart (critique v2-2, fix 1). */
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
      rows.push({ label: recipeName(id), point: r.heldout!.score, ref: r.search_score, explo: true, tag: id === win ? 'selected' : undefined, value: `${fmt(r.search_score, 3)} → ${fmt(r.heldout!.score, 3)}` });
  }
  // Four decimals for the fresh cuts only: W's first 16 must not print like the pre-registered 40-bot score.
  const cuts = [['W', 'W, first'], ['W2', 'W2, first']].map(([k, lab]) => ({ c: firstCut(ex, k), lab })).filter((x) => x.c && isNum(x.c.score));
  if (cuts.length) {
    rows.push({ label: 'Fresh bots from the selected recipe, held-out tapes', header: true });
    for (const { c, lab } of cuts) rows.push({ label: `${lab} ${c!.n ?? ''} slots`, point: c!.score, explo: true, value: fmt(c!.score, 4) });
  }
  const cm = ex.references?.C_random16_mean as ExploreScore | undefined;
  const cr = ex.references?.C_random16_range as CI | undefined;
  const cn = Object.keys(ex.references ?? {}).map((k) => /^C_random(\d+)_mean$/.exec(k)?.[1]).find(Boolean);
  if (cm && isNum(cm.score)) {
    rows.push({ label: `Classic designs, random ${cn ?? ''}-bot subsets`, header: true });
    // The range sits in the label, so the value column stays clear of the margin caption at 1440 (fix 7).
    rows.push({ label: `C, mean${isCI(cr) ? ` (range ${fmt(cr[0], 3)} to ${fmt(cr[1], 3)})` : ''}`, point: cm.score, ci: isCI(cr) ? cr : undefined, explo: true, value: fmt(cm.score, 3) });
  }
  if (!rows.length) return;

  const r = win ? ex.recipes[win] : undefined;
  const se = (v2?.search?.recipes ?? []).find((x) => x.recipe === win)?.score_jackknife_se;
  const lead: string[] = [];
  if (r && isNum(r.search_score) && isNum(r.heldout?.score)) {
    const same = isNum(se) && Math.abs(r.heldout!.score! - r.search_score) < se ? 'so the score did not overfit the search tapes' : isNum(se) && r.heldout!.score! < r.search_score - se ? 'lower, so part of the score was specific to the search tapes' : 'a change of more than one standard error';
    lead.push(`Exploratory, after the primary results: the selected recipe’s ${isNum(r.n_bots) ? `${words(r.n_bots)} ` : ''}search bots scored ${fmt(r.search_score, 3)} on the search tapes and ${fmt(r.heldout!.score, 3)} on the held-out tapes, ${same}.`);
    if (cuts.length) {
      const lower = isNum(se) && cuts.every((x) => x.c!.score! < r.search_score! - se);
      lead.push(`Fresh ${isNum(r.n_bots) ? `${words(r.n_bots)}-bot ` : ''}batches from the same recipe scored ${cuts.map((x) => `${fmt(x.c!.score, 4)} (${x.lab.split(',')[0]}’s first ${x.c!.n ?? '?'} slots)`).join(' and ')}${lower ? ': the search batch was a lucky draw of bots' : ''}.`);
    }
  }
  const o = v2?.final?.secondary?.overfitting_check;
  const nW = v2?.final?.pools?.W?.n_slots;
  if (o && isNum(o.winner_search_score) && isNum(o.W_heldout_score))
    lead.push(`The pre-registered overfitting check is a different comparison: the search score, ${fmt(o.winner_search_score, 4)}${n ? ` (${n} bots)` : ''}, against the full ${isNum(nW) ? `${nW}-bot ` : ''}pool’s held-out score, ${fmt(o.W_heldout_score, 4)} (final.secondary, run ${rid(v2?.final?.run_id ?? RUN_FINAL)}). It is not the first-${firstCut(ex, 'W')?.n ?? '16'} cut drawn here, and because this score falls as a pool grows, part of that drop is pool size.`);
  const floor = isNum(ex.c_heldout_median_activity) ? ` Scored with the search formula; activity floor: the classic designs’ held-out median, ${fmt(ex.c_heldout_median_activity, 0)} steps.` : '';
  const wrap = document.createElement('div');
  wrap.className = 'result v2-explore';
  wrap.innerHTML = `<div class="col"><h3 class="minor">The search score, re-checked on held-out tapes${tagEnd(true)}</h3>${lead.length ? `<p>${lead.join(' ')}</p>` : ''}</div><div class="chart"></div><p class="cap">Hollow dot: score S on the held-out tapes. Tick: the same bots’ score on the search tapes. For the classic designs the bar is the full range over the random subsets, not a confidence interval.${floor} From ${dataLink('v2.json')} (explore_search), run ${rid(ex.run_id ?? 'not recorded')}.</p>`;
  sec.appendChild(wrap);
  const host = wrap.querySelector<HTMLElement>('.chart')!;
  const max = Math.max(...rows.flatMap((x) => [x.point, x.ref, x.ci?.[1]]).filter(isNum), 0.1);
  renders.push(() =>
    intervalChart(host, rows, {
      domain: [0, max],
      tick: (v) => fmt(v, 1),
      compact: 26,
      labelWidth: 270,
      axis: 'Search score S.',
      aria: `Search score S on held-out tapes. ${rows.filter((x) => !x.header).map((x) => `${x.label} ${x.value}`).join(', ')}.`,
    }),
  );
}

/** Closed loop (secondary; band-only variant exploratory). Iteration 11 (critique v2-2, fix 4; lead's correction 4):
 *  the locked-engine null ends its own paragraph; the shock's own part, the filled shares and the recovery follow, with
 *  no causal story for the fills; the band-only variant gets its own paragraph, labelled first. */
function closedLoop(sec: HTMLElement, f: Final, ctx: V2Context): void {
  const cl = CL_RUNS.map((k) => [k, f[k] as CLBlock | undefined] as const).filter(([, b]) => b && b.aggregate);
  if (!cl.length) return;
  const d2 = (v: number): string => fmt(v * 100, 2);
  const qty = ctx.e2?.shock?.total_qty;
  const diffTxt = (b: CLBlock): string => {
    const d = b.vs_C?.['W-C'];
    return d && isNum(d.point) && isCI(d.ci95) ? `W minus C, ${signed(d.point * 100, 2)} points (95% CI ${d2(d.ci95[0])} to ${d2(d.ci95[1])})` : 'W minus C not available';
  };
  const extra = (b: CLBlock, again: boolean): string => {
    const W = b.aggregate?.W;
    const C = b.aggregate?.C;
    const out: string[] = [];
    if (isNum(W?.shock_filled_mean) && isNum(C?.shock_filled_mean))
      out.push(`${again ? 'again ' : ''}${W!.shock_filled_mean! < C!.shock_filled_mean! ? 'fewer' : 'more'} of the seller’s ${isNum(qty) ? `${qty} ` : ''}shares were filled (${fmt(W!.shock_filled_mean, 0)} against ${fmt(C!.shock_filled_mean, 0)})`);
    if (isNum(W?.recovery_mean) && isNum(C?.recovery_mean)) out.push(`recovery took ${W!.recovery_mean! > C!.recovery_mean! ? 'longer' : 'less time'} (${fmt(W!.recovery_mean, 0)} against ${fmt(C!.recovery_mean, 0)} steps)`);
    return out.join(', and ');
  };
  const excess = (b: CLBlock): { txt: string; same: boolean } | null => {
    const eW = b.aggregate?.W?.excess_max_dev_mean;
    const eC = b.aggregate?.C?.excess_max_dev_mean;
    if (!isNum(eW) || !isNum(eC)) return null;
    return { txt: `${pct(eW, 2)} against ${pct(eC, 2)}`, same: pct(eW, 1) === pct(eC, 1) };
  };
  const paras: string[] = [];
  const locked = cl.find(([k]) => k === 'final-cl');
  const band = cl.find(([k]) => k === 'final-cl-band');
  let lockedNull = false;
  if (locked) {
    const b = locked[1]!;
    const where = side(b.vs_C?.['W-C']?.ci95);
    lockedNull = where === 'spans';
    const aW = b.aggregate?.W?.max_dev_mean;
    const aC = b.aggregate?.C?.max_dev_mean;
    const read = where === 'spans' ? 'The interval includes zero: no difference detected.' : where === 'below' ? 'W’s markets stayed closer to value than C’s.' : where === 'above' ? 'W’s markets moved further from value than C’s.' : '';
    paras.push(`<p>On the ${esc(b.label ?? 'locked engine')} (run ${rid(b.run_id ?? locked[0])})${isNum(aW) && isNum(aC) ? `, W’s mean largest gap after the shock was ${pct(aW, 1)} against ${pct(aC, 1)} for C` : ''}: ${diffTxt(b)}. ${read}</p>`);
    const ex = excess(b);
    const x = extra(b, false);
    const s: string[] = [];
    if (ex) s.push(`The part of the gap the shock itself caused, over the same market without the shock, was ${ex.same ? 'the same for both' : 'not the same'} (${ex.txt})${ex.same && isNum(aW) && isNum(aC) && aW < aC ? ', so W’s lower peak comes from calmer markets before the shock, not from absorbing it' : ''}.`);
    if (x) s.push(`In W’s markets ${x}.`);
    if (s.length) paras.push(`<p>${s.join(' ')}</p>`);
  }
  if (band) {
    const b = band[1]!;
    const ex = excess(b);
    const x = extra(b, !!locked);
    paras.push(`<p>${tag()}. In the ${esc((b.label ?? 'band-only variant').replace(/\s*\(exploratory\)\s*/i, ''))}, with the market-maker anchor switched off (run ${rid(b.run_id ?? band[0])}): ${diffTxt(b)}${ex ? `; the shock’s own part ${ex.txt}` : ''}${x ? `; ${x}` : ''}.</p>`);
  }
  const wW = locked?.[1]?.aggregate?.W?.shock_filled_mean;
  const wC = locked?.[1]?.aggregate?.C?.shock_filled_mean;
  if (lockedNull) paras.push(`<p>So there is no evidence here that diverse bots absorb shocks better${isNum(wW) && isNum(wC) && wW < wC ? '; in these markets the diverse pool filled less of a forced seller’s order than the classic designs did' : ''}.</p>`);

  const tables = cl
    .map(([k, b]) => {
      const agg = b!.aggregate!;
      const keys = Object.keys(agg);
      const isX = (p: string): boolean => p === 'W2' && !!b!.w2_exploratory;
      const row = (p: string, cls = ''): string => {
        const v = agg[p];
        const d = b!.vs_C?.[`${p}-C`];
        // Two decimals (iteration 10): at one decimal the locked W − C interval printed as "−1.1 to 0.0".
        const ci = d && isCI(d.ci95) ? `<span class="ci-cell">${d2(d.ci95[0])} to ${d2(d.ci95[1])}</span>` : '';
        return `<tr${cls ? ` class="${cls}"` : ''}><th scope="row">${esc(p === 'none' ? 'No bots' : p)}</th><td class="num">${pct(v.max_dev_mean, 1)}</td><td class="num">${d && isNum(d.point) ? `${signed(d.point * 100, 2)} ${ci}` : '–'}</td><td class="num">${pct(v.excess_max_dev_mean, 2)}</td><td class="num">${isNum(v.shock_filled_mean) ? fmt(v.shock_filled_mean, 0) : '–'}</td><td class="num">${isNum(v.recovery_mean) ? fmt(v.recovery_mean, 0) : '–'}</td></tr>`;
      };
      const ex = keys.filter(isX);
      const rowsH = keys.filter((p) => !isX(p)).map((p) => row(p)).join('') + (ex.length ? `<tr class="cl-explo-head"><th scope="rowgroup" colspan="6">Exploratory addition</th></tr>${ex.map((p) => row(p, 'cl-explo')).join('')}` : '');
      const id = `cl-${k}`;
      return `<p class="v2-table-title" id="${esc(id)}">${esc(cap1(b!.label ?? k))}, run ${rid(b!.run_id ?? k)}</p><div class="table-scroll"><table class="sens-table v2-table v2-cl-table" aria-labelledby="${esc(id)}"><thead><tr><th scope="col">Pool</th><th scope="col">Largest gap</th><th scope="col">Minus C, points (95% CI)</th><th scope="col">Shock’s own part</th><th scope="col">Shares filled</th><th scope="col">Recovery steps</th></tr></thead><tbody>${rowsH}</tbody></table></div>`;
    })
    .join('');
  const ne = (b: CLBlock | undefined): string => {
    const n = b?.neff_w ?? {};
    return Object.keys(n).filter((p) => isNum(n[p]?.neff_w)).map((p) => `${esc(p)} ${fmt(n[p].neff_w, 1)}`).join(', ');
  };
  const neL = locked ? ne(locked[1]) : '';
  const w3 = document.createElement('div');
  w3.className = 'v2-cl';
  w3.innerHTML = `<div class="col"><h3 class="minor">Closed loop: markets where the bots move the price (secondary)</h3><p>The same sell shock as part 1, on held-out market seeds, with W2 added after the pre-registration as an exploratory row. Not a hypothesis test.</p>${paras.join('')}</div>${tables}<p class="cap">Largest gap between price and value after the shock, mean over seeds. Shock’s own part: that gap minus the largest gap of the same market without the shock. Shares filled: of the seller’s ${isNum(qty) ? `${qty} ` : ''}shares. Recovery: steps from the shock until the gap is back within that market’s own pre-shock range (its 95th percentile) for 50 steps. No bots: background traders only.${neL ? ` Activity-weighted minds in the same markets without the shock, locked engine: ${neL}.` : ''} From ${dataLink('v2.json')} (${cl.map(([k, b]) => esc(b!.run_id ?? k)).join(', ')}).</p>`;
  sec.appendChild(w3);
}

function missingV2(what: string, block: string): string {
  if (didNotLoad('v2')) return notLoadedNote(cap1(what), 'v2.json');
  return `<p class="missing"><strong>Not available yet: ${esc(what)}.</strong> This part fills in once v2/scripts/aggregate_v2.py writes the ${esc(block)} block of site/data/v2.json. Nothing on this page is filled in by hand.</p>`;
}
