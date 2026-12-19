// Part 2 outcome copy shared by the story page (one line in the "Part 2" entry) and the #v2 page (the verdict heading
// and the "how the diversity was made" sentence). Small on purpose: main.ts imports it into the initial bundle, and
// v2.ts (a lazy chunk) imports it too. Every number comes from v2.json; this file only chooses words.
//
// Iteration 10: the held-out result exists. The heading is still chosen from the H4 x H5 label table, so a null
// heading and a win heading are built the same way (null/win symmetry, critique v2-1).

import { cap1, esc, fmt, words, rid } from './copy';
import { isNum } from './data';
import type { V2Data } from './v2';

/** "R07_critic" -> "R07 critic". The recipe id is how the repository names it (v2/recipes/<id>). */
export const recipeName = (id: string): string => id.replace(/_/g, ' ');

type RecipeLike = { recipe: string; parents?: string[]; description?: string };

/** The winning recipe and every recipe it was built from (search.recipes[].parents), winner first. */
export function lineage(v2: V2Data | null): RecipeLike[] {
  const all = (v2?.search?.recipes ?? []) as RecipeLike[];
  const win = v2?.final?.guards?.winner ?? (typeof v2?.search?.winner?.winner === 'string' ? v2.search.winner.winner : undefined);
  if (!win) return [];
  const out: RecipeLike[] = [];
  const seen = new Set<string>();
  const walk = (id: string): void => {
    if (seen.has(id)) return;
    seen.add(id);
    const r = all.find((x) => x.recipe === id);
    if (!r) return;
    out.push(r);
    (r.parents ?? []).forEach(walk);
  };
  walk(win);
  return out;
}

export interface Mechanism {
  winner: string;
  /** Each new bot was shown what the batch's earlier bots do. */
  sequential: boolean;
  /** An automated critic replayed each bot and could ask for a revision. */
  critic: boolean;
  /** The critic's correlation threshold, read from the winner's own description ("... to |r| > 0.2"). */
  maxCorr: number | null;
  /** The critic's activity threshold, read from the descriptions ("25% of steps"). */
  minActivityPct: number | null;
  /** The descriptions say the critic asks for one revision ("one revision", "revised once"). */
  oneRevision: boolean;
}

/** What the winning recipe does, read from the recipe descriptions in v2.json (copied from v2/recipes/<id>/recipe.yaml). */
export function mechanism(v2: V2Data | null): Mechanism | null {
  const lin = lineage(v2);
  if (!lin.length) return null;
  const text = lin.map((r) => `${r.recipe} ${r.description ?? ''}`);
  const sequential = text.some((t) => /earlier bots|sequential/i.test(t));
  const critic = text.some((t) => /critic/i.test(t));
  // The winner's description states its own threshold last when it changes a parent's ("from |r| > 0.3 to |r| > 0.2").
  const corrs = [...(lin[0].description ?? '').matchAll(/\|r\|\s*>\s*([0-9.]+)/g)].map((m) => Number(m[1])).filter(isNum);
  let maxCorr: number | null = corrs.length ? corrs[corrs.length - 1] : null;
  if (maxCorr === null) {
    for (const r of lin.slice(1)) {
      const c = [...(r.description ?? '').matchAll(/\|r\|\s*>\s*([0-9.]+)/g)].map((m) => Number(m[1])).filter(isNum);
      if (c.length) {
        maxCorr = c[0];
        break;
      }
    }
  }
  let minActivityPct: number | null = null;
  for (const r of lin) {
    const m = /([0-9]+)%\s*of steps/.exec(r.description ?? '');
    if (m) {
      minActivityPct = Number(m[1]);
      break;
    }
  }
  const oneRevision = text.some((t) => /one revision|revised once/i.test(t));
  return { winner: lin[0].recipe, sequential, critic, maxCorr, minActivityPct, oneRevision };
}

// ---------------------------------------------------------------- the verdict heading (H4 x H5 table)

