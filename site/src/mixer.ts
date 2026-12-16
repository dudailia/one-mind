// Market mixer (Phase 9, exploratory; run mixer-twin): forty-bot markets in which a share of the bots is
// AI-written (persona or plain-prompt pool) and the rest are classic designs. Iteration 5: a static figure.
// The means are dominated by a few runs in which the price ran away (up to thousands of times its value),
// so the gap chart plots the MEDIAN largest gap over all runs, marks every mix that had runaway runs with
// its count, and the recovery chart leaves the runaway runs out. Every number is read from mixer.json;
// main.ts loads this module only when that file exists. The slider, pool toggle and per-mix sentence of
// iteration 4 were removed (Phase 10 removal: both pools are on the charts at once).

import { scaleLinear } from 'd3-scale';
import { botHref } from './badge';
import { andList, dataLink, esc, fmt, pct, tagEnd, words } from './copy';
import { isCI, isNum, type CI, type Mixer, type MixerCell, type Persona } from './data';

type AIPool = 'P' | 'N';
const POOL_WORD: Record<AIPool, string> = { P: 'persona bots', N: 'plain-prompt bots' };

const num = (c: MixerCell, k: string): number | null => (isNum(c[k]) ? (c[k] as number) : null);
const stat = (c: MixerCell, k: string): { mean?: number; ci95?: CI; median?: number } | null => {
  const v = c[k];
  return v && typeof v === 'object' ? (v as { mean?: number; ci95?: CI; median?: number }) : null;
};
/** Runs that ran away in a cell: before the shock (or in the no-shock twin) plus only after the shock. */
const runaways = (c: MixerCell): number | null => {
  const a = num(c, 'runaway');
  const b = num(c, 'shock_runaway');
  return a === null && b === null ? null : (a ?? 0) + (b ?? 0);
};

/** Shock-independent runaways outside the mixer (stretch.json e2.pools.A1.runaway.seeds_pre_or_twin_above). */
export interface OtherRunaways {
  pool: string;
  label?: string;
  runs: number;
  of?: number;
}

