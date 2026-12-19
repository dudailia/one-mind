// "Results": the three pre-registered answers (H1, H2, H3 with co-primary H3b) are the spine, each as
// one plain sentence, its verdict label word for word, and an interval chart. Sensitivity analyses sit
// behind <details>; exploratory items use a smaller heading and the same "Exploratory" tag everywhere.

import { scaleLinear } from 'd3-scale';
import { botHref } from './badge';
import { bonf, esc, fmt, h1Copy, h2Copy, h3PairCopy, looBots, looTiers, missing, pct, POOL_NAME, signed, source, stretches, tag, tagEnd, words, type ResultCopy, rid } from './copy';
import { isCI, isNum, type CI, type Diff, type E1, type E2, type E3, type Persona } from './data';

export interface Row {
  label: string;
  point?: number;
  ci?: CI;
  nullTick?: number;
  value?: string;
  /** Second estimate on the same row. Site rule (iteration 7): filled = pre-registered, hollow = exploratory.
   *  mark 'pre' = small filled --ink-2 dot (a pre-registered sensitivity, e.g. inside the shock markets);
   *  mark 'square' = small filled --ink-2 square (a comparison distribution, e.g. size-matched classic subsets). */
  alt?: { point?: number; ci?: CI; mark?: 'pre' | 'square' };
  /** Exploratory estimate that is the subject of its chart: hollow dot, --ink-2 bar, value stays --ink. */
  explo?: boolean;
  /** Reference value drawn as a short --ink tick (no dot, no bar): a pre-registered pool re-plotted for reference. */
  ref?: number;
  /** A group heading inside the chart (no data). */
  header?: boolean;
  /** A pit badge drawn before the label, linked to the bot's page (leave-one-out rows). */
  badge?: { letters: string; jacket?: string; href: string };
  /** Drawn at reference weight: hollow dot, --ink-2 bar, regular-weight --ink-2 value (exploratory rows
   *  under pre-registered ones, or pre-registered reference rows inside an exploratory chart). */
  secondary?: boolean;
  /** A short grey tag after the label (e.g. "pre-registered"). */
  tag?: string;
  /** Shorter label for phones (stacked rows), where label, tag and value share one line (iteration 12). */
  short?: string;
}

interface ChartOpts {
  domain: [number, number];
  zero?: boolean;
  marks?: { at: number; label: string }[];
  tick: (v: number) => string;
  axis: string;
  aria: string;
  nullLabel?: string;
  /** Tighter rows (the H3 difference chart and the replication module): the row height in px. */
  compact?: number;
  /** Row-label column width on wide screens (default about 27% of the chart, at most 210 px). */
  labelWidth?: number;
}

