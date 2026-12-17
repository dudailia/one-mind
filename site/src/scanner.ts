// "Pick a bot, see its crowd": the v2 crowding scanner (Phase 19, research prototype), route #scanner and
// #scanner/<pool>/<id>. Data: site/data/scanner.json (v2/scripts/aggregate_v2.py, scanner()), about 650 KB, fetched
// only when this route opens. Persona cards (badges) come from personas.json, model names from meta.json.
// Every number is read from those files; the explanation sentence is printed verbatim from the data.

import { scaleLinear } from 'd3-scale';
import { badgeSvg, botHref } from './badge';
import { cap1, dataLink, esc, fmt, signed, words } from './copy';
import { isNum, load, type Meta, type Persona } from './data';

interface ScanBot {
  key: string;
  pool: string;
  label?: string;
  summary?: string;
  idle?: string;
  activity_frac?: number;
  passive_share?: number;
  holding_steps?: number;
  exposures?: Record<string, number>;
  crowding?: number;
  n_similar?: number;
  neighbours?: { key: string; corr: number }[];
  explanation?: string;
  trace?: number[];
}
interface Scanner {
  scan_tapes?: number[];
  n_bots?: number;
  bots?: ScanBot[];
  median_crowding_by_pool?: Record<string, number>;
}
export interface ScannerContext {
  personas: Persona[];
  meta: Meta | null;
}

// Plain words for the five simple market signals the scanner correlates each bot with (v2/scan.py, SIGNALS).
const SIGNAL: Record<string, string> = {
  short_momentum: 'Short-term price moves',
  long_trend: 'The longer trend',
  order_flow: 'Order flow (signed trades)',
  touch_imbalance: 'Imbalance at the best quotes',
  spread: 'Width of the bid-ask spread',
};
const IDLE: Record<string, string> = {
  zero_variance: 'never traded',
  noise: 'trades on random numbers',
  clock: 'trades on the step counter',
  failed: 'failed validation',
};
// Pools whose bots were written for one of part 1's persona cards (the key's id is the card id, e.g. "A1/P05").
const CARD_POOLS = new Set(['P', 'P2', 'PS', 'PH', 'A1', 'A2']);
const PART1 = new Set(['P', 'N', 'C']);

let dataP: Promise<Scanner | null> | null = null;
let state: {
  root: HTMLElement;
  data: Scanner;
  byKey: Map<string, ScanBot>;
  ctx: ScannerContext;
  key: string;
  pool: string;
  q: string;
  sort: 'crowd' | 'pool';
  ro?: ResizeObserver;
} | null = null;

function nav(): string {
  return `<nav class="ex-nav" aria-label="Scanner"><a href="#part-2">Back to part 1</a><a href="#v2">Part 2: can we fix it?</a></nav>`;
}

const idOf = (key: string): string => key.slice(key.indexOf('/') + 1);
const isActive = (b: ScanBot): boolean => !b.idle;

/** Renders the scanner. Returns true when the page was already open and only the chosen bot changed, so the router
 *  keeps the scroll position. */
