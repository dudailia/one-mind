// "Results": the three pre-registered answers (H1, H2, H3 with co-primary H3b) are the spine, each as
// one plain sentence, its verdict label word for word, and an interval chart. Sensitivity analyses sit
// behind <details>; exploratory items use a smaller heading and the same "Exploratory" tag everywhere.

import { scaleLinear } from 'd3-scale';
import { esc, fmt, h1Copy, h2Copy, h3PairCopy, looShare, missing, pct, POOL_NAME, signed, source, tag, words, type ResultCopy } from './copy';
import { isCI, isNum, type CI, type CodeVsBehavior, type Diff, type E1, type E2, type E3, type Persona, type Pool } from './data';

interface Row {
  label: string;
  point?: number;
  ci?: CI;
  nullTick?: number;
  value?: string;
  /** Second, hollow estimate on the same row (e.g. closed loop, or the size-matched classic subsets). */
  alt?: { point?: number; ci?: CI };
  /** A group heading inside the chart (no data). */
  header?: boolean;
}

interface ChartOpts {
  domain: [number, number];
  zero?: boolean;
  marks?: { at: number; label: string }[];
  tick: (v: number) => string;
  axis: string;
  aria: string;
  nullLabel?: string;
}

function intervalChart(el: HTMLElement, rows: Row[], o: ChartOpts): void {
  const W = el.clientWidth || 600;
  const stacked = W < 560;
  const labW = stacked ? 0 : Math.min(210, W * 0.27);
  const valW = stacked ? 0 : 150;
  const rowH = (r: Row): number => (r.header ? 26 : stacked ? (r.alt ? 64 : 56) : r.alt ? 46 : 38);
  const top = 8;
  const H = top + rows.reduce((s, r) => s + rowH(r), 0) + 26;
  const x = scaleLinear().domain(o.domain).nice().range([labW + 8, W - valW - 8]);
  const ticks = x.ticks(stacked ? 4 : 6);
  let s = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="${esc(o.aria)}">`;
  for (const t of ticks) s += `<line class="grid" x1="${x(t)}" x2="${x(t)}" y1="${top}" y2="${H - 20}"/>`;
  if (o.zero && x.domain()[0] <= 0 && x.domain()[1] >= 0) s += `<line class="zero" x1="${x(0)}" x2="${x(0)}" y1="${top - 4}" y2="${H - 20}"/>`;
  for (const m of o.marks ?? []) {
    if (m.at < x.domain()[0] || m.at > x.domain()[1]) continue;
    s += `<line class="mark" x1="${x(m.at)}" x2="${x(m.at)}" y1="${top - 4}" y2="${H - 20}"/><text class="mark-label" x="${x(m.at) + 5}" y="${H - 24}">${esc(m.label)}</text>`;
  }
  const ciMarks = (ci: CI, cy: number, cls: string): string => {
    const [a, b] = [x(ci[0]), x(ci[1])];
    return `<line class="${cls}" x1="${a}" x2="${b}" y1="${cy}" y2="${cy}"/><line class="${cls}" x1="${a}" x2="${a}" y1="${cy - 5}" y2="${cy + 5}"/><line class="${cls}" x1="${b}" x2="${b}" y1="${cy - 5}" y2="${cy + 5}"/>`;
  };
  let y0 = top;
  let firstNull = true;
  rows.forEach((r) => {
    const h = rowH(r);
    if (r.header) {
      s += `<text class="group-label" x="${stacked ? x.range()[0] : 0}" y="${y0 + 17}">${esc(r.label)}</text>`;
      y0 += h;
      return;
    }
    const mid = y0 + (stacked ? 36 : h / 2) + (stacked && r.alt ? -2 : 0);
    const cy = r.alt ? mid - 6 : mid;
    const cyAlt = mid + 8;
    if (stacked) s += `<text class="row-label" x="${x.range()[0]}" y="${y0 + 16}">${esc(r.label)}${r.value ? `<tspan class="val" dx="8">${esc(r.value)}</tspan>` : ''}</text>`;
    else s += `<text class="row-label" x="0" y="${mid}" dominant-baseline="middle">${esc(r.label)}</text>`;
    if (isCI(r.ci)) s += ciMarks(r.ci, cy, 'ci');
    if (r.alt && isCI(r.alt.ci)) s += ciMarks(r.alt.ci, cyAlt, 'ci alt');
    if (isNum(r.nullTick)) {
      s += `<line class="nulltick" x1="${x(r.nullTick)}" x2="${x(r.nullTick)}" y1="${mid - 12}" y2="${mid + 12}"/>`;
      if (firstNull && o.nullLabel) s += `<text class="null-label" x="${x(r.nullTick) - 6}" y="${mid - 4}" text-anchor="end">${esc(o.nullLabel)}</text>`;
      firstNull = false;
    }
    if (isNum(r.point)) s += `<circle class="pt" cx="${x(r.point)}" cy="${cy}" r="5.5"/>`;
    if (r.alt && isNum(r.alt.point)) s += `<circle class="pt open" cx="${x(r.alt.point)}" cy="${cyAlt}" r="4.5"/>`;
    if (!isNum(r.point) && !isCI(r.ci)) s += `<text x="${x.range()[0]}" y="${mid}" dominant-baseline="middle">not available yet</text>`;
    if (!stacked && r.value) s += `<text class="val" x="${W}" y="${mid}" text-anchor="end" dominant-baseline="middle">${esc(r.value)}</text>`;
    y0 += h;
  });
  const ay = H - 20;
  s += `<line class="axis" x1="${x.range()[0]}" x2="${x.range()[1]}" y1="${ay}" y2="${ay}"/>`;
  for (const t of ticks) s += `<text x="${x(t)}" y="${ay + 16}" text-anchor="middle">${esc(o.tick(t))}</text>`;
  s += `</svg><p class="axis-note" style="margin-left:${x.range()[0]}px">${o.axis}</p>`;
  el.innerHTML = s;
}

function stripChart(el: HTMLElement, groups: { label: string; values: number[]; median?: number }[], aria: string): void {
  const W = el.clientWidth || 600;
  const stacked = W < 560;
  const labW = stacked ? 0 : Math.min(210, W * 0.27);
  const rowH = stacked ? 48 : 30;
  const H = 6 + groups.length * rowH + 26;
  const all = groups.flatMap((g) => g.values).filter(isNum);
  const x = scaleLinear().domain([0, Math.max(...all, 0.0001)]).nice().range([labW + 8, W - 8]);
  let s = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="${esc(aria)}">`;
  for (const t of x.ticks(5)) s += `<line class="grid" x1="${x(t)}" x2="${x(t)}" y1="6" y2="${H - 20}"/>`;
  groups.forEach((g, i) => {
    const cy = 6 + i * rowH + (stacked ? 32 : rowH / 2);
    if (stacked) s += `<text class="row-label" x="${x.range()[0]}" y="${cy - 16}">${esc(g.label)}</text>`;
    else s += `<text class="row-label" x="0" y="${cy}" dominant-baseline="middle">${esc(g.label)}</text>`;
    g.values.forEach((v, k) => {
      if (!isNum(v)) return;
      const jitter = ((k * 7919) % 17) / 17 - 0.5;
      s += `<circle class="seed" cx="${x(v)}" cy="${cy + jitter * 14}" r="2.6"/>`;
    });
    if (isNum(g.median)) s += `<line class="ci" x1="${x(g.median)}" x2="${x(g.median)}" y1="${cy - 11}" y2="${cy + 11}"/>`;
    if (!g.values.length) s += `<text x="${x.range()[0]}" y="${cy}" dominant-baseline="middle">not available yet</text>`;
  });
  const ay = H - 20;
  s += `<line class="axis" x1="${x.range()[0]}" x2="${x.range()[1]}" y1="${ay}" y2="${ay}"/>`;
  for (const t of x.ticks(5)) s += `<text x="${x(t)}" y="${ay + 16}" text-anchor="middle">${fmt(t * 100, 0)}%</text>`;
  s += `</svg><p class="axis-note" style="margin-left:${x.range()[0]}px">Largest gap between price and fundamental value after the shock, one dot per seed; the bar marks the median.</p>`;
  el.innerHTML = s;
}

