// Market mixer (Phase 9, exploratory; run mixer-twin): forty-bot markets in which a share of the bots is
// AI-written (persona or plain-prompt pool) and the rest are classic designs.
// Iteration 6 (critique round 3, MUST-1; this round's Phase 10 removal): the mixer left the story page
// for its own route, #mixer, loaded on demand. One chart (median largest gap, runaway runs marked in
// neutral ink, not the crash colour), three sentences. The recovery chart, which no sentence used, is gone.
// Every number is read from mixer.json (and, for the A1 runaways, stretch.json).

import { scaleLinear } from 'd3-scale';
import { botHref } from './badge';
import { dataLink, esc, fmt, notLoadedNote, pct, tagEnd, words, rid } from './copy';
import { didNotLoad, isNum, load, type E2, type Mixer, type MixerCell, type Persona } from './data';
import type { Stretch } from './stretch';

type AIPool = 'P' | 'N';
const POOL_WORD: Record<AIPool, string> = { P: 'persona bots', N: 'plain-prompt bots' };

const num = (c: MixerCell, k: string): number | null => (isNum(c[k]) ? (c[k] as number) : null);
const median = (c: MixerCell | undefined): number | null => {
  const v = c?.max as { median?: number } | undefined;
  return v && isNum(v.median) ? v.median : null;
};
/** Runs that ran away in a cell: before the shock (or in the no-shock twin) plus only after the shock. */
const runaways = (c: MixerCell): number | null => {
  const a = num(c, 'runaway');
  const b = num(c, 'shock_runaway');
  return a === null && b === null ? null : (a ?? 0) + (b ?? 0);
};

export interface MixerContext {
  personas: Persona[];
  e2: E2 | null;
}

function nav(): string {
  return `<nav class="ex-nav" aria-label="Mixer"><a href="#results-replicate">Back to the page</a><a href="#bots">All bots</a></nav>`;
}