const SUBJ = 'On held-out market paths, the selected recipe’s fresh pool';
const H4_PRED: Record<string, string> = {
  supported: 'behaved like more independent traders than the classic designs',
  opposite: 'behaved like fewer independent traders than the classic designs',
  'no difference detected': 'was not detectably more diverse than the classic designs',
  'not supported (activity floor failed)': 'traded less often than the classic designs, so under the pre-registered rule it did not beat them',
};
const H5_CLAUSE: Record<string, Record<string, string>> = {
  supported: { supported: ' and the persona bots', opposite: ', but fewer than the persona bots', 'no difference detected': ', but not detectably more than the persona bots' },
  opposite: { supported: ', but more than the persona bots', opposite: ' and the persona bots', 'no difference detected': ', and not detectably different from the persona bots' },
  'no difference detected': { supported: ', but more diverse than the persona bots', opposite: ', and less diverse than the persona bots', 'no difference detected': ' or the persona bots' },
};

export function finalHeading(l4: string, l5: string, qualifier: boolean, fragile: boolean): string {
  if (!H4_PRED[l4]) return `The held-out test: H4 ${l4 || 'label missing'}, H5 ${l5 || 'label missing'}.`;
  let h = `${SUBJ} ${H4_PRED[l4]}${H5_CLAUSE[l4]?.[l5] ?? ''}`;
  // Qualifiers on a win stay in the heading (pre-registered), kept short; the paragraphs below spell them out.
  const quals: string[] = [];
  if (l4 === 'supported' && qualifier) quals.push('only by spreading its trading more evenly');
  if (l4 === 'supported' && fragile) quals.push('not under every robustness check');
  if (quals.length) h += `, but ${quals.join(', and ')}`;
  return `${h}.`;
}

/** Short form of how the winner made its bots differ, for the story page ("with an automated diversity critic"). */
export function mechanismShort(m: Mechanism | null): string {
  if (!m) return 'with the winning prompt recipe';
  if (m.critic) return 'with an automated diversity critic in the loop';
  if (m.sequential) return 'with each bot told what the earlier bots do';
  return `with the winning prompt recipe (${esc(recipeName(m.winner))})`;
}

// ---------------------------------------------------------------- iteration 12: noise baseline and crash test facts

/** Exploratory run noise-baseline: random traders matched to W's activity, scored on the same held-out tapes. */
export interface NoiseFacts {
  run: string;
  /** How many random traders (one per W bot). */
  nZ: number | null;
  zNeff: number;
  zKish?: number;
  wNeff?: number;
  /** W's activity-weighted N_eff as a share of the random traders'. */
  share?: number;
}
export function noiseFacts(v2: V2Data | null): NoiseFacts | null {
  const nb = v2?.noise_baseline;
  const Z = nb?.pools?.Z;
  if (!nb || !Z || !isNum(Z.neff_w)) return null;
  const nA = nb.price_response?.Z?.n_active;
  const nW = v2?.final?.pools?.W?.n_slots;
  return {
    run: nb.run_id ?? 'not recorded',
    nZ: isNum(nA) ? nA : isNum(nW) ? nW : null,
    zNeff: Z.neff_w,
    zKish: Z.kish,
    wNeff: nb.pools?.W?.neff_w,
    share: nb.vs_Z?.W?.share_of_Z,
  };
}

export type Side = 'above' | 'below' | 'spans' | null;
export interface CrashFacts {
  run: string;
  /** Where the W minus C interval of the largest gap after the shock lies (locked engine, run final-cl). */
  side: Side;
  eW?: number;
  eC?: number;
  fW?: number;
  fC?: number;
  rW?: number;
  rC?: number;
}
type CLAgg = { excess_max_dev_mean?: number; shock_filled_mean?: number; recovery_mean?: number };
/** The closed-loop sell-shock comparison on the locked engine (pre-specified secondary, not a test). */
export function crashFacts(v2: V2Data | null): CrashFacts | null {
  const b = v2?.final?.['final-cl'] as { run_id?: string; aggregate?: Record<string, CLAgg>; vs_C?: Record<string, { ci95?: unknown }> } | undefined;
  if (!b || !b.aggregate) return null;
  const ci = b.vs_C?.['W-C']?.ci95;
  const ok = Array.isArray(ci) && ci.length === 2 && isNum(ci[0]) && isNum(ci[1]);
  const side: Side = !ok ? null : (ci as number[])[0] > 0 ? 'above' : (ci as number[])[1] < 0 ? 'below' : 'spans';
  const W = b.aggregate.W;
  const C = b.aggregate.C;
  return { run: b.run_id ?? 'final-cl', side, eW: W?.excess_max_dev_mean, eC: C?.excess_max_dev_mean, fW: W?.shock_filled_mean, fC: C?.shock_filled_mean, rW: W?.recovery_mean, rC: C?.recovery_mean };
}