export async function renderScanner(el: HTMLElement, key: string | null, ctx: ScannerContext): Promise<boolean> {
  if (state && state.root === el && el.querySelector('.scan-page')) {
    const k = key && state.byKey.has(key) ? key : state.key;
    select(k, true);
    return true;
  }
  document.title = 'ONE MIND: pick a bot, see its crowd';
  el.innerHTML = `${nav()}<div class="ex-body"><h1 tabindex="-1">Pick a bot, see its crowd</h1><p class="missing loading">Loading the scanner data.</p></div>`;
  dataP ??= load<Scanner>('scanner');
  const data = await dataP;
  const bots = data?.bots ?? [];
  if (!data || !bots.length) {
    el.innerHTML = `${nav()}<div class="ex-body"><h1 tabindex="-1">Pick a bot, see its crowd</h1><p class="missing"><strong>Not available yet: the crowding scanner.</strong> This page fills in once v2/scripts/aggregate_v2.py writes site/data/scanner.json. Nothing here is filled in by hand.</p></div>`;
    state = null;
    return false;
  }
  const byKey = new Map(bots.map((b) => [b.key, b]));
  // Default: the most crowded bot in the archive.
  const top = bots.filter(isActive).reduce((a, b) => ((b.crowding ?? 0) > (a.crowding ?? 0) ? b : a), bots[0]);
  const k = key && byKey.has(key) ? key : top.key;
  state = { root: el, data, byKey, ctx, key: k, pool: '', q: '', sort: 'crowd' };

  const nTapes = data.scan_tapes?.length;
  const nActive = bots.filter(isActive).length;
  const thr = threshold(bots);
  const models = modelsLine(bots, ctx.meta);
  el.innerHTML = `${nav()}<div class="ex-body scan-page">
    <h1 tabindex="-1">Pick a bot, see its crowd</h1>
    <p class="ex-lede">A research prototype. Every bot in the archive was replayed on the same ${isNum(nTapes) ? `${words(nTapes)} ` : ''}scan tapes in this simulator; pick one to see which others trade like it. Its crowding score is the share of all trading by the archive’s ${nActive} active bots that is done by bots whose trading correlates with it${isNum(thr) ? ` above ${fmt(thr, 1)} (or below −${fmt(thr, 1)})` : ''}, from 0 (nobody trades like it) to 100 (everyone does). Measured in this simulator only; it says nothing about real markets.</p>
    <p class="cap scan-models">${models}</p>
    <div class="scan-grid">
      <div class="scan-pick" role="search">
        <label>Pool<select data-pool>${poolOptions(data)}</select></label>
        <label>Find a bot<input type="search" data-q autocomplete="off" spellcheck="false" placeholder="Id or description"></label>
        <fieldset class="seg" data-g="sort"><legend>Order</legend>
          <label><input type="radio" name="scan-sort" value="crowd" checked><span>Most crowded first</span></label>
          <label><input type="radio" name="scan-sort" value="pool"><span>Archive order</span></label>
        </fieldset>
        <p class="scan-count" aria-live="polite"></p>
        <ul class="scan-list"></ul>
      </div>
      <article class="scan-detail" aria-labelledby="scan-h"></article>
    </div>
    <p class="cap">From ${dataLink('scanner.json')} (v2/results/scan_archive; scan tapes ${esc(rangeText(data.scan_tapes))}). A research prototype for this simulator: not a test, not pre-registered.</p>
  </div>`;

  const pick = el.querySelector<HTMLElement>('.scan-pick')!;
  pick.querySelector<HTMLSelectElement>('[data-pool]')!.addEventListener('change', (e) => {
    state!.pool = (e.target as HTMLSelectElement).value;
    renderList();
  });
  pick.querySelector<HTMLInputElement>('[data-q]')!.addEventListener('input', (e) => {
    state!.q = (e.target as HTMLInputElement).value.trim().toLowerCase();
    renderList();
  });
  pick.querySelectorAll<HTMLInputElement>('input[name="scan-sort"]').forEach((r) =>
    r.addEventListener('change', () => {
      state!.sort = r.value === 'pool' ? 'pool' : 'crowd';
      renderList();
    }),
  );
  if (!key) history.replaceState(null, '', `#scanner/${k}`);
  renderList();
  select(k, false);
  return false;
}

function threshold(bots: ScanBot[]): number | null {
  // The correlation cut is printed in each explanation ("|correlation| > 0.5"); read it from there.
  for (const b of bots) {
    const m = /\|correlation\| > ([0-9.]+)/.exec(b.explanation ?? '');
    if (m) return Number(m[1]);
  }
  return null;
}

function rangeText(t: number[] | undefined): string {
  if (!t?.length) return 'not listed';
  const s = [...t].sort((a, b) => a - b);
  const contiguous = s.every((v, i) => i === 0 || v === s[i - 1] + 1);
  return contiguous && s.length > 2 ? `${s[0]}–${s[s.length - 1]}` : s.join(', ');
}