export function intervalChart(el: HTMLElement, rows: Row[], o: ChartOpts): void {
  const W = el.clientWidth || 600;
  const stacked = W < 560;
  const labW = stacked ? 0 : Math.min(o.labelWidth ?? 210, W * (o.labelWidth ? 0.36 : 0.27));
  // The value sits 16 px right of the plot, not in a detached column (critique round 2, SHOULD-7).
  const valW = stacked ? 0 : Math.min(132, Math.max(96, W * 0.12));
  const rowH = (r: Row): number => (o.compact ? (r.header ? 28 : stacked ? 36 : o.compact) : r.header ? 26 : stacked ? (r.alt ? 64 : 56) : r.alt ? 46 : 38);
  const top = 8;
  const H = top + rows.reduce((s, r) => s + rowH(r), 0) + 26;
  const x = scaleLinear().domain(o.domain).nice().range([labW + 8, W - valW - 8]);
  const ticks = x.ticks(stacked ? 4 : 6);
  // A chart whose rows carry badge links is a named group, not an image: an image may not hold focusable parts
  // (axe nested-interactive, sprint r3). Charts without links stay role="img".
  const role = rows.some((r) => r.badge) ? 'group' : 'img';
  let s = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="${role}" aria-label="${esc(o.aria)}">`;
  // Phones (stacked rows): grid and zero lines are drawn only inside each row's plot band, with a gap above
  // and below, so no vertical line runs through a row label (critique round 3, SHOULD-2; round 2's per-row
  // zero line touched the next label and the full-height grid line still crossed every label).
  const bands: [number, number][] = [];
  {
    let yy = top;
    for (const r of rows) {
      const h = rowH(r);
      if (!r.header) bands.push([yy + (o.compact ? 21 : 24), yy + h - 3]);
      yy += h;
    }
  }
  const vline = (cls: string, xv: number, y1: number, y2: number): string => `<line class="${cls}" x1="${xv}" x2="${xv}" y1="${y1}" y2="${y2}"/>`;
  for (const t of ticks) s += stacked ? bands.map(([a, b]) => vline('grid', x(t), a, b)).join('') : vline('grid', x(t), top, H - 20);
  if (o.zero && x.domain()[0] <= 0 && x.domain()[1] >= 0) {
    if (!stacked) s += vline('zero', x(0), top - 4, H - 20);
    else s += bands.map(([a, b]) => vline('zero', x(0), a, b)).join('');
  }
  for (const m of o.marks ?? []) {
    if (m.at < x.domain()[0] || m.at > x.domain()[1]) continue;
    s += `<line class="mark" x1="${x(m.at)}" x2="${x(m.at)}" y1="${top - 4}" y2="${H - 20}"/><text class="mark-label" x="${x(m.at) + 5}" y="${H - 24}">${esc(m.label)}</text>`;
  }
  // When the interval is narrower than the dot, draw no caps (critique round 2, SHOULD-8).
  const ciMarks = (ci: CI, cy: number, cls: string): string => {
    const [a, b] = [x(ci[0]), x(ci[1])];
    if (b - a < 14) return '';
    return `<line class="${cls}" x1="${a}" x2="${b}" y1="${cy}" y2="${cy}"/><line class="${cls}" x1="${a}" x2="${a}" y1="${cy - 5}" y2="${cy + 5}"/><line class="${cls}" x1="${b}" x2="${b}" y1="${cy - 5}" y2="${cy + 5}"/>`;
  };
  let y0 = top;
  let firstNull = true;
  rows.forEach((r) => {
    const h = rowH(r);
    if (r.header) {
      s += `<text class="group-label" x="${stacked ? x.range()[0] : 0}" y="${y0 + h - 9}">${esc(r.label)}</text>`;
      y0 += h;
      return;
    }
    const mid = y0 + (stacked ? (o.compact ? 27 : 36) : h / 2) + (stacked && r.alt ? -2 : 0);
    const cy = r.alt ? mid - 6 : mid;
    const cyAlt = mid + 8;
    const bw = 34;
    const bh = 22;
    const bx = stacked ? x.range()[0] : 0;
    const by = stacked ? y0 - 1 : mid - bh / 2;
    if (r.badge) {
      const fill = r.badge.jacket ? `var(--${r.badge.jacket})` : 'var(--plain)';
      s += `<a href="${esc(r.badge.href)}" aria-label="Open ${esc(r.badge.letters)}’s page"><g class="row-badge" transform="translate(${bx},${by})"><rect class="focus-ring" x="-3" y="-3" width="${bw + 6}" height="${bh + 6}" rx="3"/><rect width="${bw}" height="${bh}" rx="2" fill="${fill}"/><rect x="2.5" y="5" width="${bw - 5}" height="${bh - 7.5}" rx="1" fill="var(--plate)"/><text class="loo-badge" x="${bw / 2}" y="${5 + (bh - 7.5) / 2 + 0.5}" text-anchor="middle" dominant-baseline="middle">${esc(r.badge.letters)}</text></g></a>`;
    }
    const lx = r.badge ? bw + 8 : 0;
    const sec = r.secondary ? ' sec' : '';
    const tagT = r.tag ? `<tspan class="row-tag" dx="6">${esc(r.tag)}</tspan>` : '';
    if (stacked) s += `<text class="row-label" x="${x.range()[0] + lx}" y="${y0 + (o.compact ? 14 : 16)}">${esc(r.short ?? r.label)}${tagT}${r.value ? `<tspan class="val${sec}" dx="8">${esc(r.value)}</tspan>` : ''}</text>`;
    else s += `<text class="row-label" x="${lx}" y="${mid}" dominant-baseline="middle">${esc(r.label)}${tagT}</text>`;
    if (isCI(r.ci)) s += ciMarks(r.ci, cy, `ci${sec || (r.explo ? ' sec' : '')}`);
    if (r.alt && isCI(r.alt.ci)) s += ciMarks(r.alt.ci, cyAlt, 'ci alt');
    if (isNum(r.ref)) s += `<line class="reftick" x1="${x(r.ref)}" x2="${x(r.ref)}" y1="${cy - 7}" y2="${cy + 7}"/>`;
    if (isNum(r.nullTick)) {
      s += `<line class="nulltick" x1="${x(r.nullTick)}" x2="${x(r.nullTick)}" y1="${mid - 12}" y2="${mid + 12}"/>`;
      if (firstNull && o.nullLabel) s += `<text class="null-label" x="${x(r.nullTick) - 6}" y="${mid - 4}" text-anchor="end">${esc(o.nullLabel)}</text>`;
      firstNull = false;
    }
    if (isNum(r.point))
      s += r.secondary ? `<circle class="pt open sec" cx="${x(r.point)}" cy="${cy}" r="4.5"/>` : r.explo ? `<circle class="pt open" cx="${x(r.point)}" cy="${cy}" r="4.5"/>` : `<circle class="pt" cx="${x(r.point)}" cy="${cy}" r="5.5"/>`;
    if (r.alt && isNum(r.alt.point)) {
      const ax = x(r.alt.point);
      s += r.alt.mark === 'pre' ? `<circle class="pt pre" cx="${ax}" cy="${cyAlt}" r="3.5"/>` : r.alt.mark === 'square' ? `<rect class="pt pre" x="${ax - 4}" y="${cyAlt - 4}" width="8" height="8"/>` : `<circle class="pt open" cx="${ax}" cy="${cyAlt}" r="4.5"/>`;
    }
    if (!isNum(r.point) && !isCI(r.ci) && !isNum(r.ref)) s += `<text x="${x.range()[0]}" y="${mid}" dominant-baseline="middle">not available yet</text>`;
    if (!stacked && r.value) s += `<text class="val${sec}" x="${x.range()[1] + 16}" y="${mid}" dominant-baseline="middle">${esc(r.value)}</text>`;
    y0 += h;
  });
  const ay = H - 20;
  s += `<line class="axis" x1="${x.range()[0]}" x2="${x.range()[1]}" y1="${ay}" y2="${ay}"/>`;
  // Edge labels anchored inward so none is clipped at the drawing's edge (critique v2-1, fix 6: "0.0" on phones).
  for (const t of ticks) s += `<text x="${x(t)}" y="${ay + 16}" text-anchor="${x(t) < 18 ? 'start' : x(t) > W - 18 ? 'end' : 'middle'}">${esc(o.tick(t))}</text>`;
  // One caption, at the text column (critique round 2, SHOULD-6): the axis note leads the source caption.
  s += `</svg>`;
  el.innerHTML = s;
  const cap = el.parentElement?.querySelector<HTMLElement>(':scope > p.cap') ?? el.closest('.result')?.querySelector<HTMLElement>(':scope > p.cap');
  if (cap) {
    cap.querySelector('.axis-lead')?.remove();
    cap.insertAdjacentHTML('afterbegin', `<span class="axis-lead">${o.axis} </span>`);
  }
}

function block(parent: HTMLElement, c: ResultCopy, caption: string, missingHtml: string, withChart = true): HTMLElement | null {
  const wrap = document.createElement('div');
  wrap.className = 'result';
  wrap.innerHTML = `<div class="col"><h3>${esc(c.sentence)}</h3>${c.status === 'missing' ? missingHtml : `<p class="lede">${c.lede}</p>`}</div>`;
  parent.appendChild(wrap);
  let ch: HTMLElement | null = null;
  if (c.status !== 'missing' && withChart) {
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
  const nPer = e1?.pools?.P?.n_bots;
  const perPool = isNum(nPer) ? `these ${nPer} bots per pool` : 'these bots';
  const tests = bonf().tests;
  intro.innerHTML = `<p>${tests.charAt(0).toUpperCase() + tests.slice(1)} were committed before the analysis (H1, H2, H3 and its co-primary H3b); each shows its label word for word, with 95% intervals conditional on ${perPool}. Where no bar is visible, the interval is narrower than the dot. In every chart a filled dot is a pre-registered result, a hollow dot an exploratory one, and a short tick a reference value.</p>`;
  const cond = `Conditional on ${perPool}.`;

  const renders: (() => void)[] = [];

  // ---- H1: per-pool chart, test tapes (filled) and inside the shock markets (small filled grey dot: pre-registered)
  const c1 = h1Copy(e1);
  const cl = e2?.closed_loop_neff?.pools;
  // Denominator (critique round 2, SHOULD-9): persona minds are divided by the bots that traded.
  const P1 = e1?.pools?.P;
  const denom =
    isNum(P1?.neff) && isNum(P1?.n_bots) && isNum(P1?.n_included) && P1!.n_included! < P1!.n_bots!
      ? ` Minds per bot divide by the bots that traded: the ${words(P1!.n_bots! - P1!.n_included!)} persona ${P1!.n_bots! - P1!.n_included! === 1 ? 'bot' : 'bots'} that never traded ${P1!.n_bots! - P1!.n_included! === 1 ? 'is' : 'are'} left out; dividing by ${P1!.n_bots} gives ${fmt(P1!.neff! / P1!.n_bots!)}.`
      : '';
  const ch1 = block(
    body,
    c1,
    `${cond}${denom}${bonfCap(e1?.verdicts?.H1?.ci_bonferroni)} ${source('e1.json', e1)}${cl ? ` Small grey dots: ${source('e2.json', e2).replace(/^From /, '')}` : ''}`,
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
          alt: c ? { point: c.neff_norm, ci: c.neff_norm_ci95, mark: 'pre' as const } : undefined,
          value: isNum(p?.neff) ? `${fmt(p!.neff!, 1)} of ${p!.n_included ?? p!.n_bots ?? '?'}` : 'n/a',
        };
      });
      intervalChart(ch1, pools, {
        domain: [0, 1],
        tick: (v) => fmt(v, 1),
        nullLabel: 'shuffled',
        axis: `Minds per bot (minds ÷ bots included), 95% CI. Large dot: fixed test tapes (primary).${cl ? ' Small grey dot: inside the shock markets (pre-registered sensitivity).' : ''} Tick: the pool shuffled in time, about what independent bots score.`,
        aria: `Minds per bot by pool. ${pools.map((p) => `${p.label} ${fmt(p.point)}`).join(', ')}.`,
      });
    });

  subsetsBlock(body, e1, renders);

  // ---- H2: the sentence and its numbers only. Removal (critique round 2, #1): its chart plotted the
  // distances between rows the H1 chart already draws.
  const c2 = h2Copy(e1, e2);
  const v2 = e1?.verdicts?.H2;
  block(body, c2, `${cond}${bonfCap(v2?.ci_bonferroni)} ${source('e1.json', e1)}`, missing('The H2 result', 'e1.json', 'experiment E1'), false);

  sensitivityBlock(body, e1);

  // ---- H3 + H3b
  crashBlock(body, e2, personas, renders);

  // E3 moved to one sentence under "How they were made" (critique round 2, removal #2).
  void e3;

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
    wrap.innerHTML = `<div class="col"><h3 class="minor">Is the persona advantage about bots that rarely trade?${tagEnd()}</h3>${missing('The activity-subset analysis', 'e1.json (subsets)', 'the e1-subsets script')}</div>`;
    return;
  }
  const keys = Object.keys(th).sort((a, b) => Number(a) - Number(b));
  const lastK = keys[keys.length - 1];
  const unit = stretches(e1.bin_size);
  const last = th[lastK];
  const frac = last?.C_frac_subsets_at_or_above_P;
  const notMore = isNum(frac) && frac >= 0.025;
  const sentence = notMore
    ? `Among bots that change position in at least ${pct(Number(lastK), 0)} of ${unit}, persona bots were not more diverse than classic ones.${tagEnd()}`
    : `Persona bots stayed more diverse than classic ones even among the most active bots.${tagEnd()}`;
  const lastRow = isNum(last?.n_P) && isNum(frac) ? ` Among the ${words(last.n_P!)} persona bots that change position in at least ${pct(Number(lastK), 0)} of ${unit}, ${pct(frac, 0)} of random classic subsets of the same size score at least as high (minds per bot rise as a pool shrinks, hence the size matching).` : '';
  // Iteration 5 (page length): no heading of its own; a run-in paragraph under the H1 chart, like the H3
  // exploratory paragraph. The sentence's verdict leads it.
  wrap.innerHTML = `<div class="col"><p class="lede">${tag()}. ${sentence.replace(tagEnd(), '')} The median persona bot changed position in ${pct(sub!.median_activity?.P, 0)} of ${unit}, the median classic bot in ${pct(sub!.median_activity?.C, 0)}.${lastRow}</p></div>`;
  // The chart sits behind <details> (iteration 4, page length): the sentence carries the finding.
  const det = document.createElement('details');
  det.innerHTML = `<summary>Show every activity threshold</summary>`;
  const inner = document.createElement('div');
  const ch = document.createElement('div');
  ch.className = 'chart';
  inner.appendChild(ch);
  inner.insertAdjacentHTML('beforeend', `<p class="cap">The percentage after each row is the share of size-matched classic subsets that score at least as high. ${source('e1.json (subsets)', sub!)}</p>`);
  det.appendChild(inner);
  wrap.appendChild(det);
  det.addEventListener('toggle', () => det.open && renders.forEach((f) => f === draw && f()));
  const draw = (): void => {
    if (!det.open) return;
    const rows: Row[] = keys.map((k) => {
      const t = th[k];
      return {
        label: Number(k) === 0 ? `All that traded (${t.n_P})` : `Active ≥ ${pct(Number(k), 0)} (${t.n_P})`,
        point: t.P_neff_norm,
        explo: true,
        alt: { point: t.C_sizematched_median, ci: t.C_sizematched_95, mark: 'square' },
        value: isNum(t.C_frac_subsets_at_or_above_P) ? `${pct(t.C_frac_subsets_at_or_above_P, 0)} as high` : 'n/a',
      };
    });
    intervalChart(ch, rows, {
      domain: [0, 1],
      tick: (v) => fmt(v, 1),
      axis: 'Minds per bot. Hollow (exploratory): the persona bots above the activity threshold. Grey square with bar: classic subsets of the same size, median and middle 95%.',
      aria: `Persona subsets against size-matched classic subsets. ${rows.map((r) => `${r.label}: persona ${fmt(r.point)}, classic median ${fmt(r.alt?.point)}`).join('; ')}.`,
    });
  };
  renders.push(draw);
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
    bin1: 'One-step stretches',
    bin50: 'Fifty-step stretches',
    active_only: `Active bots only (changing position in ≥ ${isNum(thrBins) ? pct(thrBins, 0) : '5%'} of stretches)`,
    drop_mostly_disabled: `Without bots disabled on ${thrTapes === 0.5 || !isNum(thrTapes) ? 'half' : pct(thrTapes, 0)} the tapes`,
  };
  const order = ['bin1', 'bin50', 'active_only', 'drop_mostly_disabled'] as const;
  const rows = [
    `<tr><th scope="row">Primary${isNum(e1.bin_size) ? ` (${stretches(e1.bin_size)})` : ''}</th><td class="num">${cell(e1.diffs['C-P'])}</td><td class="num">${cell(e1.diffs['P-N'])}</td></tr>`,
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
  <p class="cap">Differences in minds per bot, 95% CI, conditional on ${isNum(e1.pools?.P?.n_bots) ? `these ${e1.pools!.P!.n_bots} bots per pool` : 'these bots'}. ${source('e1.json', e1)}</p></details>`;
  body.appendChild(wrap);
}

