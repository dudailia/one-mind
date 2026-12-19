// Every sentence that states a result is composed here from site/data/*.json.
// Nothing in this file contains a result number; numbers arrive as arguments.

import { PAPER_PDF, REPO_URL } from './config';
import {
  didNotLoad,
  isCI,
  isNum,
  type CI,
  type Diff,
  type DirectionalOutcome,
  type E1,
  type E2,
  type H2Outcome,
  type H3Summary,
  type Meta,
  type Verdict,
  type VerdictH2,
} from './data';

const WORDS = [
  'zero', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten',
  'eleven', 'twelve', 'thirteen', 'fourteen', 'fifteen', 'sixteen', 'seventeen', 'eighteen',
  'nineteen', 'twenty',
];
const TENS = ['', '', 'twenty', 'thirty', 'forty', 'fifty', 'sixty', 'seventy', 'eighty', 'ninety'];

/** Integer in words for 0..99 (used for counts that open a sentence); digits otherwise. */
export function words(n: number): string {
  if (!Number.isInteger(n) || n < 0 || n > 99) return String(n);
  if (n <= 20) return WORDS[n];
  const t = Math.floor(n / 10);
  const u = n % 10;
  return u === 0 ? TENS[t] : `${TENS[t]}-${WORDS[u]}`;
}
export const cap1 = (s: string): string => s.charAt(0).toUpperCase() + s.slice(1);

export function fmt(v: number | undefined | null, d = 2): string {
  if (!isNum(v)) return 'n/a';
  const s = v.toFixed(d);
  return s.startsWith('-') ? `−${s.slice(1)}` : s;
}
export function signed(v: number, d = 2): string {
  return v > 0 ? `+${fmt(v, d)}` : fmt(v, d);
}
export function pct(v: number | undefined | null, d = 1): string {
  return isNum(v) ? `${fmt(v * 100, d)}%` : 'n/a';
}
export const ciText = (ci: CI, d = 2, unit = ''): string =>
  `95% CI ${fmt(ci[0], d)}${unit} to ${fmt(ci[1], d)}${unit}`;

/** "about six" for a rounded count of minds. */
export function about(v: number): string {
  const r = Math.round(v);
  return `about ${r <= 20 ? words(r) : r}`;
}