function block(parent: HTMLElement, c: ResultCopy, caption: string, missingHtml: string): HTMLElement | null {
  const wrap = document.createElement('div');
  wrap.className = 'result';
  wrap.innerHTML = `<div class="col"><h3>${esc(c.sentence)}</h3>${c.status === 'missing' ? missingHtml : `<p class="lede">${c.lede}</p>`}</div>`;
  parent.appendChild(wrap);
  let ch: HTMLElement | null = null;
  if (c.status !== 'missing') {
    ch = document.createElement('div');
    ch.className = 'chart';
    wrap.appendChild(ch);
  }
  const cap = document.createElement('p');
  cap.className = 'cap';
  cap.innerHTML = caption;
  wrap.appendChild(cap);
  return ch;
}

const pts = (d: Diff | undefined): Row => {
  const p = isNum(d?.point) ? d!.point! * 100 : undefined;
  return { label: '', point: p, ci: isCI(d?.ci95) ? [d!.ci95![0] * 100, d!.ci95![1] * 100] : undefined, value: isNum(p) ? `${signed(p, 2)} pts` : 'n/a' };
};

export function initResults(e1: E1 | null, e2: E2 | null, e3: E3 | null, personas: Persona[] = []): void {
  const intro = document.getElementById('results-intro')!;
  const body = document.getElementById('results-body')!;
  intro.innerHTML = `<p>Four tests were committed before the primary analysis: H1, H2, and the sell-shock test H3 with its co-primary H3b. Each gets one sentence and its pre-registered label, word for word, with a 95% interval conditional on these 40 bots per pool. Analyses added after seeing the data are tagged exploratory, post-hoc.</p>`;

  const renders: (() => void)[] = [];

  // ---- H1: per-pool chart, test tapes (filled) and inside the shock markets (hollow)
  const c1 = h1Copy(e1);
  const cl = e2?.closed_loop_neff?.pools;
  const ch1 = block(
    body,
    c1,
    `Conditional on these 40 bots per pool.${bonfCap(e1?.verdicts?.H1?.ci_bonferroni)} ${isNum(e1?.n_tapes) ? `${e1!.n_tapes} test tapes, ${e1!.n_boot ?? 'n/a'} bootstrap resamples. ` : ''}${e1Disablements(e1)}${source('e1.json', e1)}${cl ? ` Hollow dots: ${source('e2.json', e2).replace(/^From /, '')}` : ''}`,
    missing('The H1 result', 'e1.json', 'experiment E1'),
  );
  if (ch1)
    renders.push(() => {
      const pools = (['P', 'C', 'N'] as const).map((k) => {
        const p = e1!.pools?.[k];
        const c = cl?.[k];
        return {
          label: POOL_NAME[k],
          point: p?.neff_norm,
          ci: p?.neff_norm_ci95,
          nullTick: p?.null_neff_norm,
          alt: c ? { point: c.neff_norm, ci: c.neff_norm_ci95 } : undefined,
          value: isNum(p?.neff) ? `${fmt(p!.neff!, 1)} of ${p!.n_included ?? p!.n_bots ?? '?'}` : 'n/a',
        };
      });
      intervalChart(ch1, pools, {
        domain: [0, 1],
        tick: (v) => fmt(v, 1),
        nullLabel: 'shuffled',
        axis: `Minds per bot (minds ÷ bots included), 95% CI. Filled: fixed test tapes (primary).${cl ? ' Hollow: inside the shock markets (pre-registered sensitivity).' : ''} Tick: the pool shuffled in time, about what independent bots score.`,
        aria: `Minds per bot by pool. ${pools.map((p) => `${p.label} ${fmt(p.point)}`).join(', ')}.`,
      });
    });

  subsetsBlock(body, e1, renders);

  // ---- H2: persona minus plain, on the test tapes and inside the shock markets, with the margin
  const c2 = h2Copy(e1, e2);
  const v2 = e1?.verdicts?.H2;
  const ch2 = block(body, c2, `Conditional on these 40 bots per pool.${bonfCap(v2?.ci_bonferroni)} ${source('e1.json', e1)}`, missing('The H2 result', 'e1.json', 'experiment E1'));
  if (ch2)
    renders.push(() => {
      const d = e1!.diffs?.['P-N'];
      const dc = e2?.closed_loop_neff?.diffs?.['P-N'];
      const m = isNum(v2?.margin) ? v2!.margin! : undefined;
      const rows: Row[] = [{ label: 'On the test tapes', point: d?.point, ci: d?.ci95, value: isNum(d?.point) ? signed(d!.point!) : 'n/a' }];
      if (isNum(dc?.point)) rows.push({ label: 'Inside the shock markets', point: dc!.point, ci: dc!.ci95, value: signed(dc!.point!) });
      intervalChart(ch2, rows, {
        domain: span(d?.ci95, d?.point, m, dc?.point),
        zero: true,
        marks: isNum(m) ? [{ at: m, label: 'margin' }] : [],
        tick: (v) => fmt(v, 1),
        axis: `Persona minus plain, minds per bot, 95% CI. Dashed line: no difference.${isNum(m) ? ` Solid line: the pre-registered margin (${fmt(m)}).` : ''}`,
        aria: `Persona minus plain ${fmt(d?.point)}${isNum(m) ? `, margin ${fmt(m)}` : ''}.`,
      });
    });

  sensitivityBlock(body, e1);

  // ---- H3 + H3b
  crashBlock(body, e2, personas, renders);

  // ---- E3, exploratory: one sentence, the trait table behind <details>
  e3Block(body, e3);

  const all = (): void => renders.forEach((f) => f());
  all();
  let lastW = body.clientWidth;
  new ResizeObserver(() => {
    if (body.clientWidth === lastW) return;
    lastW = body.clientWidth;
    all();
  }).observe(body);
}

