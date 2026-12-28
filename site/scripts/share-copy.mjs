// Share copy (og:title, og:description, the share image's headline), computed from site/data at build time.
// Same rule as heroHeadline in src/copy.ts: the short headline is used only when the plain-prompt pool's
// pre-registered 95% CI rounds to the same whole number as its N_eff; otherwise a longer, hedged form.
// Returns null when e1.json has no plain-prompt result (no headline before data).
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const WORDS = ['zero', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten', 'eleven', 'twelve', 'thirteen', 'fourteen', 'fifteen', 'sixteen', 'seventeen', 'eighteen', 'nineteen', 'twenty'];
const TENS = ['', '', 'twenty', 'thirty', 'forty', 'fifty', 'sixty', 'seventy', 'eighty', 'ninety'];
export const words = (n) => (!Number.isInteger(n) || n < 0 || n > 99 ? String(n) : n <= 20 ? WORDS[n] : n % 10 ? `${TENS[Math.floor(n / 10)]}-${WORDS[n % 10]}` : TENS[n / 10]);

export function readData(dataDir) {
  const read = (f) => {
    try {
      return JSON.parse(readFileSync(resolve(dataDir, f), 'utf8'));
    } catch {
      return null;
    }
  };
  return { personas: read('personas.json')?.personas ?? [], e1: read('e1.json'), e2: read('e2.json'), meta: read('meta.json') };
}

export function modelOf(meta) {
  const one = (m) => (typeof m === 'string' && m ? m : Array.isArray(m) && m.length === 1 ? m[0] : null);
  return one(meta?.models_by_pool?.N) ?? one(meta?.model);
}

// Same gate as the persona title in src/hero.ts: the median persona bot changed position in at most a tenth of the
// stretches, and the subset analysis says rare traders carry the spread (rareTradersCarry in src/copy.ts).
export function personasRarelyTrade(e1) {
  const med = e1?.subsets?.median_activity?.P;
  const th = e1?.subsets?.thresholds ?? {};
  const keys = Object.keys(th).sort((a, b) => Number(a) - Number(b));
  const frac = th[keys[keys.length - 1]]?.C_frac_subsets_at_or_above_P;
  return Number.isFinite(med) && med <= 0.1 && Number.isFinite(frac) && frac >= 0.025;
}

export function shareCopy({ e1, e2, meta }) {
  const N = e1?.pools?.N;
  if (!Number.isFinite(N?.neff) || !Number.isFinite(N?.n_bots)) return null;
  const r = Math.round(N.neff);
  const ci = N.neff_ci95;
  const tight = Array.isArray(ci) && ci.length === 2 && Math.round(ci[0]) === r && Math.round(ci[1]) === r && N.n_included === N.n_bots;
  let headline;
  if (tight) headline = `Ask Claude for a trading bot ${words(N.n_bots)} times. You get about ${words(r)}.`;
  else {
    const cl = e2?.closed_loop_neff?.pools?.N?.neff;
    const b = Number.isFinite(cl) ? Math.round(cl) : r;
    const [lo, hi] = r <= b ? [r, b] : [b, r];
    headline = `Without a persona, ${words(N.n_bots)} AI-written trading bots behaved like ${lo === hi ? `about ${words(lo)}` : `${words(lo)} to ${words(hi)}`} minds in this simulator.`;
  }
  const model = modelOf(meta);
  const month = meta?.generated_month;
  const by = model ? `bots written by ${model}${month ? ` in ${month}` : ''}` : 'AI-written bots';
  const description = `In this simulator, ${by} from one plain request behave like ${N.neff.toFixed(1)} independent minds out of ${N.n_bots}. A pre-registered study; every number is traceable to saved results.`;
  const sizes = new Map();
  for (const p of e1?.points ?? []) if (p.pool === 'N' && Number.isFinite(p.cluster)) sizes.set(p.cluster, (sizes.get(p.cluster) ?? 0) + 1);
  const st = [...sizes.values()].sort((a, b) => b - a);
  const rare = personasRarelyTrade(e1);
  const alt = `${headline} Left, ${words(N.n_bots)} grey badges for the bots written from one plain request, standing in ${words(st.length)} stacks of bots that trade alike (${st.join(', ')}); right, the persona badges, mostly standing alone${rare ? '; most persona bots rarely trade' : ''}.`;
  return { headline, description, alt, tight, model, month, rare };
}