export function esc(s: unknown): string {
  return String(s ?? '').replace(/[&<>"']/g, (c) =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c] as string,
  );
}

export function dateOnly(iso?: string): string | null {
  if (!iso) return null;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  return d.toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' });
}

/** A model name that never breaks at its hyphens ("claude-opus-" / "5-5"), escaped (sprint r3). */
export function mname(m: unknown): string {
  return `<span class="nowrap">${esc(m)}</span>`;
}

/** A run ID that never breaks at its hyphens ("e1-" / "fix"), escaped. */
export function rid(id: unknown): string {
  return `<span class="nowrap">${esc(id)}</span>`;
}

/** Link to a data file as deployed next to the page (dist/data/<file>), so every caption can be checked. */
export function dataLink(file: string): string {
  const m = /^([a-z0-9_]+\.json)(.*)$/i.exec(file);
  if (!m) return esc(file);
  return `<a href="data/${esc(m[1])}">${esc(m[1])}</a>${esc(m[2])}`;
}

/** Caption sentence naming the source file and run. File names are plain caption text, not monospace,
 *  linked to the data file shipped with the page. */
export function source(file: string, stamp: { run_id?: string; generated_at?: string } | null): string {
  if (!stamp && didNotLoad(file)) return `Source: site/data/${esc(file)}, which did not load.`;
  if (!stamp) return `Source: site/data/${esc(file)} (not available yet).`;
  const run = stamp.run_id ? `run ${rid(stamp.run_id)}` : 'run id missing';
  return `From ${dataLink(file)}, ${run}.`;
}

/** The consistent tag for analyses that were not pre-registered, as a run-in at the start of a paragraph. */
export const tag = (postHoc = true): string => `<span class="tag">${postHoc ? 'Exploratory, post-hoc' : 'Exploratory'}</span>`;
/** The same tag at the end of a heading, in parentheses (critique round 2: a leading tag reads as an eyebrow). */
export const tagEnd = (postHoc = true): string => ` <span class="tag">(${postHoc ? 'exploratory, post-hoc' : 'exploratory'})</span>`;

/** Number of pre-registered primary tests (H1, H2, H3, H3b), counted from the verdicts present. */
export function nPrimary(e1: E1 | null, e2: E2 | null): number | null {
  const n = Object.keys(e1?.verdicts ?? {}).length + ['H3', 'H3b'].filter((k) => (e2?.verdicts as Record<string, unknown> | undefined)?.[k]).length;
  return n || null;
}
/** "four primary tests" and the Bonferroni level ("98.75%") for that count. */
export function bonfWords(n: number | null): { tests: string; level: string } {
  if (!n) return { tests: 'the primary tests', level: 'adjusted' };
  return { tests: `${words(n)} primary tests`, level: `${fmt(100 * (1 - 0.05 / n), 2).replace(/\.?0+$/, '')}%` };
}
let BONF = bonfWords(null);
/** Set once at start-up from the data (main.ts). */
export function setPrimaryCount(n: number | null): void {
  BONF = bonfWords(n);
}
export const bonf = (): { tests: string; level: string } => BONF;

/** Where the study's numbers live when this page cannot show them: the paper (PDF) and the repository. */
export function studyLinks(): string {
  return `The study’s numbers are in the <a href="${esc(`${REPO_URL}/blob/main/${PAPER_PDF}`)}">paper (PDF)</a> and the <a href="${esc(REPO_URL)}">repository</a>.`;
}

/** A results file that was requested and did not arrive (sprint r3, critique item 1). It says only what is known:
 *  the file did not load; it never claims that the experiment has not run. */
export function notLoadedNote(what: string, file: string): string {
  return `<p class="missing"><strong>${esc(cap1(what))} did not load.</strong> The data file site/data/${esc(file.replace(/\s.*$/, ''))} did not reach this page, so this part cannot be drawn. ${studyLinks()}</p>`;
}

export function missing(what: string, file: string, producer: string): string {
  if (didNotLoad(file)) return notLoadedNote(what, file);
  return `<p class="missing"><strong>Not available yet: ${esc(what.charAt(0).toLowerCase() + what.slice(1))}.</strong> This part fills in once ${esc(producer)} writes site/data/${esc(file)}. Nothing on this page is filled in by hand.</p>`;
}

/** The one model that wrote the persona and plain-prompt pools, or null when meta.json does not say
 *  unambiguously (e.g. it lists several models because replication pools used another one). */
export function modelName(meta: Meta | null): string | null {
  const one = (m: unknown): string | null =>
    typeof m === 'string' && m ? m : Array.isArray(m) && m.length === 1 && typeof m[0] === 'string' ? m[0] : null;
  const p = one(meta?.models_by_pool?.P);
  const n = one(meta?.models_by_pool?.N);
  if (p && (!n || n === p)) return p;
  return one(meta?.model);
}

export function modelPhrase(meta: Meta | null): string {
  const month = meta?.generated_month ?? 'the generation month (not available yet)';
  const m = modelName(meta);
  if (m) return `bots written by ${mname(m)} in ${esc(month)}`;
  if (Array.isArray(meta?.model) && meta!.model.length)
    return `bots written in ${esc(month)} by ${esc(meta!.model.join(' or '))} (meta.json does not yet say which)`;
  return `bots written by one Claude model in ${esc(month)} (the exact model name is not available yet)`;
}

// ---------------------------------------------------------------- verdicts
// Every verdict sentence is chosen by the `outcome` label written by onemind/verdicts.py.
// The site never re-derives a verdict from a CI; a missing or unknown label renders as "not available".

const DIRECTIONAL = ['supported', 'opposite', 'no difference detected'] as const;
const H2_OUTCOMES = ['supported', 'contradicted', 'inconclusive'] as const;
const H3_SUMMARIES = ['supported on both', 'supported on one (H3)', 'supported on one (H3b)', 'supported on neither'] as const;

export function directionalOutcome(v: Verdict | undefined): DirectionalOutcome | null {
  const o = v?.outcome;
  return o && (DIRECTIONAL as readonly string[]).includes(o) ? o : null;
}
export function h2Outcome(v: VerdictH2 | undefined): H2Outcome | null {
  const o = v?.outcome;
  return o && (H2_OUTCOMES as readonly string[]).includes(o) ? o : null;
}
export function h3Summary(e2: E2 | null): H3Summary | null {
  const o = e2?.verdicts?.H3_summary;
  return o && (H3_SUMMARIES as readonly string[]).includes(o) ? o : null;
}

/** "95% CI a to b" with an optional scale (e.g. 100 for percentage points). */
function ciScaled(ci: CI | undefined, scale = 1, d = 2, unit = '', level = '95%'): string {
  if (!isCI(ci)) return `${level} CI not available`;
  return `${level} CI ${fmt(ci[0] * scale, d)}${unit} to ${fmt(ci[1] * scale, d)}${unit}`;
}

/** The pre-registered label, verbatim, with its CI. Same markup for every outcome. */
function verdictLine(h: string, outcome: string, ci: CI | undefined, scale = 1, unit = ''): string {
  return `Pre-registered verdict for ${esc(h)}: <strong class="outcome">${esc(outcome)}</strong> (${ciScaled(ci, scale, 2, unit)}).`;
}

function bonferroni(outcome: string, ci: CI | undefined, survives: boolean | null | undefined, scale = 1, unit = ''): string {
  if (!isCI(ci)) return '';
  const tail =
    outcome === 'supported' && typeof survives === 'boolean'
      ? survives
        ? ' The verdict survives that adjustment.'
        : ' The verdict does not survive that adjustment.'
      : '';
  return `Adjusted for ${BONF.tests} (Bonferroni), the interval is ${ciScaled(ci, scale, 2, unit, BONF.level)}.${tail}`;
}

// ---------------------------------------------------------------- hero

export interface Headline {
  h1: string; // plain text
  dek: string; // html
  /** Below-the-fold paragraphs under the hero figure (html): the plain-prompt numbers with their run IDs, then the
   *  persona-activity caveat. Empty when the data that supports them is missing. */
  more?: string[];
}

/** The behavior unit in plain words: "ten-step stretches" (e1.bin_size steps per measurement interval). */
export function stretches(binSize: number | undefined | null): string {
  return isNum(binSize) ? `${words(binSize)}-step stretches` : 'fixed-length stretches';
}

/** Size of the largest behavior cluster in one pool (from e1.json points). */
export function largestCluster(e1: E1 | null, pool: 'P' | 'N' | 'C'): number | null {
  const counts = new Map<number, number>();
  for (const p of e1?.points ?? []) if (p.pool === pool && isNum(p.cluster)) counts.set(p.cluster, (counts.get(p.cluster) ?? 0) + 1);
  return counts.size ? Math.max(...counts.values()) : null;
}

/** "four to six" (or "about four") from an open-loop and a closed-loop count of minds. */
function minds(a: number, b: number | undefined): string {
  const r1 = Math.round(a);
  if (!isNum(b)) return `about ${words(r1)} ${r1 === 1 ? 'mind' : 'minds'}`;
  const r2 = Math.round(b);
  const [lo, hi] = r1 <= r2 ? [r1, r2] : [r2, r1];
  return lo === hi ? `about ${words(lo)} ${lo === 1 ? 'mind' : 'minds'}` : `${words(lo)} to ${words(hi)} minds`;
}

export function heroHeadline(nPersonas: number | null, e1: E1 | null, meta: Meta | null, e2: E2 | null = null): Headline {
  const n = nPersonas ?? null;
  const N = n ? `${cap1(words(n))} trader personas` : 'Trader personas';
  const by = modelPhrase(meta);
  const P = e1?.pools?.P;
  const C = e1?.pools?.C;
  const NP = e1?.pools?.N;
  const o1 = directionalOutcome(e1?.verdicts?.H1);
  const o2 = h2Outcome(e1?.verdicts?.H2);

  if (!e1 && didNotLoad('e1')) {
    return {
      h1: `${N}, one model. How many minds?`,
      dek: `The results file did not load, so this page cannot show the measurement. ${studyLinks()}`,
    };
  }
  if (!e1 || !isNum(P?.neff) || o1 === null) {
    return {
      h1: `${N}, one model. How many minds?`,
      dek: `We gave ${n ? words(n) : ''} invented trader personas to the same AI model and asked it, in separate sessions, for each one's trading bot. How many independent minds those bots add up to in this simulator is not measured yet: experiment E1 has not written its results.`.replace('  ', ' '),
    };
  }

  const nC = C?.n_included ?? C?.n_bots;
  const NC = isNum(nC) ? words(nC) : 'the same number of';
  const neffP = P!.neff!;

  // The one-mind finding sits in the plain-prompt pool: lead with it when the pre-registered H2
  // verdict says personas added diversity (contradicted, P more diverse than N).
  const plainCollapsed = o2 === 'contradicted' && e1.verdicts?.H2?.direction !== 'P less diverse than N' && isNum(NP?.neff);
  if (plainCollapsed) {
    const nN = NP!.n_included ?? NP!.n_bots;
    const nAll = NP!.n_bots ?? nN;
    const neffN = NP!.neff!;
    const cl = e2?.closed_loop_neff?.pools?.N;
    const nW = isNum(nN) ? words(nN) : 'the';
    const mn = modelName(meta);
    const model = mn ? `<span class="nowrap">${esc(mn)}</span>` : 'one Claude model';
    const month = esc(meta?.generated_month ?? 'the generation month');
    // Sprint r1: the short headline is printed only when the pre-registered interval rounds to the same whole
    // number as the point estimate (3.54 to 3.73 -> 4), so "about four" holds across the whole interval.
    const r = Math.round(neffN);
    const ci = NP!.neff_ci95;
    const tight = isCI(ci) && Math.round(ci[0]) === r && Math.round(ci[1]) === r && isNum(nAll) && nAll === nN;
    const h1 = tight
      ? `Ask Claude for a trading bot ${words(nAll!)} times. You get about ${words(r)}.`
      : `Without a persona, ${nW} AI-written trading bots behaved like ${minds(neffN, cl?.neff)} in this simulator.`;
    // One number on the first screen (sprint r1, owner's item 5); the rest moves under the figure.
    const dek = tight
      ? `Each request went to a fresh session of ${model}, in ${month}, with no trader persona. In this simulator, the bots it wrote behave like ${fmt(neffN, 1)} independent minds.`
      : `${cap1(nW)} fresh sessions of ${model}, in ${month}, got the same request for a trading bot with no trader persona. In this simulator they behave like ${fmt(neffN, 1)} independent minds.`;

    const big = largestCluster(e1, 'N');
    // Iteration 6 (SHOULD-10): name the cut. The stacks are average-linkage clusters cut at a correlation read
    // from e1.embedding_method ("... (corr 0.5) ..."); "trade as one" overclaimed at that cut.
    const cut = /corr\s*([0-9.]+)/.exec(e1.embedding_method ?? '')?.[1];
    // TODO-LEAD: "most wrote the same passive market maker" is a reading of the N pool's code and
    // behaviour, not a field. It is printed only while the largest N cluster holds more than half the pool
    // and the N pool's passive (maker) share is above one half; re-check it after the regeneration.
    const passive = e1.activity?.N?.passive_share;
    const most = isNum(big) && isNum(nN) && big > nN / 2 && isNum(passive) && passive > 0.5;
    const run1 = e1.run_id ? `, run ${rid(e1.run_id)}` : '';
    const ciT = isCI(ci) ? `${ciText(ci, 2)}; ` : '';
    const closed = isNum(cl?.neff)
      ? `, and ${fmt(cl!.neff!, 1)} when they trade with each other in one market${e2?.run_id ? ` (run ${rid(e2.run_id)})` : ''}`
      : '';
    const pile = isNum(big) && big > 1
      ? `${cap1(words(big))} of the ${nW} plain-prompt bots stand in one stack of bots that trade alike${most ? ', and most of the pool wrote the same passive market maker' : ''}. `
      : '';
    // Sprint r2 (critique item 3): the picture shows k stacks under a headline that says "about four". Say why the two
    // counts differ: the stacks are one cut of an average-linkage tree (cut and linkage read from e1.embedding_method),
    // N_eff is the participation ratio over every correlation.
    const nStacks = new Set((e1.points ?? []).filter((p) => p.pool === 'N' && isNum(p.cluster)).map((p) => p.cluster)).size;
    const linkage = /(\w+) linkage/.exec(e1.embedding_method ?? '')?.[1];
    const how = linkage ? `${esc(linkage)}-linkage clustering` : 'clustering';
    const why =
      nStacks > 1 && cut
        ? `The figure’s ${words(nStacks)} stacks come from one cut: ${how} that merges bots while their average behavior correlation is ${esc(cut)} or more. The ${fmt(neffN, 1)} instead counts all the correlations at once (the participation ratio), so it need not equal the number of stacks.`
        : '';
    // Sprint r3 (critique item 7): the stacks-versus-count explanation is its own paragraph, after the numbers.
    const more = [`${pile}On fixed test tapes they count as ${fmt(neffN, 1)} independent minds of ${nN} (${ciT}pre-registered${run1})${closed}.`];
    if (why) more.push(why);

    // The persona caveat (owner's item 1): most persona bots barely trade. Kept in words under the figure now that
    // the figure no longer sorts persona badges by activity.
    const nP = P!.n_included;
    const nPb = P!.n_bots;
    const who = isNum(nP) && isNum(nPb) ? (nP === nPb ? `all ${words(nPb)} traded on the test tapes` : `${nP} of the ${nPb} traded on the test tapes`) : '';
    let cav = `The persona bots look far more varied: ${who ? `${who}, and ` : ''}they count as ${fmt(neffP, 1)} independent minds.`;
    const med = e1.subsets?.median_activity?.P;
    const unit = stretches(e1.bin_size);
    if (isNum(med)) {
      // The "barely trade" reading is printed only when the subset analysis supports it (rareTradersCarry).
      cav += rareTradersCarry(e1)
        ? ` But much of that spread comes from bots that barely trade: the median persona bot changed position in only ${pct(med, 0)} of ${unit}.`
        : ` The median persona bot changed position in ${pct(med, 0)} of ${unit}.`;
    }
    const w = e1.activity_robustness?.weighted;
    if (isNum(w?.P?.neff_w) && isNum(w?.N?.neff_w)) {
      const wc = isNum(w?.C?.neff_w) ? ` and ${fmt(w!.C!.neff_w!, 1)} for the classic hand-written designs` : '';
      const runs = [e1.subsets?.run_id, e1.activity_robustness?.run_id].filter(Boolean).map((x) => rid(x)).join(' and ');
      cav += ` Counted by how often each bot trades, the persona bots are worth only ${fmt(w!.P!.neff_w!, 1)} minds, against ${fmt(w!.N!.neff_w!, 1)} for the plain-prompt bots${wc} (exploratory${runs ? `, runs ${runs}` : ''}).`;
    }
    more.push(cav);
    return { h1, dek, more };
  }

  const ciP = isCI(P?.neff_ci95) ? ` (${ciText(P!.neff_ci95!, 1)})` : '';
  const cPart = isNum(C?.neff)
    ? `${cap1(NC)} classic, hand-designed strategies run on the same market tapes behave like ${about(C!.neff!)} (${fmt(C!.neff!, 1)}).`
    : 'The comparison pool of classic strategies is not available yet.';

  let h1: string;
  let first: string;
  if (o1 === 'supported') {
    h1 = `${N}, ${about(neffP)} independent ${Math.round(neffP) === 1 ? 'mind' : 'minds'}.`;
    first = `In this simulator, ${by} for ${words(n ?? 0)} different personas behave like ${fmt(neffP, 1)} independent traders${ciP}.`;
  } else if (o1 === 'no difference detected') {
    h1 = `${n ? cap1(words(n)) : 'The'} AI-written traders were no less independent than ${NC} classic strategies.`;
    first = `In this simulator, ${by} behave like ${about(neffP)} independent traders (${fmt(neffP, 1)}${ciP ? `, ${ciP.slice(2, -1)}` : ''}). No difference from classic designs was detected.`;
  } else {
    h1 = `${n ? cap1(words(n)) : 'The'} AI-written traders were more independent than ${NC} classic strategies.`;
    first = `In this simulator, ${by} behave like ${about(neffP)} independent traders (${fmt(neffP, 1)}${ciP ? `, ${ciP.slice(2, -1)}` : ''}).`;
  }

  return { h1, dek: `${first} ${cPart} ${h2Clause(e1.verdicts?.H2)}` };
}

function h2Clause(v: VerdictH2 | undefined): string {
  const o = h2Outcome(v);
  if (o === null) return 'Whether the personas added any diversity over a plain prompt is not measured yet.';
  if (o === 'contradicted')
    return 'Bots from a plain prompt with no persona were less varied: the personas added at least the pre-registered margin of diversity.';
  if (o === 'inconclusive')
    return 'Whether the personas added meaningful diversity over a plain prompt is inconclusive: the data cannot tell.';
  if (v?.direction === 'P more diverse than N')
    return 'A plain prompt with no persona gave bots almost as varied: the personas added a small amount of diversity, below the pre-registered margin.';
  if (v?.direction === 'P less diverse than N')
    return 'A plain prompt with no persona gave bots that were more varied than the persona bots.';
  return 'A plain prompt with no persona gave bots just as varied: the personas added no meaningful diversity.';
}

// ---------------------------------------------------------------- results

export interface ResultCopy {
  sentence: string; // h3, plain text
  lede: string; // html
  status: 'supported' | 'null' | 'reverse' | 'missing';
  outcome?: string; // verbatim label from onemind/verdicts.py
}

const STATUS: Record<string, ResultCopy['status']> = {
  supported: 'supported',
  'no difference detected': 'null',
  inconclusive: 'null',
  opposite: 'reverse',
  contradicted: 'reverse',
};

const diffText = (d: Diff | undefined, scale = 1, unit = ''): string =>
  isNum(d?.point) ? `${signed(d!.point! * scale)}${unit}` : 'n/a';

/** Composition of the classic pool ("eight designs at five settings each"), from e1 subsets. */
export function classicPool(e1: E1 | null): string {
  const fam = Object.keys(e1?.subsets?.C_within_family_mean_corr ?? {}).length;
  const nC = e1?.pools?.C?.n_bots;
  if (fam > 0 && isNum(nC) && nC % fam === 0) return `${words(fam)} classic strategy designs at ${words(nC / fam)} settings each, written by hand`;
  return 'classic strategy designs written by hand';
}

export function h1Copy(e1: E1 | null): ResultCopy {
  const v = e1?.verdicts?.H1;
  const o = directionalOutcome(v);
  if (!e1 || o === null) {
    return { status: 'missing', sentence: 'Are persona bots less independent than classic strategy designs?', lede: '' };
  }
  const d = e1.diffs?.['C-P'];
  const P = e1.pools?.P;
  const C = e1.pools?.C;
  const head = verdictLine('H1', o, v!.ci95 ?? d?.ci95);
  const of = (p: typeof P): string => (isNum(p?.neff) ? ` (${fmt(p!.neff!, 1)} minds of ${p!.n_included ?? p!.n_bots ?? '?'})` : '');
  const nums = `Minds per bot: persona bots ${fmt(P?.neff_norm)}${of(P)}, classic designs ${fmt(C?.neff_norm)}${of(C)}. Classic pool: ${classicPool(e1)}.`;
  const bonf = o === 'supported' ? bonferroni(o, v!.ci_bonferroni ?? d?.ci_bonferroni, v!.supported_bonferroni) : '';
  const sparse = rareTradersCarry(e1);
  const sentence = {
    supported: 'Persona bots behaved less independently than classic strategy designs.',
    'no difference detected': 'No difference detected in this simulator: persona bots were not measurably less independent than classic designs.',
    opposite: sparse
      ? 'Persona bots were more independent than classic designs, the opposite of H1, but much of the gap comes from bots that rarely trade.'
      : 'Persona bots were more independent than classic strategy designs, the opposite of H1.',
  }[o];
  return { status: STATUS[o], outcome: o, sentence, lede: `${head} ${nums} ${bonf}` };
}

export function h2Copy(e1: E1 | null, e2: E2 | null): ResultCopy {
  const v = e1?.verdicts?.H2;
  const o = h2Outcome(v);
  if (!e1 || o === null) {
    return { status: 'missing', sentence: 'Do personas buy diversity over a plain prompt?', lede: '' };
  }
  const d = e1.diffs?.['P-N'];
  const dc = e2?.closed_loop_neff?.diffs?.['P-N'];
  const m = isNum(v!.margin) ? v!.margin! : null;
  const nP = e1.pools?.P?.n_bots;
  const mText =
    m === null
      ? 'the pre-registered margin'
      : `${fmt(m)} minds per bot${isNum(nP) ? ` (${words(Math.round(m * nP))} minds in ${words(nP)})` : ''}`;
  const smallPositive = o === 'supported' && (v!.direction === 'P more diverse than N' || (isCI(v!.ci95) && v!.ci95[0] > 0));
  const bonf = o === 'supported' ? bonferroni(o, v!.ci_bonferroni ?? d?.ci_bonferroni, v!.supported_bonferroni) : '';
  const closed = isNum(dc?.point) ? ` and ${diffText(dc)} inside the shock markets (${ciScaled(dc!.ci95)}, pre-registered sensitivity)` : '';
  let sentence: string;
  let lede: string;
  if (o === 'contradicted') {
    sentence = 'Personas did add diversity over a plain prompt.';
    lede = `Pre-registered verdict for H2: <strong class="outcome">contradicted</strong>. We had predicted that personas would add no more than ${mText} over the same request with no persona. They added ${diffText(d)} on the test tapes (${ciScaled(v!.ci95 ?? d?.ci95)})${closed}. ${bonf}`;
  } else {
    const head = verdictLine('H2', o, v!.ci95 ?? d?.ci95).replace(/\.$/, '') + (smallPositive ? ', a small positive difference, below the margin.' : '.');
    const rule = `The test has a margin: supported if persona bots are not more diverse than plain-prompt bots by more than ${mText}, contradicted if personas add at least that much, inconclusive if the data cannot tell.`;
    const nums = `Persona minus plain: ${diffText(d)} minds per bot on the test tapes${closed}.`;
    lede = `${head} ${rule} ${nums} ${bonf}`;
    if (o === 'inconclusive') sentence = 'Inconclusive in this simulator: the data cannot tell whether personas buy meaningful diversity over a plain prompt.';
    else if (smallPositive) sentence = 'Personas bought a little diversity over a plain prompt, less than the pre-registered margin.';
    else if (v!.direction === 'P less diverse than N') sentence = 'Personas made the bots less varied than a plain prompt did.';
    else sentence = 'Personas did not buy meaningful diversity: persona bots were no more varied than bots from a plain prompt.';
  }
  return { status: STATUS[o], outcome: o, sentence, lede };
}

/** Share of the P − C largest-gap difference that disappears when the top leave-one-out bot is removed. */
export function looShare(e2: E2 | null): { bot: string; share: number; without: Diff } | null {
  const all = looBots(e2);
  return all.length ? all[0] : null;
}

/** Every persona bot whose removal moves P − C (largest gap) by more than half of the full effect,
 *  largest move first (critique round 2, MUST-2). Read from e2.json robustness.leave_one_out_P. */
export function looBots(e2: E2 | null, threshold = 0.5): { bot: string; share: number; without: Diff }[] {
  const r = e2?.robustness;
  const asRun = e2?.comparisons?.['P-C']?.max_dev?.point;
  const loo = { ...(r?.leave_one_out_top?.P ?? {}), ...(r?.leave_one_out_P ?? {}) };
  if (!isNum(asRun) || asRun === 0) return [];
  return Object.entries(loo)
    .filter(([, v]) => isNum(v?.P_minus_C_max?.point))
    .map(([bot, v]) => ({ bot, share: 1 - v.P_minus_C_max!.point! / asRun, without: v.P_minus_C_max! }))
    .filter((d) => d.share > threshold)
    .sort((a, b) => b.share - a.share);
}

/** "removing SPQ erases the difference; removing RTQ or PGX halves it", from the leave-one-out data, or null.
 *  A bot "erases" the difference only when the 95% CI of P − C without it includes 0. */
export function looTiers(e2: E2 | null, badgeOf: (id: string) => string): string | null {
  const movers = looBots(e2);
  if (!movers.length) return null;
  const ci = (m: { without: Diff }): CI | null => (isCI(m.without.ci95) ? m.without.ci95 : null);
  const erase = movers.filter((m) => {
    const c = ci(m);
    return c !== null && c[0] <= 0 && c[1] >= 0;
  });
  const rest = movers.filter((m) => !erase.includes(m));
  const parts: string[] = [];
  if (erase.length) parts.push(`removing ${orList(erase.map((m) => badgeOf(m.bot)))} erases the difference`);
  if (rest.length) {
    const lo = Math.min(...rest.map((m) => m.share));
    const hi = Math.max(...rest.map((m) => m.share));
    const how =
      lo >= 0.4 && hi <= 0.6
        ? 'halves it'
        : Math.round(lo * 100) === Math.round(hi * 100)
          ? `cuts it by about ${Math.round(lo * 100)}%`
          : `cuts it by ${Math.round(lo * 100)}% to ${Math.round(hi * 100)}%`;
    parts.push(`removing ${orList(rest.map((m) => badgeOf(m.bot)))} ${how}`);
  }
  return parts.join('; ');
}

/** True when the exploratory subset analysis says the persona advantage does not hold among active bots
 *  (at the highest activity threshold, at least 2.5% of size-matched classic subsets score as high). */
export function rareTradersCarry(e1: E1 | null): boolean {
  const th = e1?.subsets?.thresholds;
  if (!th) return false;
  const keys = Object.keys(th).sort((a, b) => Number(a) - Number(b));
  const frac = th[keys[keys.length - 1]]?.C_frac_subsets_at_or_above_P;
  return isNum(frac) && frac >= 0.025;
}

/** "SPQ", "SPQ or RTQ", "SPQ, RTQ or GLZ". */
export function orList(xs: string[]): string {
  if (xs.length <= 1) return xs.join('');
  return `${xs.slice(0, -1).join(', ')} or ${xs[xs.length - 1]}`;
}
export function andList(xs: string[]): string {
  if (xs.length <= 1) return xs.join('');
  return `${xs.slice(0, -1).join(', ')} and ${xs[xs.length - 1]}`;
}

/** Heading and lede for H3 + H3b (co-primary), chosen by the H3_summary label. */
export function h3PairCopy(e2: E2 | null, badgeOf: (id: string) => string): { sentence: string; lede: string; status: ResultCopy['status'] } {
  const s = h3Summary(e2);
  if (s === null) return { sentence: 'After the same sell shock, is the price gap larger in persona-bot markets?', lede: '', status: 'missing' };
  // Qualifier from the leave-one-out data (iteration 5b, skeptic phase 13 M2): two tiers. "Erases" only for a
  // bot whose without-CI includes 0; the others "halve" it (40-60% removed) or "cut it by about X%".
  // Iteration 7 (critique round 4, SHOULD-7): the heading names only the bots whose removal erases the
  // difference (CI without them includes 0); the halving tier stays in the paragraph and the badge rows.
  const erasers = looBots(e2).filter((m) => isCI(m.without.ci95) && m.without.ci95[0] <= 0 && m.without.ci95[1] >= 0);
  const tiers = looTiers(e2, badgeOf);
  const qual = erasers.length
    ? `; in an exploratory re-run without ${orList(erasers.map((m) => badgeOf(m.bot)))} the difference disappears`
    : tiers
      ? `; in an exploratory re-run, ${tiers.replace(/; /g, ' and ')}`
      : '';
  // One bot and a simulator weakness: printed only when exactly one bot's removal erases the difference AND that bot
  // owned the best bid at the peak in more than half of the persona markets (e2.json peak_owners_P, exploratory).
  const po = e2!.peak_owners_P;
  const owners = Object.entries(po?.main_best_bid_owner_at_peak ?? {}).sort(([, a], [, b]) => (b.seeds ?? 0) - (a.seeds ?? 0));
  const [topId, top] = owners[0] ?? [];
  const driver =
    erasers.length === 1 && topId === erasers[0].bot && isNum(top?.seeds) && isNum(po?.n_seeds) && top!.seeds! > po!.n_seeds! / 2
      ? { badge: badgeOf(topId!), seeds: top!.seeds!, n: po!.n_seeds!, run: po?.run_id }
      : null;
  const oneBot = driver && s !== 'supported on neither'
    ? `After the same sell shock, persona-bot markets showed a larger price gap (pre-registered: ${s}), driven by one bot, ${driver.badge}, and a weakness of this simulator.`
    : null;
  const sentence = oneBot ?? {
    'supported on both': `After the same sell shock, persona-bot markets showed a larger price gap on both pre-registered measures${qual}.`,
    'supported on one (H3)': `After the same sell shock, persona-bot markets showed a larger largest gap, but not a larger gap attributable to the shock${qual}.`,
    'supported on one (H3b)': `After the same sell shock, persona-bot markets showed a larger gap attributable to the shock, but not a larger largest gap${qual}.`,
    'supported on neither': 'After the same sell shock, no difference in the price gap was detected between persona-bot and classic-design markets.',
  }[s];
  const pc = e2!.comparisons?.['P-C'];
  const P = e2!.pools?.P;
  const C = e2!.pools?.C;
  const v3 = e2!.verdicts?.H3;
  const v3b = e2!.verdicts?.H3b;
  const surv =
    s === 'supported on both' && v3?.supported_bonferroni === true && v3b?.supported_bonferroni === true
      ? ` Both survive the Bonferroni adjustment for ${BONF.tests}.`
      : s !== 'supported on neither' && typeof v3?.supported_bonferroni === 'boolean'
        ? ` After the Bonferroni adjustment for ${BONF.tests}, H3 ${v3.supported_bonferroni ? 'survives' : 'does not survive'}${typeof v3b?.supported_bonferroni === 'boolean' ? ` and H3b ${v3b.supported_bonferroni ? 'survives' : 'does not survive'}` : ''}.`
        : '';
  const lede =
    `Pre-registered summary for H3 and H3b: <strong class="outcome">${esc(s)}</strong> (H3 <strong class="outcome">${esc(v3?.outcome ?? 'n/a')}</strong>, H3b <strong class="outcome">${esc(v3b?.outcome ?? 'n/a')}</strong>). ` +
    `Mean largest gap between price and fundamental value after the shock: persona-bot markets ${pct(P?.max_dev_mean, 2)}, classic-design markets ${pct(C?.max_dev_mean, 2)}. ` +
    `Persona minus classic: ${diffText(pc?.max_dev, 100, ' points')} on the largest gap (H3, ${ciScaled(v3?.ci95 ?? pc?.max_dev?.ci95, 100)}) and ${diffText(pc?.excess_max_dev, 100, ' points')} on the excess over the same seed without the shock (H3b, ${ciScaled(v3b?.ci95 ?? pc?.excess_max_dev?.ci95, 100)}).${surv}` +
    (oneBot && driver
      ? ` Exploratory: once the shock emptied the bid side, ${esc(driver.badge)}’s deep bids became the best bid, and the quoted midpoint fell halfway to that one order; this simulator has no price band or reference price to stop it. ${esc(driver.badge)} owned the best bid at the peak in ${driver.seeds} of ${driver.n} persona markets${driver.run ? ` (run ${rid(driver.run)})` : ''}, and without it the difference disappears.`
      : '');
  return { sentence, lede, status: STATUS[v3?.outcome ?? ''] ?? 'supported' };
}

export const POOL_NAME: Record<string, string> = {
  P: 'Persona bots',
  N: 'Plain-prompt bots',
  C: 'Classic designs',
  none: 'No active bots',
};

/** Part 2's data date in the footer (critique v2-2, fix 8): #v2 and the scanner fill it from v2.json generated_at.
 *  Once filled it stays, and it is true on every route. */
export function footDate(iso?: string): void {
  const el = document.querySelector<HTMLElement>('#foot .foot-v2');
  const d = dateOnly(iso);
  if (el && d) el.textContent = `; part 2’s data on ${d}`;
}