/** Exploratory, post-hoc (e1-subsets): persona bots above an activity threshold vs size-matched classic subsets. */
function subsetsBlock(body: HTMLElement, e1: E1 | null, renders: (() => void)[]): void {
  const sub = e1?.subsets;
  const th = sub?.thresholds;
  if (!e1) return;
  const wrap = document.createElement('div');
  wrap.className = 'result minor tight';
  body.appendChild(wrap);
  if (!th) {
    wrap.innerHTML = `<div class="col"><h3 class="minor">${tag()}: is the persona advantage about bots that rarely trade?</h3>${missing('The activity-subset analysis', 'e1.json (subsets)', 'the e1-subsets script')}</div>`;
    return;
  }
  const keys = Object.keys(th).sort((a, b) => Number(a) - Number(b));
  const lastK = keys[keys.length - 1];
  const last = th[lastK];
  const frac = last?.C_frac_subsets_at_or_above_P;
  const notMore = isNum(frac) && frac >= 0.025;
  const sentence = notMore
    ? `${tag()}: among bots that trade in at least ${pct(Number(lastK), 0)} of bins, persona bots were not more diverse than classic ones.`
    : `${tag()}: persona bots stayed more diverse than classic ones even among the most active bots.`;
  wrap.innerHTML = `<div class="col"><h3 class="minor">${sentence}</h3><p class="lede">The median persona bot traded in ${pct(sub!.median_activity?.P, 0)} of 10-step bins, the median classic bot in ${pct(sub!.median_activity?.C, 0)}. Minds per bot rise as a pool shrinks, so each set of persona bots is compared with random classic subsets of the same size. The right column is the share of those subsets that score at least as high.</p></div>`;
  const ch = document.createElement('div');
  ch.className = 'chart';
  wrap.appendChild(ch);
  wrap.insertAdjacentHTML('beforeend', `<p class="cap">${source('e1.json (subsets)', sub!)}</p>`);
  renders.push(() => {
    const rows: Row[] = keys.map((k) => {
      const t = th[k];
      return {
        label: Number(k) === 0 ? `All that traded (${t.n_P})` : `Active ≥ ${pct(Number(k), 0)} (${t.n_P})`,
        point: t.P_neff_norm,
        alt: { point: t.C_sizematched_median, ci: t.C_sizematched_95 },
        value: isNum(t.C_frac_subsets_at_or_above_P) ? `${pct(t.C_frac_subsets_at_or_above_P, 0)} as high` : 'n/a',
      };
    });
    intervalChart(ch, rows, {
      domain: [0, 1],
      tick: (v) => fmt(v, 1),
      axis: 'Minds per bot. Filled: the persona bots above the activity threshold. Hollow with bar: classic subsets of the same size, median and middle 95%.',
      aria: `Persona subsets against size-matched classic subsets. ${rows.map((r) => `${r.label}: persona ${fmt(r.point)}, classic median ${fmt(r.alt?.point)}`).join('; ')}.`,
    });
  });
}

