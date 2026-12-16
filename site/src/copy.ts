// Every sentence that states a result is composed here from site/data/*.json.
// Nothing in this file contains a result number; numbers arrive as arguments.

import { isCI, isNum, type CI, type Diff, type E1, type E2, type Meta, type Verdict } from './data';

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

type Direction = 'above' | 'below' | 'spans';
export function direction(ci: CI | undefined): Direction | null {
  if (!isCI(ci)) return null;
  if (ci[0] > 0) return 'above';
  if (ci[1] < 0) return 'below';
  return 'spans';
}

// ---------------------------------------------------------------- hero

export interface Headline {
  h1: string; // plain text
  dek: string; // html
}

export function heroHeadline(nPersonas: number | null, e1: E1 | null, meta: Meta | null): Headline {
  const n = nPersonas ?? null;
  const N = n ? `${cap1(words(n))} trader personas` : 'Trader personas';
  const by = modelPhrase(meta);
  const P = e1?.pools?.P;
  const C = e1?.pools?.C;
  const v1 = e1?.verdicts?.H1;
  const d1 = direction(e1?.diffs?.['C-P']?.ci95 ?? v1?.ci95);

  if (!e1 || !isNum(P?.neff) || d1 === null) {
    return {
      h1: `${N}, one model. How many minds?`,
      dek: `We gave ${n ? words(n) : ''} invented trader personas to the same AI model and asked it, in separate sessions, for each one's trading bot. How many independent minds those bots add up to in this simulator is not measured yet: experiment E1 has not written its results.`.replace('  ', ' '),
    };
  }

  const nC = C?.n_bots ?? C?.n_included;
  const NC = isNum(nC) ? words(nC) : 'the same number of';
  const neffP = P!.neff!;
  const ciP = isCI(P?.neff_ci95) ? ` (${ciText(P!.neff_ci95!, 1)})` : '';
  const cPart = isNum(C?.neff)
    ? `${cap1(NC)} classic, hand-designed strategies run on the same market tapes behave like ${about(C!.neff!)} (${fmt(C!.neff!, 1)}).`
    : 'The comparison pool of classic strategies is not available yet.';

  let h1: string;
  let first: string;
  if (d1 === 'above' && v1?.supported !== false) {
    h1 = `${N}, ${about(neffP)} independent ${Math.round(neffP) === 1 ? 'mind' : 'minds'}.`;
    first = `In this simulator, ${by} for ${words(n ?? 0)} different personas behave like ${fmt(neffP, 1)} independent traders${ciP}.`;
  } else if (d1 === 'spans') {
    h1 = `${n ? cap1(words(n)) : 'The'} AI-written traders were no less independent than ${NC} classic strategies.`;
    first = `In this simulator, ${by} behave like ${about(neffP)} independent traders (${fmt(neffP, 1)}${ciP ? `, ${ciP.slice(2, -1)}` : ''}). No difference from classic designs was detected.`;
  } else {
    h1 = `${n ? cap1(words(n)) : 'The'} AI-written traders were more independent than ${NC} classic strategies.`;
    first = `In this simulator, ${by} behave like ${about(neffP)} independent traders (${fmt(neffP, 1)}${ciP ? `, ${ciP.slice(2, -1)}` : ''}).`;
  }

  return { h1, dek: `${first} ${cPart} ${h2Clause(e1.verdicts?.H2, e1.diffs?.['P-N'])}` };
}

function h2Clause(v: Verdict | undefined, d: Diff | undefined): string {
  const dir = direction(d?.ci95 ?? v?.ci95);
  if (!v || dir === null) return 'Whether the personas added any diversity over a plain prompt is not measured yet.';
  if (v.personas_add_diversity === true || dir === 'above')
    return 'Bots from a plain prompt with no persona were less varied, so the personas did add some diversity.';
  return 'A plain prompt with no persona gave bots just as varied: the personas added no detectable diversity.';
}

// ---------------------------------------------------------------- results

export interface ResultCopy {
  sentence: string; // h3, plain text
  lede: string; // html
  status: 'supported' | 'null' | 'reverse' | 'missing';
}

