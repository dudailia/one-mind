// "Results": each pre-registered hypothesis as one plain sentence plus its interval chart.
// A null result gets the same size, position and chart as a positive one.

import { scaleLinear } from 'd3-scale';
import { cap1, esc, fmt, h1Copy, h2Copy, h3bCopy, h3Copy, h3PairCopy, missing, pct, POOL_NAME, signed, source, words, type ResultCopy } from './copy';
import { isCI, isNum, type CI, type Diff, type E1, type E2, type E3, type Meta, type Pool } from './data';

interface Row {
  label: string;
  point?: number;
  ci?: CI;
  nullTick?: number;
  value?: string;
}

interface ChartOpts {
  domain: [number, number];
  zero?: boolean;
  marks?: { at: number; label: string }[];
  tick: (v: number) => string;
  axis: string;
  aria: string;
}

function intervalChart(el: HTMLElement, rows: Row[], o: ChartOpts): void {
  const W = el.clientWidth || 600;
  const stacked = W < 560;
  const labW = stacked ? 0 : Math.min(190, W * 0.26);
  const valW = stacked ? 0 : 150;
  const rowH = stacked ? 58 : 40;
  const top = 6;
  const H = top + rows.length * rowH + 26;
  const x = scaleLinear().domain(o.domain).nice().range([labW + 8, W - valW - 8]);
  const ticks = x.ticks(stacked ? 4 : 6);
  let s = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="${esc(o.aria)}">`;
  for (const t of ticks) s += `<line class="grid" x1="${x(t)}" x2="${x(t)}" y1="${top}" y2="${H - 20}"/>`;
  if (o.zero && x.domain()[0] <= 0 && x.domain()[1] >= 0)
    s += `<line class="zero" x1="${x(0)}" x2="${x(0)}" y1="${stacked ? top + 26 : top - 4}" y2="${H - 20}"/>`;
  for (const m of o.marks ?? []) {
    if (m.at < x.domain()[0] || m.at > x.domain()[1]) continue;
    s += `<line class="mark" x1="${x(m.at)}" x2="${x(m.at)}" y1="${stacked ? top + 26 : top - 4}" y2="${H - 20}"/><text class="mark-label" x="${x(m.at) + 5}" y="${H - 24}">${esc(m.label)}</text>`;
  }
  rows.forEach((r, i) => {
    const cy = top + i * rowH + (stacked ? 38 : rowH / 2);
    if (stacked) s += `<text class="row-label" x="${x.range()[0]}" y="${cy - 18}">${esc(r.label)}${r.value ? `<tspan class="val" dx="8">${esc(r.value)}</tspan>` : ''}</text>`;
    else s += `<text class="row-label" x="0" y="${cy}" dominant-baseline="middle">${esc(r.label)}</text>`;
    if (isCI(r.ci)) {
      const [a, b] = [x(r.ci[0]), x(r.ci[1])];
      s += `<line class="ci" x1="${a}" x2="${b}" y1="${cy}" y2="${cy}"/><line class="ci" x1="${a}" x2="${a}" y1="${cy - 6}" y2="${cy + 6}"/><line class="ci" x1="${b}" x2="${b}" y1="${cy - 6}" y2="${cy + 6}"/>`;
    }
    if (isNum(r.nullTick)) s += `<line class="nulltick" x1="${x(r.nullTick)}" x2="${x(r.nullTick)}" y1="${cy - 11}" y2="${cy + 11}"/>`;
    if (isNum(r.point)) s += `<circle class="pt" cx="${x(r.point)}" cy="${cy}" r="5.5"/>`;
    if (!isNum(r.point) && !isCI(r.ci)) s += `<text x="${x.range()[0]}" y="${cy}" dominant-baseline="middle">not available yet</text>`;
    if (!stacked && r.value) s += `<text class="val" x="${W}" y="${cy}" text-anchor="end" dominant-baseline="middle">${esc(r.value)}</text>`;
  });
  const ay = H - 20;
  s += `<line class="axis" x1="${x.range()[0]}" x2="${x.range()[1]}" y1="${ay}" y2="${ay}"/>`;
  for (const t of ticks) s += `<text x="${x(t)}" y="${ay + 16}" text-anchor="middle">${esc(o.tick(t))}</text>`;
  s += `</svg><p class="axis-note" style="margin-left:${x.range()[0]}px">${esc(o.axis)}</p>`;
  el.innerHTML = s;
}

function stripChart(el: HTMLElement, groups: { label: string; values: number[]; median?: number }[], aria: string): void {
  const W = el.clientWidth || 600;
  const stacked = W < 560;
  const labW = stacked ? 0 : Math.min(190, W * 0.26);
  const rowH = stacked ? 56 : 40;
  const H = 6 + groups.length * rowH + 26;
  const all = groups.flatMap((g) => g.values).filter(isNum);
  const x = scaleLinear().domain([0, Math.max(...all, 0.0001)]).nice().range([labW + 8, W - 8]);
  let s = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="${esc(aria)}">`;
  for (const t of x.ticks(5)) s += `<line class="grid" x1="${x(t)}" x2="${x(t)}" y1="6" y2="${H - 20}"/>`;
  groups.forEach((g, i) => {
    const cy = 6 + i * rowH + (stacked ? 36 : rowH / 2);
    if (stacked) s += `<text class="row-label" x="${x.range()[0]}" y="${cy - 18}">${esc(g.label)}</text>`;
    else s += `<text class="row-label" x="0" y="${cy}" dominant-baseline="middle">${esc(g.label)}</text>`;
    g.values.forEach((v, k) => {
      if (!isNum(v)) return;
      const jitter = ((k * 7919) % 17) / 17 - 0.5;
      s += `<circle class="seed" cx="${x(v)}" cy="${cy + jitter * 16}" r="2.6"/>`;
    });
    if (isNum(g.median)) s += `<line class="ci" x1="${x(g.median)}" x2="${x(g.median)}" y1="${cy - 12}" y2="${cy + 12}"/>`;
    if (!g.values.length) s += `<text x="${x.range()[0]}" y="${cy}" dominant-baseline="middle">not available yet</text>`;
  });
  const ay = H - 20;
  s += `<line class="axis" x1="${x.range()[0]}" x2="${x.range()[1]}" y1="${ay}" y2="${ay}"/>`;
  for (const t of x.ticks(5)) s += `<text x="${x(t)}" y="${ay + 16}" text-anchor="middle">${fmt(t * 100, 1)}%</text>`;
  s += `</svg><p class="axis-note" style="margin-left:${x.range()[0]}px">Largest gap between price and fundamental value, one dot per seed; the bar marks the median.</p>`;
  el.innerHTML = s;
}