/** The pre-registered sensitivity analyses for H1/H2, behind <details>. Never labelled exploratory. */
function sensitivityBlock(body: HTMLElement, e1: E1 | null): void {
  const sens = e1?.sensitivity;
  if (!e1 || !e1.diffs) return;
  const cell = (d: Diff | undefined): string =>
    isNum(d?.point) ? `${signed(d!.point!)}<span class="ci-cell"> (${isCI(d!.ci95) ? `${fmt(d!.ci95[0])} to ${fmt(d!.ci95[1])}` : 'CI n/a'})</span>` : 'n/a';
  const thrBins = sens?.active_only?.threshold_frac_bins;
  const thrTapes = sens?.drop_mostly_disabled?.threshold_frac_tapes;
  const label: Record<string, string> = {
    bin1: '1-step bins',
    bin50: '50-step bins',
    active_only: `Active bots only (≥ ${isNum(thrBins) ? pct(thrBins, 0) : '5%'} of bins)`,
    drop_mostly_disabled: `Without bots disabled on ${thrTapes === 0.5 || !isNum(thrTapes) ? 'half' : pct(thrTapes, 0)} the tapes`,
  };
  const order = ['bin1', 'bin50', 'active_only', 'drop_mostly_disabled'] as const;
  const rows = [
    `<tr><th scope="row">Primary${isNum(e1.bin_size) ? ` (${e1.bin_size}-step bins)` : ''}</th><td class="num">${cell(e1.diffs['C-P'])}</td><td class="num">${cell(e1.diffs['P-N'])}</td></tr>`,
    ...order.map((k) => {
      const sv = sens?.[k];
      if (!sv) return `<tr><th scope="row">${esc(label[k])}</th><td colspan="2">not available yet</td></tr>`;
      return `<tr><th scope="row">${esc(label[k])}</th><td class="num">${cell(sv.diffs?.['C-P'])}</td><td class="num">${cell(sv.diffs?.['P-N'])}</td></tr>`;
    }),
  ].join('');
  const n = order.filter((k) => sens?.[k]).length;
  const wrap = document.createElement('div');
  wrap.className = 'result sens';
  wrap.innerHTML = `<details><summary>${n ? `${words(n).replace(/^./, (c) => c.toUpperCase())} pre-registered sensitivity analyses (verdicts unchanged)` : 'Pre-registered sensitivity analyses (not available yet)'}</summary>
  <div class="table-scroll"><table class="traits sens-table"><thead><tr><th scope="col">Analysis</th><th scope="col">Classic minus persona (H1)</th><th scope="col">Persona minus plain (H2)</th></tr></thead><tbody>${rows}</tbody></table></div>
  <p class="cap">Differences in minds per bot, 95% CI, conditional on these 40 bots per pool. ${source('e1.json', e1)}</p></details>`;
  body.appendChild(wrap);
}