/** H3 + H3b (co-primary) with the exploratory qualifiers in the same block, at the same size. */
function crashBlock(body: HTMLElement, e2: E2 | null, personas: Persona[], renders: (() => void)[]): void {
  const badgeOf = (id: string): string => personas.find((p) => p.id === id)?.badge ?? id;
  const pair = h3PairCopy(e2, badgeOf);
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
  const mean = r?.robust_measures?.per_pool_mean;
  const dg = e2!.diagnostics?.per_pool;
  const movers = looBots(e2);
  const parts: string[] = [];
  const ci = (c: unknown, k = 100, d = 2): string => (isCI(c) ? `95% CI ${fmt(c[0] * k, d)} to ${fmt(c[1] * k, d)}` : 'CI n/a');
  // Leave-one-out (MUST-2): every bot whose removal erases more than half of P − C, with its CI.
  // The leave-one-out numbers themselves are in the sell-shock section (looFigure); not repeated here.
  // The leave-one-out sentence (iteration 5: the separate leave-one-out figure is gone; its movers are rows
  // of the difference chart below, and this sentence gives the range for all other bots).
  const loo = r?.leave_one_out_P;
  const asRun = e2!.comparisons?.['P-C']?.max_dev?.point;
  if (loo && isNum(asRun)) {
    const marked = new Set(movers.map((m) => m.bot));
    const vals = Object.entries(loo).filter(([, v]) => isNum(v.P_minus_C_max?.point)).map(([id, v]) => ({ id, v: v.P_minus_C_max!.point! * 100 }));
    const others = vals.filter((d) => !marked.has(d.id)).map((d) => d.v);
    const nSeeds = isNum(e2!.n_seeds) ? `${words(e2!.n_seeds!)} ` : '';
    const rest = others.length ? `without any ${movers.length ? 'other ' : ''}single bot it stays between ${signed(Math.min(...others), 1)} and ${signed(Math.max(...others), 1)} points` : '';
    const tiers = looTiers(e2, (id) => esc(badgeOf(id)));
    const named = tiers ? `${tiers.charAt(0).toUpperCase()}${tiers.slice(1)} (badge rows in the chart below); ` : '';
    parts.push(
      `We re-ran the ${nSeeds}persona markets ${words(vals.length)} times, each time without one persona bot${r?.run_id ? ` (run ${rid(r.run_id)})` : ''}. ${named}${rest}.${movers.length > 1 ? ' The effects are not additive.' : ''}`,
    );
  }
  // Steps above 5% (MUST-3): median and mean, both from the data.
  const capParts: string[] = []; // iteration 6: the steps and classic-distress sentences moved to the caption
  const mdS = med?.P?.steps_above_5pct;
  const mnS = mean?.P?.steps_above_5pct;
  if (isNum(mdS)) {
    const st = (v: number): string => `${fmt(v, Number.isInteger(v) ? 0 : 1)} ${v === 1 ? 'step' : 'steps'}`;
    const avg = isNum(mnS) ? `; averaged over seeds it was ${st(mnS)}${mnS > 2 * mdS ? ', because a few seeds stayed far off for longer' : ''}` : '';
    capParts.push(
      mdS === 0
        ? `In the median persona market the price was never more than 5% off value${isNum(mnS) ? `; averaged over seeds it was off by that much for ${st(mnS)}${mnS > 0 ? ', because a few seeds stayed far off for longer' : ''}` : ''}.`
        : `In the median persona market the price was more than 5% off value for ${st(mdS)}${avg}.`,
    );
  }
  // Without the top bot, on the 5-step median gap (MUST-3, "say it").
  const top = movers[0];
  const topLoo = top ? (r?.leave_one_out_P?.[top.bot] ?? r?.leave_one_out_top?.P?.[top.bot]) : undefined;
  const m5 = topLoo?.P_minus_C_max_median5;
  if (top && isNum(m5?.point)) {
    const c5 = m5!.ci95;
    const word = isCI(c5) ? (c5[1] < 0 ? 'slightly calmer than' : c5[0] > 0 ? 'rougher than' : 'no different from') : m5!.point! < 0 ? 'calmer than' : 'rougher than';
    parts.push(`Without ${esc(badgeOf(top.bot))}, persona markets were ${word} classic ones on the largest 5-step median gap (${signed(m5!.point! * 100, 2)} points, ${ci(c5)}).`);
  }
  // Iteration 5: the window-average sentence is gone; the same number is a row of the difference chart.
  const total = e2!.shock?.total_qty;
  // TODO-LEAD: the classic-distress sentence assumes no-bid steps are frequent enough to matter; it is
  // printed only when classic markets averaged at least one no-bid step per seed.
  if (isNum(dg?.C?.no_bid_steps_mean) && dg!.C!.no_bid_steps_mean! >= 1 && isNum(dg?.C?.shock_filled_mean))
    capParts.push(
      `Classic markets had distress this measure does not register: no bids at all on ${fmt(dg!.C!.no_bid_steps_mean, 0)} steps per seed, and only ${Math.round(dg!.C!.shock_filled_mean!).toLocaleString('en-US')}${isNum(total) ? ` of ${total.toLocaleString('en-US')}` : ''} shock shares filled; with no bid the midpoint falls back to the ask, which the measure scores as calm.`,
    );
  // The replication pointer (critique round 3, SHOULD-8) is appended to .h3-explo by main.ts once stretch.json loads.
  // The spike-robust measures, as one caption clause (critique round 4, removal 1; they were two chart rows).
  const pv = (d: unknown): number | null => (d && typeof d === 'object' && isNum((d as { point?: number }).point) ? (d as { point: number }).point : null);
  const m5v = pv(rc?.max_median5);
  const mnv = pv(rc?.mean);
  if (m5v !== null || mnv !== null)
    capParts.push(
      `On spike-robust measures the difference is smaller: ${[m5v !== null ? `${signed(m5v * 100, 2)} points on the largest 5-step median gap` : '', mnv !== null ? `${signed(mnv * 100, 2)} averaged over the window` : ''].filter(Boolean).join(' and ')} (exploratory; e2.json robustness${r?.run_id ? `, run ${rid(r.run_id)}` : ''}).`,
    );
  const explo = parts.length ? `<p class="lede h3-explo">${tag()}. ${parts.join(' ')}</p>` : '';
  wrap.innerHTML = `<div class="col"><h3>${esc(pair.sentence)}</h3><p class="lede">${pair.lede}</p>${explo}</div>`;
  // Iteration 5 removal: the per-seed strip (the scariest picture on the page, and its spread is explained by
  // the leave-one-out figure and the peak-owner sentence in the sell-shock section). The difference chart stays.
  const diff = document.createElement('div');
  diff.className = 'chart';
  wrap.appendChild(diff);
  const runs = [r?.run_id, e2!.diagnostics?.run_id].filter(Boolean).map((x) => rid(x)).join(' and ');
  const nPer = e2!.closed_loop_neff?.pools?.P?.n_bots;
  wrap.insertAdjacentHTML(
    'beforeend',
    `<p class="cap">Hollow rows are exploratory and post-hoc. ${capParts.length ? `${capParts.join(' ')} ` : ''}Conditional on ${isNum(nPer) ? `these ${nPer} bots per pool` : 'these bots'}.${isNum(e2!.n_seeds) ? ` ${e2!.n_seeds} seeds per market.` : ''} ${source('e2.json', e2)}${runs ? ` Exploratory rows and sentences: runs ${runs}.` : ''}</p>`,
  );
  renders.push(() => {
    const pc = e2!.comparisons?.['P-C'];
    const rows: Row[] = [
      { ...pts(pc?.max_dev), label: 'H3: largest gap' },
      { ...pts(pc?.excess_max_dev), label: 'H3b: excess over no shock' },
    ];
    const ex: Row[] = [];
    // Leave-one-out (moved here from the sell-shock section in iteration 5): one row per bot whose removal
    // erases more than half of P − C, drawn with its pit badge and linked to its page.
    for (const m of movers) {
      const p = personas.find((q) => q.id === m.bot);
      ex.push({ ...pts(m.without), secondary: true, label: 'removed, largest gap', badge: { letters: badgeOf(m.bot), jacket: p?.jacket, href: botHref(`P/${m.bot}`) } });
    }
    // Iteration 7 removal: the two diagnostic rows are one caption clause (capParts, above).
    if (ex.length) rows.push({ label: 'Exploratory, post-hoc', header: true }, ...ex);
    const vals = rows.flatMap((q) => [...(isCI(q.ci) ? q.ci : []), ...(isNum(q.point) ? [q.point] : [])]);
    intervalChart(diff, rows, {
      domain: span(undefined, undefined, ...vals),
      zero: true,
      compact: 28,
      tick: (v) => fmt(v, 0),
      axis: 'Persona minus classic markets, mean over seeds, percentage points, 95% CI; dashed line, no difference.',
      aria: `Persona minus classic: ${rows.filter((q) => !q.header).map((q) => `${q.label} ${fmt(q.point)} points`).join(', ')}.`,
    });
  });
}

