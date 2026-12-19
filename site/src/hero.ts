// Hero (sprint r1): one encoding for both pools. Every bot is one pit badge, all badges are the same size, and bots
// in the same behavior cluster (e1.json points: average linkage, cut at correlation 0.5) stand in one vertical stack
// with a constant offset per badge. Both sides stand on one shared floor line.
//   Left, the plain-prompt pool: a few stacks (24, 10, 4, 1, 1 in e1-fix).
//   Right, the persona pool: mostly lone badges, a few small stacks; bots that never traded are dashed.
// The one orchestrated motion of the page: on load the plain-prompt side starts as forty separate badges and
// collapses into its stacks. Reduced motion: a crossfade. The persona side never moves.

import { select, type Selection } from 'd3-selection';
import 'd3-transition';
import { easeCubicInOut } from 'd3-ease';
import { badgeMarkup, botHref } from './badge';
import { dataLink, esc, heroHeadline, missing, pct, source, stretches, words } from './copy';
import { isNum, type E1, type E2, type Meta, type Persona, type Personas } from './data';

interface Pos {
  x: number;
  y: number;
}

interface Item {
  key: string; // "P/P01", "N/N07"
  id: string;
  label: string;
  jacket: string | null;
  cluster: number | null;
  silent: boolean; // persona bot that never traded (no behavior, no cluster)
  persona?: Persona;
}

interface Label {
  x: number;
  y: number;
  text: string;
  strong: boolean;
}

interface Side {
  pool: 'N' | 'P';
  items: Item[];
  host: HTMLElement;
  svg: Selection<SVGSVGElement, unknown, null, undefined>;
  floor: Selection<SVGLineElement, unknown, null, undefined>;
  labelLayer: Selection<SVGGElement, unknown, null, undefined>;
  layer: Selection<SVGGElement, unknown, null, undefined>;
  ring: Selection<SVGRectElement, unknown, null, undefined>;
  badges?: Selection<SVGGElement, Item, SVGGElement, unknown>;
  start: Pos[]; // separate badges (plain side before the collapse; equals `end` on the persona side)
  end: Pos[]; // stacks on the floor
  labels: Label[];
  seq: number[]; // item indices in keyboard and draw order (draw: front badge of a stack last)
  delay: number[]; // per item, ms
  stackOf: Map<string, number>; // item key -> size of its stack
  active: number;
}

const reduced = (): boolean => window.matchMedia('(prefers-reduced-motion: reduce)').matches;

/** Persona columns. Seven keeps letters near 11 px at 360 px and puts the small stacks in the bottom row. */
const P_COLS = 7;

