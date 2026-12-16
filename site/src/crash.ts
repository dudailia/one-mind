// "The crash": canvas replay of one E2 seed. Price vs fundamental, depth ladder, and the bots'
// badges, which flash Signal red when they sell. Motion here only answers the user.

import { scaleLinear } from 'd3-scale';
import { esc, fmt, missing, pct, POOL_NAME, source, words } from './copy';
import { isNum, type E2, type Persona, type Pool, type Replay } from './data';

interface Prepared {
  r: Replay;
  pool: Pool;
  n: number;
  sells: number[][]; // per step: bot indices that sold
  buys: number[][];
  maxQty: number;
  priceScale: number; // multiply ladder prices by this to get price units
  worst: number; // step index of largest |mid - f| / f
  worstDev: number;
  labels: { text: string; jacket: string | null }[];
}

const SPEEDS = [1, 4, 16];
const BASE_RATE = 24; // steps per second at 1x

function prepare(r: Replay | null, pool: Pool, personas: Map<string, Persona>): Prepared | null {
  if (!r || !Array.isArray(r.t) || !Array.isArray(r.mid) || !Array.isArray(r.f)) return null;
  const n = Math.min(r.t.length, r.mid.length, r.f.length);
  if (n < 2) return null;
  const sells: number[][] = [];
  const buys: number[][] = [];
  for (let i = 0; i < n; i++) {
    const row = r.bot_dq?.[i] ?? [];
    sells.push(row.filter((d) => d[1] < 0).map((d) => d[0]));
    buys.push(row.filter((d) => d[1] > 0).map((d) => d[0]));
  }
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
  const labels = (r.bot_ids ?? []).map((id) => {
    const p = personas.get(id);
    return p ? { text: p.badge, jacket: p.jacket } : { text: id, jacket: null };
  });
  return { r, pool, n, sells, buys, maxQty, priceScale, worst, worstDev, labels };
}