/** The H4 and H5 labels word for word, one phrase for any label pair. */
export function labelsPhrase(v2: V2Data | null): string {
  const l4 = v2?.final?.primary?.H4_W_vs_C?.label ?? 'label missing';
  const l5 = v2?.final?.primary?.H5_W_vs_P?.label ?? 'label missing';
  return l4 === l5 ? `both pre-registered tests ${esc(l4)}` : `pre-registered tests: H4 ${esc(l4)}, H5 ${esc(l5)}`;
}

/** The outcome paragraph for the story page's "Part 2" entry, or null while the held-out test has not run.
 *  Iteration 11 (critique v2-2, fix 5): first in the entry, at body size; the model and month; the measure named on
 *  the plain-prompt number (part 1 printed 3.6 unweighted for the same bots); what the intervals cover; profit not
 *  measured; and DV3. The labels are printed word for word, the same sentence shape for every label pair.
 *  Iteration 12 (owner): the first sentence carries the lead, "uncorrelated on paper, not more resilient in the crash
 *  test", with the noise baseline number. Each half is printed only when the data say so. */
export function storyOutcome(v2: V2Data | null): string | null {
  const f = v2?.final;
  const pools = f?.pools;
  const W = pools?.W;
  const C = pools?.C;
  const P = pools?.P;
  if (!f || !f.primary || !isNum(W?.neff_w) || !isNum(C?.neff_w) || !isNum(P?.neff_w)) return null;
  const labels = labelsPhrase(v2);
  const models = (v2?.models_reported ?? []).filter((x) => typeof x === 'string' && x);
  const who = models.length ? `, with bots written by ${esc(models.join(' and '))}${v2?.generated_month ? ` in ${esc(v2.generated_month)}` : ''}` : '';
  const n = isNum(W!.n_slots) ? `${words(W!.n_slots)} ` : '';
  const N = pools?.N;
  const plain = isNum(N?.neff_w) ? ` ${isNum(N!.n_slots) ? `${cap1(words(N!.n_slots))} plain-prompt` : 'Plain-prompt'} bots, with no recipe, still behave like ${fmt(N!.neff_w, 1)} on part 2’s activity-weighted measure.` : '';
  // DV3: the search's pick is not established; the runner-up's fresh pool (exploratory).
  const X = v2?.dv3?.x13?.pools?.X13;
  const dv3 = v2?.dv3?.dv3 && isNum(X?.neff_w) ? ` A generator bug found in review means the search might have picked the runner-up recipe instead; a fresh pool from it reached ${fmt(X!.neff_w, 1)} (exploratory).` : '';
  const nz = noiseFacts(v2);
  const cr = crashFacts(v2);
  const paper = f.primary.H4_W_vs_C?.label === 'supported';
  const notMore = cr?.side === 'spans' || cr?.side === 'above';
  const claim = paper ? ` were uncorrelated on paper${notMore ? ' but not more resilient in the crash test' : ''}:` : '';
  const noise = nz ? `, yet ${nz.nZ ? `${words(nz.nZ)} ` : ''}random traders that never read market data, matched to their activity, behaved like ${fmt(nz.zNeff, 1)} (exploratory, run ${rid(nz.run)})` : '';
  const crashVerb = cr?.side === 'spans' ? 'absorbed a forced sale no better than the classic designs’ markets' : cr?.side === 'below' ? 'stayed closer to value after a forced sale than the classic designs’ markets' : cr?.side === 'above' ? 'moved further from value after a forced sale than the classic designs’ markets' : '';
  const crash = crashVerb ? ` In the closed-market crash test their markets ${crashVerb} (run ${rid(cr!.run)}).` : '';
  return `In this simulator${who}, ${n}fresh bots from the selected recipe, made ${mechanismShort(mechanism(v2))},${claim ? `${claim} they` : ''} behaved like ${fmt(W!.neff_w, 1)} independent traders on held-out market paths, against ${fmt(C!.neff_w, 1)} for the classic designs and ${fmt(P!.neff_w, 1)} for the persona bots, ${labels} (run ${rid(f.run_id ?? 'not recorded')})${noise}.${crash}${plain}${dv3} Intervals cover market paths, not which bots were drawn; profit was not measured.`;
}
