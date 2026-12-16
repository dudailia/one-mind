// "The sell shock": canvas replay of one E2 seed (the typical persona market, exploratory replay run
// e2-replay). Price vs fundamental, the depth ladder with the owner of each level, and the bots'
// badges. Signal red marks only the shock window and a short outline pulse when a bot sells.
// Below it, the leave-one-out figure (exploratory, post-hoc, run e2-loo). Motion only answers the user.

import { scaleLinear } from 'd3-scale';
import { botHref } from './badge';
import { esc, fmt, looBots, missing, orList, pct, signed, source, tagEnd, words } from './copy';
import { isCI, isNum, whenNear, type E2, type Persona, type Pool, type Replay } from './data';

type Market = Pool | 'none';
const MARKET_LABEL: Record<Market, string> = { P: 'Persona bots', C: 'Classic designs', N: 'Plain-prompt bots', none: 'Background only' };
const MARKET_ADJ: Record<Market, string> = { P: 'persona-bot', C: 'classic-design', N: 'plain-prompt', none: 'background-only' };

interface Prepared {
  r: Replay;
  pool: Market;
  n: number;
  sells: number[][]; // per step: bot indices that sold
  maxQty: number;
  priceScale: number; // multiply ladder prices by this to get price units
  worst: number; // step index of largest |mid - f| / f
  worstDev: number;
  labels: { id: string; text: string; jacket: string | null }[];
  indexOf: Map<string, number>; // bot id -> strip index
}

const SPEEDS = [1, 4, 16];
const BASE_RATE = 24; // steps per second at 1x
const ZOOM_RATE = 4;

function prepare(r: Replay | null, pool: Market, personas: Map<string, Persona>): Prepared | null {
  if (!r || !Array.isArray(r.t) || !Array.isArray(r.mid) || !Array.isArray(r.f)) return null;
  const n = Math.min(r.t.length, r.mid.length, r.f.length);
  if (n < 2) return null;
  const sells: number[][] = [];
  for (let i = 0; i < n; i++) sells.push((r.bot_dq?.[i] ?? []).filter((d) => d[1] < 0).map((d) => d[0]));
  let maxQty = 1;
  for (const side of [r.bids, r.asks]) for (const lv of side ?? []) for (const [, q] of lv) maxQty = Math.max(maxQty, q);
  // Ladder prices may arrive in integer ticks; detect and convert with the replay's tick size.
  let priceScale = 1;
  const b0 = r.bids?.find((l) => l.length)?.[0]?.[0];
  if (isNum(b0) && isNum(r.tick) && isNum(r.mid[0]) && r.mid[0] > 0 && b0 > r.mid[0] * 10) priceScale = r.tick;
  let worst = 0;
  let worstDev = -1;
  for (let i = 0; i < n; i++) {
    const d = r.f[i] ? Math.abs(r.mid[i] - r.f[i]) / r.f[i] : 0;
    if (d > worstDev) {
      worstDev = d;
      worst = i;
    }
  }
  const labels = (r.bot_ids ?? []).map((id, i) => {
    const p = personas.get(id);
    return { id, text: r.bot_badges?.[i] ?? p?.badge ?? id, jacket: r.bot_jackets?.[i] ?? p?.jacket ?? null };
  });
  const indexOf = new Map(labels.map((l, i) => [l.id, i]));
  return { r, pool, n, sells, maxQty, priceScale, worst, worstDev, labels, indexOf };
}

/** Reader-facing name of a ladder owner: a bot's badge, or the background participants. */
function ownerName(p: Prepared, id: string | undefined): string {
  if (!id) return '';
  if (id === 'MM') return 'maker';
  if (id === 'ZI') return 'background';
  return p.r.owner_badges?.[id] ?? p.labels[p.indexOf.get(id) ?? -1]?.text ?? id;
}
const isBot = (id: string | undefined): boolean => !!id && id !== 'MM' && id !== 'ZI';

/** Best bid (price, qty, owner) at step i. */
function bestBid(p: Prepared, i: number): { price: number; qty: number; owner?: string } | null {
  const lv = p.r.bids?.[i] ?? [];
  if (!lv.length) return null;
  let k = 0;
  for (let j = 1; j < lv.length; j++) if (lv[j][0] > lv[k][0]) k = j;
  return { price: lv[k][0] * p.priceScale, qty: lv[k][1], owner: p.r.bid_owners?.[i]?.[k] };
}
function bestAsk(p: Prepared, i: number): number | null {
  const lv = p.r.asks?.[i] ?? [];
  return lv.length ? Math.min(...lv.map((l) => l[0])) * p.priceScale : null;
}

/** Replays are large (about 280 KB gzipped together), so they load only when the section nears the
 *  viewport: the persona and classic markets first (the classic one is drawn behind the persona price),
 *  the other two on the first toggle (critique round 2, SHOULD-11). */
export function initCrash(loadReplay: (k: Market) => Promise<Replay | null>, e2: E2 | null, personaList: Persona[]): void {
  const fig = document.getElementById('crash-fig')!;
  const sec = document.getElementById('crash')!;
  whenNear(sec, () => {
    Promise.all([loadReplay('P'), loadReplay('C')]).then(([p, c]) => buildCrash({ P: p, C: c }, loadReplay, e2, personaList));
  });
  // Until then, keep the space roughly reserved so the page does not jump.
  fig.innerHTML = '<p class="missing loading">Loading the replay.</p>';
}