export function h1Copy(e1: E1 | null): ResultCopy {
  const d = e1?.diffs?.['C-P'];
  const ci = d?.ci95 ?? e1?.verdicts?.H1?.ci95;
  const dir = direction(ci);
  if (!e1 || dir === null) {
    return { status: 'missing', sentence: 'Are persona bots less independent than classic strategy designs?', lede: '' };
  }
  const P = e1.pools?.P;
  const C = e1.pools?.C;
  const nums = `Minds per bot: persona bots ${fmt(P?.neff_norm)}, classic designs ${fmt(C?.neff_norm)}. Difference (classic minus persona) ${isNum(d?.point) ? signed(d!.point!) : 'n/a'}, ${ciText(ci!)}.`;
  if (dir === 'above')
    return {
      status: 'supported',
      sentence: 'Persona bots behaved less independently than classic strategy designs.',
      lede: `${nums} The interval lies entirely above zero, which is the pre-registered test for H1.`,
    };
  if (dir === 'spans')
    return {
      status: 'null',
      sentence: 'No effect detected in this simulator: persona bots were not measurably less independent than classic designs.',
      lede: `${nums} The interval includes zero, so H1 is not supported.`,
    };
  return {
    status: 'reverse',
    sentence: 'Persona bots were more independent than classic strategy designs, the opposite of H1.',
    lede: `${nums} The interval lies entirely below zero.`,
  };
}

export function h2Copy(e1: E1 | null): ResultCopy {
  const d = e1?.diffs?.['P-N'];
  const v = e1?.verdicts?.H2;
  const ci = d?.ci95 ?? v?.ci95;
  const dir = direction(ci);
  if (!e1 || dir === null) {
    return { status: 'missing', sentence: 'Do personas buy diversity over a plain prompt?', lede: '' };
  }
  const P = e1.pools?.P;
  const N = e1.pools?.N;
  const nums = `Minds per bot: persona bots ${fmt(P?.neff_norm)}, plain-prompt bots ${fmt(N?.neff_norm)}. Difference (persona minus plain) ${isNum(d?.point) ? signed(d!.point!) : 'n/a'}, ${ciText(ci!)}.`;
  if (v?.personas_add_diversity === true || dir === 'above')
    return {
      status: 'reverse',
      sentence: 'Personas did buy some diversity: persona bots were more varied than plain-prompt bots.',
      lede: `${nums} The interval lies above zero, so H2 ("personas don't buy diversity") is not supported. That is a finding too.`,
    };
  return {
    status: 'supported',
    sentence:
      dir === 'spans'
        ? 'Personas did not buy detectable diversity: persona bots were no more varied than bots from a plain prompt.'
        : 'Personas made the bots less varied than a plain prompt did.',
    lede: `${nums} The interval ${dir === 'spans' ? 'includes zero' : 'lies below zero'}, which is the pre-registered support rule for H2.`,
  };
}

export function h3Copy(e2: E2 | null): ResultCopy {
  const d = e2?.comparisons?.['P-C']?.max_dev;
  const ci = d?.ci95 ?? e2?.verdicts?.H3?.ci95;
  const dir = direction(ci);
  if (!e2 || dir === null) {
    return { status: 'missing', sentence: 'Does a market of persona bots crash harder?', lede: '' };
  }
  const P = e2.pools?.P;
  const C = e2.pools?.C;
  const nums = `Median largest gap between price and fundamental value after the shock: persona-bot markets ${pct(P?.max_dev_median, 2)}, classic-design markets ${pct(C?.max_dev_median, 2)}. Difference (persona minus classic) ${isNum(d?.point) ? signed(d!.point! * 100, 2) + ' points' : 'n/a'}, ${ciText([ci![0] * 100, ci![1] * 100], 2, ' pts')}.`;
  if (dir === 'above')
    return {
      status: 'supported',
      sentence: 'After the same sell shock, markets of persona bots moved further from fundamental value than markets of classic designs.',
      lede: `${nums} The interval lies entirely above zero, the pre-registered test for H3.`,
    };
  if (dir === 'spans')
    return {
      status: 'null',
      sentence: 'No effect detected in this simulator: persona-bot markets did not crash measurably harder than classic-design markets.',
      lede: `${nums} The interval includes zero, so H3 is not supported.`,
    };
  return {
    status: 'reverse',
    sentence: 'Persona-bot markets moved less far from fundamental value than classic-design markets, the opposite of H3.',
    lede: `${nums} The interval lies entirely below zero.`,
  };
}

export const POOL_NAME: Record<string, string> = {
  P: 'Persona bots',
  N: 'Plain-prompt bots',
  C: 'Classic designs',
  none: 'No active bots',
};