function modelsLine(bots: ScanBot[], meta: Meta | null): string {
  const by = meta?.models_by_pool ?? {};
  const one = (v: unknown): string | null => (typeof v === 'string' ? v : Array.isArray(v) && v.length === 1 ? String(v[0]) : null);
  const main = one(by.P) ?? one(meta?.model);
  const month = meta?.generated_month;
  const others = [...new Set(bots.map((b) => b.pool))]
    .map((p) => ({ p, m: one(by[p]) }))
    .filter((x) => x.m && x.m !== main);
  const label = (p: string): string => bots.find((b) => b.pool === p)?.label ?? p;
  const oth = others.length ? ` The ${others.map((x) => `“${esc(label(x.p))}” pool by ${esc(x.m)}`).join(', the ')}.` : '';
  return `${main ? `Bots written by ${esc(main)}${month ? ` in ${esc(month)}` : ''}` : 'Bots written by Claude models'}, except the classic designs, which were written by hand.${oth} Pools marked v1 are from part 1; pools named “v2 search” are part 2’s search batches.`;
}

function poolOptions(d: Scanner): string {
  const bots = d.bots ?? [];
  const pools = [...new Set(bots.map((b) => b.pool))];
  const med = d.median_crowding_by_pool ?? {};
  const label = (p: string): string => bots.find((b) => b.pool === p)?.label ?? p;
  const opt = (p: string): string => {
    const n = bots.filter((b) => b.pool === p).length;
    return `<option value="${esc(p)}">${esc(cap1(label(p)))} (${n}${isNum(med[p]) ? `, median crowding ${fmt(med[p], 1)}` : ''})</option>`;
  };
  const g1 = pools.filter((p) => PART1.has(p));
  const g3 = pools.filter((p) => /^v2 /.test(label(p)));
  const g2 = pools.filter((p) => !g1.includes(p) && !g3.includes(p));
  const group = (name: string, ps: string[]): string => (ps.length ? `<optgroup label="${esc(name)}">${ps.map(opt).join('')}</optgroup>` : '');
  return `<option value="">All pools (${bots.length})</option>${group('Part 1 pools', g1)}${group('Part 1 replication pools (exploratory)', g2)}${group('Part 2 search batches', g3)}`;
}

function personaOf(b: ScanBot): Persona | undefined {
  if (!state || !CARD_POOLS.has(b.pool)) return undefined;
  return state.ctx.personas.find((p) => p.id === idOf(b.key));
}

function renderList(): void {
  if (!state) return;
  const { data, pool, q, sort, root } = state;
  let list = (data.bots ?? []).filter((b) => !pool || b.pool === pool);
  if (q) {
    list = list.filter((b) => {
      const p = personaOf(b);
      return `${b.key} ${b.label ?? ''} ${b.summary ?? ''} ${p?.badge ?? ''}`.toLowerCase().includes(q);
    });
  }
  if (sort === 'crowd') list = [...list].sort((a, b) => Number(isActive(b)) - Number(isActive(a)) || (b.crowding ?? 0) - (a.crowding ?? 0));
  const ul = root.querySelector<HTMLElement>('.scan-list')!;
  root.querySelector<HTMLElement>('.scan-count')!.textContent = list.length === 1 ? 'One bot' : list.length ? `${list.length} bots` : 'No bot matches. Clear the search or pick another pool.';
  ul.innerHTML = list
    .map((b) => {
      const p = personaOf(b);
      const name = p ? `${p.badge} ${idOf(b.key)}` : idOf(b.key);
      const right = isActive(b) ? fmt(b.crowding, 1) : 'idle';
      return `<li><a href="#scanner/${esc(b.key)}"${b.key === state!.key ? ' aria-current="true"' : ''}><span class="sl-name">${esc(name)}${idOf(b.key).startsWith(b.pool) ? '' : `<span class="sl-pool">${esc(b.pool)}</span>`}</span><span class="sl-sum">${esc(b.summary || b.label || '')}</span><span class="sl-c">${esc(right)}</span></a></li>`;
    })
    .join('');
}