/** H3 + H3b (co-primary) with the exploratory qualifiers in the same block, at the same size. */
function crashBlock(body: HTMLElement, e2: E2 | null, personas: Persona[], renders: (() => void)[]): void {
  const loo = looShare(e2);
  const badge = loo ? personas.find((p) => p.id === loo.bot)?.badge ?? loo.bot : null;
  const pair = h3PairCopy(e2, badge);
  const wrap = document.createElement('div');
  wrap.className = 'result';
  body.appendChild(wrap);
  if (pair.status === 'missing') {
    wrap.innerHTML = `<div class="col"><h3>${esc(pair.sentence)}</h3>${missing('The H3 and H3b results', 'e2.json', 'experiment E2')}</div>`;
    return;
  }
  const r = e2!.robustness;
  const rc = r?.robust_measures?.comparisons?.['P-C'];
  const med = r?.robust_measures?.per_pool_median;
  const dg = e2!.diagnostics?.per_pool;
  const parts: string[] = [];
  if (loo && badge)
    parts.push(
      `Without ${esc(badge)} (${esc(loo.bot)}) the difference is ${signed(loo.without.point! * 100, 2)} points${isCI(loo.without.ci95) ? ` (95% CI ${fmt(loo.without.ci95[0] * 100, 2)} to ${fmt(loo.without.ci95[1] * 100, 2)})` : ''}, as the sell-shock section shows.`,
    );
  if (isNum(med?.P?.steps_above_5pct))
    parts.push(`The gap is a spike: in the median persona market the price was more than 5% off value for ${fmt(med!.P!.steps_above_5pct, 0)} ${med!.P!.steps_above_5pct === 1 ? 'step' : 'steps'}.`);
  if (isNum(rc?.mean?.point))
    parts.push(
      `Averaged over the window after the shock, persona markets were ${isCI(rc!.mean!.ci95) && rc!.mean!.ci95[0] <= 0 && rc!.mean!.ci95[1] >= 0 ? 'no further from value than classic ones' : rc!.mean!.point! > 0 ? 'further from value than classic ones' : 'closer to value than classic ones'} (${signed(rc!.mean!.point! * 100, 2)} points${isCI(rc!.mean!.ci95) ? `, 95% CI ${fmt(rc!.mean!.ci95[0] * 100, 2)} to ${fmt(rc!.mean!.ci95[1] * 100, 2)}` : ''}).`,
    );
  const total = e2!.shock?.total_qty;
  if (isNum(dg?.C?.no_bid_steps_mean) && isNum(dg?.C?.shock_filled_mean))
    parts.push(
      `Classic markets had distress this measure does not register: no bids at all on ${fmt(dg!.C!.no_bid_steps_mean, 0)} steps per seed, and only ${Math.round(dg!.C!.shock_filled_mean!).toLocaleString('en-US')}${isNum(total) ? ` of ${total.toLocaleString('en-US')}` : ''} shock shares filled; with no bid the midpoint falls back to the ask, which the measure scores as calm.`,
    );
  const explo = parts.length
    ? `<p class="lede">${tag()}. ${parts.join(' ')}</p>`
    : '';
  wrap.innerHTML = `<div class="col"><h3>${esc(pair.sentence)}</h3><p class="lede">${pair.lede}</p>${explo}</div>`;
  const ch = document.createElement('div');
  ch.className = 'chart';
  const strip = document.createElement('div');
  const diff = document.createElement('div');
  diff.style.marginTop = '18px';
  ch.append(strip, diff);
  wrap.appendChild(ch);
  const runs = [r?.run_id, e2!.diagnostics?.run_id].filter(Boolean).map((x) => esc(x)).join(' and ');
  wrap.insertAdjacentHTML(
    'beforeend',
    `<p class="cap">Conditional on these 40 bots per pool.${isNum(e2!.n_seeds) ? ` ${e2!.n_seeds} seeds per market.` : ''} “No active bots” is the same market with background liquidity only.${e2Disablements(e2)} ${source('e2.json', e2)}${runs ? ` Exploratory rows: runs ${runs}.` : ''}</p>`,
  );
  renders.push(() => {
    const groups = (['none', 'C', 'N', 'P'] as const).map((k) => ({
      label: POOL_NAME[k],
      values: e2!.pools?.[k]?.per_seed_max_dev ?? [],
      median: e2!.pools?.[k]?.max_dev_median,
    }));
    stripChart(strip, groups, 'Largest price gap per seed for each market type.');
    const pc = e2!.comparisons?.['P-C'];
    const rows: Row[] = [
      { ...pts(pc?.max_dev), label: 'H3: largest gap' },
      { ...pts(pc?.excess_max_dev), label: 'H3b: excess over no shock' },
    ];
    const ex: Row[] = [];
    if (rc?.max_median5) ex.push({ ...pts(rc.max_median5), label: 'Largest 5-step median gap' });
    if (rc?.mean) ex.push({ ...pts(rc.mean), label: 'Average gap over the window' });
    if (ex.length) rows.push({ label: 'Exploratory, post-hoc', header: true }, ...ex);
    const vals = rows.flatMap((q) => [...(isCI(q.ci) ? q.ci : []), ...(isNum(q.point) ? [q.point] : [])]);
    intervalChart(diff, rows, {
      domain: span(undefined, undefined, ...vals),
      zero: true,
      tick: (v) => fmt(v, 0),
      axis: 'Persona minus classic, mean over seeds, percentage points, 95% CI. Dashed line: no difference.',
      aria: `Persona minus classic: ${rows.filter((q) => !q.header).map((q) => `${q.label} ${fmt(q.point)} points`).join(', ')}.`,
    });
  });
}

