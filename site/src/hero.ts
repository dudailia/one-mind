// Hero: two fields of pit badges, the persona bots and the plain-prompt bots, in loose grids.
// The one orchestrated motion of the page: every badge slides onto a pile with the bots it
// behaves like (E1 clusters from e1.json points / personas.json). Persona badges barely move;
// the plain-prompt badges collapse into a few piles. The headline is written from e1/e2 verdicts.

import { select, type Selection } from 'd3-selection';
import 'd3-transition';
import { easeCubicInOut } from 'd3-ease';
import { badgeMarkup, hash01 } from './badge';
import { ciText, esc, fmt, heroHeadline, missing, modelPhrase, source, words } from './copy';
import { isCI, isNum, type E1, type E2, type Meta, type Persona, type Personas, type Pool } from './data';

interface Pos {
  x: number;
  y: number;
  r: number;
}

interface Item {
  key: string; // "P/P01", "N/N07"
  id: string;
  label: string;
  jacket: string | null;
  cluster: number | null;
  persona?: Persona;
}

interface FieldState {
  pool: 'P' | 'N';
  items: Item[];
  el: HTMLElement;
  svg: Selection<SVGSVGElement, unknown, null, undefined>;
  labelLayer: Selection<SVGGElement, unknown, null, undefined>;
  layer: Selection<SVGGElement, unknown, null, undefined>;
  badges?: Selection<SVGGElement, Item, SVGGElement, unknown>;
  grid: Pos[];
  sorted: Pos[];
  labels: { x: number; y: number; text: string }[];
  rank: number[]; // animation order
  groupOf: Map<string, number>; // item key -> size of its pile
  bw: number;
  bh: number;
  height: number;
  lastW: number;
  active: number;
}

const reduced = (): boolean => window.matchMedia('(prefers-reduced-motion: reduce)').matches;