function select(key: string, fromLink: boolean): void {
  if (!state) return;
  state.key = key;
  const b = state.byKey.get(key);
  const art = state.root.querySelector<HTMLElement>('.scan-detail')!;
  state.root.querySelectorAll('.scan-list a[aria-current]').forEach((a) => a.removeAttribute('aria-current'));
  const cur = [...state.root.querySelectorAll<HTMLAnchorElement>('.scan-list a')].find((a) => a.getAttribute('href') === `#scanner/${key}`);
  cur?.setAttribute('aria-current', 'true');
  if (!b) {
    art.innerHTML = `<p class="missing"><strong>No bot with the key ${esc(key)} in the archive.</strong> Pick one from the list.</p>`;
    return;
  }
  art.innerHTML = detailHtml(b);
  drawDetail(art, b);
  state.ro?.disconnect();
  let lastW = art.clientWidth;
  state.ro = new ResizeObserver(() => {
    if (!art.isConnected) return state?.ro?.disconnect();
    if (art.clientWidth === lastW) return;
    lastW = art.clientWidth;
    drawDetail(art, b);
  });
  state.ro.observe(art);
  if (fromLink) {
    const h = art.querySelector<HTMLElement>('#scan-h');
    h?.focus({ preventScroll: true });
    const r = art.getBoundingClientRect();
    if (r.top < 0 || r.top > window.innerHeight * 0.6) art.scrollIntoView({ block: 'start' });
  }
}

function writtenBy(b: ScanBot): string {
  const meta = state?.ctx.meta;
  if (b.pool === 'C') return 'Written by hand (a classic design).';
  const v = meta?.models_by_pool?.[b.pool];
  const m = typeof v === 'string' ? v : Array.isArray(v) && v.length === 1 ? v[0] : null;
  if (m) return `Written by ${esc(m)}${meta?.generated_month ? ` in ${esc(meta.generated_month)}` : ''}.`;
  // v2 search batches: PREREGISTRATION_v2.md fixes the generating model to part 1's (meta.json model).
  if (/^v2 /.test(b.label ?? '') && typeof meta?.model === 'string') return `Written by ${esc(meta.model)}${meta.generated_month ? ` in ${esc(meta.generated_month)}` : ''}.`;
  return '';
}

function detailHtml(b: ScanBot): string {
  const p = personaOf(b);
  const badge = p ? badgeSvg(esc(p.badge), p.jacket, 64, true, undefined, b.idle === 'zero_variance') : '';
  let summary = '';
  if (b.summary) {
    if (p) summary = `Written for the persona card “${esc(b.summary)}”.`;
    else if (/^v2 /.test(b.label ?? '')) summary = `Its own one-line description: “${esc(b.summary)}”`;
    else summary = esc(b.summary);
  } else if (b.pool === 'N' || /plain/i.test(b.label ?? '')) summary = 'Written from a plain request with no persona; it carries no description.';
  const page = PART1.has(b.pool) ? ` <a href="${botHref(b.key)}">Open its page in the bot explorer</a>.` : '';
  const active = isActive(b);
  const nb = (b.neighbours ?? []).filter((n) => state!.byKey.has(n.key));
  return `<div class="scan-head">${badge}<div><h2 id="scan-h" tabindex="-1">${esc(p ? `${p.badge} ${idOf(b.key)}` : idOf(b.key))}</h2><p class="ex-meta">${esc(cap1(b.label ?? b.pool))}. ${writtenBy(b)}</p></div></div>
    ${summary ? `<p class="scan-sum">${summary}${page}</p>` : page ? `<p class="scan-sum">${page.trim()}</p>` : ''}
    <p class="scan-expl">${esc(b.explanation ?? '')}</p>
    ${active ? `<figure class="scan-fig"><div class="scan-crowd"></div><figcaption class="cap scan-crowd-cap"></figcaption></figure>` : `<p class="missing"><strong>Not scored as an active strategy (${esc(IDLE[b.idle ?? ''] ?? b.idle ?? '')}).</strong> Idle bots get no crowding score and no neighbours.</p>`}
    ${active && nb.length ? `<h3 class="scan-h3">Its ${nb.length === 1 ? 'nearest neighbour' : `${words(nb.length)} nearest neighbours`}</h3><p class="cap scan-nb-cap">Each panel: this bot’s position (ink) and the neighbour’s (blue) over the first scan tape, in shares, on one scale. One tape only; the correlation uses all scan tapes. A negative correlation means the neighbour trades against it.</p><ul class="scan-nb">${nb
      .map((n) => {
        const o = state!.byKey.get(n.key)!;
        const op = personaOf(o);
        return `<li><div class="nb-trace" data-k="${esc(n.key)}"></div><div class="nb-text"><a href="#scanner/${esc(n.key)}">${esc(op ? `${op.badge} ${idOf(n.key)}` : idOf(n.key))}</a> <span class="nb-c">correlation ${esc(signed(n.corr, 2))}</span><span class="nb-l">${esc(cap1(o.label ?? o.pool))}${o.summary ? `: ${esc(o.summary)}` : ''}</span></div></li>`;
      })
      .join('')}</ul>` : `<figure class="scan-fig"><h3 class="scan-h3">Its position</h3><div class="nb-trace solo"></div><figcaption class="cap">Position change since the start of the first scan tape, in shares.</figcaption></figure>`}
    ${active ? `<h3 class="scan-h3">What it trades on</h3><div class="scan-exp"></div><p class="cap">Correlation of its trading with ${words(Object.keys(b.exposures ?? {}).length)} simple market signals, on one scale for every bot in the archive.</p>` : ''}`;
}