export async function renderMixerPage(el: HTMLElement, ctx: MixerContext): Promise<void> {
  document.title = 'ONE MIND: market mixer (exploratory)';
  el.innerHTML = `${nav()}<p class="missing loading">Loading the mixer data.</p>`;
  const [mx, st] = await Promise.all([load<Mixer>('mixer'), load<Stretch>('stretch')]);
  const head = `<h1 tabindex="-1">What if part of a classic market were AI-written?${tagEnd()}</h1>`;
  const cells = (mx?.cells ?? []).filter((c) => (c.ai_pool === 'P' || c.ai_pool === 'N') && isNum(c.share));
  if (!mx || !cells.length) {
    el.innerHTML = `${nav()}<div class="ex-body mixer-page">${head}${!mx && didNotLoad('mixer') ? notLoadedNote('The market mixer', 'mixer.json') : '<p class="missing"><strong>Not available yet: the market mixer.</strong> This page fills in once scripts/mixer.py writes site/data/mixer.json.</p>'}</div>`;
    return;
  }

  const pools = (['P', 'N'] as const).filter((p) => cells.some((c) => c.ai_pool === p));
  const shares = [...new Set(cells.map((c) => Math.round(c.share * 1000) / 1000))].sort((a, b) => a - b);
  const nBots = isNum((mx as Record<string, unknown>).n_bots) ? ((mx as Record<string, unknown>).n_bots as number) : null;
  const sized = cells.find((c) => c.share > 0 && isNum(c.n_ai));
  const total = nBots ?? (sized ? Math.round(sized.n_ai! / sized.share) : null);
  const seedsRaw = (mx as Record<string, unknown>).seeds;
  const nSeeds = isNum(seedsRaw) ? seedsRaw : Array.isArray(seedsRaw) ? seedsRaw.length : cells.find((c) => isNum(c.n_seeds))?.n_seeds;
  const thr = isNum((mx as Record<string, unknown>).runaway_threshold) ? ((mx as Record<string, unknown>).runaway_threshold as number) : null;
  const badgeOf = (id: string): string => ctx.personas.find((p) => p.id === id)?.badge ?? id;
  const cellAt = (pool: AIPool, share: number): MixerCell | undefined => cells.find((c) => c.ai_pool === pool && Math.abs(c.share - share) < 1e-6);
  const pctS = (s: number): string => `${fmt(s * 100, 0)}%`;
  const line = (pool: AIPool): MixerCell[] => shares.map((s) => cellAt(pool, s)).filter((c): c is MixerCell => !!c);

  // ---- sentence 1: the setup
  const s1 = `${total ? cap(words(total)) : 'Small'}-bot markets in which ${shares.length > 1 ? `${pctS(shares[0])} to ${pctS(shares[shares.length - 1])}` : 'a share'} of the bots were AI-written and the rest classic designs, all hit by the same sell shock${isNum(nSeeds) ? `, ${nSeeds} seeds per mix` : ''}.`;

  // ---- sentence 2: the medians of both pools, and whether it is a smooth dose-response
  const parts2: string[] = [];
  let irregular = false;
  if (pools.includes('N')) {
    const ms = line('N').map(median);
    const a = ms[0];
    const b = ms[ms.length - 1];
    if (isNum(a) && isNum(b))
      parts2.push(`with plain-prompt bots the median largest gap ${b > a ? 'rose' : b < a ? 'fell' : 'stayed'} from ${pct(a, 1)} ${shares[0] === 0 ? 'with none' : `at ${pctS(shares[0])}`} to ${pct(b, 1)} ${shares[shares.length - 1] === 1 ? 'with all of them' : `at ${pctS(shares[shares.length - 1])}`}`);
  }
  if (pools.includes('P')) {
    const nMax = pools.includes('N') ? Math.max(...line('N').map(median).filter(isNum)) : null;
    const meds = line('P')
      .map((c) => ({ s: c.share, m: median(c) }))
      .filter((d): d is { s: number; m: number } => isNum(d.m));
    // "Flat" prefix: shares whose persona median stays inside the plain-prompt pool's whole range.
    let k = 0;
    while (isNum(nMax) && k < meds.length && meds[k].m <= nMax) k++;
    if (k > 0 && k < meds.length) {
      const h = meds.slice(0, k);
      const t = meds.slice(k);
      const rising = t.every((d, i) => i === 0 || d.m >= t[i - 1].m);
      const tMax = t.reduce((x, y) => (y.m > x.m ? y : x));
      irregular = !rising;
      parts2.push(
        `with persona bots it stayed between ${pct(Math.min(...h.map((d) => d.m)), 1)} and ${pct(Math.max(...h.map((d) => d.m)), 1)} up to ${pctS(h[h.length - 1].s)}, then ${rising ? 'rose' : 'moved irregularly'}, up to ${pct(tMax.m, 1)} at ${pctS(tMax.s)}`,
      );
    } else if (meds.length) {
      parts2.push(`with persona bots it ranged from ${pct(Math.min(...meds.map((d) => d.m)), 1)} to ${pct(Math.max(...meds.map((d) => d.m)), 1)}`);
    }
  }
  const s2 = parts2.length ? `${cap(parts2.join('; '))}${irregular ? ': in this simulator, not a smooth dose-response from AI share to the largest gap' : ''}.` : '';

  // ---- sentence 3: the runaways, SPQ and A1 reconciled in one sentence
  let s3 = '';
  let a1Src = '';
  if (pools.includes('P')) {
    const mixed = line('P').filter((c) => c.share > 0 && c.share < 1);
    const ran = mixed.reduce((s, c) => s + (runaways(c) ?? 0), 0);
    const runs = mixed.reduce((s, c) => s + (num(c, 'n_seeds') ?? 0), 0);
    if (ran > 0) {
      // A bot is named only if it was in every runaway run of every mixed cell (runaway_with_<id> keys).
      const ids = new Set<string>();
      for (const c of mixed) for (const key of Object.keys(c)) {
        const m = /^runaway_with_([A-Z]\d+)$/.exec(key);
        if (m) ids.add(m[1]);
      }
      const all = [...ids].filter((id) =>
        mixed.every((c) => num(c, `runaway_with_${id}`) === (num(c, 'runaway') ?? 0) && num(c, `shock_runaway_with_${id}`) === (num(c, 'shock_runaway') ?? 0)),
      );
      const bot = all.length === 1 ? `<a href="${botHref(`P/${all[0]}`)}">${esc(badgeOf(all[0]))}</a> (${esc(all[0])})` : '';
      // Iteration 7 (critique round 4, MUST-4): the two kinds of runaway are counted separately and compared
      // like with like. "Before or without" = runaway (before the shock, or in the same seed with no shock);
      // "only after" = shock_runaway. For the prompt-variant pool A1 the same split comes from stretch.json:
      // seeds_pre_or_twin_above, and seeds_max_above minus those.
      const pre = mixed.reduce((a, c) => a + (num(c, 'runaway') ?? 0), 0);
      const post = mixed.reduce((a, c) => a + (num(c, 'shock_runaway') ?? 0), 0);
      const rw = (st?.e2 as { pools?: Record<string, { runaway?: { seeds_pre_or_twin_above?: number[]; seeds_max_above?: number[] } }> } | undefined)?.pools?.A1?.runaway;
      const aPre = Array.isArray(rw?.seeds_pre_or_twin_above) ? rw!.seeds_pre_or_twin_above! : null;
      const aPost = Array.isArray(rw?.seeds_max_above) ? rw!.seeds_max_above!.filter((x) => !(aPre ?? []).includes(x)) : null;
      const nA1 = (aPre?.length ?? 0) + (aPost?.length ?? 0);
      const a1Label = st?.pool_labels?.A1;
      const of = isNum(ctx.e2?.n_seeds) ? ` of ${ctx.e2!.n_seeds}` : '';
      const left = thr !== null ? `left ${fmt(thr * 100, 0)}% of value` : 'ran far from value';
      const split = [pre ? `${pre} before the shock or in the same seed without it` : '', post ? `${post} only after the shock` : ''].filter(Boolean).join(', ');
      const sents3: string[] = [`In ${ran} of the ${runs} mixed persona runs the price ${left}${split ? `: ${split}` : ''}.`];
      if (bot) sents3.push(`All ${ran} contained ${bot}.`);
      if (bot && nA1 > 0 && aPre && aPost) {
        sents3.push(`A prompt-variant pool without ${esc(badgeOf(all[0]))}${a1Label ? ` (“${esc(a1Label)}”)` : ''} did the same in ${nA1}${of} markets (${aPre.length} and ${aPost.length}).`);
        a1Src = ` The prompt-variant counts are from ${dataLink('stretch.json')} (e2.pools.A1.runaway: seeds_pre_or_twin_above and seeds_max_above).`;
      }
      if (pre) sents3.push(`The runs that left before the shock or without it come from the simulated market maker following orders that rest far from the price (paper, section 5.7).`);
      s3 = sents3.join(' ');
    }
  }

  const nRunN = pools.includes('N') ? line('N').reduce((a, c) => a + (runaways(c) ?? 0), 0) : null;
  el.innerHTML = `${nav()}<div class="ex-body mixer-page">${head}
    <p class="ex-lede">${[s1, s2, s3].filter(Boolean).join(' ')}</p>
    <figure class="mixer-fig"><div class="mixer-charts" data-c="max"></div>
    <figcaption class="cap">Everything on this page is exploratory. Ink dots: persona bots in the mix; blue dots: plain-prompt bots. Median over all runs, runaway runs included${thr !== null ? `; a run ran away when the price left ${fmt(thr * 100, 0)}% of value` : ''}. A number above a mix counts its runaway runs with persona bots${nRunN === 0 ? '; no plain-prompt run ran away' : isNum(nRunN) ? `; plain-prompt runs that ran away: ${nRunN}` : ''}. None of it was pre-registered, and it does not replace the pre-registered results. From ${dataLink('mixer.json')}${mx.run_id ? `, run ${rid(mx.run_id)}` : ''}.${a1Src}</figcaption></figure>
  </div>`;

  if (!s2) {
    el.querySelector('.mixer-charts')!.innerHTML = `<p class="missing"><strong>Not available yet: the median largest gap per mix.</strong> This part fills in once scripts/mixer.py writes medians to site/data/mixer.json.</p>`;
    return;
  }

  const host = el.querySelector<HTMLElement>('[data-c="max"]')!;
  const draw = (): void => {
    const W = host.clientWidth || 600;
    const H = W < 500 ? 260 : 320;
    const anyFlag = cells.some((c) => (runaways(c) ?? 0) > 0);
    const m = { l: 44, r: 12, t: anyFlag ? 48 : 22, b: 36 };
    const vals = cells.map(median).filter(isNum);
    const x = scaleLinear().domain([0, 1]).range([m.l + 14, W - m.r - 8]);
    const y = scaleLinear().domain([0, Math.max(...vals)]).nice().range([H - m.b, m.t]);
    const tick = (v: number): string => `${fmt(v * 100, 0)}%`;
    const aria = `Median largest gap after the shock by share of AI-written bots. ${pools
      .map((p) => `${POOL_WORD[p]}: ${line(p).map((c) => { const v = median(c); const f = runaways(c); return isNum(v) ? `${pctS(c.share)} ${pct(v, 1)}${f ? ` (${f} ran away)` : ''}` : ''; }).filter(Boolean).join(', ')}`)
      .join('. ')}.`;
    let s = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="${esc(aria)}">`;
    s += `<text class="mix-title" x="0" y="14">Median largest gap after the shock</text>`;
    if (anyFlag) s += `<text x="0" y="${m.t - 12}">ran away</text>`;
    for (const t of y.ticks(3)) s += `<line class="grid" x1="${m.l}" x2="${W - m.r}" y1="${y(t)}" y2="${y(t)}"/><text x="${m.l - 6}" y="${y(t) + 4}" text-anchor="end">${esc(tick(t))}</text>`;
    const step = W < 420 ? 2 : 1;
    shares.forEach((sh, i) => {
      if (i % step === 0 || i === shares.length - 1) s += `<text x="${x(sh)}" y="${H - m.b + 18}" text-anchor="middle">${fmt(sh * 100, 0)}</text>`;
    });
    s += `<text x="${W - m.r}" y="${H - 2}" text-anchor="end">% of bots AI-written</text>`;
    s += `<line class="axis" x1="${m.l}" x2="${W - m.r}" y1="${H - m.b}" y2="${H - m.b}"/>`;
    // Runaway counts: neutral ink numbers in one row above the plot (iteration 6: no crash colour here).
    for (const sh of shares) {
      const c = cellAt('P', sh);
      const f = c ? runaways(c) : null;
      if (f) s += `<text class="runaway-n" x="${x(sh)}" y="${m.t - 12}" text-anchor="middle">${f}</text>`;
    }
    for (const p of [...pools].reverse()) {
      const filled = p === 'P';
      const dx = pools.length > 1 ? (p === 'P' ? -4 : 4) : 0;
      for (const c of line(p)) {
        const v = median(c);
        if (!isNum(v)) continue;
        const f = runaways(c);
        const n = isNum(c.n_seeds) ? ` of ${c.n_seeds}` : '';
        s += `<circle class="${filled ? 'pt' : 'pt plain'}" cx="${x(c.share) + dx}" cy="${y(v)}" r="4"><title>${esc(`${POOL_WORD[p]}, ${pctS(c.share)}: median ${pct(v, 1)}${f ? `; ${f}${n} runs ran away` : ''}`)}</title></circle>`;
      }
    }
    host.innerHTML = `${s}</svg>`;
  };
  draw();
  let lastW = host.clientWidth;
  const ro = new ResizeObserver(() => {
    if (!host.isConnected) return ro.disconnect();
    if (host.clientWidth === lastW) return;
    lastW = host.clientWidth;
    draw();
  });
  ro.observe(host);
}

const cap = (s: string): string => s.charAt(0).toUpperCase() + s.slice(1);