function buildCrash(
  replays: Partial<Record<Market, Replay | null>>,
  loadReplay: (k: Market) => Promise<Replay | null>,
  e2: E2 | null,
  personaList: Persona[],
): void {
  const intro = document.getElementById('crash-intro')!;
  const fig = document.getElementById('crash-fig')!;
  const personas = new Map(personaList.map((p) => [p.id, p]));
  const order: Market[] = ['P', 'C', 'N', 'none'];
  const prepared = new Map<Market, Prepared>();
  const failed = new Set<Market>();
  for (const k of order) {
    if (!(k in replays)) continue;
    const p = prepare(replays[k] ?? null, k, personas);
    if (p) prepared.set(k, p);
    else failed.add(k);
  }

  const any = prepared.values().next().value as Prepared | undefined;
  const shockStep = e2?.shock?.step ?? any?.r.shock_step;
  const qty = e2?.shock?.total_qty;
  const dur = e2?.shock?.duration ?? (any && isNum(any.r.shock_end) && isNum(any.r.shock_step) ? any.r.shock_end - any.r.shock_step : undefined);
  const shockText = isNum(shockStep)
    ? `At step ${shockStep} an identical sell order${isNum(qty) ? ` of ${qty.toLocaleString('en-US')} shares` : ''} hits FLSH${isNum(dur) ? ` over ${dur} steps` : ''}.`
    : 'Partway through, an identical large sell order hits FLSH.';
  const r0 = any?.r;
  const typical = r0?.selection && /median/i.test(r0.selection) && r0.pool === 'P';
  const which = r0 && isNum(r0.seed)
    ? ` The replay shows seed ${r0.seed}${typical ? ', picked as the persona market with the median largest gap' : ''}${r0.replay_run_id ? ` (an exploratory replay, run ${esc(r0.replay_run_id)})` : ''}.`
    : '';
  const seeds = isNum(e2?.n_seeds) ? ` The tests in Results use all ${words(e2!.n_seeds!)} seeds.` : '';
  intro.innerHTML = `<p>Every simulated market starts calm, with the same background liquidity. ${shockText} Only the active traders differ.${which}${seeds}</p>`;

  if (!any) {
    fig.innerHTML = missing('The sell-shock replay', 'replay_P.json and replay_C.json', 'experiment E2');
    return;
  }

  // ---- DOM. Order is set in CSS: wide = chart, strip, controls, readout; narrow = chart, controls, readout, book.
  fig.innerHTML = `
    <div class="crash-stage">
      <canvas class="c-chart" role="img"></canvas>
      <canvas class="c-book" aria-hidden="true"></canvas>
      <div class="crash-controls">
        <button type="button" class="btn" data-act="play">Play the shock</button>
        <button type="button" class="btn quiet" data-act="zoom" aria-pressed="false">Zoom to the gap</button>
        <fieldset class="seg" data-g="speed"><legend>Playback speed</legend>${SPEEDS.map((s, i) => `<label><input type="radio" name="speed" value="${s}" ${i === 0 ? 'checked' : ''}><span>${s}×</span></label>`).join('')}</fieldset>
        <fieldset class="seg" data-g="pool"><legend>Market</legend>${order
          .filter((k) => !failed.has(k))
          .map((k) => `<label><input type="radio" name="pool" value="${k}" ${k === any.pool ? 'checked' : ''}><span>${MARKET_LABEL[k]}</span></label>`)
          .join('')}</fieldset>
        <div class="scrub"><label for="scrub">Step</label><input id="scrub" type="range" min="0" step="1" /></div>
      </div>
      <dl class="crash-readout" aria-live="off">
        <div><dt>Price</dt><dd data-k="mid"></dd></div>
        <div><dt>Gap from value</dt><dd data-k="gap"></dd></div>
        <div><dt>Best bid</dt><dd data-k="bb"></dd></div>
      </dl>
    </div>
    <p class="crash-event" data-k="event"></p>
    <p class="cap" data-k="cap"></p>`;
  const canvas = fig.querySelector<HTMLCanvasElement>('canvas.c-chart')!;
  const book = fig.querySelector<HTMLCanvasElement>('canvas.c-book')!;
  const ctx = canvas.getContext('2d')!;
  const bctx = book.getContext('2d')!;
  const playBtn = fig.querySelector<HTMLButtonElement>('[data-act="play"]')!;
  const zoomBtn = fig.querySelector<HTMLButtonElement>('[data-act="zoom"]')!;
  const scrub = fig.querySelector<HTMLInputElement>('#scrub')!;
  const out = (k: string): HTMLElement => fig.querySelector(`[data-k="${k}"]`)!;
  const missingNote = document.createElement('div');
  fig.appendChild(missingNote);
  const showMissing = (): void => {
    const gone = order.filter((k) => failed.has(k));
    missingNote.innerHTML = gone.length
      ? missing(`The ${gone.map((k) => MARKET_LABEL[k].toLowerCase()).join(' and ')} replay`, gone.map((k) => `replay_${k}.json`).join(', '), 'experiment E2')
      : '';
  };
  showMissing();

  // Shared price domain across loaded markets so the toggle compares like with like.
  let lo = Infinity;
  let hi = -Infinity;
  let padY = 1;
  const domain = (): void => {
    for (const p of prepared.values()) {
      for (let i = 0; i < p.n; i++) {
        lo = Math.min(lo, p.r.mid[i], p.r.f[i]);
        hi = Math.max(hi, p.r.mid[i], p.r.f[i]);
      }
    }
    padY = (hi - lo) * 0.08 || 1;
  };
  domain();
  /** The classic market of the same seed, drawn faintly behind the persona price (critique round 2, SHOULD-1). */
  const ghost = (): Prepared | null => {
    const c = prepared.get('C');
    return cur.pool === 'P' && c && isNum(c.r.seed) && c.r.seed === cur.r.seed ? c : null;
  };

  let cur: Prepared = any;
  let idx = cur.worst;
  let speed = 1;
  let playing = false;
  let last = 0;
  let acc = 0;
  let started = false; // until the user plays or scrubs, the playhead rests at the largest gap
  let zoom = false;
  let zoomT: [number, number] | null = null; // zoom window in simulated steps, kept across markets
  const zoomRange = (): [number, number] => [Math.max(0, cur.worst - 14), Math.min(cur.n - 1, cur.worst + 26)];
  const tIndex = (t: number): number => {
    const j = cur.r.t.findIndex((v) => v >= t);
    return j < 0 ? cur.n - 1 : j;
  };
  const visible = (): [number, number] => (zoom && zoomT ? [tIndex(zoomT[0]), tIndex(zoomT[1])] : [0, cur.n - 1]);

  let C: Record<string, string> = {};
  const readColors = (): void => {
    const cs = getComputedStyle(document.documentElement);
    C = {};
    for (const k of ['ground', 'ink', 'ink-2', 'rule', 'rule-soft', 'plate', 'signal', 'plain', 'line-b', 'mustard', 'oxblood', 'pine', 'cobalt', 'plum']) {
      C[k] = cs.getPropertyValue(`--${k}`).trim();
    }
  };
  readColors();
  window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => {
    readColors();
    draw();
  });

  let W = 0;
  let wide = true;
  let perRow = 1;
  const CHART_H_WIDE = 300;
  const CHART_H_NARROW = 230;
  const LADDER_H_NARROW = 196;
  const setup = (cv: HTMLCanvasElement, c: CanvasRenderingContext2D, h: number): void => {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    cv.width = Math.round(W * dpr);
    cv.height = Math.round(h * dpr);
    cv.style.height = `${h}px`;
    c.setTransform(dpr, 0, 0, dpr, 0, 0);
  };
  let bookH = 0;
  function size(): void {
    W = fig.clientWidth;
    wide = W >= 760;
    fig.classList.toggle('narrow', !wide);
    const n = cur.labels.length;
    perRow = Math.max(1, Math.min(n, Math.floor((W + 4) / ((wide ? 35 : 40) + 4))));
    const stripH = n === 0 ? 0 : wide ? Math.ceil(n / perRow) * 34 + 6 : 22 + 34;
    bookH = wide ? stripH : LADDER_H_NARROW + 12 + stripH;
    setup(canvas, ctx, wide ? CHART_H_WIDE : CHART_H_NARROW);
    setup(book, bctx, Math.max(1, bookH));
    book.style.display = bookH > 0 ? 'block' : 'none';
  }

  const font = (px: number, weight = 400): string => `${weight} ${px}px 'Schibsted Grotesk', 'Helvetica Neue', Arial, sans-serif`;

  function draw(): void {
    if (!W) return;
    const r = cur.r;
    ctx.clearRect(0, 0, W, wide ? CHART_H_WIDE : CHART_H_NARROW);
    bctx.clearRect(0, 0, W, bookH);

    const chart = wide ? { x: 0, y: 0, w: W * 0.7, h: CHART_H_WIDE } : { x: 0, y: 0, w: W, h: CHART_H_NARROW };

    // --- price chart
    const m = { l: 52, r: 10, t: wide ? 30 : 48, b: 26 };
    const [va, vb] = visible();
    const x = scaleLinear().domain([r.t[va], r.t[vb]]).range([chart.x + m.l, chart.x + chart.w - m.r]);
    const y = scaleLinear().domain([lo - padY, hi + padY]).nice().range([chart.y + chart.h - m.b, chart.y + m.t]);

    ctx.font = font(12);
    ctx.textBaseline = 'middle';
    ctx.textAlign = 'right';
    for (const tv of y.ticks(4)) {
      const yy = Math.round(y(tv)) + 0.5;
      ctx.strokeStyle = C['rule-soft'];
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(x.range()[0], yy);
      ctx.lineTo(x.range()[1], yy);
      ctx.stroke();
      ctx.fillStyle = C['ink-2'];
      ctx.fillText(tv.toFixed(0), x.range()[0] - 8, yy);
    }
    ctx.textAlign = 'center';
    ctx.textBaseline = 'top';
    for (const tv of x.ticks(wide ? 6 : 3)) if (Number.isInteger(tv)) ctx.fillText(String(tv), x(tv), chart.y + chart.h - m.b + 8);
    ctx.save();
    ctx.beginPath();
    ctx.rect(chart.x + m.l, chart.y, chart.w - m.l - m.r, chart.h);
    ctx.clip();

    // the shock window: the only Signal fill on the chart
    if (isNum(r.shock_step) && isNum(r.shock_end)) {
      // a light wash plus a solid bar on the top edge, so a zoomed view inside the shock is not all red
      const x0 = x(r.shock_step);
      const sw = Math.max(2, x(r.shock_end) - x0);
      ctx.globalAlpha = 0.08;
      ctx.fillStyle = C.signal;
      ctx.fillRect(x0, chart.y + m.t, sw, chart.h - m.t - m.b);
      ctx.globalAlpha = 1;
      ctx.fillRect(x0, chart.y + m.t, sw, 4);
    }

    // gap between price and fundamental value, up to the playhead (Slate, not Signal)
    ctx.fillStyle = C.rule;
    ctx.globalAlpha = 0.22;
    const hi_ = Math.min(idx, vb);
    if (hi_ >= va) {
      ctx.beginPath();
      for (let i = va; i <= hi_; i++) ctx.lineTo(x(r.t[i]), y(r.mid[i]));
      for (let i = hi_; i >= va; i--) ctx.lineTo(x(r.t[i]), y(r.f[i]));
      ctx.closePath();
      ctx.fill();
    }
    ctx.globalAlpha = 1;

    // classic designs, same seed (persona view only): a thin Slate line behind the persona price
    const gh = ghost();
    if (gh) {
      ctx.strokeStyle = C['line-b'];
      ctx.globalAlpha = 0.8;
      ctx.lineWidth = 1.25;
      ctx.beginPath();
      const t0 = r.t[va];
      const t1 = r.t[vb];
      for (let i = 0; i < gh.n; i++) if (gh.r.t[i] >= t0 && gh.r.t[i] <= t1) ctx.lineTo(x(gh.r.t[i]), y(gh.r.mid[i]));
      ctx.stroke();
      ctx.globalAlpha = 1;
    }

    // fundamental
    ctx.strokeStyle = C['ink-2'];
    ctx.setLineDash([5, 4]);
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    for (let i = va; i <= vb; i++) ctx.lineTo(x(r.t[i]), y(r.f[i]));
    ctx.stroke();
    ctx.setLineDash([]);

    // price: faint ink ahead of the playhead, solid behind it
    ctx.strokeStyle = C.ink;
    ctx.globalAlpha = 0.3;
    ctx.lineWidth = 1.25;
    ctx.beginPath();
    for (let i = Math.max(idx, va); i <= vb; i++) ctx.lineTo(x(r.t[i]), y(r.mid[i]));
    ctx.stroke();
    ctx.globalAlpha = 1;
    ctx.strokeStyle = C.ink;
    ctx.lineWidth = 2;
    ctx.lineJoin = 'round';
    ctx.beginPath();
    for (let i = va; i <= hi_; i++) ctx.lineTo(x(r.t[i]), y(r.mid[i]));
    ctx.stroke();
    if (zoom) {
      ctx.fillStyle = C.ink;
      for (let i = va; i <= hi_; i++) {
        ctx.beginPath();
        ctx.arc(x(r.t[i]), y(r.mid[i]), 2.2, 0, Math.PI * 2);
        ctx.fill();
      }
    }

    // playhead
    const px = Math.round(x(r.t[idx])) + 0.5;
    ctx.strokeStyle = C.ink;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(px, chart.y + m.t);
    ctx.lineTo(px, chart.y + chart.h - m.b);
    ctx.stroke();
    ctx.fillStyle = C.ink;
    ctx.beginPath();
    ctx.arc(px, y(r.mid[idx]), 4, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();

    // the largest gap, named by who held the best bid at that step (shown once the playhead reaches it)
    const w = cur.worst;
    if (idx >= w && w >= va && w <= vb) {
      const bb = bestBid(cur, w);
      const g = pct((r.mid[w] - r.f[w]) / r.f[w], 1);
      const owner = bb && isBot(bb.owner) ? ownerName(cur, bb.owner) : null;
      ctx.font = font(13, 600);
      const wx = x(r.t[w]);
      const wy = y(r.mid[w]);
      const L = chart.x + m.l;
      const R = chart.x + chart.w - m.r;
      const fits = (t: string): boolean => wx + 14 + ctx.measureText(t).width <= R || wx - 14 - ctx.measureText(t).width >= L;
      const long = owner ? `${owner}’s bid sets the price, ${g}` : `largest gap, ${g}`;
      const text = fits(long) ? long : owner ? `${owner}’s bid, ${g}` : g;
      const tw = ctx.measureText(text).width;
      const right = wx + 14 + tw <= R || wx - 14 - tw < L;
      const tx = right ? Math.min(wx + 14, R - tw) : wx - 14;
      const ty = Math.min(chart.h - m.b - 10, wy + 2);
      ctx.strokeStyle = C['ink-2'];
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(wx + (right ? 5 : -5), wy);
      ctx.lineTo(tx + (right ? -3 : 3), ty);
      ctx.stroke();
      ctx.textAlign = right ? 'left' : 'right';
      ctx.textBaseline = 'middle';
      ctx.lineWidth = 4;
      ctx.strokeStyle = C.ground;
      ctx.strokeText(text, tx, ty);
      ctx.fillStyle = C.ink;
      ctx.fillText(text, tx, ty);
    }

    // legend (direct, top-left)
    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';
    ctx.font = font(12, 500);
    let lx = chart.x + m.l;
    let ly = chart.y + 10;
    const key = (sw: () => void, label: string): void => {
      if (lx + 22 + ctx.measureText(label).width > chart.x + chart.w) {
        lx = chart.x + m.l;
        ly += 18;
      }
      sw();
      ctx.fillStyle = C['ink-2'];
      ctx.fillText(label, lx + 22, ly);
      lx += 22 + ctx.measureText(label).width + 16;
    };
    const lineKey = (dash: number[], color: string, width: number) => (): void => {
      ctx.strokeStyle = color;
      ctx.lineWidth = width;
      ctx.setLineDash(dash);
      ctx.beginPath();
      ctx.moveTo(lx, ly);
      ctx.lineTo(lx + 16, ly);
      ctx.stroke();
      ctx.setLineDash([]);
    };
    const boxKey = (color: string, alpha: number) => (): void => {
      ctx.fillStyle = color;
      ctx.globalAlpha = alpha;
      ctx.fillRect(lx + 2, ly - 6, 12, 12);
      ctx.globalAlpha = 1;
    };
    key(lineKey([], C.ink, 2), 'Price');
    key(lineKey([5, 4], C['ink-2'], 1.5), 'Fundamental value');
    key(boxKey(C.signal, 0.35), 'Sell shock');
    key(boxKey(C.rule, 0.45), 'Gap from value');
    if (gh) key(lineKey([], C['line-b'], 1.5), 'Classic designs, same seed');

    if (wide) drawLadder(ctx, { x: W * 0.74, y: 0, w: W * 0.26, h: CHART_H_WIDE });
    else drawLadder(bctx, { x: 0, y: 0, w: W, h: LADDER_H_NARROW });
    drawStrip(bctx, { x: 0, y: wide ? 4 : LADDER_H_NARROW + 12, w: W });

    // readout
    const gap = r.f[idx] ? (r.mid[idx] - r.f[idx]) / r.f[idx] : NaN;
    const bb = bestBid(cur, idx);
    out('mid').textContent = fmt(r.mid[idx], 2);
    out('gap').textContent = isNum(gap) ? pct(gap, 2) : 'n/a';
    out('bb').textContent = bb ? `${fmt(bb.price, 2)}${bb.owner ? `, ${ownerName(cur, bb.owner)}` : ''}` : 'none';
    scrub.value = String(idx);
  }

  function drawLadder(c: CanvasRenderingContext2D, box: { x: number; y: number; w: number; h: number }): void {
    const r = cur.r;
    const lv = (side: 'b' | 'a'): { p: number; q: number; o?: string }[] =>
      ((side === 'b' ? r.bids : r.asks)?.[idx] ?? []).slice(0, 8).map(([p, q], k) => ({ p: p * cur.priceScale, q, o: (side === 'b' ? r.bid_owners : r.ask_owners)?.[idx]?.[k] }));
    const bids = lv('b').sort((m, n) => n.p - m.p);
    const asks = lv('a').sort((m, n) => m.p - n.p);
    c.font = font(12, 500);
    c.fillStyle = C['ink-2'];
    c.textAlign = 'left';
    c.textBaseline = 'middle';
    c.fillText('Order book at this step', box.x, box.y + 10);
    if (!bids.length && !asks.length) {
      c.fillText('No depth recorded for this step.', box.x, box.y + 40);
      return;
    }
    const hasOwners = !!r.bid_owners;
    const labW = 44;
    const ownW = hasOwners ? 64 : 0;
    const bar = (side: 'a' | 'b', x0: number, yy: number, w: number, rowH: number): void => {
      if (side === 'b') {
        c.fillStyle = C.ink;
        c.fillRect(x0, yy + 2, w, rowH - 4);
      } else {
        c.strokeStyle = C['ink-2'];
        c.lineWidth = 1;
        c.strokeRect(x0 + 0.5, yy + 2.5, Math.max(1, w - 1), rowH - 5);
      }
    };
    const row = (d: { p: number; q: number; o?: string }, side: 'a' | 'b', x0: number, w: number, yy: number, rowH: number, best: boolean): void => {
      const barMax = w - labW - 6 - ownW;
      c.font = font(11, best ? 700 : 400);
      c.fillStyle = best ? C.ink : C['ink-2'];
      c.textAlign = 'right';
      c.fillText(d.p.toFixed(2), x0 + labW, yy + rowH / 2);
      const bw = Math.max(1, (d.q / cur.maxQty) * barMax);
      bar(side, x0 + labW + 6, yy, bw, rowH);
      // Only bot-owned levels and the background maker are named; background traders stay unlabelled.
      if (hasOwners && d.o && d.o !== 'ZI') {
        c.textAlign = 'left';
        c.font = font(11, isBot(d.o) ? 700 : 400);
        c.fillStyle = isBot(d.o) ? C.ink : C['ink-2'];
        c.fillText(ownerName(cur, d.o), x0 + labW + 6 + Math.min(bw, barMax) + 5, yy + rowH / 2);
      }
    };
    if (!wide) {
      // Phone: bids and asks side by side, best price at the top of each column.
      const colW = (box.w - 14) / 2;
      const top = box.y + 44;
      const rowH = Math.min(15, (box.h - 44 - 22) / 8);
      ([['b', bids, 'Bids'], ['a', asks, 'Asks']] as const).forEach(([side, levels, title], k) => {
        const x0 = box.x + k * (colW + 14);
        c.font = font(12, 500);
        c.fillStyle = C['ink-2'];
        c.textAlign = 'left';
        c.fillText(title, x0, box.y + 30);
        levels.forEach((d, j) => row(d, side, x0, colW, top + j * rowH, rowH, j === 0));
      });
    } else {
      const top = box.y + 30;
      const rowH = (box.h - 30 - 26) / 17;
      // asks fill the top 8 rows bottom-aligned; bids the bottom 8 rows top-aligned; one spread row between
      [...asks].reverse().forEach((d, k) => row(d, 'a', box.x, box.w, top + (8 - asks.length + k) * rowH, rowH, k === asks.length - 1));
      bids.forEach((d, k) => row(d, 'b', box.x, box.w, top + (9 + k) * rowH, rowH, k === 0));
    }
    c.font = font(11);
    c.textAlign = 'left';
    c.fillStyle = C['ink-2'];
    const ky = box.y + box.h - 8;
    c.fillText(hasOwners ? 'Bar = size; named if a bot or the maker owns most' : 'Bar length = size', box.x, ky);
  }

  /** Badge rectangles in the strip (canvas coordinates), for click-to-open. */
  const hits: { x: number; y: number; w: number; h: number; id: string }[] = [];
  let hitTop = 0;
  const botKey = (id: string): string | null => {
    const pool = cur.pool === 'none' ? null : cur.pool;
    return pool ? `${pool}/${id}` : null;
  };
  book.addEventListener('click', (ev) => {
    const rect = book.getBoundingClientRect();
    const px = ev.clientX - rect.left;
    const py = ev.clientY - rect.top;
    const h = hits.find((b) => px >= b.x - 2 && px <= b.x + b.w + 2 && py >= b.y - 2 && py <= b.y + b.h + 2);
    const k = h ? botKey(h.id) : null;
    if (k) window.location.hash = botHref(k);
  });
  book.addEventListener('mousemove', (ev) => {
    const rect = book.getBoundingClientRect();
    const px = ev.clientX - rect.left;
    const py = ev.clientY - rect.top;
    book.style.cursor = hits.some((b) => px >= b.x && px <= b.x + b.w && py >= b.y && py <= b.y + b.h) ? 'pointer' : '';
  });
  void hitTop;

  /** Steps over which a sell pulse fades: about 300 ms of playback, or just this step when paused. */
  const pulseSpan = (): number => (playing ? Math.max(1, Math.round(0.3 * (zoom ? ZOOM_RATE : BASE_RATE) * speed)) : 1);

  function drawStrip(c: CanvasRenderingContext2D, box: { x: number; y: number; w: number }): void {
    const labels = cur.labels;
    const n = labels.length;
    if (!n) return;
    const gap = 4;
    const span = pulseSpan();
    const glow = new Float32Array(n);
    for (let k = Math.max(0, idx - span + 1); k <= idx; k++) {
      const a = 1 - (idx - k) / span;
      for (const b of cur.sells[k]) if (b < n) glow[b] = Math.max(glow[b], a);
    }
    const bb = bestBid(cur, idx);
    const holder = bb && isBot(bb.owner) ? cur.indexOf.get(bb.owner!) ?? -1 : -1;
    const rr = cur.r;
    const inShockNow = isNum(rr.shock_step) && isNum(rr.shock_end) && rr.t[idx] >= rr.shock_step && rr.t[idx] < rr.shock_end;
    hits.length = 0;
    hitTop = box.y;
    let shown = labels.map((_, i) => i);
    let top = box.y;
    if (!wide) {
      // Phone: one row: the best-bid holder (ringed), then the bots selling now.
      shown = shown.filter((i) => glow[i] > 0 && i !== holder).sort((p, q) => glow[q] - glow[p]);
      if (holder >= 0) shown.unshift(holder);
      c.font = font(12, 500);
      c.fillStyle = C['ink-2'];
      c.textAlign = 'left';
      c.textBaseline = 'middle';
      const sellers = shown.filter((i) => i !== holder).length;
      const more = shown.length > perRow ? `, ${shown.length - perRow} more not shown` : '';
      c.fillText(
        `${holder >= 0 ? 'Ringed: holds the best bid. ' : ''}${sellers ? `${inShockNow ? 'Red outline' : 'Outline'}: selling now${more}` : 'No bot selling at this step'}`,
        box.x,
        box.y + 8,
      );
      shown = shown.slice(0, perRow);
      top = box.y + 22;
    }
    const bw = Math.min(wide ? 36 : 40, (box.w - gap * (perRow - 1)) / perRow);
    const bh = Math.min(28, bw * 0.72);
    shown.forEach((i, slot) => {
      const lab = labels[i];
      const bx = box.x + (slot % perRow) * (bw + gap);
      const by = top + Math.floor(slot / perRow) * (bh + 6);
      c.fillStyle = lab.jacket && C[lab.jacket] ? C[lab.jacket] : C.plain;
      c.fillRect(bx, by, bw, bh);
      const ins = Math.max(2, bw * 0.08);
      const topIns = Math.max(3, bh * 0.22);
      c.fillStyle = C.plate;
      c.fillRect(bx + ins, by + topIns, bw - ins * 2, bh - topIns - ins);
      if (bw >= 26) {
        c.fillStyle = '#1b2733';
        c.font = font(Math.min(11, bw / 3.2), 700);
        c.textAlign = 'center';
        c.textBaseline = 'middle';
        c.fillText(lab.text, bx + bw / 2, by + topIns + (bh - topIns - ins) / 2 + 0.5);
      }
      if (i === holder) {
        c.strokeStyle = C.ink;
        c.lineWidth = 2;
        c.strokeRect(bx - 3, by - 3, bw + 6, bh + 6);
      }
      hits.push({ x: bx, y: by, w: bw, h: bh, id: lab.id });
      if (glow[i] > 0) {
        c.globalAlpha = glow[i];
        // Signal only for selling inside the shock window; ordinary selling gets an ink outline.
        c.strokeStyle = inShockNow ? C.signal : C.ink;
        c.lineWidth = 2.5;
        c.strokeRect(bx + 1.25, by + 1.25, bw - 2.5, bh - 2.5);
        c.globalAlpha = 1;
      }
    });
  }

  /** What happened at the largest gap of the replayed seed, written from the replay itself. */
  function eventText(): string {
    const r = cur.r;
    const w = cur.worst;
    const gap = r.f[w] ? (r.mid[w] - r.f[w]) / r.f[w] : NaN;
    const bb = bestBid(cur, w);
    const ba = bestAsk(cur, w);
    const inShock = isNum(r.shock_step) && isNum(r.shock_end) && r.t[w] >= r.shock_step && r.t[w] < r.shock_end;
    const parts: string[] = [`In this ${MARKET_ADJ[cur.pool]} market the largest gap came at step ${r.t[w]}${inShock ? ', inside the shock' : ''}.`];
    if (bb) {
      const owners = r.bid_owners?.[w] ?? [];
      const name = ownerName(cur, bb.owner);
      if (bb.owner && isBot(bb.owner)) {
        const only = owners.length > 0 && owners.every((o) => o === bb.owner);
        const below = r.f[w] ? (r.f[w] - bb.price) / r.f[w] : NaN;
        const how = isNum(below) && below > 0 ? `, ${pct(below, 1)} below fundamental value` : '';
        parts.push(
          `${only ? `The only bids left in the book were ${name}’s` : `The best bid was ${name}’s`}: ${bb.qty} ${bb.qty === 1 ? 'share' : 'shares'} at ${fmt(bb.price)}${how}.`,
        );
      } else parts.push(`The best bid was ${fmt(bb.price)}${name ? `, held by the ${name === 'maker' ? 'background market maker' : 'background traders'}` : ''}.`);
      if (isNum(ba)) parts.push(`The best ask was ${fmt(ba)}, so the quoted midpoint printed ${fmt(r.mid[w])} against a fundamental value of ${fmt(r.f[w])}, a gap of ${pct(gap, 2)}.`);
    } else {
      parts.push(`No bids were resting, so the midpoint falls back to the best ask: ${fmt(r.mid[w])} against a fundamental value of ${fmt(r.f[w])} (${pct(gap, 2)}).`);
    }
    if (w + 1 < cur.n && r.f[w + 1]) {
      const nx = Math.abs(r.mid[w + 1] - r.f[w + 1]) / r.f[w + 1];
      if (nx < cur.worstDev / 2) parts.push(`One step later the midpoint was back within ${pct(nx, 1)} of value.`);
    }
    const all = e2?.per_seed_max_dev_by_seed?.[cur.pool];
    const mine = all?.find((d) => d[0] === r.seed)?.[1];
    if (all && isNum(mine)) {
      const larger = all.filter((d) => d[1] > mine).length;
      parts.push(`Of all ${words(all.length)} seeds of this market, ${larger === 0 ? 'none' : larger} had a larger gap.`);
    }
    return parts.join(' ');
  }

  function setCaption(): void {
    const r = cur.r;
    const name = MARKET_LABEL[cur.pool].toLowerCase();
    canvas.setAttribute(
      'aria-label',
      `Replay of the ${name} market${isNum(r.seed) ? `, seed ${r.seed}` : ''}. The largest gap between price and fundamental value is ${pct(cur.worstDev, 2)}, at step ${r.t[cur.worst]}.`,
    );
    out('event').innerHTML = eventText();
    const strip = cur.labels.length
      ? wide
        ? 'Badges are the active bots (click one to open its page): ringed, holding the best bid; outlined, selling (red inside the shock window).'
        : 'Under the order book: the bot holding the best bid (ringed) and the bots selling now; tap one to open its page.'
      : 'This market has no active bots, only the background liquidity.';
    const run = r.replay_run_id ? `From replay_${esc(cur.pool)}.json, run ${esc(r.replay_run_id)} (exploratory replay of ${esc(r.run_id ?? 'the primary run')}).` : source(`replay_${esc(cur.pool)}.json`, r);
    const g = ghost();
    const ghostCap = g ? ` The thin blue line is the classic-design market on the same seed (${source(`replay_C.json`, g.r).replace(/^From /, 'from ').replace(/\.$/, '')}).` : '';
    out('cap').innerHTML = `${MARKET_LABEL[cur.pool]} market${isNum(r.seed) ? `, seed ${r.seed}` : ''}. ${strip} In the book, “maker” is the background market maker; unlabelled levels belong to the background traders.${ghostCap} ${run}`;
    scrub.max = String(cur.n - 1);
  }

  const end = (): number => (zoom ? visible()[1] : cur.n - 1);

  function setPlaying(v: boolean): void {
    playing = v;
    playBtn.textContent = v ? 'Pause' : idx >= end() ? 'Play the shock again' : 'Play the shock';
    if (v) {
      last = performance.now();
      acc = 0;
      requestAnimationFrame(tick);
    } else draw();
  }

  function tick(now: number): void {
    if (!playing) return;
    acc += ((now - last) / 1000) * (zoom ? ZOOM_RATE : BASE_RATE) * speed;
    last = now;
    const step = Math.floor(acc);
    if (step > 0) {
      acc -= step;
      idx = Math.min(end(), idx + step);
      draw();
    }
    if (idx >= end()) {
      setPlaying(false);
      return;
    }
    requestAnimationFrame(tick);
  }

  playBtn.addEventListener('click', () => {
    if (playing) return setPlaying(false);
    if (!started || idx >= end()) idx = visible()[0];
    started = true;
    setPlaying(true);
  });
  zoomBtn.addEventListener('click', () => {
    if (playing) setPlaying(false);
    zoom = !zoom;
    if (zoom) {
      const [a, b] = zoomRange();
      zoomT = [cur.r.t[a], cur.r.t[b]];
      idx = Math.max(a, cur.worst - 8);
      started = true;
    } else zoomT = null;
    zoomBtn.textContent = zoom ? 'Show all steps' : 'Zoom to the gap';
    zoomBtn.setAttribute('aria-pressed', String(zoom));
    setPlaying(false);
  });
  scrub.addEventListener('input', () => {
    idx = Number(scrub.value);
    started = true;
    if (playing) setPlaying(false);
    if (zoom) {
      const [a, b] = visible();
      if (idx < a || idx > b) zoomBtn.click();
    }
    draw();
  });
  fig.querySelectorAll<HTMLInputElement>('input[name="speed"]').forEach((el) => el.addEventListener('change', () => (speed = Number(el.value))));
  const switchTo = (k: Market): void => {
      const next = prepared.get(k);
      if (!next) return;
      const t = cur.r.t[idx];
      cur = next;
      // keep the same simulated step (and the same zoom window) when switching markets
      let j = cur.r.t.findIndex((v) => v >= t);
      if (j < 0) j = cur.n - 1;
      idx = j;
      size();
      setCaption();
      draw();
  };
  fig.querySelectorAll<HTMLInputElement>('input[name="pool"]').forEach((el) =>
    el.addEventListener('change', () => {
      const k = el.value as Market;
      if (prepared.has(k)) return switchTo(k);
      loadReplay(k).then((rep) => {
        const p = prepare(rep, k, personas);
        if (!p) {
          failed.add(k);
          showMissing();
          el.closest('label')?.remove();
          (fig.querySelector<HTMLInputElement>(`input[name="pool"][value="${cur.pool}"]`) as HTMLInputElement | null)?.click();
          return;
        }
        prepared.set(k, p);
        domain();
        if (el.checked) switchTo(k);
      });
    }),
  );

  size();
  setCaption();
  draw();
  let lastW = W;
  new ResizeObserver(() => {
    if (fig.clientWidth === lastW) return;
    lastW = fig.clientWidth;
    size();
    setCaption();
    draw();
  }).observe(fig);
}

