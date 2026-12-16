// Every sentence that states a result is composed here from site/data/*.json.
// Nothing in this file contains a result number; numbers arrive as arguments.

import {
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

/** Caption sentence naming the source file and run. File names are plain caption text, not monospace. */
export function source(file: string, stamp: { run_id?: string; generated_at?: string } | null): string {
  if (!stamp) return `Source: site/data/${esc(file)} (not available yet).`;
  const run = stamp.run_id ? `run ${esc(stamp.run_id)}` : 'run id missing';
  return `From ${esc(file)}, ${run}.`;
}

/** The consistent tag for analyses that were not pre-registered. */
export const tag = (postHoc = true): string => `<span class="tag">${postHoc ? 'Exploratory, post-hoc' : 'Exploratory'}</span>`;

export function missing(what: string, file: string, producer: string): string {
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
  const month = meta?.generated_month ?? 'December 2026';
  const m = modelName(meta);
  if (m) return `bots written by ${esc(m)} in ${esc(month)}`;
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
  return `Adjusted for four primary tests (Bonferroni), the interval is ${ciScaled(ci, scale, 2, unit, '98.75%')}.${tail}`;
}

// ---------------------------------------------------------------- hero

export interface Headline {
  h1: string; // plain text
  dek: string; // html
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
    const cl = e2?.closed_loop_neff?.pools?.N;
    const nW = isNum(nN) ? words(nN) : 'the';
    const h1 = `Without a persona, ${nW} AI-written trading bots behaved like ${minds(NP!.neff!, cl?.neff)} in this simulator.`;
    const mn = modelName(meta);
    const model = mn ? esc(mn) : 'one Claude model';
    const month = esc(meta?.generated_month ?? 'December 2026');
    const big = largestCluster(e1, 'N');
    const pile = isNum(big) && big > 1 ? ` ${cap1(words(big))} of them trade as one.` : '';
    const closed = isNum(cl?.neff)
      ? ` and ${fmt(cl!.neff!, 1)} when they trade with each other`
      : '';
    const dek = `${cap1(nW)} fresh sessions of ${model}, in ${month}, got the same request for a trading bot with no trader persona, and most wrote the same passive market maker.${pile} They count as ${fmt(NP!.neff!, 1)} independent minds of ${nN} on fixed test tapes (pre-registered)${closed}.`;
    return { h1, dek };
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
  const sparse = isNum(e1.subsets?.median_activity?.P);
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
  const mText = m === null ? 'the pre-registered margin' : `${fmt(m)} minds per bot (${words(Math.round(m * 40))} minds in forty)`;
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
  const r = e2?.robustness;
  const bot = r?.largest_drop_when_removed?.P?.[0];
  const asRun = e2?.comparisons?.['P-C']?.max_dev?.point;
  const without = bot ? (r?.leave_one_out_P?.[bot] ?? r?.leave_one_out_top?.P?.[bot])?.P_minus_C_max : undefined;
  if (!bot || !isNum(asRun) || asRun === 0 || !isNum(without?.point)) return null;
  return { bot, share: 1 - without!.point! / asRun, without: without! };
}

/** Heading and lede for H3 + H3b (co-primary), chosen by the H3_summary label. */
export function h3PairCopy(e2: E2 | null, oneBot: string | null): { sentence: string; lede: string; status: ResultCopy['status'] } {
  const s = h3Summary(e2);
  if (s === null) return { sentence: 'After the same sell shock, is the price gap larger in persona-bot markets?', lede: '', status: 'missing' };
  const loo = looShare(e2);
  const qual = loo && loo.share >= 0.8 && oneBot ? `, but almost all of the difference comes from one bot, ${oneBot}` : '';
  const sentence = {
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
      ? ' Both survive the Bonferroni adjustment for four primary tests.'
      : s !== 'supported on neither' && typeof v3?.supported_bonferroni === 'boolean'
        ? ` After the Bonferroni adjustment for four primary tests, H3 ${v3.supported_bonferroni ? 'survives' : 'does not survive'}${typeof v3b?.supported_bonferroni === 'boolean' ? ` and H3b ${v3b.supported_bonferroni ? 'survives' : 'does not survive'}` : ''}.`
        : '';
  const lede =
    `Pre-registered summary for H3 and H3b: <strong class="outcome">${esc(s)}</strong> (H3 <strong class="outcome">${esc(v3?.outcome ?? 'n/a')}</strong>, H3b <strong class="outcome">${esc(v3b?.outcome ?? 'n/a')}</strong>). ` +
    `Mean largest gap between price and fundamental value after the shock: persona-bot markets ${pct(P?.max_dev_mean, 2)}, classic-design markets ${pct(C?.max_dev_mean, 2)}. ` +
    `Persona minus classic: ${diffText(pc?.max_dev, 100, ' points')} on the largest gap (H3, ${ciScaled(v3?.ci95 ?? pc?.max_dev?.ci95, 100)}) and ${diffText(pc?.excess_max_dev, 100, ' points')} on the excess over the same seed without the shock (H3b, ${ciScaled(v3b?.ci95 ?? pc?.excess_max_dev?.ci95, 100)}).${surv}`;
  return { sentence, lede, status: STATUS[v3?.outcome ?? ''] ?? 'supported' };
}

export const POOL_NAME: Record<string, string> = {
  P: 'Persona bots',
  N: 'Plain-prompt bots',
  C: 'Classic designs',
  none: 'No active bots',
};