export function renderMixer(host: HTMLElement, mx: Mixer, personas: Persona[], windowSteps?: number, other?: OtherRunaways | null): void {
  const cells = (mx.cells ?? []).filter((c) => (c.ai_pool === 'P' || c.ai_pool === 'N') && isNum(c.share));
  if (!cells.length) return;
  const pools = (['P', 'N'] as const).filter((p) => cells.some((c) => c.ai_pool === p));
  const shares = [...new Set(cells.map((c) => Math.round(c.share * 1000) / 1000))].sort((a, b) => a - b);
  const sized = cells.find((c) => c.share > 0 && isNum(c.n_ai));
  const total = sized ? Math.round(sized.n_ai! / sized.share) : null;
  const nSeeds = mx.seeds?.length ?? cells.find((c) => isNum(c.n_seeds))?.n_seeds;
  const thr = isNum((mx as Record<string, unknown>).runaway_threshold) ? ((mx as Record<string, unknown>).runaway_threshold as number) : null;
  const badgeOf = (id: string): string => personas.find((p) => p.id === id)?.badge ?? id;
  const cellAt = (pool: AIPool, share: number): MixerCell | undefined => cells.find((c) => c.ai_pool === pool && Math.abs(c.share - share) < 1e-6);
  const med = (c: MixerCell | undefined): number | null => (c && isNum(stat(c, 'max')?.median) ? stat(c, 'max')!.median! : null);
  const pctS = (s: number): string => `${fmt(s * 100, 0)}%`;

  // ---- the sentence, from the data
  const sents: string[] = [];
  const line = (pool: AIPool): { first: number | null; last: number | null; cells: MixerCell[] } => {
    const cs = shares.map((s) => cellAt(pool, s)).filter((c): c is MixerCell => !!c);
    return { first: med(cs[0]), last: med(cs[cs.length - 1]), cells: cs };
  };
  const nLine = pools.includes('N') ? line('N') : null;
  const nRun = nLine ? nLine.cells.reduce((s, c) => s + (runaways(c) ?? 0), 0) : null;
  if (nLine && isNum(nLine.first) && isNum(nLine.last)) {
    const lo = shares[0];
    const hi = shares[shares.length - 1];
    const dir = nLine.last > nLine.first ? 'rose' : nLine.last < nLine.first ? 'fell' : 'stayed';
    sents.push(
      `With plain-prompt bots the median largest gap ${dir === 'stayed' ? `stayed at ${pct(nLine.first, 1)}` : `${dir} from ${pct(nLine.first, 1)} ${lo === 0 ? 'with none' : `at ${pctS(lo)}`} to ${pct(nLine.last, 1)} ${hi === 1 ? 'with all of them' : `at ${pctS(hi)}`}`}${nRun === 0 ? ', and no run ran away' : ''}.`,
    );
  }
  let carrierNote = '';
  let irregular = false;
  if (pools.includes('P')) {
    const pl = line('P');
    const nMax = nLine ? Math.max(...nLine.cells.map(med).filter(isNum)) : null;
    // "Flat" prefix: shares whose P median stays inside the plain-prompt pool's whole range.
    const meds = pl.cells.map((c) => ({ s: c.share, m: med(c) })).filter((d): d is { s: number; m: number } => isNum(d.m));
    let k = 0;
    while (isNum(nMax) && k < meds.length && meds[k].m <= nMax) k++;
    if (meds.length) {
      if (k > 0 && k < meds.length) {
        const head = meds.slice(0, k);
        const tail = meds.slice(k);
        const rising = tail.every((d, i) => i === 0 || d.m >= tail[i - 1].m);
        const tMax = tail.reduce((a, b) => (b.m > a.m ? b : a));
        irregular = !rising;
        sents.push(
          `With persona bots it stayed between ${pct(Math.min(...head.map((d) => d.m)), 1)} and ${pct(Math.max(...head.map((d) => d.m)), 1)} up to ${pctS(head[head.length - 1].s)}, then ${rising ? 'rose' : 'moved irregularly'}: between ${pct(Math.min(...tail.map((d) => d.m)), 1)} and ${pct(tMax.m, 1)} (at ${pctS(tMax.s)}).`,
        );
        if (irregular) sents.push('In this simulator, that is not a smooth dose-response from AI share to crash depth.');
      } else {
        sents.push(`With persona bots the median ranged from ${pct(Math.min(...meds.map((d) => d.m)), 1)} to ${pct(Math.max(...meds.map((d) => d.m)), 1)}.`);
      }
    }
    // Runaways in mixed markets only (10-90% persona bots; the 100% cell is not a mix: skeptic phase 13, M2),
    // and which bot every one of them contained.
    const mixed = pl.cells.filter((c) => c.share > 0 && c.share < 1);
    const pre = mixed.reduce((s, c) => s + (num(c, 'runaway') ?? 0), 0);
    const post = mixed.reduce((s, c) => s + (num(c, 'shock_runaway') ?? 0), 0);
    const runs = mixed.reduce((s, c) => s + (num(c, 'n_seeds') ?? 0), 0);
    const range = mixed.length ? `${pctS(mixed[0].share)} to ${pctS(mixed[mixed.length - 1].share)} persona bots` : '';
    if (pre + post > 0) {
      // Bots named by keys runaway_with_<id> / shock_runaway_with_<id>; "every" only if the counts match in every cell.
      const ids = new Set<string>();
      for (const c of mixed) for (const key of Object.keys(c)) {
        const m = /^runaway_with_([A-Z]\d+)$/.exec(key);
        if (m) ids.add(m[1]);
      }
      const all = [...ids].filter((id) =>
        mixed.every((c) => num(c, `runaway_with_${id}`) === (num(c, 'runaway') ?? 0) && num(c, `shock_runaway_with_${id}`) === (num(c, 'shock_runaway') ?? 0)),
      );
      const link = (id: string): string => `<a href="${botHref(`P/${id}`)}">${esc(badgeOf(id))}</a> (${esc(id)})`;
      const parts = [pre ? `${pre} before the shock or also without one` : '', post ? `${post} only after it` : ''].filter(Boolean);
      sents.push(
        `In ${pre + post} of the ${runs} mixed runs (${range}) the price ran more than ${thr !== null ? `${fmt(thr * 100, 0)}%` : 'far'} away from value (${parts.join(', ')})${all.length ? `; in the mixer, every one of them contained ${andList(all.map(link))}` : ''}.`,
      );
      if (other && other.runs > 0)
        sents.push(
          `The same kind of runaway, before the shock or without one, also happened in ${other.runs}${isNum(other.of) ? ` of ${other.of}` : ''} markets of the ${other.label ? `“${esc(other.label)}” pool` : `${esc(other.pool)} pool`} (a prompt variant${all.length ? ` with no ${esc(badgeOf(all[0]))}` : ''}), so it is not specific to ${all.length ? esc(badgeOf(all[0])) : 'one bot'}.`,
        );
      carrierNote = ` The paper (section 5.7) traces these runs to orders left resting far from the price that became the best quote when the rest of that side of the book emptied; the background market maker, which quotes around the midpoint, followed them. That is a property of this simulated market maker, not of one bot.`;
    } else if (runs) sents.push(`No run with persona bots ran away.`);
  }

  host.innerHTML = `<div class="mixer">
    <div class="col"><h3 class="minor">What if part of a classic market were AI-written?${tagEnd()}</h3>
    <p class="lede">${total ? `${cap(words(total))}-bot` : 'Small'} markets in which ${shares.length > 1 ? `${pctS(shares[0])} to ${pctS(shares[shares.length - 1])}` : 'a share'} of the bots were AI-written and the rest classic designs, all hit by the same sell shock${isNum(nSeeds) ? `, ${nSeeds} seeds per mix` : ''}. ${sents.join(' ')}</p></div>
    <div class="mixer-charts"><div data-c="max"></div><div data-c="rec"></div></div>
    <p class="cap">Filled dots: persona bots in the mix; hollow: plain-prompt bots. Left: median over all runs, runaway runs included${thr !== null ? ` (a run ran away when the price left ${fmt(thr * 100, 0)}% of value)` : ''}; a red mark above a mix gives its number of runaway runs. Right: mean and 95% CI with the runs that ran away before the shock left out; runs that had not recovered by the end of the${isNum(windowSteps) ? ` ${windowSteps.toLocaleString('en-US')}-step` : ''} window count as ${isNum(windowSteps) ? windowSteps.toLocaleString('en-US') : 'the window length'}.${carrierNote} ${source(mx)}${other && other.runs > 0 ? ` The ${esc(other.pool)} count is from ${dataLink('stretch.json')} (e2.pools.${esc(other.pool)}.runaway).` : ''}</p>
  </div>`;

  // Small notice instead of an unexplained absurd chart when the needed fields are missing.
  if (!sents.length) {
    host.querySelector('.mixer-charts')!.innerHTML = `<p class="missing"><strong>Not available yet: the median largest gap per mix.</strong> This part fills in once scripts/mixer.py writes medians to site/data/mixer.json.</p>`;
    return;
  }

  const cMax = host.querySelector<HTMLElement>('[data-c="max"]')!;
  const cRec = host.querySelector<HTMLElement>('[data-c="rec"]')!;

  type Pt = { v: number; ci?: CI; flag?: number; title: string };
  const chart = (el: HTMLElement, title: string, get: (c: MixerCell) => Pt | null, tick: (v: number) => string, flags: boolean): void => {
    const W = el.clientWidth || 400;
    const H = 180;
    const m = { l: 44, r: 10, t: flags ? 50 : 26, b: 34 };
    const vals: number[] = [];
    for (const c of cells) {
      const p = get(c);
      if (p) vals.push(p.v, ...(p.ci ?? []));
    }
    if (!vals.length) {
      el.innerHTML = `<p class="missing"><strong>Not available yet: ${esc(title.toLowerCase())}.</strong></p>`;
      return;
    }
    const x = scaleLinear().domain([0, 1]).range([m.l + 14, W - m.r - 8]);
    const y = scaleLinear().domain([0, Math.max(...vals)]).nice().range([H - m.b, m.t]);
    let s = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="${esc(`${title} by share of AI-written bots. ${pools.map((p) => `${POOL_WORD[p]}: ${shares.map((sh) => { const c = cellAt(p, sh); const q = c ? get(c) : null; return q ? `${pctS(sh)} ${tick(q.v)}${q.flag ? ` (${q.flag} ran away)` : ''}` : ''; }).filter(Boolean).join(', ')}`).join('. ')}.`)}">`;
    s += `<text class="mix-title" x="0" y="14">${esc(title)}</text>`;
    if (flags && cells.some((c) => (runaways(c) ?? 0) > 0)) s += `<text x="0" y="${m.t - 14}">ran away</text>`;
    for (const t of y.ticks(4)) s += `<line class="grid" x1="${m.l}" x2="${W - m.r}" y1="${y(t)}" y2="${y(t)}"/><text x="${m.l - 6}" y="${y(t) + 4}" text-anchor="end">${esc(tick(t))}</text>`;
    const step = W < 420 ? 2 : 1;
    shares.forEach((sh, i) => {
      if (i % step === 0 || i === shares.length - 1) s += `<text x="${x(sh)}" y="${H - m.b + 18}" text-anchor="middle">${fmt(sh * 100, 0)}</text>`;
    });
    s += `<text x="${W - m.r}" y="${H - 2}" text-anchor="end">% of bots AI-written</text>`;
    s += `<line class="axis" x1="${m.l}" x2="${W - m.r}" y1="${H - m.b}" y2="${H - m.b}"/>`;
    for (const p of [...pools].reverse()) {
      const filled = p === 'P';
      const dx = pools.length > 1 ? (p === 'P' ? -4 : 4) : 0;
      for (const sh of shares) {
        const c = cellAt(p, sh);
        const q = c ? get(c) : null;
        if (!q) continue;
        const cx = x(sh) + dx;
        if (q.ci && isCI(q.ci) && y(q.ci[0]) - y(q.ci[1]) > 8) s += `<line class="${filled ? 'ci' : 'ci alt'}" x1="${cx}" x2="${cx}" y1="${y(q.ci[0])}" y2="${y(q.ci[1])}"/>`;
        s += `<circle class="${filled ? 'pt' : 'pt open'}" cx="${cx}" cy="${y(q.v)}" r="${filled ? 4.5 : 3.5}"><title>${esc(q.title)}</title></circle>`;
        if (flags && q.flag) {
          // Runaway runs: a Signal mark at the top of the plot (the crash colour) with the count in ink.
          const fx = x(sh);
          s += `<path class="runaway" d="M${fx - 9},${m.t - 14} L${fx - 1},${m.t - 14} L${fx - 5},${m.t - 21} Z"/><text class="runaway-n" x="${fx + 1}" y="${m.t - 14}" text-anchor="start">${q.flag}</text>`;
        }
      }
    }
    el.innerHTML = `${s}</svg>`;
  };

  const n = (c: MixerCell): string => (isNum(c.n_seeds) ? ` of ${c.n_seeds}` : '');
  const render = (): void => {
    chart(
      cMax,
      'Median largest gap after the shock',
      (c) => {
        const v = med(c);
        if (!isNum(v)) return null;
        const f = runaways(c);
        return { v, flag: f ?? 0, title: `${POOL_WORD[c.ai_pool as AIPool]}, ${pctS(c.share)}: median ${pct(v, 1)}${f ? `; ${f}${n(c)} runs ran away` : ''}` };
      },
      (v) => `${fmt(v * 100, 0)}%`,
      true,
    );
    chart(
      cRec,
      'Mean recovery time (steps)',
      (c) => {
        const r = stat(c, 'recovery_no_runaway');
        if (!r || !isNum(r.mean)) return null;
        return { v: r.mean, ci: isCI(r.ci95) ? r.ci95 : undefined, title: `${POOL_WORD[c.ai_pool as AIPool]}, ${pctS(c.share)}: ${fmt(r.mean, 0)} steps${isCI(r.ci95) ? ` (95% CI ${fmt(r.ci95[0], 0)} to ${fmt(r.ci95[1], 0)})` : ''}${isNum(c.censored) && c.censored ? `; ${c.censored} censored` : ''}` };
      },
      (v) => fmt(v, 0),
      false,
    );
  };
  render();
  let lastW = host.clientWidth;
  new ResizeObserver(() => {
    if (host.clientWidth === lastW) return;
    lastW = host.clientWidth;
    render();
  }).observe(host);
}

const cap = (s: string): string => s.charAt(0).toUpperCase() + s.slice(1);
const source = (mx: Mixer): string => `From ${dataLink('mixer.json')}${mx.run_id ? `, run ${esc(mx.run_id)}` : ''}; exploratory${mx.seeds?.length ? `, seeds ${mx.seeds[0]} to ${mx.seeds[mx.seeds.length - 1]}` : ''}.`;