/** Bonferroni-adjusted interval (four primary tests) as a short caption phrase. */
const bonfCap = (ci: CI | undefined): string => (isCI(ci) ? ` Adjusted for ${bonf().tests} (Bonferroni), ${bonf().level} CI ${fmt(ci[0])} to ${fmt(ci[1])}.` : '');

function span(ci: CI | undefined, pt: number | undefined, ...extra: (number | undefined)[]): [number, number] {
  const vals = [0, ...(isCI(ci) ? ci : []), ...(isNum(pt) ? [pt] : []), ...extra.filter(isNum)];
  const lo = Math.min(...vals);
  const hi = Math.max(...vals);
  const pad = (hi - lo) * 0.12 || 0.1;
  return [lo - pad, hi + pad];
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
export function e1Disablements(e1: E1 | null): string {
  const a = e1?.activity;
  if (!a) return '';
  const s = countsLine('on any tape', (['P', 'N', 'C'] as const).map((p) => ({ pool: p, t: a[p]?.timeouts_total, e: a[p]?.exceptions_total, i: a[p]?.init_failures_total }))).trim();
  return s ? `${s} ` : '';
}
export function e2Disablements(e2: E2 | null): string {
  const a = e2?.pools;
  if (!a) return '';
  return countsLine('in any seed', (['P', 'N', 'C'] as const).map((p) => ({ pool: p, t: a[p]?.bot_timeouts_total, e: a[p]?.bot_exceptions_total, i: a[p]?.bots_init_failed_total })));
}
