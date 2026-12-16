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

/** Caption sentence naming the source file and run. */
export function source(file: string, stamp: { run_id?: string; generated_at?: string } | null): string {
  if (!stamp) return `Source: <code>site/data/${esc(file)}</code> (not available yet).`;
  const run = stamp.run_id ? `run ${esc(stamp.run_id)}` : 'run id missing';
  const when = dateOnly(stamp.generated_at);
  return `From <code>${esc(file)}</code>, ${run}${when ? `, generated ${esc(when)}` : ''}.`;
}

export function missing(what: string, file: string, producer: string): string {
  return `<p class="missing"><strong>Not available yet: ${esc(what.charAt(0).toLowerCase() + what.slice(1))}.</strong> This part fills in once ${esc(producer)} writes <code>site/data/${esc(file)}</code>. Nothing on this page is filled in by hand.</p>`;
}

export function modelPhrase(meta: Meta | null): string {
  const month = meta?.generated_month ?? 'December 2026';
  if (meta?.model) return `bots written by ${esc(meta.model)} in ${esc(month)}`;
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
  const plainCollapsed =
    o2 === 'contradicted' && e1.verdicts?.H2?.direction !== 'P less diverse than N' && isNum(NP?.neff) && isNum(P?.n_included);
  if (plainCollapsed) {
    const nN = NP!.n_included ?? NP!.n_bots;
    const r = Math.round(NP!.neff!);
    const h1 = `Without a persona, ${isNum(nN) ? words(nN) : 'the'} AI-written trading bots behaved like ${about(NP!.neff!)} ${r === 1 ? 'mind' : 'minds'}.`;
    const vsC = isNum(C?.neff)
      ? {
          opposite: `, more than ${NC} classic hand-built strategies (${fmt(C!.neff!, 1)}). We had pre-registered the opposite.`,
          supported: `, fewer than ${NC} classic hand-built strategies (${fmt(C!.neff!, 1)}), as pre-registered.`,
          'no difference detected': `; ${NC} classic hand-built strategies scored ${fmt(C!.neff!, 1)}, and no difference per bot was detected.`,
        }[o1]
      : '.';
    const s3 = h3Summary(e2);
    const crash = s3
      ? {
          'supported on both': ' Markets full of persona bots also fell further from fair value after the same sell shock.',
          'supported on one (H3)': ' After the same sell shock, persona-bot markets fell further on one of the two pre-registered measures.',
          'supported on one (H3b)': ' After the same sell shock, persona-bot markets fell further on one of the two pre-registered measures.',
          'supported on neither': ' After the same sell shock, markets of persona bots did not fall measurably further.',
        }[s3]
      : '';
    const dek = `In this simulator, bots written for ${n ? words(n) : 'the'} different personas spread out: the ${P!.n_included} that traded behaved like ${fmt(neffP, 1)} independent minds${vsC}${crash}`;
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
  const nums = `Minds per bot: persona bots ${fmt(P?.neff_norm)}, classic designs ${fmt(C?.neff_norm)}; difference (classic minus persona) ${diffText(d)}.`;
  const bonf = bonferroni(o, v!.ci_bonferroni ?? d?.ci_bonferroni, v!.supported_bonferroni);
  const sentence = {
    supported: 'Persona bots behaved less independently than classic strategy designs.',
    'no difference detected': 'No difference detected in this simulator: persona bots were not measurably less independent than classic designs.',
    opposite: 'Persona bots were more independent than classic strategy designs, the opposite of H1.',
  }[o];
  return { status: STATUS[o], outcome: o, sentence, lede: `${head} ${nums} ${bonf}` };
}

export function h2Copy(e1: E1 | null): ResultCopy {
  const v = e1?.verdicts?.H2;
  const o = h2Outcome(v);
  if (!e1 || o === null) {
    return { status: 'missing', sentence: 'Do personas buy diversity over a plain prompt?', lede: '' };
  }
  const d = e1.diffs?.['P-N'];
  const P = e1.pools?.P;
  const N = e1.pools?.N;
  const m = isNum(v!.margin) ? v!.margin! : null;
  const mText = m === null ? 'the pre-registered margin' : `${fmt(m)} minds per bot (${words(Math.round(m * 40))} minds in forty)`;
  const smallPositive = o === 'supported' && (v!.direction === 'P more diverse than N' || (isCI(v!.ci95) && v!.ci95[0] > 0));
  const head =
    verdictLine('H2', o, v!.ci95 ?? d?.ci95).replace(/\.$/, '') + (smallPositive ? ', a small positive difference, below the margin.' : '.');
  const rule = `This test has a margin: it is supported if persona bots are not more diverse than plain-prompt bots by more than ${mText}, contradicted if personas add at least that much, and inconclusive if the data cannot tell.`;
  const nums = `Minds per bot: persona bots ${fmt(P?.neff_norm)}, plain-prompt bots ${fmt(N?.neff_norm)}; difference (persona minus plain) ${diffText(d)}.`;
  const dir =
    v!.direction && o !== 'supported'
      ? ` Direction of the difference: ${esc(v!.direction === 'none detected' ? 'none detected (the interval includes zero)' : v!.direction.replace(/\bP\b/, 'persona bots').replace(/\bN$/, 'plain-prompt bots'))}.`
      : '';
  const bonf = bonferroni(o, v!.ci_bonferroni ?? d?.ci_bonferroni, v!.supported_bonferroni);
  let sentence: string;
  if (o === 'contradicted') sentence = 'Personas did buy diversity: persona bots were more varied than plain-prompt bots, by at least the pre-registered margin.';
  else if (o === 'inconclusive') sentence = 'Inconclusive in this simulator: the data cannot tell whether personas buy meaningful diversity over a plain prompt.';
  else if (smallPositive) sentence = 'Personas bought a little diversity over a plain prompt, less than the pre-registered margin.';
  else if (v!.direction === 'P less diverse than N') sentence = 'Personas made the bots less varied than a plain prompt did.';
  else sentence = 'Personas did not buy meaningful diversity: persona bots were no more varied than bots from a plain prompt.';
  return { status: STATUS[o], outcome: o, sentence, lede: `${head} ${rule} ${nums}${dir} ${bonf}` };
}

function crashCopy(e2: E2 | null, h: 'H3' | 'H3b'): ResultCopy {
  const v = e2?.verdicts?.[h];
  const o = directionalOutcome(v);
  const excess = h === 'H3b';
  if (!e2 || o === null) {
    return {
      status: 'missing',
      sentence: excess ? 'H3b: is the extra dislocation caused by the shock larger?' : 'H3: is the largest price gap after the shock larger?',
      lede: '',
    };
  }
  const d = e2.comparisons?.['P-C']?.[excess ? 'excess_max_dev' : 'max_dev'];
  const P = e2.pools?.P;
  const C = e2.pools?.C;
  const head = verdictLine(h, o, v!.ci95 ?? d?.ci95, 100, ' pts');
  const key = excess ? 'excess_max_dev_mean' : 'max_dev_mean';
  const nums = excess
    ? `Mean excess gap (shock run minus the same seed without the shock): persona-bot markets ${pct(P?.[key], 2)}, classic-design markets ${pct(C?.[key], 2)}; difference ${diffText(d, 100, ' points')}.`
    : `Mean largest gap between price and fundamental value after the shock: persona-bot markets ${pct(P?.[key], 2)}, classic-design markets ${pct(C?.[key], 2)}; difference ${diffText(d, 100, ' points')}.`;
  const bonf = bonferroni(o, v!.ci_bonferroni ?? d?.ci_bonferroni, v!.supported_bonferroni, 100, ' pts');
  const what = excess ? 'the dislocation attributable to the shock' : 'the largest gap from fundamental value';
  const sentence = {
    supported: `${h}: persona-bot markets showed a larger ${excess ? 'shock-attributable dislocation' : 'gap from fundamental value'} than classic-design markets.`,
    'no difference detected': `${h}: no difference detected in ${what}.`,
    opposite: `${h}: persona-bot markets showed a smaller ${excess ? 'shock-attributable dislocation' : 'gap from fundamental value'} than classic-design markets, the opposite of the hypothesis.`,
  }[o];
  return { status: STATUS[o], outcome: o, sentence, lede: `${head} ${nums} ${bonf}` };
}

export const h3Copy = (e2: E2 | null): ResultCopy => crashCopy(e2, 'H3');
export const h3bCopy = (e2: E2 | null): ResultCopy => crashCopy(e2, 'H3b');

/** Heading for the H3 + H3b pair, chosen by the H3_summary label. */
export function h3PairCopy(e2: E2 | null): { sentence: string; summary: string | null } {
  const s = h3Summary(e2);
  if (s === null) return { sentence: 'Does a market of persona bots crash harder?', summary: null };
  const sentence = {
    'supported on both': 'After the same sell shock, markets of persona bots crashed harder than markets of classic designs, on both pre-registered measures.',
    'supported on one (H3)': 'After the same sell shock, persona-bot markets moved further from fundamental value, but the extra move attributable to the shock was not measurably larger.',
    'supported on one (H3b)': 'After the same sell shock, the extra move attributable to the shock was larger in persona-bot markets, but the largest gap overall was not measurably larger.',
    'supported on neither': 'No effect detected in this simulator: persona-bot markets did not crash measurably harder than classic-design markets on either pre-registered measure.',
  }[s];
  return {
    sentence,
    summary: `H3 and H3b are co-primary and reported together. Pre-registered summary: <strong class="outcome">${esc(s)}</strong>.`,
  };
}

export const POOL_NAME: Record<string, string> = {
  P: 'Persona bots',
  N: 'Plain-prompt bots',
  C: 'Classic designs',
  none: 'No active bots',
};