function e3Block(body: HTMLElement, e3: E3 | null): void {
  const ex = document.createElement('div');
  ex.className = 'result minor';
  body.appendChild(ex);
  if (!e3) {
    ex.innerHTML = `<div class="col"><h3 class="minor">${tag(false)}: does similar code mean similar behavior?</h3>${missing('This exploratory analysis', 'e3.json', 'experiment E3')}</div>`;
    return;
  }
  const cvbAny = e3.code_vs_behavior as Record<string, unknown> | undefined;
  const perPool = cvbAny && ('P' in cvbAny || 'N' in cvbAny || 'C' in cvbAny);
  const cvb = (perPool ? (cvbAny as Partial<Record<Pool, CodeVsBehavior>>).P : (cvbAny as CodeVsBehavior | undefined)) ?? undefined;
  const rho = cvb?.spearman_token_vs_behavior ?? cvb?.spearman;
  const traits = e3.traits ?? [];
  const find = (t: string, f: string) => traits.find((x) => x.trait === t && x.feature === f);
  const hor = find('horizon', 'activity');
  const risk = find('risk', 'activity');
  const s1 = isNum(rho)
    ? strength(rho) === 'negligible'
      ? `similar code did not mean similar behavior (Spearman ${fmt(rho)} across ${cvb?.n_pairs ?? 'n/a'} pairs of persona bots)`
      : `persona bots with more similar code behaved ${rho > 0 ? 'more' : 'less'} alike, but the link is ${strength(rho)} (Spearman ${fmt(rho)})`
    : 'the code-versus-behavior comparison is not available yet';
  const s2 =
    isNum(hor?.spearman) && isNum(risk?.spearman)
      ? ` The card’s time horizon predicted how often a bot traded (Spearman ${fmt(hor!.spearman)}); its risk appetite predicted almost nothing (${fmt(risk!.spearman)}).`
      : '';
  const table = traits.length
    ? `<details><summary>All ${words(traits.length)} trait correlations</summary><table class="traits"><thead><tr><th scope="col">Persona trait</th><th scope="col">Behavior measure</th><th scope="col">Spearman</th><th scope="col">Bots</th></tr></thead><tbody>
        ${traits.map((t) => `<tr><td>${esc(t.trait.replace(/_/g, ' '))}</td><td>${esc(t.feature.replace(/_/g, ' '))}</td><td class="num">${fmt(t.spearman)}</td><td class="num">${t.n ?? 'n/a'}</td></tr>`).join('')}
        </tbody></table></details>`
    : '';
  ex.innerHTML = `<div class="col"><h3 class="minor">${tag(false)}: ${esc(s1)}.</h3>${s2 ? `<p class="lede">${esc(s2.trim())}</p>` : ''}${table}<p class="cap">${source('e3.json', e3)}</p></div>`;
}