function scatter(el: HTMLElement, pairs: [number, number][], aria: string): void {
  const W = el.clientWidth || 600;
  const H = Math.min(320, Math.max(220, W * 0.42));
  const m = { l: 44, r: 8, t: 8, b: 26 };
  const xs = pairs.map((p) => p[0]);
  const ys = pairs.map((p) => p[1]);
  const x = scaleLinear().domain([Math.min(0, ...xs), Math.max(1e-6, ...xs)]).nice().range([m.l, W - m.r]);
  const y = scaleLinear().domain([Math.min(0, ...ys), Math.max(1e-6, ...ys)]).nice().range([H - m.b, m.t]);
  let s = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="${esc(aria)}">`;
  for (const t of y.ticks(4)) s += `<line class="grid" x1="${m.l}" x2="${W - m.r}" y1="${y(t)}" y2="${y(t)}"/><text x="${m.l - 8}" y="${y(t)}" text-anchor="end" dominant-baseline="middle">${fmt(t, 1)}</text>`;
  for (const [a, b] of pairs) s += `<circle class="seed" cx="${x(a).toFixed(1)}" cy="${y(b).toFixed(1)}" r="2.2" opacity="0.35"/>`;
  s += `<line class="axis" x1="${m.l}" x2="${W - m.r}" y1="${H - m.b}" y2="${H - m.b}"/>`;
  for (const t of x.ticks(5)) s += `<text x="${x(t)}" y="${H - m.b + 16}" text-anchor="middle">${fmt(t, 1)}</text>`;
  s += `</svg><p class="axis-note" style="margin-left:${m.l}px">Code similarity (across) against behavior correlation (up), one dot per pair of persona bots.</p>`;
  el.innerHTML = s;
}

function block(parent: HTMLElement, c: ResultCopy, caption: string, missingHtml: string): HTMLElement[] {
  const wrap = document.createElement('div');
  wrap.className = 'result';
  wrap.innerHTML = `<div class="col"><h3>${esc(c.sentence)}</h3>${c.status === 'missing' ? missingHtml : `<p class="lede">${c.lede}</p>`}</div>`;
  parent.appendChild(wrap);
  const charts: HTMLElement[] = [];
  if (c.status !== 'missing') {
    const ch = document.createElement('div');
    ch.className = 'chart';
    wrap.appendChild(ch);
    charts.push(ch);
  }
  const cap = document.createElement('p');
  cap.className = 'cap';
  cap.innerHTML = caption;
  wrap.appendChild(cap);
  return charts;
}

export function initResults(e1: E1 | null, e2: E2 | null, e3: E3 | null, meta: Meta | null): void {
  const intro = document.getElementById('results-intro')!;
  const body = document.getElementById('results-body')!;
  const commit = meta?.prereg_commit;
  intro.innerHTML = `<p>Four tests were written down and committed${commit ? ` (pre-registration commit <code>${esc(commit)}</code>)` : ''} before the primary analysis ran: H1, H2, and the crash test H3 with its co-primary H3b. Each is answered below in one sentence and the pre-registered verdict label, word for word, with its 95% bootstrap interval. Where no effect was detected or the data cannot tell, the sentence says so in the same place and at the same size.</p>
  <p>The measure is the effective number of minds: how many truly independent traders the pool behaves like. Forty independent bots score close to forty; one bot copied forty times scores one. "Minds per bot" divides by the number of bots, so pools of different sizes compare fairly.</p>`;

  const renders: (() => void)[] = [];

  // ---- H1 (with the per-pool chart)
  const c1 = h1Copy(e1);
  const rule1 = e1?.verdicts?.H1?.rule ?? 'supported if the 95% CI of classic minus persona lies entirely above zero';
  const [ch1] = block(
    body,
    c1,
    `Pre-registered as H1; rule: ${esc(rule1)}. The short vertical mark on each pool row is the same pool with its behavior shuffled in time, roughly what fully independent bots would score.${isNum(e1?.n_tapes) ? ` ${e1!.n_tapes} test tapes, ${e1!.n_boot ?? 'n/a'} bootstrap resamples.` : ''}${e1Disablements(e1)} ${source('e1.json', e1)}`,
    missing('The H1 result', 'e1.json', 'experiment E1'),
  );
  if (ch1) {
    const poolChart = document.createElement('div');
    const diffChart = document.createElement('div');
    diffChart.style.marginTop = '20px';
    ch1.append(poolChart, diffChart);
    renders.push(() => {
      const pools = (['P', 'N', 'C'] as const).map((k) => {
        const p = e1!.pools?.[k];
        return {
          label: POOL_NAME[k],
          point: p?.neff_norm,
          ci: p?.neff_norm_ci95,
          nullTick: p?.null_neff_norm,
          value: isNum(p?.neff) ? `${fmt(p!.neff!, 1)} minds of ${p!.n_included ?? p!.n_bots ?? '?'}` : 'n/a',
        };
      });
      intervalChart(poolChart, pools, {
        domain: [0, 1],
        tick: (v) => fmt(v, 1),
        axis: 'Minds per bot (effective number of minds divided by bots included), 95% CI',
        aria: `Minds per bot by pool. ${pools.map((p) => `${p.label} ${fmt(p.point)}`).join(', ')}.`,
      });
      const d = e1!.diffs?.['C-P'];
      intervalChart(diffChart, [{ label: 'Classic minus persona', point: d?.point, ci: d?.ci95, value: isNum(d?.point) ? fmt(d!.point!) : 'n/a' }], {
        domain: span(d?.ci95, d?.point),
        zero: true,
        tick: (v) => fmt(v, 2),
        axis: 'Difference in minds per bot, 95% CI; dashed line = no difference',
        aria: `Difference classic minus persona ${fmt(d?.point)}.`,
      });
    });
  }

  // ---- H2
  const c2 = h2Copy(e1);
  const v2 = e1?.verdicts?.H2;
  const rule2 = v2?.rule ?? 'equivalence form: supported if the 95% CI upper bound of persona minus plain is below the margin';
  const [ch2] = block(body, c2, `Pre-registered as H2; rule: ${esc(rule2)}. ${source('e1.json', e1)}`, missing('The H2 result', 'e1.json', 'experiment E1'));
  if (ch2)
    renders.push(() => {
      const d = e1!.diffs?.['P-N'];
      const m = isNum(v2?.margin) ? v2!.margin! : undefined;
      intervalChart(ch2, [{ label: 'Persona minus plain', point: d?.point, ci: d?.ci95, value: isNum(d?.point) ? fmt(d!.point!) : 'n/a' }], {
        domain: span(d?.ci95, d?.point, m),
        zero: true,
        marks: isNum(m) ? [{ at: m, label: 'margin' }] : [],
        tick: (v) => fmt(v, 2),
        axis: `Difference in minds per bot, 95% CI; dashed line = no difference${isNum(m) ? `; solid line = the pre-registered margin (${fmt(m)})` : ''}`,
        aria: `Difference persona minus plain ${fmt(d?.point)}${isNum(m) ? `, margin ${fmt(m)}` : ''}.`,
      });
    });

  // ---- pre-registered sensitivity analyses (next to H1/H2; they do not change the verdicts)
  sensitivityBlock(body, e1);

  // ---- H3 + H3b (co-primary, reported together)
  const pair = h3PairCopy(e2);
  const c3 = h3Copy(e2);
  const c3b = h3bCopy(e2);
  const anyCrash = c3.status !== 'missing' || c3b.status !== 'missing';
  const wrap3 = document.createElement('div');
  wrap3.className = 'result';
  const sub = (c: ResultCopy, h: string): string =>
    `<div class="col"><h4>${esc(c.sentence)}</h4>${c.status === 'missing' ? missing(`The ${h} result`, 'e2.json', 'experiment E2') : `<p class="lede">${c.lede}</p>`}</div>`;
  wrap3.innerHTML = `<div class="col"><h3>${esc(pair.sentence)}</h3>${
    pair.summary ? `<p class="lede">${pair.summary}</p>` : anyCrash ? '' : missing('The H3 and H3b results', 'e2.json', 'experiment E2')
  }</div>${anyCrash ? `<div class="pair">${sub(c3, 'H3')}${sub(c3b, 'H3b')}</div>` : ''}`;
  body.appendChild(wrap3);
  if (anyCrash) {
    const ch3 = document.createElement('div');
    ch3.className = 'chart';
    const strip = document.createElement('div');
    const diff = document.createElement('div');
    diff.style.marginTop = '20px';
    ch3.append(strip, diff);
    wrap3.appendChild(ch3);
    renders.push(() => {
      const groups = (['none', 'C', 'N', 'P'] as const).map((k) => ({
        label: POOL_NAME[k],
        values: e2!.pools?.[k]?.per_seed_max_dev ?? [],
        median: e2!.pools?.[k]?.max_dev_median,
      }));
      stripChart(strip, groups, `Largest price gap per seed for each market type.`);
      const pc = e2!.comparisons?.['P-C'];
      const row = (label: string, d: Diff | undefined): Row => {
        const pt = isNum(d?.point) ? d!.point! * 100 : undefined;
        const ci: CI | undefined = isCI(d?.ci95) ? [d!.ci95![0] * 100, d!.ci95![1] * 100] : undefined;
        return { label, point: pt, ci, value: isNum(pt) ? `${fmt(pt)} pts` : 'n/a' };
      };
      const rows = [row('H3: largest gap', pc?.max_dev), row('H3b: excess over no shock', pc?.excess_max_dev)];
      const vals = rows.flatMap((r) => [...(isCI(r.ci) ? r.ci : []), ...(isNum(r.point) ? [r.point] : [])]);
      intervalChart(diff, rows, {
        domain: span(undefined, undefined, ...vals),
        zero: true,
        tick: (v) => fmt(v, 1),
        axis: 'Persona minus classic, mean over seeds, percentage points, 95% CI; dashed line = no difference',
        aria: `Persona minus classic: largest gap ${fmt(rows[0].point)} points, excess over the no-shock run ${fmt(rows[1].point)} points.`,
      });
    });
  }
  const rule3 = e2?.verdicts?.H3?.rule ?? 'supported if the 95% CI of persona minus classic lies entirely above zero';
  const rule3b = e2?.verdicts?.H3b?.rule ?? 'the same rule on the excess over the same seed without the shock';
  const cap3 = document.createElement('p');
  cap3.className = 'cap';
  cap3.innerHTML = `Pre-registered as H3; rule: ${esc(rule3)}. Co-primary H3b; rule: ${esc(rule3b)}.${isNum(e2?.n_seeds) ? ` ${e2!.n_seeds} seeds per market.` : ''} "No active bots" is the same market with background liquidity only.${e2Disablements(e2)} ${source('e2.json', e2)}`;
  wrap3.appendChild(cap3);

  // ---- exploratory
  const ex = document.createElement('div');
  ex.className = 'result';
  body.appendChild(ex);
  const cvb = e3?.code_vs_behavior;
  if (!e3) {
    ex.innerHTML = `<div class="col"><h3>Exploratory: does similar code mean similar behavior?</h3>${missing('This exploratory analysis', 'e3.json', 'experiment E3')}</div>`;
  } else {
    const rho = cvb?.spearman;
    const tail = `(Spearman ${isNum(rho) ? fmt(rho) : 'n/a'} across ${cvb?.n_pairs ?? 'n/a'} pairs)`;
    const sentence = !isNum(rho)
      ? 'Exploratory: the code-versus-behavior comparison is not available yet.'
      : strength(rho) === 'negligible'
        ? `Exploratory: similar code did not mean similar behavior ${tail}.`
        : `Exploratory: bots with more similar code ${rho > 0 ? 'behaved more alike' : 'behaved less alike'}, a ${strength(rho)} rank correlation ${tail}.`;
    ex.innerHTML = `<div class="col"><h3>${esc(sentence)}</h3><p class="lede">Not pre-registered. Shown because it says whether reading the code would have revealed the shared mind.</p></div>`;
    if (cvb?.pairs?.length) {
      const sc = document.createElement('div');
      sc.className = 'chart';
      ex.appendChild(sc);
      renders.push(() => scatter(sc, cvb.pairs!, `Scatter of code similarity against behavior correlation, ${cvb.pairs!.length} pairs.`));
    }
    if (e3.traits?.length) {
      ex.insertAdjacentHTML(
        'beforeend',
        `<div class="col"><p class="lede" style="margin-top:28px">Which persona traits survived into behavior (Spearman rank correlation between a card's trait and the bot's measured behavior):</p>
        <table class="traits"><thead><tr><th scope="col">Persona trait</th><th scope="col">Behavior measure</th><th scope="col">Spearman</th><th scope="col">Bots</th></tr></thead><tbody>
        ${e3.traits.map((t) => `<tr><td>${esc(cap1(t.trait.replace(/_/g, ' ')))}</td><td>${esc(t.feature.replace(/_/g, ' '))}</td><td class="num">${fmt(t.spearman)}</td><td class="num">${t.n ?? 'n/a'}</td></tr>`).join('')}
        </tbody></table></div>`,
      );
    }
    ex.insertAdjacentHTML('beforeend', `<p class="cap">${source('e3.json', e3)}</p>`);
  }

  const all = (): void => renders.forEach((f) => f());
  all();
  let lastW = body.clientWidth;
  new ResizeObserver(() => {
    if (body.clientWidth === lastW) return;
    lastW = body.clientWidth;
    all();
  }).observe(body);
}

function span(ci: CI | undefined, pt: number | undefined, ...extra: (number | undefined)[]): [number, number] {
  const vals = [0, ...(isCI(ci) ? ci : []), ...(isNum(pt) ? [pt] : []), ...extra.filter(isNum)];
  const lo = Math.min(...vals);
  const hi = Math.max(...vals);
  const pad = (hi - lo) * 0.15 || 0.1;
  return [lo - pad, hi + pad];
}

function strength(r: number): string {
  const a = Math.abs(r);
  if (a < 0.1) return 'negligible';
  if (a < 0.3) return 'weak';
  if (a < 0.5) return 'moderate';
  return 'strong';
}

const POOL_SHORT: Record<string, string> = { P: 'persona bots', N: 'plain-prompt bots', C: 'classic designs' };

/** Caption sentence: disablement counts per pool (timeouts, exceptions, init failures), when present. */
function countsLine(intro: string, rows: { pool: string; t?: number; e?: number; i?: number }[]): string {
  const have = rows.filter((r) => isNum(r.t) || isNum(r.e) || isNum(r.i));
  if (!have.length) return '';
  const n = (v?: number): string => (isNum(v) ? String(v) : 'n/a');
  return ` ${intro} ${have.map((r) => `${POOL_SHORT[r.pool]} ${n(r.t)}, ${n(r.e)}, ${n(r.i)}`).join('; ')}.`;
}
function e1Disablements(e1: E1 | null): string {
  const a = e1?.activity;
  if (!a) return '';
  return countsLine(
    'Bot timeouts, exceptions and init failures, summed over all tapes:',
    (['P', 'N', 'C'] as const).map((p) => ({ pool: p, t: a[p]?.timeouts_total, e: a[p]?.exceptions_total, i: a[p]?.init_failures_total })),
  );
}
function e2Disablements(e2: E2 | null): string {
  const a = e2?.pools;
  if (!a) return '';
  return countsLine(
    'Bot timeouts, exceptions and init failures, summed over all seeds:',
    (['P', 'N', 'C'] as const).map((p) => ({ pool: p, t: a[p]?.bot_timeouts_total, e: a[p]?.bot_exceptions_total, i: a[p]?.bots_init_failed_total })),
  );
}

/** The pre-registered sensitivity analyses for H1/H2, as one compact table. Never labelled exploratory. */
function sensitivityBlock(body: HTMLElement, e1: E1 | null): void {
  const sens = e1?.sensitivity;
  if (!e1 || !e1.diffs) return;
  const cell = (d: Diff | undefined): string =>
    isNum(d?.point) ? `${signed(d!.point!)}<span class="ci-cell"> (${isCI(d!.ci95) ? `${fmt(d!.ci95[0])} to ${fmt(d!.ci95[1])}` : 'CI n/a'})</span>` : 'n/a';
  const kept = (pools: Partial<Record<Pool, { n_included?: number; n_bots?: number }>> | undefined): string => {
    if (!pools) return '';
    const parts = (['P', 'N', 'C'] as const)
      .filter((p) => isNum(pools[p]?.n_included))
      .map((p) => `${p} ${pools[p]!.n_included}`);
    return parts.length ? `<span class="kept">bots in the matrix: ${parts.join(', ')}</span>` : '';
  };
  const thrBins = sens?.active_only?.threshold_frac_bins;
  const thrTapes = sens?.drop_mostly_disabled?.threshold_frac_tapes;
  const label: Record<string, string> = {
    bin1: 'Behavior in 1-step bins',
    bin50: 'Behavior in 50-step bins',
    active_only: `Active bots only (trading in at least ${isNum(thrBins) ? pct(thrBins, 0) : '5%'} of bins)`,
    drop_mostly_disabled: `Without bots disabled on more than ${thrTapes === 0.5 || !isNum(thrTapes) ? 'half' : pct(thrTapes, 0)} of the tapes`,
  };
  const order = ['bin1', 'bin50', 'active_only', 'drop_mostly_disabled'] as const;
  const rows = [
    `<tr><th scope="row">Primary analysis${isNum(e1.bin_size) ? ` (${words(e1.bin_size)}-step bins)` : ''}</th><td class="num">${cell(e1.diffs['C-P'])}</td><td class="num">${cell(e1.diffs['P-N'])}</td></tr>`,
    ...order.map((k) => {
      const sv = sens?.[k];
      if (!sv) return `<tr><th scope="row">${esc(label[k])}</th><td colspan="2">not available yet</td></tr>`;
      return `<tr><th scope="row">${esc(label[k])}${kept(sv.pools)}</th><td class="num">${cell(sv.diffs?.['C-P'])}</td><td class="num">${cell(sv.diffs?.['P-N'])}</td></tr>`;
    }),
  ].join('');
  const wrap = document.createElement('div');
  wrap.className = 'result sens';
  wrap.innerHTML = `<div class="col"><p class="lede">The same two differences under the pre-registered sensitivity analyses. They are reported next to H1 and H2 and do not change the verdicts above.</p></div>
  <div class="table-scroll"><table class="traits sens-table"><thead><tr><th scope="col">Analysis</th><th scope="col">Classic minus persona (H1), 95% CI</th><th scope="col">Persona minus plain (H2), 95% CI</th></tr></thead><tbody>${rows}</tbody></table></div>
  <p class="cap">Differences in minds per bot. ${source('e1.json', e1)}</p>`;
  body.appendChild(wrap);
}