function drawDetail(art: HTMLElement, b: ScanBot): void {
  if (!state) return;
  const crowd = art.querySelector<HTMLElement>('.scan-crowd');
  if (crowd) drawCrowd(crowd, art.querySelector<HTMLElement>('.scan-crowd-cap')!, b);
  drawTrace(art, b);
  const ex = art.querySelector<HTMLElement>('.scan-exp');
  if (ex) drawExposures(ex, b);
}

function drawCrowd(host: HTMLElement, cap: HTMLElement, b: ScanBot): void {
  const all = (state!.data.bots ?? []).filter(isActive).map((x) => x.crowding).filter(isNum);
  const W = host.clientWidth || 560;
  const H = 58;
  const m = { l: 6, r: 10 };
  const max = Math.max(...all, b.crowding ?? 0);
  const x = scaleLinear().domain([0, max]).nice().range([m.l, W - m.r]);
  const v = b.crowding ?? 0;
  const others = all.length - 1; // the bot itself is one of the active bots
  const below = all.filter((c) => c < v).length;
  let s = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="${esc(`Crowding score ${fmt(v, 1)} against ${all.length} active bots, from 0 to ${fmt(max, 1)}.`)}">`;
  for (const c of all) s += `<line class="rug" x1="${x(c)}" x2="${x(c)}" y1="14" y2="34"/>`;
  s += `<line class="rug-me" x1="${x(v)}" x2="${x(v)}" y1="6" y2="40"/>`;
  s += `<line class="axis" x1="${m.l}" x2="${W - m.r}" y1="40" y2="40"/>`;
  for (const t of x.ticks(5)) s += `<text x="${x(t)}" y="54" text-anchor="middle">${fmt(t, 0)}</text>`;
  host.innerHTML = `${s}</svg>`;
  const domTop = x.domain()[1];
  cap.innerHTML = `Crowding score ${fmt(v, 1)} of 100: ${b.n_similar === 0 ? 'no active bot' : `${b.n_similar}`} ${b.n_similar === 1 ? 'bot trades' : 'bots trade'} like it, and ${below >= others ? `no other active bot in the archive scores higher` : below === 0 ? `none of the other ${others} active bots scores lower` : `${below} of the other ${others} active bots score lower`}. Faint ticks: every active bot; ink tick: this one. The scale stops at ${fmt(domTop, 0)} because no bot scores higher.`;
}

function drawTrace(art: HTMLElement, b: ScanBot): void {
  if (!state) return;
  const me = b.trace ?? [];
  const hosts = [...art.querySelectorAll<HTMLElement>('.nb-trace')];
  const series = hosts.map((h) => (h.dataset.k ? state!.byKey.get(h.dataset.k)?.trace ?? [] : []));
  const vals = [...me, ...series.flat()].filter(isNum);
  const ext = Math.max(1, ...vals.map(Math.abs));
  hosts.forEach((host, i) => {
    const other = series[i];
    if (!me.length && !other.length) {
      host.innerHTML = `<p class="missing"><strong>No position trace in the data for this bot.</strong></p>`;
      return;
    }
    const solo = host.classList.contains('solo');
    const W = host.clientWidth || 280;
    const H = solo ? 150 : 78;
    const m = { l: 30, r: 4, t: 6, b: solo ? 18 : 6 };
    const n = Math.max(me.length, other.length);
    const x = scaleLinear().domain([0, Math.max(1, n - 1)]).range([m.l, W - m.r]);
    const y = scaleLinear().domain([-ext, ext]).nice().range([H - m.b, m.t]);
    const path = (t: number[]): string => t.map((v, j) => `${j ? 'L' : 'M'}${x(j).toFixed(1)},${y(v).toFixed(1)}`).join('');
    const who = host.dataset.k ? ` and ${idOf(host.dataset.k)}` : '';
    let s = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="${esc(`Position over the first scan tape: ${idOf(b.key)}${who}.`)}">`;
    const ticks = y.domain();
    s += `<line class="zero-solid" x1="${m.l}" x2="${W - m.r}" y1="${y(0)}" y2="${y(0)}"/>`;
    for (const t of ticks) s += `<line class="grid" x1="${m.l}" x2="${W - m.r}" y1="${y(t)}" y2="${y(t)}"/><text x="${m.l - 5}" y="${y(t) + 4}" text-anchor="end">${fmt(t, 0)}</text>`;
    if (solo) s += `<text x="${m.l}" y="${H - 3}">start of tape</text><text x="${W - m.r}" y="${H - 3}" text-anchor="end">end</text>`;
    if (other.length) s += `<path class="tr-nb" d="${path(other)}"/>`;
    if (me.length) s += `<path class="tr-me" d="${path(me)}"/>`;
    host.innerHTML = `${s}</svg>`;
  });
}