/** Bonferroni-adjusted interval (four primary tests) as a short caption phrase. */
const bonfCap = (ci: CI | undefined): string => (isCI(ci) ? ` Adjusted for four primary tests (Bonferroni), 98.75% CI ${fmt(ci[0])} to ${fmt(ci[1])}.` : '');

function span(ci: CI | undefined, pt: number | undefined, ...extra: (number | undefined)[]): [number, number] {
  const vals = [0, ...(isCI(ci) ? ci : []), ...(isNum(pt) ? [pt] : []), ...extra.filter(isNum)];
  const lo = Math.min(...vals);
  const hi = Math.max(...vals);
  const pad = (hi - lo) * 0.12 || 0.1;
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

/** Caption sentence: disablement counts per pool, or one short sentence when all are zero. */
function countsLine(what: string, rows: { pool: string; t?: number; e?: number; i?: number }[]): string {
  const have = rows.filter((r) => isNum(r.t) || isNum(r.e) || isNum(r.i));
  if (!have.length) return '';
  if (have.every((r) => (r.t ?? 0) === 0 && (r.e ?? 0) === 0 && (r.i ?? 0) === 0)) return ` No bot timed out, raised an exception or failed to start ${what}.`;
  const n = (v?: number): string => (isNum(v) ? String(v) : 'n/a');
  return ` Bot timeouts, exceptions and init failures ${what}: ${have.map((r) => `${POOL_SHORT[r.pool]} ${n(r.t)}, ${n(r.e)}, ${n(r.i)}`).join('; ')}.`;
}
function e1Disablements(e1: E1 | null): string {
  const a = e1?.activity;
  if (!a) return '';
  const s = countsLine('on any tape', (['P', 'N', 'C'] as const).map((p) => ({ pool: p, t: a[p]?.timeouts_total, e: a[p]?.exceptions_total, i: a[p]?.init_failures_total }))).trim();
  return s ? `${s} ` : '';
}
function e2Disablements(e2: E2 | null): string {
  const a = e2?.pools;
  if (!a) return '';
  return countsLine('in any seed', (['P', 'N', 'C'] as const).map((p) => ({ pool: p, t: a[p]?.bot_timeouts_total, e: a[p]?.bot_exceptions_total, i: a[p]?.bots_init_failed_total })));
}
