// Market mixer (Phase 9, exploratory): forty-bot markets in which a share of the bots is AI-written
// (persona or plain-prompt pool) and the rest are classic designs. A slider picks the share, a toggle
// the AI pool; the sentence and the two charts read site/data/mixer.json only. main.ts loads this
// module only when that file exists, so the section renders nothing before then.

import { scaleLinear } from 'd3-scale';
import { botHref } from './badge';
import { dataLink, esc, fmt, pct, tagEnd, words } from './copy';
import { isCI, isNum, type CI, type Mixer, type MixerCell, type Persona } from './data';

const POOL_WORD: Record<'P' | 'N', [string, string]> = {
  P: ['persona bots', 'Persona bots'],
  N: ['plain-prompt bots', 'Plain-prompt bots'],
};

export function renderMixer(host: HTMLElement, mx: Mixer, personas: Persona[]): void {
  const cells = (mx.cells ?? []).filter((c) => (c.ai_pool === 'P' || c.ai_pool === 'N') && isNum(c.share));
  if (!cells.length) return;
  const pools = (['P', 'N'] as const).filter((p) => cells.some((c) => c.ai_pool === p));
  const shares = [...new Set(cells.map((c) => Math.round(c.share * 1000) / 1000))].sort((a, b) => a - b);
  // Market size from the data: n_ai / share for any cell with share > 0.
  const sized = cells.find((c) => c.share > 0 && isNum(c.n_ai));
  const total = sized ? Math.round(sized.n_ai! / sized.share) : null;
  const nSeeds = mx.seeds?.length ?? cells.find((c) => isNum(c.n_seeds))?.n_seeds;
  const badgeOf = (id: string): string => personas.find((p) => p.id === id)?.badge ?? id;
  const cellAt = (pool: 'P' | 'N', share: number): MixerCell | undefined => cells.find((c) => c.ai_pool === pool && Math.abs(c.share - share) < 1e-6);

  let pool: 'P' | 'N' = pools[0];
  let si = Math.min(shares.length - 1, Math.max(0, shares.findIndex((s) => s >= 0.5)));
  if (si < 0) si = shares.length - 1;

  host.innerHTML = `<div class="mixer">
    <div class="col"><h3 class="minor">What if part of a classic market were AI-written?${tagEnd()}</h3>
    <p class="lede">${total ? `${cap(words(total))}-bot` : 'Small'} markets in which a share of the bots was written by the model and the rest are classic designs, each hit by the same sell shock${isNum(nSeeds) ? `, ${nSeeds} seeds per mix` : ''}. In this simulator only; not part of the pre-registered tests.</p></div>
    <div class="mixer-controls">
      <div class="mix-slide"><label for="mix-share">Share written by AI</label><input id="mix-share" type="range" min="0" max="${shares.length - 1}" step="1" value="${si}" /><output for="mix-share" id="mix-out"></output></div>
      ${pools.length > 1 ? `<fieldset class="seg" data-g="mix"><legend>Which AI-written bots</legend>${pools.map((p) => `<label><input type="radio" name="mixpool" value="${p}" ${p === pool ? 'checked' : ''}><span>${POOL_WORD[p][1]}</span></label>`).join('')}</fieldset>` : ''}
    </div>
    <p class="mixer-read" aria-live="polite"></p>
    <div class="mixer-charts"><div data-c="max"></div><div data-c="rec"></div></div>
    <p class="cap">Filled dots: the chosen AI pool; hollow: the other pool; bars, 95% CI; the ringed dot is the chosen mix. ${source(mx)}</p>
  </div>`;

  const slider = host.querySelector<HTMLInputElement>('#mix-share')!;
  const out = host.querySelector<HTMLOutputElement>('#mix-out')!;
  const read = host.querySelector<HTMLElement>('.mixer-read')!;
  const cMax = host.querySelector<HTMLElement>('[data-c="max"]')!;
  const cRec = host.querySelector<HTMLElement>('[data-c="rec"]')!;

  const update = (): void => {
    const share = shares[si];
    const label = `${fmt(share * 100, 0)}%`;
    out.textContent = label;
    slider.setAttribute('aria-valuetext', `${label} written by AI (${POOL_WORD[pool][0]})`);
    read.innerHTML = sentence(cellAt(pool, share), share);
    chart(cMax, 'max', 'Mean largest gap after the shock', (v) => `${fmt(v * 100, 0)}%`);
    chart(cRec, 'recovery', 'Mean recovery time (steps)', (v) => fmt(v, 0));
  };

  function sentence(c: MixerCell | undefined, share: number): string {
    if (!c) return `No result for ${fmt(share * 100, 0)}% ${POOL_WORD[pool][0]} in ${dataLink('mixer.json')}.`;
    const nAi = isNum(c.n_ai) ? c.n_ai : null;
    const mix =
      share === 0
        ? `With no AI-written bots${total ? ` (all ${total} classic designs)` : ''}`
        : `With ${fmt(share * 100, 0)}% of the bots AI-written${nAi !== null && total ? ` (${nAi} ${POOL_WORD[pool][0]}, ${total - nAi} classic designs)` : ''}`;
    const ci = (x?: CI, k = 1, d = 1, u = ''): string => (isCI(x) ? ` (95% CI ${fmt(x[0] * k, d)}${u} to ${fmt(x[1] * k, d)}${u})` : '');
    const max = isNum(c.max?.mean) ? `the mean largest gap after the shock was ${pct(c.max!.mean, 1)}${ci(c.max!.ci95, 100, 1, '%')}` : 'the largest gap is not in the data';
    const med5 = isNum(c.max_median5?.mean) ? `, ${pct(c.max_median5!.mean, 1)} on the 5-step median gap` : '';
    const rec = isNum(c.recovery?.mean) ? `, and recovery took ${fmt(c.recovery!.mean, 0)} steps on average${ci(c.recovery!.ci95, 1, 0)}` : '';
    const n = isNum(c.n_seeds) ? ` over ${c.n_seeds} seeds` : '';
    // TODO-LEAD: confirm how censored runs (no recovery inside the window) enter the recovery mean.
    const cens = isNum(c.censored) && c.censored > 0 ? ` In ${c.censored} of ${c.n_seeds ?? 'the'} runs the price had not recovered by the end of the window.` : '';
    // runs_with_<id> / max_without_<id>_runs: a bot-specific check, the bot read from the field name.
    let carrier = '';
    for (const k of Object.keys(c)) {
      const m = /^runs_with_([A-Z]\d+)$/.exec(k);
      if (!m || !isNum(c[k])) continue;
      const id = m[1];
      const without = c[`max_without_${id}_runs`];
      const runs = c[k] as number;
      if (runs === 0) continue;
      carrier += ` ${runs} of ${c.n_seeds ?? 'the'} runs included <a href="${botHref(`P/${id}`)}">${esc(badgeOf(id))}</a>${isNum(without) ? `; without those runs the mean largest gap was ${pct(without, 1)}` : ''}.`;
    }
    return `${mix}, ${max}${med5}${rec}${n}.${cens}${carrier}`;
  }

  function chart(el: HTMLElement, key: 'max' | 'recovery', title: string, tick: (v: number) => string): void {
    const W = el.clientWidth || 400;
    const H = 190;
    const m = { l: 44, r: 10, t: 26, b: 34 };
    const all = cells.flatMap((c) => {
      const v = c[key] as { mean?: number; ci95?: CI } | undefined;
      return [v?.mean, ...(isCI(v?.ci95) ? v!.ci95! : [])].filter(isNum);
    });
    if (!all.length) {
      el.innerHTML = `<p class="missing"><strong>Not available yet: ${esc(title.toLowerCase())}.</strong></p>`;
      return;
    }
    const x = scaleLinear().domain([0, 1]).range([m.l + 14, W - m.r - 8]);
    const y = scaleLinear().domain([0, Math.max(...all)]).nice().range([H - m.b, m.t]);
    let s = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="${esc(`${title} by share of AI-written bots.`)}">`;
    s += `<text class="mix-title" x="0" y="14">${esc(title)}</text>`;
    for (const t of y.ticks(4)) s += `<line class="grid" x1="${m.l}" x2="${W - m.r}" y1="${y(t)}" y2="${y(t)}"/><text x="${m.l - 6}" y="${y(t) + 4}" text-anchor="end">${esc(tick(t))}</text>`;
    for (const sh of shares) s += `<text x="${x(sh)}" y="${H - m.b + 18}" text-anchor="middle">${fmt(sh * 100, 0)}</text>`;
    s += `<text x="${W - m.r}" y="${H - 2}" text-anchor="end">% of bots AI-written</text>`;
    s += `<line class="axis" x1="${m.l}" x2="${W - m.r}" y1="${H - m.b}" y2="${H - m.b}"/>`;
    const order = pools.filter((p) => p !== pool).concat(pool);
    for (const p of order) {
      const mine = p === pool;
      const dx = pools.length > 1 ? (p === 'P' ? -4 : 4) : 0;
      for (const sh of shares) {
        const c = cellAt(p, sh);
        const v = c?.[key] as { mean?: number; ci95?: CI } | undefined;
        if (!v || !isNum(v.mean)) continue;
        const cx = x(sh) + dx;
        if (isCI(v.ci95)) s += `<line class="${mine ? 'ci' : 'ci alt'}" x1="${cx}" x2="${cx}" y1="${y(v.ci95[0])}" y2="${y(v.ci95[1])}"/>`;
        s += `<circle class="${mine ? 'pt' : 'pt open'}" cx="${cx}" cy="${y(v.mean)}" r="${mine ? 4.5 : 3.5}"/>`;
        if (mine && Math.abs(sh - shares[si]) < 1e-6) s += `<circle class="pick" cx="${cx}" cy="${y(v.mean)}" r="9"/>`;
      }
    }
    el.innerHTML = `${s}</svg>`;
  }

  slider.addEventListener('input', () => {
    si = Number(slider.value);
    update();
  });
  host.querySelectorAll<HTMLInputElement>('input[name="mixpool"]').forEach((r) =>
    r.addEventListener('change', () => {
      pool = r.value as 'P' | 'N';
      update();
    }),
  );
  update();
  let lastW = host.clientWidth;
  new ResizeObserver(() => {
    if (host.clientWidth === lastW) return;
    lastW = host.clientWidth;
    update();
  }).observe(host);
}

const cap = (s: string): string => s.charAt(0).toUpperCase() + s.slice(1);
const source = (mx: Mixer): string => `From ${dataLink('mixer.json')}${mx.run_id ? `, run ${esc(mx.run_id)}` : ''}; exploratory${mx.seeds?.length ? `, seeds ${mx.seeds[0]} to ${mx.seeds[mx.seeds.length - 1]}` : ''}.`;