function drawExposures(host: HTMLElement, b: ScanBot): void {
  const keys = Object.keys(b.exposures ?? {});
  const maxAll = Math.max(...(state!.data.bots ?? []).flatMap((x) => Object.values(x.exposures ?? {}).map((v) => Math.abs(v))).filter(isNum), 0.1);
  const W = host.clientWidth || 560;
  const narrow = W < 480;
  const labW = narrow ? 0 : 210;
  const rowH = narrow ? 40 : 26;
  const H = keys.length * rowH + 22;
  const x = scaleLinear().domain([-maxAll, maxAll]).nice().range([labW + 4, W - 52]);
  let s = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="${esc(`Correlation with simple signals: ${keys.map((k) => `${SIGNAL[k] ?? k} ${signed(b.exposures![k], 2)}`).join(', ')}.`)}">`;
  if (!narrow) s += `<line class="zero-solid" x1="${x(0)}" x2="${x(0)}" y1="2" y2="${H - 20}"/>`;
  keys.forEach((k, i) => {
    const v = b.exposures![k];
    const y0 = i * rowH;
    const cy = narrow ? y0 + 28 : y0 + rowH / 2;
    s += narrow ? `<text class="row-label" x="${x.range()[0]}" y="${y0 + 13}">${esc(SIGNAL[k] ?? k)}</text>` : `<text class="row-label" x="0" y="${cy}" dominant-baseline="middle">${esc(SIGNAL[k] ?? k)}</text>`;
    if (narrow) s += `<line class="zero-solid" x1="${x(0)}" x2="${x(0)}" y1="${cy - 8}" y2="${cy + 8}"/>`;
    const x0 = Math.min(x(0), x(v));
    s += `<rect class="exp-bar" x="${x0}" y="${cy - 5}" width="${Math.max(1, Math.abs(x(v) - x(0)))}" height="10"/>`;
    s += `<text class="val" x="${W - 2}" y="${cy}" dominant-baseline="middle" text-anchor="end">${esc(signed(v, 2))}</text>`;
  });
  for (const t of [x.domain()[0], 0, x.domain()[1]]) s += `<text x="${x(t)}" y="${H - 4}" text-anchor="middle">${esc(t === 0 ? '0' : signed(t, 1))}</text>`;
  host.innerHTML = `${s}</svg>`;
}