export function initHero(personasDoc: Personas | null, e1: E1 | null, e2: E2 | null, meta: Meta | null): void {
  const personas = personasDoc?.personas ?? null;
  const h1 = document.getElementById('headline')!;
  const dek = document.getElementById('dek')!;
  const readout = document.getElementById('readout')!;
  const actions = document.getElementById('field-actions')!;
  const more = document.getElementById('hero-more')!;
  const figure = document.getElementById('stacks')!;

  const head = heroHeadline(personas?.length ?? null, e1, meta, e2);
  // One sentence per line when the headline is two short sentences.
  const parts = head.h1.match(/[^.]+\.(\s|$)/g);
  h1.innerHTML =
    parts && parts.length === 2
      ? parts.map((p) => `<span class="h1-line">${esc(p.trim())}</span>`).join(' ')
      : esc(head.h1).replace(/AI-written/g, '<span class="nowrap">AI-written</span>');
  h1.classList.toggle('two', !!parts && parts.length === 2);
  dek.innerHTML = head.dek;

  // ---- items per pool
  const pointCluster = new Map<string, number | null>();
  for (const pt of e1?.points ?? []) pointCluster.set(pt.id, isNum(pt.cluster) ? pt.cluster : null);
  const silentIds = new Set<string>(e1?.activity?.P?.zero_variance_bots ?? []);
  const activity = e1?.activity?.P?.frac_active_bins ?? null;
  const unit = stretches(e1?.bin_size);

  const pItems: Item[] = (personas ?? []).map((p) => {
    const key = `P/${p.id}`;
    const c = pointCluster.has(key) ? pointCluster.get(key)! : isNum(p.cluster) ? p.cluster : null;
    return { key, id: p.id, label: p.badge, jacket: p.jacket, cluster: c, silent: silentIds.has(p.id), persona: p };
  });
  const nItems: Item[] = (e1?.points ?? [])
    .filter((pt) => pt.pool === 'N')
    .map((pt) => {
      const id = pt.id.replace(/^N\//, '');
      return { key: pt.id, id, label: id, jacket: null, cluster: isNum(pt.cluster) ? pt.cluster : null, silent: false };
    })
    .sort((a, b) => a.id.localeCompare(b.id));

  const nN = e1?.pools?.N?.n_bots ?? (nItems.length || null);
  const nP = pItems.length || null;
  document.querySelector('#head-N .side-title')!.textContent = nN ? `The same request, ${words(nN)} times` : 'The same request, again and again';
  document.querySelector('#head-P .side-title')!.textContent = nP
    ? `${words(nP).charAt(0).toUpperCase() + words(nP).slice(1)} requests, each with a different trader persona`
    : 'Each request with a different trader persona';

  // ---- below the fold: the numbers that left the first screen, with their run IDs, then the caption
  const runs = [e1?.run_id, e1?.subsets?.run_id, e1?.activity_robustness?.run_id].filter(Boolean).map((r) => esc(r)).join(', ');
  const cap = `Each badge is one bot, run in this simulator. Bots in one stack trade alike (behavior clusters; method under Method). ${
    runs ? `From ${dataLink('e1.json')}, runs ${runs}` : source('e1.json', e1).replace(/\.$/, '')
  }${e2?.run_id ? `; ${dataLink('e2.json')}, run ${esc(e2.run_id)}` : ''}; badges from ${dataLink('personas.json')}. <a href="#bots">Every bot has its own page</a>.`;
  more.innerHTML = `${(head.more ?? []).map((p) => `<p>${p}</p>`).join('')}<p class="cap">${cap}</p>`;

  const legend = pItems.some((i) => i.silent) ? 'Grey badges have no persona; dashed badges never traded.' : 'Grey badges have no persona.';
  const hint = `<span class="hint">Hover or tap a badge to meet that bot; click it, or tap it again, to open its page. ${legend}</span>`;
  readout.innerHTML = hint;

  // ---- the two sides
  const sides: Side[] = [];
  const mk = (pool: 'N' | 'P', items: Item[]): void => {
    const host = document.getElementById(`fig-${pool}`)!;
    if (!items.length) {
      host.innerHTML =
        pool === 'P'
          ? missing('The persona badges', 'personas.json', 'scripts/aggregate.py')
          : missing('The plain-prompt bots', 'e1.json (points)', 'experiment E1');
      return;
    }
    const sizes = stackSizes(items);
    const label =
      pool === 'N'
        ? `Plain-prompt bots: ${items.length} badges${sizes.length ? `, in stacks of ${sizes.join(', ')}` : ''}`
        : `Persona bots: ${items.length} badges, mostly standing alone${sizes.some((s) => s > 1) ? `; stacks of ${sizes.filter((s) => s > 1).join(', ')}` : ''}`;
    const svg = select(host).append('svg').attr('role', 'group').attr('aria-label', label);
    const floor = svg.append('line').attr('class', 'floor').attr('aria-hidden', 'true');
    const labelLayer = svg.append('g').attr('class', 'labels').attr('aria-hidden', 'true');
    const layer = svg.append('g').attr('class', 'badges');
    const ring = svg.append('rect').attr('class', 'ring').attr('aria-hidden', 'true').attr('rx', 4);
    sides.push({ pool, items, host, svg, floor, labelLayer, layer, ring, start: [], end: [], labels: [], seq: [], delay: [], stackOf: new Map(), active: 0 });
  };
  mk('N', nItems);
  mk('P', pItems);
  if (!sides.length) return;
  const sideN = sides.find((s) => s.pool === 'N') ?? null;
  const sideP = sides.find((s) => s.pool === 'P') ?? null;
  const hasClusters = nItems.some((i) => i.cluster !== null);
  let collapsed = !hasClusters; // the plain side starts separate and collapses once
  let animating = false;

  function stackSizes(items: Item[]): number[] {
    const m = new Map<string, number>();
    for (const it of items) if (it.cluster !== null) m.set(`c${it.cluster}`, (m.get(`c${it.cluster}`) ?? 0) + 1);
    return [...m.values()].sort((a, b) => b - a);
  }
  /** Groups of item indices: one per cluster, then each never-traded bot on its own. Largest first. */
  function groups(items: Item[]): number[][] {
    const m = new Map<string, number[]>();
    items.forEach((it, i) => {
      const k = it.cluster !== null ? `c${it.cluster}` : `x${i}`;
      if (!m.has(k)) m.set(k, []);
      m.get(k)!.push(i);
    });
    return [...m.values()];
  }

  // ---- geometry: one badge size, one stack offset, one floor for both sides
  interface Geo {
    bw: number;
    bh: number;
    off: number;
    floorY: number;
    height: number;
  }

  function layout(): Geo | null {
    const wP = sideP?.host.clientWidth ?? 0;
    const wN = sideN?.host.clientWidth ?? 0;
    const wRef = wP || wN;
    if (!wRef) return null;
    const bw = Math.min(64, (wRef / P_COLS) * 0.84);
    const bh = bw * 0.7;
    const gapY = bh * 0.45;

    // Persona slots: lone bots in card order, then stacks (largest first), then the bots that never traded.
    // The stacks and the never-traded bots come last, so they stand on the floor in the bottom row.
    const pg = sideP ? groups(sideP.items) : [];
    const lone = pg.filter((g) => g.length === 1 && !sideP!.items[g[0]].silent);
    const piles = pg.filter((g) => g.length > 1).sort((a, b) => b.length - a.length);
    const silent = pg.filter((g) => g.length === 1 && sideP!.items[g[0]].silent);
    const slots = [...lone, ...piles, ...silent];
    const rows = Math.max(1, Math.ceil(slots.length / P_COLS));
    const mP = piles.length ? piles[0].length : 1;
    const ng = sideN ? groups(sideN.items).sort((a, b) => b.length - a.length || a[0] - b[0]) : [];
    const mN = ng.length ? ng[0].length : 1;

    // Offset per stacked badge, chosen so the tallest stack is exactly as tall as the persona field:
    //   bh + (mN - 1) * off = rows * bh + (rows - 1) * gapY + (mP - 1) * off
    const denom = mN - 1 - (mP - 1);
    const raw = denom > 0 ? ((rows - 1) * (bh + gapY)) / denom : bh * 0.28;
    const off = Math.max(bh * 0.18, Math.min(bh * 0.36, raw));
    const fieldH = rows * bh + (rows - 1) * gapY + (mP - 1) * off;
    const towerH = bh + (mN - 1) * off;
    const top = 6;
    const floorY = top + Math.max(fieldH, towerH);
    const height = floorY + 30;

    if (sideP) {
      const s = sideP;
      const pitch = wP / P_COLS;
      // The partial row is the top row, filled from the left (reading order); every later row is full.
      const firstRow = slots.length - (rows - 1) * P_COLS;
      const lead = P_COLS - firstRow;
      s.end = s.items.map(() => ({ x: 0, y: 0 }));
      s.labels = [];
      s.seq = [];
      s.stackOf = new Map();
      const rowTop = (r: number): number => floorY - bh - (rows - 1 - r) * (bh + gapY) - (r < rows - 1 ? (mP - 1) * off : 0);
      let silentRun: number[] = [];
      slots.forEach((g, k) => {
        const cell = k < firstRow ? k : k + lead;
        const c = cell % P_COLS;
        const r = Math.floor(cell / P_COLS);
        const x = c * pitch + (pitch - bw) / 2;
        const y0 = rowTop(r);
        g.forEach((i, j) => {
          s.end[i] = { x, y: y0 - j * off };
          s.stackOf.set(s.items[i].key, g.length);
        });
        for (const i of g) s.seq.push(i);
        const bottom = r === rows - 1;
        if (g.length > 1) s.labels.push({ x: x + bw / 2, y: bottom ? floorY + 18 : y0 + bh + 13, text: pitch > 40 ? `${g.length} alike` : `${g.length}`, strong: false });
        if (s.items[g[0]].silent && bottom) silentRun.push(x + bw / 2);
      });
      if (silentRun.length) {
        const cx = (silentRun[0] + silentRun[silentRun.length - 1]) / 2;
        s.labels.push({ x: cx, y: floorY + 18, text: silentRun.length > 1 || pitch > 70 ? 'never traded' : 'never', strong: false });
        silentRun = [];
      }
      s.start = s.end.map((p) => ({ ...p }));
      s.delay = s.items.map(() => 0);
    }

    if (sideN) {
      const s = sideN;
      const n = s.items.length;
      // Stacks: largest on the left, spread over the side's width.
      const step = ng.length > 1 ? Math.min((wN - bw) / (ng.length - 1), bw * 2.3) : 0;
      s.end = s.items.map(() => ({ x: 0, y: 0 }));
      s.delay = s.items.map(() => 0);
      s.labels = [];
      s.seq = [];
      s.stackOf = new Map();
      ng.forEach((g, k) => {
        const x = k * step;
        g.forEach((i, j) => {
          s.end[i] = { x, y: floorY - bh - j * off };
          s.delay[i] = j * 26 + k * 70;
          s.stackOf.set(s.items[i].key, g.length);
        });
        for (const i of g) s.seq.push(i);
        s.labels.push({ x: x + bw / 2, y: floorY + 20, text: step > 58 ? `${g.length} ${g.length === 1 ? 'bot' : 'bots'}` : String(g.length), strong: true });
      });
      // Before the collapse: forty separate badges in a grid as tall as the stacks, standing on the same floor.
      let cols = 8;
      while (cols > 4 && cols * bw * 1.1 > wN) cols--;
      const rowsN = Math.ceil(n / cols);
      const stepX = cols > 1 ? (wN - bw) / (cols - 1) : 0;
      const stepY = rowsN > 1 ? Math.min((Math.max(fieldH, towerH) - bh) / (rowsN - 1), bh * 1.8) : 0;
      s.start = s.items.map((_, i) => {
        const c = i % cols;
        const r = Math.floor(i / cols);
        return { x: c * stepX, y: floorY - bh - (rowsN - 1 - r) * stepY };
      });
      if (!hasClusters) s.end = s.start.map((p) => ({ ...p }));
    }
    return { bw, bh, off, floorY, height };
  }

  const tf = (p: Pos): string => `translate(${p.x.toFixed(1)},${p.y.toFixed(1)})`;
  const posOf = (s: Side, i: number): Pos => (s.pool === 'N' && !collapsed ? s.start[i] : s.end[i]);

  let geo: Geo | null = null;
  let lastKey = '';
  function render(): void {
    const key = sides.map((s) => s.host.clientWidth).join('x');
    if (key === lastKey) return;
    const g = layout();
    if (!g) return;
    lastKey = key;
    geo = g;
    // Side by side, the plain side's floor runs on under the gap, so both sides read as standing on one line.
    const together = !!(sideN && sideP && Math.abs(sideN.host.getBoundingClientRect().top - sideP.host.getBoundingClientRect().top) < 2);
    const gap = together ? sideP!.host.getBoundingClientRect().left - sideN!.host.getBoundingClientRect().right : 0;
    for (const s of sides) {
      const W = s.host.clientWidth;
      s.svg.attr('viewBox', `0 0 ${W} ${g.height}`).attr('height', g.height);
      s.floor
        .attr('x1', 0)
        .attr('x2', W + (s.pool === 'N' && together ? gap : 0))
        .attr('y1', g.floorY + 0.5)
        .attr('y2', g.floorY + 0.5);
      s.badges = s.layer
        .selectAll<SVGGElement, Item>('g.badge')
        .data(s.items, (d) => d.key)
        .join('g')
        .attr('class', (d) => `badge${d.jacket ? '' : ' plain'}${d.silent ? ' silent' : ''}`)
        .attr('role', 'button')
        .attr('aria-label', (d) => ariaFor(s, d))
        .html((d) => badgeMarkup(esc(d.label), d.jacket ?? undefined, g.bw, g.bh, true, d.silent));
      // Draw order: within a stack the front (bottom) badge last, so the badges behind show their jacket bands.
      const nodes = s.badges.nodes();
      const drawOrder = [...s.seq].sort((a, b) => stackIndex(s, a) - stackIndex(s, b) || s.end[a].y - s.end[b].y);
      for (const i of drawOrder) s.layer.node()!.appendChild(nodes[i]);
      s.badges.attr('tabindex', (_, i) => (i === s.active ? 0 : -1));
      s.badges.interrupt().attr('transform', (_, i) => tf(posOf(s, i)));
      s.layer.interrupt().attr('opacity', 1);
      drawLabels(s, s.pool === 'P' || collapsed ? 1 : 0);
      s.ring.attr('width', g.bw + 7).attr('height', g.bh + 7);
      placeRing();
      wire(s);
    }
  }

  /** Stack membership index for draw ordering: same stack -> same index. */
  function stackIndex(s: Side, i: number): number {
    const it = s.items[i];
    return it.cluster !== null ? it.cluster : 1000 + i;
  }

  function ariaFor(s: Side, d: Item): string {
    const n = s.stackOf.get(d.key) ?? 1;
    const where = d.silent ? 'never traded' : n > 1 ? `one of ${n} that trade alike` : 'trades like no other bot in its pool';
    return d.persona ? `${d.label}: ${d.persona.archetype ?? 'persona'}; ${where}` : `${d.label}: plain-prompt bot, no persona; ${where}`;
  }

  function drawLabels(s: Side, opacity: number, delayMs = 0): void {
    const t = s.labelLayer
      .selectAll<SVGTextElement, Label>('text')
      .data(s.labels)
      .join('text')
      .attr('class', (d) => (d.strong ? 'stack-count' : 'stack-note'))
      .attr('x', (d) => d.x)
      .attr('y', (d) => d.y)
      .attr('text-anchor', 'middle')
      .text((d) => d.text);
    t.interrupt();
    if (delayMs) t.attr('opacity', 0).transition().delay(delayMs).duration(350).attr('opacity', opacity);
    else t.attr('opacity', opacity);
  }

  function placeRing(): void {
    for (const s of sides) {
      const on = activeSide === s && !animating;
      s.ring.attr('display', on ? null : 'none');
      if (on) {
        const p = posOf(s, s.active);
        s.ring.attr('x', p.x - 3.5).attr('y', p.y - 3.5);
      }
    }
  }

  let activeSide: Side | null = null;
  function show(s: Side, i: number): void {
    const it = s.items[i];
    activeSide = s;
    s.active = i;
    s.badges!.attr('tabindex', (_, k) => (k === i ? 0 : -1));
    for (const o of sides) o.badges?.classed('active', (_, k) => o === s && k === i);
    placeRing();
    const n = s.stackOf.get(it.key);
    const stackText = it.silent
      ? ' It never traded on the test tapes, so it is left out of the count of minds.'
      : n && n > 1
        ? ` It stands in a stack of ${n} bots that trade alike.`
        : n === 1
          ? ' No other bot in its pool trades like it.'
          : '';
    const a = it.persona && activity ? activity[it.id] : undefined;
    const actText = isNum(a) && a > 0 ? ` It changed position in ${pct(a, a < 0.01 ? 1 : 0)} of ${unit}.` : '';
    if (it.persona) {
      const p = it.persona;
      const where = [p.venue, p.era].filter(Boolean).map(esc).join(', ');
      readout.innerHTML =
        `<b>${esc(p.badge)}</b> ${esc(p.archetype ?? '')}${where ? `. ${where}.` : '.'}` +
        (p.voice ? ` <span class="voice">“${esc(p.voice)}”</span>` : '') +
        `<span class="hint">${esc((actText + stackText).trim())} <a class="link" href="${botHref(it.key)}">Open ${esc(p.badge)}’s page</a></span>`;
    } else {
      readout.innerHTML =
        `<b>${esc(it.label)}</b> Written from the same request, with no persona.` +
        `<span class="hint">${esc(stackText.trim())} <a class="link" href="${botHref(it.key)}">Open ${esc(it.label)}’s page</a></span>`;
    }
  }

  // Touch: the first tap on a badge shows its line, a second tap on the same badge opens its page.
  // Mouse: hover shows the line, a click opens the page. Keyboard: focus shows it, Enter opens it.
  let lastPointer = 'mouse';
  let armed = '';
  document.addEventListener('pointerdown', (e) => (lastPointer = e.pointerType), { capture: true, passive: true });

  function wire(s: Side): void {
    s.badges!
      .on('mouseenter', (_, d) => show(s, s.items.indexOf(d)))
      .on('focus', (_, d) => show(s, s.items.indexOf(d)))
      .on('click', (_, d) => {
        if (lastPointer === 'touch' && armed !== d.key) {
          armed = d.key;
          show(s, s.items.indexOf(d));
          return;
        }
        window.location.hash = botHref(d.key);
      })
      .on('keydown', (ev: KeyboardEvent, d) => {
        const i = s.items.indexOf(d);
        const k = s.seq.indexOf(i);
        const n = s.seq.length;
        let j = -1;
        if (ev.key === 'ArrowRight' || ev.key === 'ArrowDown') j = (k + 1) % n;
        else if (ev.key === 'ArrowLeft' || ev.key === 'ArrowUp') j = (k - 1 + n) % n;
        else if (ev.key === 'Home') j = 0;
        else if (ev.key === 'End') j = n - 1;
        else if (ev.key === 'Enter' || ev.key === ' ') {
          ev.preventDefault();
          window.location.hash = botHref(d.key);
          return;
        }
        if (j >= 0) {
          ev.preventDefault();
          (s.badges!.nodes()[s.seq[j]] as SVGGElement).focus();
        }
      });
  }

  /** The collapse: plain-prompt badges move from the separate grid into their stacks. */
  function collapse(): void {
    const s = sideN;
    if (!s?.badges || !geo) return;
    collapsed = true;
    if (reduced()) {
      // Reduced motion: a crossfade replaces the movement.
      animating = true;
      placeRing();
      s.layer.interrupt().transition().duration(240).attr('opacity', 0).on('end', () => {
        s.badges!.attr('transform', (_, i) => tf(s.end[i]));
        drawLabels(s, 1);
        s.layer.transition().duration(360).attr('opacity', 1).on('end', () => {
          animating = false;
          placeRing();
        });
      });
      return;
    }
    animating = true;
    placeRing();
    const maxDelay = Math.max(...s.delay);
    let left = s.items.length;
    s.badges
      .interrupt()
      .transition()
      .delay((_, i) => s.delay[i])
      .duration(900)
      .ease(easeCubicInOut)
      .attr('transform', (_, i) => tf(s.end[i]))
      .on('end interrupt', () => {
        if (--left === 0) {
          animating = false;
          placeRing();
        }
      });
    drawLabels(s, 1, maxDelay + 700);
  }

  /** Replay: put the badges back as forty separate ones (instantly), then collapse again. */
  function replay(): void {
    const s = sideN;
    if (!s?.badges) return;
    collapsed = false;
    s.badges.interrupt().attr('transform', (_, i) => tf(s.start[i]));
    s.layer.interrupt().attr('opacity', 1);
    drawLabels(s, 0);
    placeRing();
    window.setTimeout(collapse, reduced() ? 400 : 650);
  }

  if (hasClusters && sideN) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'btn quiet small';
    btn.textContent = 'Replay';
    btn.setAttribute('aria-label', 'Replay: show the plain-prompt bots as separate badges, then stack them again');
    btn.addEventListener('click', replay);
    actions.appendChild(btn);
  } else if (sides.length) {
    figure.insertAdjacentHTML('afterend', missing('Stacking the badges by behavior', 'e1.json (points)', 'experiment E1'));
  }

  render();
  let raf = 0;
  const ro = new ResizeObserver(() => {
    cancelAnimationFrame(raf);
    raf = requestAnimationFrame(render);
  });
  for (const s of sides) ro.observe(s.host);

  // The one orchestrated motion: plays once, on load, when the figure is on screen.
  if (hasClusters && sideN) {
    let played = false;
    const io = new IntersectionObserver(
      (entries) => {
        if (played || !entries.some((e) => e.isIntersecting)) return;
        played = true;
        io.disconnect();
        // Wait for the web fonts (badge letters), but never more than 1.5 s.
        const fontsReady = Promise.race([document.fonts ? document.fonts.ready : Promise.resolve(), new Promise((r) => setTimeout(r, 1500))]);
        fontsReady.then(() => window.setTimeout(() => !collapsed && collapse(), 700));
      },
      { threshold: 0.3 },
    );
    io.observe(sideN.host);
  }
}