/** Exploratory, post-hoc: persona minus classic (largest gap) with each persona bot removed in turn.
 *  Every bot whose removal moves P − C by more than half of the full effect is drawn as its pit badge,
 *  linked to its page (critique round 2, MUST-2). */
export function looFigure(host: HTMLElement, e2: E2 | null, personaList: Persona[]): void {
  const personas = new Map(personaList.map((p) => [p.id, p]));
  const r = e2?.robustness;
  const loo = r?.leave_one_out_P;
  const movers = looBots(e2);
  const wrap = document.createElement('div');
  wrap.className = 'loo';
  host.appendChild(wrap);
  const asRunF = e2?.comparisons?.['P-C']?.max_dev?.point;
  if (!loo || !isNum(asRunF)) {
    wrap.innerHTML = `<h3 class="minor">Remove one bot at a time${tagEnd()}</h3>${missing('The leave-one-out analysis', 'e2.json (robustness)', 'the e2-loo script')}`;
    return;
  }
  const asRun = asRunF * 100;
  const rows = Object.entries(loo)
    .filter(([, v]) => isNum(v.P_minus_C_max?.point))
    .map(([id, v]) => ({ id, v: v.P_minus_C_max!.point! * 100 }));
  const marked = new Set(movers.map((m) => m.bot));
  const badge = (id: string): string => personas.get(id)?.badge ?? id;
  const others = rows.filter((d) => !marked.has(d.id)).map((d) => d.v);
  const ciTxt = (ci: unknown): string => (isCI(ci) ? ` (95% CI ${fmt(ci[0] * 100, 2)} to ${fmt(ci[1] * 100, 2)})` : '');
  const names = movers.map((m) => esc(badge(m.bot)));
  const heading = !movers.length
    ? `No single persona bot carries the difference`
    : movers.length === 1
      ? movers[0].share >= 0.8
        ? `Without ${names[0]}, the difference all but disappears`
        : `Without ${names[0]}, most of the difference disappears`
      : `Without ${orList(names)}, most of the difference disappears`;
  // Badge plus era only: the archetypes are one click away on each bot's page (iteration 4, page length).
  const without = movers.map((m) => `without ${esc(badge(m.bot))}${personas.get(m.bot)?.era ? ` (${esc(personas.get(m.bot)!.era!)})` : ''}, it is ${signed(m.without.point! * 100, 2)}${ciTxt(m.without.ci95)}`);
  const rest = others.length
    ? `without any ${movers.length ? 'other ' : ''}single bot it stays between ${signed(Math.min(...others), 1)} and ${signed(Math.max(...others), 1)}`
    : '';
  const sentences = [...without, rest].filter(Boolean);
  const listed = sentences.length > 1 ? `${sentences.slice(0, -1).join('; ')}; ${sentences[sentences.length - 1]}` : sentences[0] ?? '';
  const nSeeds = isNum(e2!.n_seeds) ? `${words(e2!.n_seeds!)} ` : '';
  wrap.innerHTML = `<div class="col"><h3 class="minor">${heading}.${tagEnd()}</h3>
    <p class="lede">We re-ran the ${nSeeds}persona markets ${words(rows.length)} times, each time without one persona bot. With all ${words(rows.length)}, persona minus classic is ${signed(asRun, 1)} points on the largest gap. ${listed.charAt(0).toUpperCase() + listed.slice(1)}.${movers.length > 1 ? ' The effects are not additive: each of these bots alone carries most of the gap.' : ''}</p></div>
    <div class="chart loo-chart"></div>
    <p class="cap">Mean largest gap after the shock, persona minus classic markets, in percentage points; one dot per removed bot${movers.length ? `; a badge marks each bot whose removal erases more than half of the difference (click it to open its page)` : ''}. ${source('e2.json (robustness)', r ?? null)}</p>`;
  const el = wrap.querySelector<HTMLElement>('.loo-chart')!;
  const render = (): void => {
    const W = el.clientWidth || 600;
    const H = 104;
    const cy = 50;
    const vals = rows.map((d) => d.v);
    const x = scaleLinear().domain([Math.min(0, ...vals), Math.max(asRun, ...vals)]).nice().range([10, W - 10]);
    const aria = `Persona minus classic with one bot removed: ${movers.map((m) => `${badge(m.bot)} ${fmt(m.without.point! * 100, 2)} points`).join(', ')}${others.length ? `${movers.length ? ', the other' : ''} ${others.length} between ${fmt(Math.min(...others), 1)} and ${fmt(Math.max(...others), 1)}` : ''}.`;
    let s = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="${esc(aria)}">`;
    for (const t of x.ticks(6)) s += `<line class="grid" x1="${x(t)}" x2="${x(t)}" y1="14" y2="${H - 20}"/><text x="${x(t)}" y="${H - 4}" text-anchor="middle">${fmt(t, 0)}</text>`;
    s += `<line class="zero" x1="${x(0)}" x2="${x(0)}" y1="10" y2="${H - 20}"/>`;
    s += `<line class="mark" x1="${x(asRun)}" x2="${x(asRun)}" y1="10" y2="${H - 20}"/><text class="mark-label" x="${x(asRun) - 5}" y="12" text-anchor="end">all ${rows.length} bots</text>`;
    rows.forEach((d, k) => {
      if (marked.has(d.id)) return;
      const jitter = (((k * 7919) % 13) / 13 - 0.5) * 18;
      s += `<circle class="seed" cx="${x(d.v).toFixed(1)}" cy="${(cy + jitter).toFixed(1)}" r="3.4"/>`;
    });
    // each removed bot that matters, drawn as its pit badge and linked to its page; labels alternate above/below
    const bw = 40;
    const bh = 28;
    let prevRight = -Infinity;
    movers.forEach((m, j) => {
      const id = m.bot;
      const p = personas.get(id);
      let bx = Math.max(2, Math.min(W - bw - 2, x(m.without.point! * 100) - bw / 2));
      const lift = bx < prevRight + 4 ? (j % 2 ? 1 : -1) : 0;
      prevRight = bx + bw;
      const by = cy - bh / 2 + lift * 18;
      const jacket = p?.jacket ? `var(--${p.jacket})` : 'var(--plain)';
      const above = j % 2 === 0;
      s += `<a href="${botHref(`P/${id}`)}" aria-label="Open ${esc(badge(id))}’s page"><g class="loo-b" transform="translate(${bx.toFixed(1)},${by})"><rect class="hit" x="-4" y="-4" width="${bw + 8}" height="${bh + 8}" fill="transparent"/><rect width="${bw}" height="${bh}" rx="2" fill="${jacket}"/><rect x="2.5" y="6" width="${bw - 5}" height="${bh - 8.5}" rx="1" fill="var(--plate)"/><text class="loo-badge" x="${bw / 2}" y="${6 + (bh - 8.5) / 2 + 0.5}" text-anchor="middle" dominant-baseline="middle">${esc(badge(id))}</text></g></a>`;
      s += `<text class="row-label" x="${bx.toFixed(1)}" y="${above ? by - 6 : by + bh + 14}">without ${esc(badge(id))}</text>`;
      bx = 0;
    });
    s += `<line class="axis" x1="${x.range()[0]}" x2="${x.range()[1]}" y1="${H - 20}" y2="${H - 20}"/></svg>`;
    el.innerHTML = s;
  };
  render();
  let lastW = el.clientWidth;
  new ResizeObserver(() => {
    if (el.clientWidth === lastW) return;
    lastW = el.clientWidth;
    render();
  }).observe(el);
}
