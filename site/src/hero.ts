// Hero (sprint r1, r2): one encoding for both pools. Every bot is one pit badge, all badges are the same size, and bots
// in the same behavior cluster (e1.json points: average linkage, cut at correlation 0.5) stand in one vertical stack
// with a constant offset per badge. Both sides stand on one shared floor line.
//   Left, the plain-prompt pool: a few stacks (24, 10, 4, 1, 1 in e1-fix).
//   Right, the persona pool: the lone bots in full rows, and on the floor the few small stacks and the bots that
//   never traded (dashed).
// The one orchestrated motion of the page: on load the plain-prompt side starts as forty separate badges and
// collapses into its stacks. Reduced motion: a crossfade. The persona side never moves.
// Sprint r2: the readout always shows a bot (it opens on the front badge of the tallest stack), and it sits where the
// reader is looking: in the plain side's empty corner when there is room for every bot's text, otherwise under the
// figure; on phones, under the floor of the side that was tapped.

import { select, type Selection } from 'd3-selection';
import 'd3-transition';
import { easeCubicInOut } from 'd3-ease';
import { badgeMarkup, botHref } from './badge';
import { cap1, dataLink, esc, heroHeadline, missing, pct, rareTradersCarry, rid, source, stretches, words } from './copy';
import { didNotLoad, isNum, type E1, type E2, type Meta, type Persona, type Personas } from './data';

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
  picked: boolean; // the reader chose one of this side's badges (hover, focus or tap); only then is a ring drawn
}

type Mode = 'inset' | 'below' | 'split';

const reduced = (): boolean => window.matchMedia('(prefers-reduced-motion: reduce)').matches;

/** Persona columns to try, in order. The lone bots fill whole rows; the stacks and the never-traded bots stand on
 *  the floor in the bottom row (32 lone + 5 on the floor in e1-fix: eight columns, no orphan row). */
const P_COL_CHOICES = [8, 7];