export function initCrash(
  replays: Partial<Record<Pool, Replay | null>>,
  e2: E2 | null,
  personaList: Persona[],
): void {
  const intro = document.getElementById('crash-intro')!;
  const fig = document.getElementById('crash-fig')!;
  const personas = new Map(personaList.map((p) => [p.id, p]));
  const order: Pool[] = ['P', 'C', 'N'];
  const prepared = new Map<Pool, Prepared>();
  for (const k of order) {
    const p = prepare(replays[k] ?? null, k, personas);
    if (p) prepared.set(k, p);
  }

  const any = prepared.values().next().value as Prepared | undefined;
  const shockStep = e2?.shock?.step ?? any?.r.shock_step;
  const qty = e2?.shock?.total_qty;
  const dur = e2?.shock?.duration ?? (any && isNum(any.r.shock_end) && isNum(any.r.shock_step) ? any.r.shock_end - any.r.shock_step : undefined);
  const shockText = isNum(shockStep)
    ? `At step ${shockStep}, a large sell order${isNum(qty) ? ` of ${qty.toLocaleString('en-US')} shares` : ''} hits FLSH${isNum(dur) ? ` over ${dur} steps` : ''}, identical in every market.`
    : 'Partway through, an identical large sell order hits FLSH in every market.';
  const seeds = isNum(e2?.n_seeds) ? ` The replay shows one seed; the results below use all ${words(e2!.n_seeds!)} seeds per market.` : '';
  intro.innerHTML = `<p>Each simulated market starts calm, with the same background liquidity. ${shockText} The only thing that differs is who the active traders are: persona bots in one market, classic strategy designs in the other.${seeds}</p>`;

  if (!any) {
    fig.innerHTML = missing('The crash replay', 'replay_P.json and replay_C.json', 'experiment E2');
    return;
  }

  // ---- DOM
  fig.innerHTML = `
    <canvas role="img"></canvas>
    <div class="crash-controls">
      <button type="button" class="btn" data-act="play">Play the crash</button>
      <fieldset class="seg" data-g="speed"><legend>Playback speed</legend>${SPEEDS.map((s, i) => `<label><input type="radio" name="speed" value="${s}" ${i === 0 ? 'checked' : ''}><span>${s}×</span></label>`).join('')}</fieldset>
      <fieldset class="seg" data-g="pool"><legend>Market</legend>${order
        .filter((k) => prepared.has(k))
        .map((k, i) => `<label><input type="radio" name="pool" value="${k}" ${i === 0 ? 'checked' : ''}><span>${POOL_NAME[k]}</span></label>`)
        .join('')}</fieldset>
      <div class="scrub"><label for="scrub">Step</label><input id="scrub" type="range" min="0" step="1" /></div>
    </div>
    <dl class="crash-readout" aria-live="off">
      <div><dt>Step</dt><dd data-k="t"></dd></div>
      <div><dt>Price</dt><dd data-k="mid"></dd></div>
      <div><dt>Fundamental value</dt><dd data-k="f"></dd></div>
      <div><dt>Gap</dt><dd data-k="gap"></dd></div>
    </dl>
    <p class="cap" data-k="cap"></p>`;
  const canvas = fig.querySelector('canvas')!;
  const ctx = canvas.getContext('2d')!;
  const playBtn = fig.querySelector<HTMLButtonElement>('[data-act="play"]')!;
  const scrub = fig.querySelector<HTMLInputElement>('#scrub')!;
  const out = (k: string): HTMLElement => fig.querySelector(`[data-k="${k}"]`)!;
  const missingPools = order.filter((k) => k !== 'N' && !prepared.has(k));
  if (missingPools.length) {
    fig.insertAdjacentHTML(
      'beforeend',
      missing(`The ${missingPools.map((k) => POOL_NAME[k].toLowerCase()).join(' and ')} replay`, missingPools.map((k) => `replay_${k}.json`).join(', '), 'experiment E2'),
    );
  }

  // Shared price domain across markets so the toggle compares like with like.
  let lo = Infinity;
  let hi = -Infinity;
  for (const p of prepared.values()) {
    for (let i = 0; i < p.n; i++) {
      lo = Math.min(lo, p.r.mid[i], p.r.f[i]);
      hi = Math.max(hi, p.r.mid[i], p.r.f[i]);
    }
  }
  const padY = (hi - lo) * 0.08 || 1;

  let cur: Prepared = any;
  let idx = cur.worst;
  let speed = 1;
  let playing = false;
  let last = 0;
  let acc = 0;
  let started = false; // until the user plays or scrubs, the playhead rests at the largest gap

  let C: Record<string, string> = {};
  const readColors = (): void => {
    const cs = getComputedStyle(document.documentElement);
    C = {};
    for (const k of ['ground', 'ink', 'ink-2', 'rule', 'rule-soft', 'plate', 'signal', 'mustard', 'oxblood', 'pine', 'cobalt', 'plum']) {
      C[k] = cs.getPropertyValue(`--${k}`).trim();
    }
  };
  readColors();
  window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => {
    readColors();
    draw();
  });

  let W = 0;
  let H = 0;
  let wide = true;
  let perRow = 1;
  let stripRows = 1;
  function size(): void {
    W = fig.clientWidth;
    wide = W >= 760;
    const n = cur.labels.length;
    perRow = Math.max(1, Math.min(n, Math.floor((W + 4) / ((wide ? 44 : 34) + 4))));
    stripRows = Math.ceil(n / perRow);
    const stripH = stripRows * ((wide ? 30 : 26) + 6);
    H = wide ? 318 + stripH : 232 + 168 + 14 + stripH;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(W * dpr);
    canvas.height = Math.round(H * dpr);
    canvas.style.height = `${H}px`;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  const font = (px: number, weight = 400): string => `${weight} ${px}px 'Schibsted Grotesk', 'Helvetica Neue', Arial, sans-serif`;

  function draw(): void {
    if (!W) return;
    const r = cur.r;
    ctx.clearRect(0, 0, W, H);

    const chart = wide ? { x: 0, y: 0, w: W * 0.72, h: 300 } : { x: 0, y: 0, w: W, h: 220 };
    const ladder = wide ? { x: W * 0.76, y: 0, w: W * 0.24, h: 300 } : { x: 0, y: 232, w: W, h: 168 };
    const strip = wide ? { x: 0, y: 318, w: W, h: H - 318 } : { x: 0, y: 232 + 168 + 14, w: W, h: H - 414 };

    // --- price chart
    const m = { l: 52, r: 10, t: wide ? 30 : 46, b: 26 };
    const x = scaleLinear().domain([r.t[0], r.t[cur.n - 1]]).range([chart.x + m.l, chart.x + chart.w - m.r]);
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
      ctx.fillText(tv.toFixed(2), x.range()[0] - 8, yy);
    }
    ctx.textAlign = 'center';
    ctx.textBaseline = 'top';
    for (const tv of x.ticks(wide ? 6 : 3)) ctx.fillText(String(tv), x(tv), chart.y + chart.h - m.b + 8);

    // shock window
    if (isNum(r.shock_step) && isNum(r.shock_end)) {
      ctx.globalAlpha = 0.13;
      ctx.fillStyle = C.signal;
      const x0 = x(r.shock_step);
      ctx.fillRect(x0, chart.y + m.t, Math.max(2, x(r.shock_end) - x0), chart.h - m.t - m.b);
      ctx.globalAlpha = 1;
    }

    // deviation wedge between price and fundamental, up to the playhead (the crash itself)
    ctx.fillStyle = C.signal;
    ctx.globalAlpha = 0.22;
    ctx.beginPath();
    for (let i = 0; i <= idx; i++) ctx.lineTo(x(r.t[i]), y(r.mid[i]));
    for (let i = idx; i >= 0; i--) ctx.lineTo(x(r.t[i]), y(r.f[i]));
    ctx.closePath();
    ctx.fill();
    ctx.globalAlpha = 1;

    // fundamental
    ctx.strokeStyle = C['ink-2'];
    ctx.setLineDash([5, 4]);
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    for (let i = 0; i < cur.n; i++) ctx.lineTo(x(r.t[i]), y(r.f[i]));
    ctx.stroke();
    ctx.setLineDash([]);

    // price: faint ahead of the playhead, solid behind it
    ctx.strokeStyle = C['rule'];
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (let i = idx; i < cur.n; i++) ctx.lineTo(x(r.t[i]), y(r.mid[i]));
    ctx.stroke();
    ctx.strokeStyle = C.ink;
    ctx.lineWidth = 2;
    ctx.lineJoin = 'round';
    ctx.beginPath();
    for (let i = 0; i <= idx; i++) ctx.lineTo(x(r.t[i]), y(r.mid[i]));
    ctx.stroke();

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

    // legend (direct, top-left)
    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';
    ctx.font = font(12, 500);
    let lx = chart.x + m.l;
    let ly = chart.y + 10;
    const key = (draw: () => void, label: string): void => {
      if (lx + 22 + ctx.measureText(label).width > chart.x + chart.w) {
        lx = chart.x + m.l;
        ly += 18;
      }
      draw();
      ctx.fillStyle = C['ink-2'];
      ctx.fillText(label, lx + 22, ly);
      lx += 22 + ctx.measureText(label).width + 18;
    };
    key(() => {
      ctx.strokeStyle = C.ink;
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(lx, ly);
      ctx.lineTo(lx + 16, ly);
      ctx.stroke();
    }, 'Price');
    key(() => {
      ctx.strokeStyle = C['ink-2'];
      ctx.lineWidth = 1.5;
      ctx.setLineDash([5, 4]);
      ctx.beginPath();
      ctx.moveTo(lx, ly);
      ctx.lineTo(lx + 16, ly);
      ctx.stroke();
      ctx.setLineDash([]);
    }, 'Fundamental value');
    key(() => {
      ctx.fillStyle = C.signal;
      ctx.globalAlpha = 0.4;
      ctx.fillRect(lx + 2, ly - 6, 12, 12);
      ctx.globalAlpha = 1;
    }, 'Sell shock and gap');

    // --- depth ladder
    drawLadder(ladder);

    // --- badge strip
    drawStrip(strip);

    // readout
    const gap = r.f[idx] ? (r.mid[idx] - r.f[idx]) / r.f[idx] : NaN;
    out('t').textContent = String(r.t[idx]);
    out('mid').textContent = fmt(r.mid[idx], 2);
    out('f').textContent = fmt(r.f[idx], 2);
    out('gap').textContent = isNum(gap) ? pct(gap, 2) : 'n/a';
    scrub.value = String(idx);
  }

  function drawLadder(box: { x: number; y: number; w: number; h: number }): void {
    const r = cur.r;
    const bids = (r.bids?.[idx] ?? []).slice(0, 8);
    const asks = (r.asks?.[idx] ?? []).slice(0, 8);
    ctx.font = font(12, 500);
    ctx.fillStyle = C['ink-2'];
    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';
    ctx.fillText('Order book at this step', box.x, box.y + 10);
    if (!bids.length && !asks.length) {
      ctx.fillText('No depth recorded for this step.', box.x, box.y + 40);
      return;
    }
    const q = (barW: number) => scaleLinear().domain([0, cur.maxQty]).range([0, barW]);
    const bar = (side: 'a' | 'b', x0: number, yy: number, w: number, rowH: number): void => {
      if (side === 'b') {
        ctx.fillStyle = C.ink;
        ctx.fillRect(x0, yy + 2, w, rowH - 4);
      } else {
        ctx.strokeStyle = C['ink-2'];
        ctx.lineWidth = 1;
        ctx.strokeRect(x0 + 0.5, yy + 2.5, Math.max(1, w - 1), rowH - 5);
      }
    };
    const labW = 50;
    if (!wide) {
      // Phone: bids and asks side by side, best price at the top of each column.
      const colW = (box.w - 16) / 2;
      const top = box.y + 44;
      const rowH = Math.min(16, (box.h - 48) / 8);
      const cols: ['b' | 'a', [number, number][], string][] = [
        ['b', [...bids].sort((m, n) => n[0] - m[0]), 'Bids'],
        ['a', [...asks].sort((m, n) => m[0] - n[0]), 'Asks'],
      ];
      cols.forEach(([side, lv, title], c) => {
        const x0 = box.x + c * (colW + 16);
        const sc = q(colW - labW - 8);
        ctx.font = font(12, 500);
        ctx.fillStyle = C['ink-2'];
        ctx.textAlign = 'left';
        ctx.fillText(title, x0, box.y + 30);
        lv.forEach(([p, qn], k) => {
          const yy = top + k * rowH;
          ctx.font = font(11);
          ctx.fillStyle = C['ink-2'];
          ctx.textAlign = 'right';
          ctx.fillText((p * cur.priceScale).toFixed(2), x0 + labW, yy + rowH / 2);
          bar(side, x0 + labW + 8, yy, Math.max(1, sc(qn)), rowH);
        });
      });
      return;
    }
    const top = box.y + 30;
    const rowH = (box.h - 30 - 26) / 17;
    const barX = box.x + labW + 8;
    const sc = q(box.w - labW - 12);
    const rows: { p: number; qn: number; side: 'a' | 'b' }[] = [
      ...asks.map(([p, qn]) => ({ p, qn, side: 'a' as const })).sort((m, n) => n.p - m.p),
      ...bids.map(([p, qn]) => ({ p, qn, side: 'b' as const })).sort((m, n) => n.p - m.p),
    ];
    // asks fill the top 8 rows bottom-aligned; bids the bottom 8 rows top-aligned; one spread row between
    const nA = rows.filter((d) => d.side === 'a').length;
    rows.forEach((d, k) => {
      const slot = d.side === 'a' ? 8 - nA + k : 9 + (k - nA);
      const yy = top + slot * rowH;
      ctx.fillStyle = C['ink-2'];
      ctx.textAlign = 'right';
      ctx.font = font(11);
      ctx.fillText((d.p * cur.priceScale).toFixed(2), box.x + labW, yy + rowH / 2);
      bar(d.side, barX, yy, Math.max(1, sc(d.qn)), rowH);
    });
    ctx.font = font(11);
    ctx.textAlign = 'left';
    const ky = box.y + box.h - 10;
    ctx.fillStyle = C.ink;
    ctx.fillRect(box.x, ky - 5, 10, 10);
    ctx.fillStyle = C['ink-2'];
    ctx.fillText('Bids', box.x + 14, ky);
    ctx.strokeStyle = C['ink-2'];
    ctx.strokeRect(box.x + 56.5, ky - 4.5, 9, 9);
    ctx.fillText('Asks, bar length = size', box.x + 70, ky);
  }

  function drawStrip(box: { x: number; y: number; w: number; h: number }): void {
    const labels = cur.labels;
    const n = labels.length;
    if (!n) return;
    const gap = 4;
    const bw = Math.min(44, (box.w - gap * (perRow - 1)) / perRow);
    const bh = Math.min(wide ? 30 : 26, bw * 0.75);
    // Pulse: a sell at step k glows with decay over the next few steps.
    const glow = new Float32Array(n);
    for (let k = Math.max(0, idx - 8); k <= idx; k++) {
      const a = Math.pow(0.72, idx - k);
      for (const b of cur.sells[k]) if (b < n) glow[b] = Math.max(glow[b], a);
    }
    labels.forEach((lab, i) => {
      const row = Math.floor(i / perRow);
      const col = i % perRow;
      const bx = box.x + col * (bw + gap);
      const by = box.y + row * (bh + 6);
      ctx.fillStyle = lab.jacket ? C[lab.jacket] : C['rule'];
      ctx.fillRect(bx, by, bw, bh);
      const ins = Math.max(2, bw * 0.08);
      const topIns = Math.max(3, bh * 0.22);
      ctx.fillStyle = C.plate;
      ctx.fillRect(bx + ins, by + topIns, bw - ins * 2, bh - topIns - ins);
      if (glow[i] > 0.05) {
        ctx.globalAlpha = glow[i];
        ctx.fillStyle = C.signal;
        ctx.fillRect(bx, by, bw, bh);
        ctx.globalAlpha = 1;
      }
      if (bw >= 26) {
        ctx.fillStyle = glow[i] > 0.5 ? '#ffffff' : '#1b2733';
        ctx.font = font(Math.min(11, bw / 3.2), 700);
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.fillText(lab.text, bx + bw / 2, by + topIns + (bh - topIns - ins) / 2 + 0.5);
      }
    });
  }

  function setCaption(): void {
    const r = cur.r;
    const name = POOL_NAME[cur.pool].toLowerCase();
    canvas.setAttribute(
      'aria-label',
      `Replay of the ${name} market${isNum(r.seed) ? `, seed ${r.seed}` : ''}. The largest gap between price and fundamental value is ${pct(cur.worstDev, 2)}, at step ${r.t[cur.worst]}.`,
    );
    out('cap').innerHTML = `${POOL_NAME[cur.pool]} market${isNum(r.seed) ? `, seed ${r.seed}` : ''}. Largest gap from fundamental value in this seed: ${pct(cur.worstDev, 2)} at step ${r.t[cur.worst]}. Badges along the bottom are the active bots; one flashes red when it sells. The playhead starts at the largest gap. ${source(`replay_${esc(cur.pool)}.json`, r)}`;
    scrub.max = String(cur.n - 1);
  }

  function setPlaying(v: boolean): void {
    playing = v;
    playBtn.textContent = v ? 'Pause' : idx >= cur.n - 1 ? 'Play the crash again' : 'Play the crash';
    if (v) {
      last = performance.now();
      acc = 0;
      requestAnimationFrame(tick);
    }
  }

  function tick(now: number): void {
    if (!playing) return;
    acc += ((now - last) / 1000) * BASE_RATE * speed;
    last = now;
    const step = Math.floor(acc);
    if (step > 0) {
      acc -= step;
      idx = Math.min(cur.n - 1, idx + step);
      draw();
    }
    if (idx >= cur.n - 1) {
      setPlaying(false);
      return;
    }
    requestAnimationFrame(tick);
  }

  playBtn.addEventListener('click', () => {
    if (playing) return setPlaying(false);
    if (!started || idx >= cur.n - 1) idx = 0;
    started = true;
    setPlaying(true);
  });
  scrub.addEventListener('input', () => {
    idx = Number(scrub.value);
    started = true;
    if (playing) setPlaying(false);
    draw();
  });
  fig.querySelectorAll<HTMLInputElement>('input[name="speed"]').forEach((el) =>
    el.addEventListener('change', () => {
      speed = Number(el.value);
    }),
  );
  fig.querySelectorAll<HTMLInputElement>('input[name="pool"]').forEach((el) =>
    el.addEventListener('change', () => {
      const next = prepared.get(el.value as Pool);
      if (!next) return;
      const t = cur.r.t[idx];
      cur = next;
      // keep the same simulated step when switching markets
      let j = cur.r.t.findIndex((v) => v >= t);
      if (j < 0) j = cur.n - 1;
      idx = j;
      setCaption();
      size();
      draw();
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
    draw();
  }).observe(fig);
}