export function initHero(
  personasDoc: Personas | null,
  e1: E1 | null,
  e2: E2 | null,
  meta: Meta | null,
  onRead: (key: string) => void,
): void {
  const personas = personasDoc?.personas ?? null;
  const h1 = document.getElementById('headline')!;
  const dek = document.getElementById('dek')!;
  const readout = document.getElementById('readout')!;
  const actions = document.getElementById('field-actions')!;
  const cap = document.getElementById('field-cap')!;

  const head = heroHeadline(personas?.length ?? null, e1, meta, e2);
  // Keep "AI-written" on one line (the headline otherwise breaks after the hyphen).
  h1.innerHTML = esc(head.h1).replace(/AI-written/g, '<span class="nowrap">AI-written</span>');
  dek.innerHTML = head.dek;

  // ---- items per pool
  const pointCluster = new Map<string, number | null>();
  for (const pt of e1?.points ?? []) pointCluster.set(pt.id, isNum(pt.cluster) ? pt.cluster : null);
  const silent = new Set<string>(e1?.activity?.P?.zero_variance_bots ?? []);

  const pItems: Item[] = (personas ?? []).map((p) => {
    const key = `P/${p.id}`;
    const c = pointCluster.has(key) ? pointCluster.get(key)! : isNum(p.cluster) ? p.cluster : null;
    return { key, id: p.id, label: p.badge, jacket: p.jacket, cluster: c, persona: p };
  });
  const nItems: Item[] = (e1?.points ?? [])
    .filter((pt) => pt.pool === 'N')
    .map((pt) => {
      const id = pt.id.replace(/^N\//, '');
      return { key: pt.id, id, label: id, jacket: null, cluster: isNum(pt.cluster) ? pt.cluster : null };
    })
    .sort((a, b) => a.id.localeCompare(b.id));

  const fieldEls = { P: document.getElementById('field-P')!, N: document.getElementById('field-N')! };
  const summary = (pool: Pool): string => {
    const p = e1?.pools?.[pool];
    if (!p || !isNum(p.neff)) return 'Behavior not measured yet (experiment E1).';
    const nb = p.n_bots;
    const ni = p.n_included;
    const ci = isCI(p.neff_ci95) ? ` (${ciText(p.neff_ci95, 1)})` : '';
    const who = isNum(ni) && isNum(nb) && ni === nb ? `All ${words(nb)} traded on the test tapes` : `${ni ?? '?'} of ${nb ?? '?'} traded on the test tapes`;
    return `${who} and behave like ${fmt(p.neff, 1)} independent minds${ci}.`;
  };
  if (pItems.length) fieldEls.P.querySelector('.field-title')!.textContent = `Written for ${words(pItems.length)} different personas`;
  fieldEls.P.querySelector('.field-sum')!.textContent = summary('P');
  fieldEls.N.querySelector('.field-sum')!.textContent = summary('N');

  const thr = /corr ([0-9.]+)/.exec(e1?.embedding_method ?? '')?.[1];
  readout.innerHTML = `<span class="hint">Hover or tap a badge to meet that bot. Jacket colors only tell persona badges apart; grey badges have no persona.</span>`;
  cap.innerHTML = [
    `Each badge is one bot. The colored badges were written for the persona cards; the grey ones came from the same request with no persona.`,
    `After sorting, bots pile up when their trading on the E1 test tapes correlates above ${thr ?? 'a fixed threshold'} (average-linkage clusters). The piles illustrate the clusters; the counts of minds come from the eigenvalues of each pool's full correlation matrix.`,
    `${modelPhrase(meta).replace(/^b/, 'B')}, run in this simulator.`,
    source('e1.json', e1),
    source('personas.json', personasDoc).replace(/^From/, 'Badges from'),
  ].join(' ');

  const fields: FieldState[] = [];
  const mk = (pool: 'P' | 'N', items: Item[]): void => {
    const host = fieldEls[pool].querySelector<HTMLElement>('.field')!;
    if (!items.length) {
      host.innerHTML =
        pool === 'P'
          ? missing('The persona badges', 'personas.json', 'scripts/aggregate.py')
          : missing('The plain-prompt bots', 'e1.json (points)', 'experiment E1');
      return;
    }
    const svg = select(host).append('svg').attr('role', 'group').attr('aria-label', pool === 'P' ? 'Persona bots' : 'Plain-prompt bots');
    const labelLayer = svg.append('g').attr('class', 'labels').attr('aria-hidden', 'true');
    const layer = svg.append('g').attr('class', 'badges');
    fields.push({ pool, items, el: host, svg, labelLayer, layer, grid: [], sorted: [], labels: [], rank: [], groupOf: new Map(), bw: 50, bh: 35, height: 200, lastW: 0, active: 0 });
  };
  mk('P', pItems);
  mk('N', nItems);
  if (!fields.length) return;

  const hasClusters = fields.some((f) => f.items.some((i) => i.cluster !== null));
  let state: 'grid' | 'sorted' = 'grid';

  function layout(f: FieldState, W: number): void {
    const n = f.items.length;
    const cols = 8;
    const rows = Math.ceil(n / cols);
    const cellW = W / cols;
    f.bw = Math.min(64, cellW * 0.8);
    f.bh = f.bw * 0.7;
    const cellH = f.bh * 1.42;
    const gridH = rows * cellH;
    f.grid = f.items.map((it, i) => {
      const c = i % cols;
      const r = Math.floor(i / cols);
      return {
        x: c * cellW + (cellW - f.bw) / 2 + (hash01(it.key, 1) - 0.5) * cellW * 0.12,
        y: r * cellH + (cellH - f.bh) / 2 + (hash01(it.key, 2) - 0.5) * f.bh * 0.24,
        r: (hash01(it.key, 3) - 0.5) * 7,
      };
    });
    f.sorted = f.grid.map((g) => ({ ...g }));
    f.labels = [];
    f.rank = f.items.map((_, i) => i);
    f.height = gridH + 20;
    if (!hasClusters) return;

    // Groups: one per behavior cluster, largest first; bots that never traded form the last pile.
    const groups = new Map<string, number[]>();
    f.items.forEach((it, i) => {
      const k = it.cluster !== null ? `c${it.cluster}` : 'silent';
      if (!groups.has(k)) groups.set(k, []);
      groups.get(k)!.push(i);
    });
    const manyGroups = groups.size > cols;
    const ordered = [...groups.entries()].sort(([ka, a], [kb, b]) => {
      if (ka === 'silent') return 1;
      if (kb === 'silent') return -1;
      // few groups: largest pile first; many groups: lone bots first (in card order), piles after
      return manyGroups ? a.length - b.length || a[0] - b[0] : b.length - a.length || a[0] - b[0];
    });
    f.groupOf = new Map();
    for (const [, m] of ordered) for (const i of m) f.groupOf.set(f.items[i].key, m.length);

    const single = ordered.length <= cols;
    const slotW = single ? W / ordered.length : cellW;
    // Grid of slots (many groups): lone bots first in reading order, then the piles on fresh rows
    // at the bottom, so each pile's count label has free space under it.
    const slots: { cx: number; cy: number }[] = [];
    let stride = 1;
    if (single) {
      ordered.forEach((_, g) => slots.push({ cx: (g + 0.5) * slotW, cy: gridH / 2 - 6 }));
    } else {
      const lone = ordered.filter(([k, m]) => m.length === 1 && k !== 'silent').length;
      const pileRow = Math.ceil(lone / cols);
      // On narrow fields each pile takes two cells, so its label ("never traded") has room.
      stride = cellW < 72 && (ordered.length - lone) * 2 <= cols ? 2 : 1;
      ordered.forEach(([k, m], g) => {
        const isLone = m.length === 1 && k !== 'silent';
        const pos = isLone ? g : pileRow * cols + (g - lone) * stride + (stride - 1) * 0.5;
        slots.push({ cx: ((pos % cols) + 0.5) * cellW, cy: Math.floor(pos / cols) * cellH + cellH / 2 - 4 });
      });
      const lastRow = Math.floor((pileRow * cols + (ordered.length - lone) * stride - 1) / cols);
      f.height = Math.max(f.height, (lastRow + 1) * cellH + 22);
    }
    let r = 0;
    ordered.forEach(([k, members], g) => {
      const m = members.length;
      const { cx, cy } = slots[g];
      const room = Math.max(0, slotW * 0.92 - f.bw);
      const dx = m > 1 ? Math.min(f.bw * 0.07, room / (m - 1)) : 0;
      const dy = m > 1 ? Math.min(f.bh * 0.09, (single ? gridH * 0.5 : f.bh * 0.3) / (m - 1)) : 0;
      const pw = f.bw + (m - 1) * dx;
      const ph = f.bh + (m - 1) * dy;
      const left = cx - pw / 2;
      const top = cy - ph / 2;
      members.forEach((i, j) => {
        f.sorted[i] = { x: left + j * dx, y: top + (m - 1 - j) * dy, r: 0 };
        f.rank[i] = r++;
      });
      if (k === 'silent') f.labels.push({ x: cx, y: top + ph + 14, text: 'never traded' });
      else if (m > 1) f.labels.push({ x: cx, y: top + ph + 14, text: (single ? slotW : cellW * stride) > 56 ? `${m} bots` : String(m) });
    });
  }

  const tf = (f: FieldState, p: Pos): string =>
    `translate(${p.x.toFixed(1)},${p.y.toFixed(1)}) rotate(${p.r.toFixed(2)},${(f.bw / 2).toFixed(1)},${(f.bh / 2).toFixed(1)})`;

  function render(f: FieldState): void {
    const W = f.el.clientWidth;
    if (!W || W === f.lastW) return;
    f.lastW = W;
    layout(f, W);
    f.svg.attr('viewBox', `0 0 ${W} ${f.height}`).attr('height', f.height);
    f.badges = f.layer
      .selectAll<SVGGElement, Item>('g.badge')
      .data(f.items, (d) => d.key)
      .join('g')
      .attr('class', (d) => `badge${d.jacket ? '' : ' plain'}${d.persona && silent.has(d.id) ? ' silent' : ''}`)
      .attr('role', 'button')
      .attr('aria-label', (d) => (d.persona ? `${d.label}: ${d.persona.archetype ?? 'persona'}` : `${d.label}: plain-prompt bot, no persona`))
      .attr('tabindex', (_, i) => (i === f.active ? 0 : -1))
      .html((d) => badgeMarkup(esc(d.label), d.jacket ?? undefined, f.bw, f.bh, true));
    // DOM order = pile order, so later members of a pile sit on top.
    const nodes = f.badges.nodes();
    const byRank = f.items.map((_, i) => i).sort((a, b) => f.rank[a] - f.rank[b]);
    for (const i of byRank) f.layer.node()!.appendChild(nodes[i]);
    f.badges.interrupt().attr('transform', (_, i) => tf(f, state === 'sorted' ? f.sorted[i] : f.grid[i]));
    drawLabels(f, state === 'sorted' ? 1 : 0, false);
    wire(f);
  }

  function drawLabels(f: FieldState, opacity: number, animate: boolean): void {
    const t = f.labelLayer
      .selectAll<SVGTextElement, { x: number; y: number; text: string }>('text')
      .data(f.labels)
      .join('text')
      .attr('class', 'cluster-label')
      .attr('x', (d) => d.x)
      .attr('y', (d) => d.y)
      .attr('text-anchor', 'middle')
      .text((d) => d.text);
    if (animate) t.attr('opacity', 0).transition().delay(1300).duration(400).attr('opacity', opacity);
    else t.attr('opacity', opacity);
  }

  function show(f: FieldState, i: number): void {
    const it = f.items[i];
    for (const g of fields) g.badges?.classed('active', (_, k) => g === f && k === i);
    f.active = i;
    f.badges!.attr('tabindex', (_, k) => (k === i ? 0 : -1));
    const pile = f.groupOf.get(it.key);
    const pileText =
      it.cluster === null
        ? ' It never traded on the test tapes, so it is left out of the count of minds.'
        : pile && pile > 1
          ? ` It trades in a pile of ${pile} bots that behave alike.`
          : pile === 1
            ? ' No other bot in its pool behaves like it.'
            : '';
    if (it.persona) {
      const p = it.persona;
      const where = [p.venue, p.era].filter(Boolean).map(esc).join(', ');
      readout.innerHTML =
        `<b>${esc(p.badge)}</b> ${esc(p.archetype ?? '')}${where ? `. ${where}.` : '.'}` +
        (p.voice ? ` <span class="voice">“${esc(p.voice)}”</span>` : '') +
        `<span class="hint">${esc(pileText)}</span>` +
        ` <button type="button" class="link">Read ${esc(p.badge)}’s code</button>`;
    } else {
      readout.innerHTML =
        `<b>${esc(it.label)}</b> Written from the same request, with no persona.<span class="hint">${esc(pileText)}</span>` +
        ` <button type="button" class="link">Read ${esc(it.label)}’s code</button>`;
    }
    readout.querySelector('button')!.addEventListener('click', () => onRead(it.key));
  }

  function wire(f: FieldState): void {
    f.badges!
      .on('mouseenter', (_, d) => show(f, f.items.indexOf(d)))
      .on('focus', (_, d) => show(f, f.items.indexOf(d)))
      .on('click', (_, d) => show(f, f.items.indexOf(d)))
      .on('keydown', (ev: KeyboardEvent, d) => {
        const i = f.items.indexOf(d);
        const n = f.items.length;
        let j = -1;
        if (ev.key === 'ArrowRight' || ev.key === 'ArrowDown') j = (i + 1) % n;
        else if (ev.key === 'ArrowLeft' || ev.key === 'ArrowUp') j = (i - 1 + n) % n;
        else if (ev.key === 'Home') j = 0;
        else if (ev.key === 'End') j = n - 1;
        else if (ev.key === 'Enter' || ev.key === ' ') {
          ev.preventDefault();
          onRead(d.key);
          return;
        }
        if (j >= 0) {
          ev.preventDefault();
          (f.badges!.nodes()[j] as SVGGElement).focus();
        }
      });
  }

  function go(to: 'grid' | 'sorted', animate: boolean): void {
    state = to;
    updateButton();
    for (const f of fields) {
      const target = to === 'sorted' ? f.sorted : f.grid;
      if (!f.badges) continue;
      if (!animate) {
        f.badges.interrupt().attr('transform', (_, i) => tf(f, target[i]));
        drawLabels(f, to === 'sorted' ? 1 : 0, false);
        continue;
      }
      if (reduced()) {
        // Reduced motion: a crossfade replaces the slide.
        f.layer.interrupt().transition().duration(220).attr('opacity', 0).on('end', () => {
          f.badges!.attr('transform', (_, i) => tf(f, target[i]));
          drawLabels(f, to === 'sorted' ? 1 : 0, false);
          f.layer.transition().duration(320).attr('opacity', 1);
        });
        continue;
      }
      f.labelLayer.selectAll('text').interrupt().attr('opacity', 0);
      f.badges
        .interrupt()
        .transition()
        .delay((_, i) => (to === 'sorted' ? f.rank[i] * 18 : 0))
        .duration(to === 'sorted' ? 1200 : 650)
        .ease(easeCubicInOut)
        .attr('transform', (_, i) => tf(f, target[i]));
      if (to === 'sorted') drawLabels(f, 1, true);
    }
  }

  let btn: HTMLButtonElement | null = null;
  function updateButton(): void {
    if (btn) btn.textContent = state === 'sorted' ? 'Show them unsorted' : 'Sort by behavior';
  }
  if (hasClusters) {
    btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'btn quiet';
    btn.addEventListener('click', () => go(state === 'sorted' ? 'grid' : 'sorted', true));
    actions.appendChild(btn);
    updateButton();
  } else if (fields.length) {
    fieldEls.P.insertAdjacentHTML('afterend', missing('Sorting the badges by behavior', 'e1.json (points)', 'experiment E1'));
  }

  for (const f of fields) render(f);
  let raf = 0;
  const ro = new ResizeObserver(() => {
    cancelAnimationFrame(raf);
    raf = requestAnimationFrame(() => fields.forEach(render));
  });
  for (const f of fields) ro.observe(f.el);

  // The one orchestrated motion: plays once, when the fields are on screen.
  if (hasClusters) {
    let played = false;
    const io = new IntersectionObserver(
      (entries) => {
        if (played || !entries.some((e) => e.isIntersecting)) return;
        played = true;
        io.disconnect();
        // Wait for the web fonts (badge letters are measured once), but never more than 1.5 s.
        const fontsReady = Promise.race([document.fonts ? document.fonts.ready : Promise.resolve(), new Promise((r) => setTimeout(r, 1500))]);
        fontsReady.then(() => window.setTimeout(() => state === 'grid' && go('sorted', true), 900));
      },
      { threshold: 0.3 },
    );
    io.observe(fields[0].el);
  }
}