export function initHero(personasDoc: Personas | null, e1: E1 | null, e2: E2 | null, meta: Meta | null): void {
  const personas = personasDoc?.personas ?? null;
  const hero = document.getElementById('hero')!;
  const h1 = document.getElementById('headline')!;
  const dek = document.getElementById('dek')!;
  const roN = document.getElementById('readout')!;
  const roP = document.getElementById('readout-p')!;
  const srcEl = document.getElementById('fig-src')!;
  const more = document.getElementById('hero-more')!;
  const figure = document.getElementById('stacks')!;
  const titleN = document.getElementById('title-N')!;
  const titleP = document.getElementById('title-P')!;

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
  // A lone bot is one that average linkage did not merge at the cut. That bounds its AVERAGE correlation with
  // every stack, not each pairwise one (SPQ/P40 correlates 0.577 with P39 yet stands alone: critique sprint 3).
  const cutCorr = /corr\s*([0-9.]+)/.exec(e1?.embedding_method ?? '')?.[1];
  const loneText = cutCorr
    ? `It joins no stack: its average correlation with each stack is below ${cutCorr}.`
    : 'It joins no stack at the clustering cut used here.';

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
  titleN.textContent = nN ? `The same request, ${words(nN)} times` : 'The same request, again and again';
  // Owner's copy fix (after critique sprint 3): the persona title says most of these bots rarely trade, so the
  // spread on the first screen is not read as diversity (the 5.4 activity-weighted count is below the fold).
  // Printed only when the median persona bot changed position in at most a tenth of the stretches and the
  // subset analysis says rare traders carry the spread (the same gate as the caveat under the figure).
  const medP = e1?.subsets?.median_activity?.P;
  const rare = isNum(medP) && medP <= 0.1 && rareTradersCarry(e1);
  titleP.textContent = nP && rare
    ? `Written for ${words(nP)} different personas — most rarely trade`
    : nP
      ? `${words(nP).charAt(0).toUpperCase() + words(nP).slice(1)} requests, each with a different trader persona`
      : 'Each request with a different trader persona';

  // ---- the source line under the floor (sprint r2, critique item 2): the run ID within reach of the dek's number
  srcEl.innerHTML = e1?.run_id
    ? `From ${dataLink('e1.json')}, run ${rid(e1.run_id)} (pre-registered). In this simulator.`
    : `${source('e1.json', e1)} In this simulator.`;

  // ---- below the fold: the numbers that left the first screen, with their run IDs, then the caption
  const runs = [e1?.subsets?.run_id, e1?.activity_robustness?.run_id].filter(Boolean).map((r) => rid(r)).join(', ');
  const legend = pItems.some((i) => i.silent) ? 'grey badges have no persona, dashed ones never traded' : 'grey badges have no persona';
  const srcs = [runs ? `${dataLink('e1.json')}, runs ${runs}` : '', e2?.run_id ? `${dataLink('e2.json')}, run ${rid(e2.run_id)}` : ''].filter(Boolean);
  const cap = `Each badge is one bot in this simulator; ${legend}. ${srcs.length ? `Also from ${srcs.join('; ')}. ` : ''}Badges from ${dataLink('personas.json')}. <a href="#bots">Every bot has its own page</a>.`;
  more.innerHTML = `${(head.more ?? []).map((p) => `<p>${p}</p>`).join('')}<p class="cap">${cap}</p>`;

  // ---- the two sides
  const sides: Side[] = [];
  const mk = (pool: 'N' | 'P', items: Item[]): void => {
    const host = document.getElementById(`fig-${pool}`)!;
    if (!items.length) {
      // A file that did not arrive: one short line here; the dek carries the links to the paper and the repository.
      const file = pool === 'P' ? 'personas' : 'e1';
      if (didNotLoad(file)) {
        host.innerHTML = `<p class="missing">${pool === 'P' ? 'The persona badges' : 'The plain-prompt bots'} did not load (site/data/${file}.json).</p>`;
        return;
      }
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
    sides.push({ pool, items, host, svg, floor, labelLayer, layer, ring, start: [], end: [], labels: [], seq: [], delay: [], stackOf: new Map(), active: 0, picked: false });
  };
  mk('N', nItems);
  mk('P', pItems);
  if (!sides.length) {
    hero.classList.add('ready');
    return;
  }
  const sideN = sides.find((s) => s.pool === 'N') ?? null;
  const sideP = sides.find((s) => s.pool === 'P') ?? null;
  const hasClusters = nItems.some((i) => i.cluster !== null);
  let collapsed = !hasClusters; // the plain side starts separate and collapses once
  let animating = false;
  figure.classList.toggle('pre', !collapsed);

  function stackSizes(items: Item[]): number[] {
    const m = new Map<string, number>();
    for (const it of items) if (it.cluster !== null) m.set(`c${it.cluster}`, (m.get(`c${it.cluster}`) ?? 0) + 1);
    return [...m.values()].sort((a, b) => b - a);
  }
  /** Groups of item indices: one per cluster, then each never-traded bot on its own. */
  function groups(items: Item[]): number[][] {
    const m = new Map<string, number[]>();
    items.forEach((it, i) => {
      const k = it.cluster !== null ? `c${it.cluster}` : `x${i}`;
      if (!m.has(k)) m.set(k, []);
      m.get(k)!.push(i);
    });
    return [...m.values()];
  }

  // Persona groups do not depend on the width: lone bots in card order, stacks largest first, never-traded bots.
  const pg = sideP ? groups(sideP.items) : [];
  const lone = pg.filter((g) => g.length === 1 && !sideP!.items[g[0]].silent);
  const piles = pg.filter((g) => g.length > 1).sort((a, b) => b.length - a.length);
  const silentG = pg.filter((g) => g.length === 1 && sideP!.items[g[0]].silent);
  const floorCount = piles.length + silentG.length;
  // Columns: the first choice where the lone bots fill whole rows, or their remainder fits on the floor row.
  let pCols = P_COL_CHOICES[0];
  let carry = 0; // lone bots that stand on the floor row (left end)
  let topPartial = 0; // lone bots in a partial top row (right-aligned), when no choice divides evenly
  {
    let found = false;
    for (const c of P_COL_CHOICES) {
      if (floorCount > c) continue;
      const r = lone.length % c;
      if (r === 0 || r + floorCount <= c) {
        pCols = c;
        carry = r;
        found = true;
        break;
      }
    }
    if (!found) topPartial = lone.length % pCols;
  }
  const ng = sideN ? groups(sideN.items).sort((a, b) => b.length - a.length || a[0] - b[0]) : [];

  // ---- geometry: one badge size, one stack offset, one floor for both sides
  interface Geo {
    bw: number;
    bh: number;
    off: number;
    floorY: number;
    height: number;
    towerTop: number;
  }

  function layout(): Geo | null {
    const wP = sideP?.host.clientWidth ?? 0;
    const wN = sideN?.host.clientWidth ?? 0;
    const wRef = wP || wN;
    if (!wRef) return null;
    const pitch = wRef / pCols;
    const bw = Math.min(64, pitch * (wRef < 440 ? 0.88 : 0.84));
    const bh = bw * 0.7;

    const fullRows = Math.floor((lone.length - carry - topPartial) / pCols);
    const rows = Math.max(1, fullRows + (topPartial ? 1 : 0) + (floorCount || carry ? 1 : 0));
    const mP = piles.length ? piles[0].length : 1;
    const mN = ng.length ? ng[0].length : 1;

    // Offset per stacked badge and one even row gap, solved so the tallest plain-prompt stack is exactly as tall as
    // the persona field. The persona stacks rise into the gap above the floor row, so the gap leaves them 0.2 bh of
    // air (no taller band above the floor row, critique r1 item 6):
    //   bh + (mN - 1) off = rows bh + (rows - 1) gap,  gap = max(0.45 bh, (mP - 1) off + 0.2 bh)
    const lo = bh * 0.18;
    const hi = bh * 0.36;
    const clamp = (v: number): number => Math.max(lo, Math.min(hi, v));
    const dA = mN - 1 - (rows - 1) * (mP - 1);
    let off = dA > 0 ? clamp((1.2 * (rows - 1) * bh) / dA) : hi;
    let gap = (mP - 1) * off + bh * 0.2;
    if (gap < bh * 0.45) {
      gap = bh * 0.45;
      off = mN > 1 ? clamp(((rows - 1) * (bh + gap)) / (mN - 1)) : off;
      gap = Math.max(gap, (mP - 1) * off + bh * 0.2);
    }
    const fieldH = rows * bh + (rows - 1) * gap + (rows === 1 ? (mP - 1) * off : 0);
    const towerH = bh + (mN - 1) * off;
    const top = 6;
    const floorY = top + Math.max(fieldH, towerH);
    const height = floorY + 28;

    if (sideP) {
      const s = sideP;
      const pitchP = wP / pCols;
      const cx = (c: number): number => c * pitchP + (pitchP - bw) / 2;
      const rowTop = (r: number): number => floorY - bh - (rows - 1 - r) * (bh + gap);
      s.end = s.items.map(() => ({ x: 0, y: 0 }));
      s.labels = [];
      s.seq = [];
      s.stackOf = new Map();
      const put = (g: number[], c: number, r: number): void => {
        const x = cx(c);
        const y0 = rowTop(r);
        g.forEach((i, j) => {
          s.end[i] = { x, y: y0 - j * off };
          s.stackOf.set(s.items[i].key, g.length);
        });
        for (const i of g) s.seq.push(i);
      };
      // Upper rows: lone bots in reading order; a partial top row is right-aligned.
      let k = 0;
      let r = 0;
      if (topPartial) {
        for (let c = pCols - topPartial; c < pCols; c++) put(lone[k++], c, r);
        r++;
      }
      for (let fr = 0; fr < fullRows; fr++, r++) for (let c = 0; c < pCols; c++) put(lone[k++], c, r);
      // Floor row: remaining lone bots, then each stack with a free cell after it while cells are spare (room for
      // its label), then the never-traded bots right-aligned.
      if (floorCount || carry) {
        const fr = rows - 1;
        let c = 0;
        for (; k < lone.length; k++) put(lone[k], c++, fr);
        let spare = pCols - carry - floorCount;
        for (const g of piles) {
          put(g, c, fr);
          const room = spare > 0 ? 2 : 1;
          s.labels.push({ x: cx(c) + bw / 2, y: floorY + 19, text: room * pitchP > 56 ? `${g.length} alike` : `${g.length}` });
          c += room;
          if (spare > 0) spare--;
        }
        const c0 = pCols - silentG.length;
        silentG.forEach((g, j) => put(g, c0 + j, fr));
        if (silentG.length) {
          const mid = (cx(c0) + cx(pCols - 1)) / 2 + bw / 2;
          s.labels.push({ x: mid, y: floorY + 19, text: silentG.length * pitchP > 80 ? 'never traded' : 'never' });
        }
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
          s.delay[i] = j * 24 + k * 70;
          s.stackOf.set(s.items[i].key, g.length);
        });
        for (const i of g) s.seq.push(i);
        s.labels.push({ x: x + bw / 2, y: floorY + 19, text: step > 56 ? (g.length === 1 ? 'alone' : `${g.length} alike`) : String(g.length) });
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
    return { bw, bh, off, floorY, height, towerTop: floorY - towerH };
  }

  const tf = (p: Pos): string => `translate(${p.x.toFixed(1)},${p.y.toFixed(1)})`;
  const posOf = (s: Side, i: number): Pos => (s.pool === 'N' && !collapsed ? s.start[i] : s.end[i]);

  let geo: Geo | null = null;
  let mode: Mode = 'below';
  let lastKey = '';
  function render(force = false): void {
    const key = sides.map((s) => s.host.clientWidth).join('x');
    if (key === lastKey && !force) return;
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
      wire(s);
    }
    placeReadout(together, g);
    placeRing();
  }

  /** Where the readout goes at this width (see the file comment). In the plain side's corner it must hold the
   *  longest bot text without reaching the second stack, at 16, 15 or 14 px; that is measured, not assumed. */
  function placeReadout(together: boolean, g: Geo): void {
    let next: Mode = together ? 'below' : 'split';
    if (together && sideN && ng.length) {
      const wN = sideN.host.clientWidth;
      const x = g.bw + Math.max(16, g.bw * 0.4);
      const yTop = g.towerTop;
      // Bottom of the box: above the second stack's top badge (or the floor labels when there is one stack).
      const second = ng.length > 1 ? g.floorY - g.bh - (ng[1].length - 1) * g.off : g.floorY;
      const h = second - 16 - yTop;
      const w = wN - x;
      if (w >= 260 && h >= 110) {
        for (const fs of [16, 15, 14]) {
          if (tallest(w, fs) <= h) {
            next = 'inset';
            figure.style.setProperty('--ro-x', `${x.toFixed(1)}px`);
            figure.style.setProperty('--ro-y', `${yTop.toFixed(1)}px`);
            figure.style.setProperty('--ro-w', `${w.toFixed(1)}px`);
            figure.style.setProperty('--ro-fs', `${fs}px`);
            break;
          }
        }
      }
    }
    mode = next;
    figure.classList.toggle('ro-inset', mode === 'inset');
    figure.classList.toggle('ro-below', mode === 'below');
    figure.classList.toggle('ro-split', mode === 'split');
    // Re-show the current choices in the readouts that apply at this width. Phones (split) show a readout only after
    // a tap (sprint r3, critique remove 1); wider layouts open on the front badge of the tallest stack, with no ring.
    if (mode === 'split') {
      for (const s of sides) {
        if (s.picked) show(s, s.active, true);
        else (s.pool === 'P' ? roP : roN).innerHTML = '';
      }
    } else {
      roP.innerHTML = '';
      const cur = activeSide ?? sideN ?? sideP;
      if (cur) show(cur, cur.active, true);
    }
  }

  let probe: HTMLElement | null = null;
  function tallest(w: number, fs: number): number {
    if (!probe) {
      probe = document.createElement('p');
      probe.className = 'readout probe';
      probe.setAttribute('aria-hidden', 'true');
      figure.appendChild(probe);
    }
    probe.style.width = `${w}px`;
    probe.style.fontSize = `${fs}px`;
    let m = 0;
    for (const s of sides) {
      for (let i = 0; i < s.items.length; i++) {
        probe.innerHTML = readoutHtml(s, i);
        m = Math.max(m, probe.offsetHeight);
      }
    }
    probe.innerHTML = '';
    return m;
  }

  /** Stack membership index for draw ordering: same stack -> same index. */
  function stackIndex(s: Side, i: number): number {
    const it = s.items[i];
    return it.cluster !== null ? it.cluster : 1000 + i;
  }

  function ariaFor(s: Side, d: Item): string {
    const n = s.stackOf.get(d.key) ?? 1;
    const where = d.silent ? 'never traded' : n > 1 ? `one of ${n} that trade alike` : 'in no stack';
    return d.persona ? `${d.label}: ${d.persona.archetype ?? 'persona'}; ${where}` : `${d.label}: plain-prompt bot, no persona; ${where}`;
  }

  function drawLabels(s: Side, opacity: number, delayMs = 0): void {
    const t = s.labelLayer
      .selectAll<SVGTextElement, Label>('text')
      .data(s.labels)
      .join('text')
      .attr('class', 'stack-note')
      .attr('x', (d) => d.x)
      .attr('y', (d) => d.y)
      .attr('text-anchor', 'middle')
      .text((d) => d.text);
    t.interrupt();
    if (delayMs) t.attr('opacity', 0).transition().delay(delayMs).duration(300).attr('opacity', opacity);
    else t.attr('opacity', opacity);
  }

  let activeSide: Side | null = null;

  function placeRing(): void {
    for (const s of sides) {
      const settled = s.pool === 'P' || (collapsed && !animating);
      const on = settled && s.picked && (mode === 'split' || activeSide === s);
      s.ring.attr('display', on ? null : 'none');
      if (on) {
        const p = posOf(s, s.active);
        s.ring.attr('x', p.x - 3.5).attr('y', p.y - 3.5);
      }
    }
  }

  function readoutHtml(s: Side, i: number): string {
    const it = s.items[i];
    const n = s.stackOf.get(it.key);
    const stackText = it.silent
      ? 'It never traded on the test tapes, so it is left out of the count of minds.'
      : n && n > 1
        ? `It stands in a stack of ${n} bots that trade alike.`
        : n === 1
          ? loneText
          : '';
    const go = (name: string): string => `<span class="go"><a class="link" href="${botHref(it.key)}">Open ${esc(name)}’s page</a></span>`;
    if (it.persona) {
      const p = it.persona;
      const a = activity ? activity[it.id] : undefined;
      const actText = isNum(a) && a > 0 ? `It changed position in ${pct(a, a < 0.01 ? 1 : 0)} of ${unit}. ` : '';
      const where = cap1([p.venue, p.era].filter(Boolean).map(esc).join(', '));
      return (
        `<b>${esc(p.badge)}</b> ${esc(p.archetype ?? '')}${where ? `. ${where}.` : '.'}` +
        (p.voice ? ` <span class="voice">“${esc(p.voice)}”</span>` : '') +
        ` ${esc(actText + stackText)}${go(p.badge)}`
      );
    }
    return `<b>${esc(it.label)}</b> Written from the same request, with no persona. ${esc(stackText)}${go(it.label)}`;
  }

  /** Writes a bot into the readout that serves its side. `quiet`: a layout pass, not a reader's choice. */
  function show(s: Side, i: number, quiet = false): void {
    if (!quiet) {
      activeSide = s;
      s.picked = true;
    } else if (!activeSide && s.pool === 'N') activeSide = s;
    s.active = i;
    s.badges?.attr('tabindex', (_, k) => (k === i ? 0 : -1));
    // Phones: one readout open at a time. A reader's pick on one side closes the other side's readout
    // (critique sprint 3, a11y 1: two readouts were open after tapping both sides).
    if (!quiet && mode === 'split') {
      for (const o of sides) {
        if (o === s || !o.picked) continue;
        o.picked = false;
        (o.pool === 'P' ? roP : roN).innerHTML = '';
      }
    }
    for (const o of sides) o.badges?.classed('active', (_, k) => k === o.active && o.picked && (mode === 'split' || o === activeSide));
    const target = mode === 'split' && s.pool === 'P' ? roP : roN;
    target.innerHTML = readoutHtml(s, i);
    placeRing();
    // On a phone the readout sits under the floor of the tapped side; if it is cut off by the bottom of the screen,
    // bring it up just far enough (critique r1 item 1, tested at 390 x 664).
    if (!quiet && mode === 'split') {
      const r = target.getBoundingClientRect();
      if (r.bottom > window.innerHeight - 8) target.scrollIntoView({ block: 'nearest', behavior: reduced() ? 'auto' : 'smooth' });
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

  /** The collapse: plain-prompt badges move from the separate grid into their stacks. The count labels and the
   *  readout (which sits where the separate grid stood) arrive with the last badge. */
  function collapse(): void {
    const s = sideN;
    if (!s?.badges || !geo) return;
    collapsed = true;
    const settle = (): void => {
      animating = false;
      figure.classList.remove('pre');
      placeRing();
    };
    if (reduced()) {
      // Reduced motion: a crossfade replaces the movement.
      animating = true;
      placeRing();
      s.layer.interrupt().transition().duration(240).attr('opacity', 0).on('end', () => {
        s.badges!.attr('transform', (_, i) => tf(s.end[i]));
        drawLabels(s, 1);
        figure.classList.remove('pre');
        s.layer.transition().duration(360).attr('opacity', 1).on('end', settle);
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
        if (--left === 0) settle();
      });
    drawLabels(s, 1, maxDelay + 600);
    window.setTimeout(() => collapsed && figure.classList.remove('pre'), maxDelay + 600);
  }

  /** Replay: put the badges back as forty separate ones (instantly), then collapse again. */
  function replay(): void {
    const s = sideN;
    if (!s?.badges) return;
    collapsed = false;
    figure.classList.add('pre');
    s.badges.interrupt().attr('transform', (_, i) => tf(s.start[i]));
    s.layer.interrupt().attr('opacity', 1);
    drawLabels(s, 0);
    placeRing();
    window.setTimeout(collapse, reduced() ? 400 : 650);
  }

  if (hasClusters && sideN) {
    // Sprint r2 (critique item 5): a text button on the title's baseline, right after the words it belongs to.
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'replay';
    btn.textContent = 'Replay';
    btn.setAttribute('aria-label', 'Replay: show the plain-prompt bots as separate badges, then stack them again');
    btn.addEventListener('click', replay);
    titleN.after(' ', btn);
  } else if (sides.length && !didNotLoad('e1')) {
    // (When e1.json did not load, the dek and the plain side already say so, with the links.)
    figure.insertAdjacentHTML('afterend', missing('Stacking the badges by behavior', 'e1.json (points)', 'experiment E1'));
  }

  // The readout opens on a bot, never on instructions: the front badge of the tallest plain-prompt stack, and on
  // phones (one readout per side) the first lone persona bot.
  if (sideN) sideN.active = sideN.seq[0] ?? 0;
  if (sideP) sideP.active = sideP.seq[0] ?? 0;
  render();
  hero.classList.add('ready');

  let raf = 0;
  const ro = new ResizeObserver(() => {
    cancelAnimationFrame(raf);
    raf = requestAnimationFrame(() => render());
  });
  for (const s of sides) ro.observe(s.host);
  // The readout's room is measured in the web font; measure again once it has loaded.
  document.fonts?.ready.then(() => render(true));

  // The one orchestrated motion: plays once, on load, when the figure is on screen.
  if (hasClusters && sideN) {
    let played = false;
    const io = new IntersectionObserver(
      (entries) => {
        if (played || !entries.some((e) => e.isIntersecting)) return;
        played = true;
        io.disconnect();
        // Wait for the badge letters' font (preloaded), but never more than 0.6 s; then start almost at once.
        const fontsReady = Promise.race([document.fonts ? document.fonts.ready : Promise.resolve(), new Promise((r) => setTimeout(r, 600))]);
        fontsReady.then(() => window.setTimeout(() => !collapsed && collapse(), 120));
      },
      { threshold: 0.3 },
    );
    io.observe(sideN.host);
  }
}
