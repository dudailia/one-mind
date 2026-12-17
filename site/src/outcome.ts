// Part 2 outcome copy shared by the story page (one line in the "Part 2" entry) and the #v2 page (the verdict heading
// and the "how the diversity was made" sentence). Small on purpose: main.ts imports it into the initial bundle, and
// v2.ts (a lazy chunk) imports it too. Every number comes from v2.json; this file only chooses words.
//
// Iteration 10: the held-out result exists. The heading is still chosen from the H4 x H5 label table, so a null
// heading and a win heading are built the same way (null/win symmetry, critique v2-1).

import { cap1, esc, fmt, words } from './copy';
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

const SUBJ = 'On held-out market paths, the winning recipe’s fresh pool';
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

/** One-line outcome for the story page's "Part 2" entry, or null while the held-out test has not run. The same sentence
 *  shape for every label pair: the numbers, then the labels word for word. */
export function storyOutcome(v2: V2Data | null): string | null {
  const f = v2?.final;
  const pools = f?.pools;
  const W = pools?.W;
  const C = pools?.C;
  const P = pools?.P;
  if (!f || !f.primary || !isNum(W?.neff_w) || !isNum(C?.neff_w) || !isNum(P?.neff_w)) return null;
  const l4 = f.primary.H4_W_vs_C?.label ?? 'label missing';
  const l5 = f.primary.H5_W_vs_P?.label ?? 'label missing';
  const models = (v2?.models_reported ?? []).filter((x) => typeof x === 'string' && x);
  const who = models.length ? ` written by ${esc(models.join(' and '))}` : '';
  const n = isNum(W!.n_slots) ? `${W!.n_slots} ` : '';
  const N = pools?.N;
  const plain = isNum(N?.neff_w) ? ` ${isNum(N!.n_slots) ? `${cap1(words(N!.n_slots))} plain-prompt` : 'Plain-prompt'} bots, with no recipe, still behave like ${fmt(N!.neff_w, 1)}.` : '';
  return `Result, in this simulator, ${mechanismShort(mechanism(v2))}: the winning recipe’s ${n}fresh bots${who} behaved like ${fmt(W!.neff_w, 1)} independent traders, against ${fmt(C!.neff_w, 1)} for the classic designs and ${fmt(P!.neff_w, 1)} for the persona bots (H4 ${esc(l4)}, H5 ${esc(l5)}; run ${esc(f.run_id ?? 'not recorded')}).${plain}`;
}
