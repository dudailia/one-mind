// Hero: 40 pit badges in a loose grid, then the one orchestrated motion of the page:
// the badges slide into the behavior clusters E1 measured (personas.json cluster/x/y).

import { select, type Selection } from 'd3-selection';
import 'd3-transition';
import { easeCubicInOut } from 'd3-ease';
import { badgeMarkup, hash01 } from './badge';
import { esc, heroHeadline, missing, source, words } from './copy';
import { isNum, type E1, type Meta, type Persona, type Personas } from './data';

interface Pos {
  x: number;
  y: number;
  r: number;
}

const reduced = (): boolean => window.matchMedia('(prefers-reduced-motion: reduce)').matches;

export function initHero(
  personasDoc: Personas | null,
  e1: E1 | null,
  meta: Meta | null,
  onRead: (id: string) => void,
): void {
  const personas = personasDoc?.personas ?? null;
  const h1 = document.getElementById('headline')!;
  const dek = document.getElementById('dek')!;
  const field = document.getElementById('field')!;
  const readout = document.getElementById('readout')!;
  const actions = document.getElementById('field-actions')!;
  const cap = document.getElementById('field-cap')!;

  const head = heroHeadline(personas?.length ?? null, e1, meta);
  h1.textContent = head.h1;
  dek.innerHTML = head.dek;

  if (!personas || personas.length === 0) {
    field.innerHTML = missing('The persona badges', 'personas.json', 'scripts/aggregate.py');
    cap.innerHTML = '';
    return;
  }

  const clustered = personas.filter((p) => isNum(p.cluster) && isNum(p.x) && isNum(p.y));
  const hasClusters = clustered.length >= 2;
  const unplaced = personas.filter((p) => !(isNum(p.cluster) && isNum(p.x) && isNum(p.y)));
  const nClusters = new Set(clustered.map((p) => p.cluster)).size;

  const hint = `<span class="hint">Hover or tap a badge to meet that trader. Jacket colors only tell the badges apart; they do not encode behavior.</span>`;
  readout.innerHTML = hint;

  const capParts = [
    `Each badge is one of the ${words(personas.length)} persona cards, written before any bot existed.`,
  ];
  if (hasClusters) {
    capParts.push(
      `Sorted by behavior, badges that traded alike on the E1 test tapes sit close together (a 2D embedding of their behavior correlations), grouped into ${nClusters} clusters.`,
    );
  }
  capParts.push(source('personas.json', personasDoc));
  cap.innerHTML = capParts.join(' ');

  if (!hasClusters) {
    field.insertAdjacentHTML(
      'afterend',
      missing('Sorting the badges by behavior', 'personas.json (cluster, x, y)', 'experiment E1'),
    );
  }

  // ---- svg scaffold
  const svg = select(field).append('svg').attr('role', 'group').attr('aria-label', 'Persona badges');
  const labelLayer = svg.append('g').attr('class', 'labels').attr('aria-hidden', 'true');
  const layer = svg.append('g').attr('class', 'badges');

  let state: 'grid' | 'sorted' = 'grid';
  let active = 0;
  let gridPos: Pos[] = [];
  let sortPos: Pos[] = [];
  let bw = 80;
  let bh = 56;
  let height = 400;
  let labels: { x: number; y: number; text: string }[] = [];
  let lastW = 0;

  const index = new Map(personas.map((p, i) => [p.id, i]));

  function layout(W: number): void {
    const n = personas!.length;
    const cols = W < 640 ? 5 : 8;
    const rows = Math.ceil(n / cols);
    const cellW = W / cols;
    bw = Math.min(92, cellW * 0.74);
    bh = bw * 0.7;
    const cellH = bh * 1.6;
    const gridH = rows * cellH;
    gridPos = personas!.map((p, i) => {
      const c = i % cols;
      const r = Math.floor(i / cols);
      const jx = (hash01(p.id, 1) - 0.5) * cellW * 0.14;
      const jy = (hash01(p.id, 2) - 0.5) * bh * 0.3;
      return {
        x: c * cellW + (cellW - bw) / 2 + jx,
        y: r * cellH + (cellH - bh) / 2 + jy,
        r: (hash01(p.id, 3) - 0.5) * 7,
      };
    });

    height = gridH;
    sortPos = gridPos.map((g) => ({ ...g }));
    labels = [];
    if (!hasClusters) return;

    // Each cluster becomes one tight block of badges, placed at the centroid of its members'
    // 2D embedding (aspect ratio preserved, so distances between clusters stay comparable).
    // Blocks are then nudged apart until none overlap.
    const areaH = W < 640 ? W * 1.15 : W * 0.36;
    const xs = clustered.map((p) => p.x!);
    const ys = clustered.map((p) => p.y!);
    const [x0, x1] = [Math.min(...xs), Math.max(...xs)];
    const [y0, y1] = [Math.min(...ys), Math.max(...ys)];
    const pad = bw;
    const sc = Math.min((W - 2 * pad) / (x1 - x0 || 1), (areaH - 2 * pad) / (y1 - y0 || 1));
    const ox = (W - (x1 - x0) * sc) / 2;
    const oy = (areaH - (y1 - y0) * sc) / 2;
    const gx = Math.max(3, bw * 0.07);
    const gy = Math.max(4, bh * 0.16);
    const labelH = 24;

    const groups = new Map<number, Persona[]>();
    for (const p of clustered) {
      const k = p.cluster as number;
      if (!groups.has(k)) groups.set(k, []);
      groups.get(k)!.push(p);
    }
    interface Block { members: Persona[]; cols: number; w: number; h: number; cx: number; cy: number }
    const blocks: Block[] = [];
    for (const [, members] of groups) {
      members.sort((a, b) => a.y! - b.y! || a.x! - b.x!);
      const maxCols = Math.max(1, Math.floor((W - 8 + gx) / (bw + gx)));
      const cols = Math.min(maxCols, Math.ceil(Math.sqrt(members.length * 1.4)));
      const rows = Math.ceil(members.length / cols);
      const w = cols * bw + (cols - 1) * gx;
      const h = rows * bh + (rows - 1) * gy + labelH;
      const cx = ox + (members.reduce((a, p) => a + p.x!, 0) / members.length - x0) * sc;
      const cy = oy + (members.reduce((a, p) => a + p.y!, 0) / members.length - y0) * sc;
      blocks.push({ members, cols, w, h, cx, cy });
    }
    const margin = bw * 0.45;
    for (let it = 0; it < 300; it++) {
      let moved = false;
      for (let a = 0; a < blocks.length; a++) {
        for (let b = a + 1; b < blocks.length; b++) {
          const A = blocks[a];
          const B = blocks[b];
          const ovx = (A.w + B.w) / 2 + margin - Math.abs(A.cx - B.cx);
          const ovy = (A.h + B.h) / 2 + margin - Math.abs(A.cy - B.cy);
          if (ovx <= 0 || ovy <= 0) continue;
          moved = true;
          // push apart along the axis that needs the smaller move (prefer vertical on narrow fields)
          const horiz = ovx < ovy && A.w + B.w + margin < W;
          if (horiz) {
            const d = (ovx / 2) * (A.cx <= B.cx ? -1 : 1);
            A.cx += d;
            B.cx -= d;
          } else {
            const d = (ovy / 2) * (A.cy <= B.cy ? -1 : 1);
            A.cy += d;
            B.cy -= d;
          }
        }
      }
      for (const B of blocks) B.cx = Math.max(B.w / 2 + 2, Math.min(W - B.w / 2 - 2, B.cx));
      if (!moved) break;
    }
    // If nudging could not separate the blocks (narrow screens), fall back to shelf packing:
    // blocks in reading order of their embedding position, wrapped into rows.
    const overlaps = blocks.some((A, a) =>
      blocks.some((B, b) => b > a && Math.abs(A.cx - B.cx) < (A.w + B.w) / 2 + 1 && Math.abs(A.cy - B.cy) < (A.h + B.h) / 2 + 1),
    );
    if (overlaps) {
      const ordered = [...blocks].sort((A, B) => A.cy - B.cy || A.cx - B.cx);
      let cx = 0;
      let cy = 0;
      let rowH = 0;
      for (const B of ordered) {
        if (cx > 0 && cx + B.w > W) {
          cx = 0;
          cy += rowH + margin;
          rowH = 0;
        }
        B.cx = cx + B.w / 2;
        B.cy = cy + B.h / 2;
        cx += B.w + margin;
        rowH = Math.max(rowH, B.h);
      }
    }
    const minTop = Math.min(...blocks.map((B) => B.cy - B.h / 2));
    let maxY = 0;
    for (const B of blocks) {
      const left = B.cx - B.w / 2;
      const topY = B.cy - B.h / 2 - minTop + 4;
      B.members.forEach((p, k) => {
        const c = k % B.cols;
        const r = Math.floor(k / B.cols);
        sortPos[index.get(p.id)!] = { x: left + c * (bw + gx), y: topY + r * (bh + gy), r: 0 };
      });
      const n = B.members.length;
      labels.push({ x: B.cx, y: topY + B.h - 6, text: n === 1 ? '1 bot' : `${n} bots` });
      maxY = Math.max(maxY, topY + B.h);
    }

    // Tray for personas without behavior (failed validation or no E1 data).
    if (unplaced.length) {
      const ty = maxY + 34;
      const step = Math.min(bw * 1.15, (W - 10) / Math.max(unplaced.length, 1));
      unplaced.forEach((p, k) => {
        sortPos[index.get(p.id)!] = { x: k * step + 2, y: ty, r: 0 };
      });
      labels.push({ x: 2, y: ty - 12, text: 'No behavior recorded (failed validation or excluded)' });
      maxY = ty + bh;
    }
    height = Math.max(gridH, maxY + 8);
  }

  const tf = (p: Pos): string => `translate(${p.x.toFixed(1)},${p.y.toFixed(1)}) rotate(${p.r.toFixed(2)},${(bw / 2).toFixed(1)},${(bh / 2).toFixed(1)})`;

  let badges: Selection<SVGGElement, Persona, SVGGElement, unknown>;

  function render(): void {
    const W = field.clientWidth;
    if (!W || W === lastW) return;
    lastW = W;
    layout(W);
    svg.attr('viewBox', `0 0 ${W} ${height}`).attr('height', height);
    badges = layer
      .selectAll<SVGGElement, Persona>('g.badge')
      .data(personas!, (d) => d.id)
      .join('g')
      .attr('class', (d) => `badge${d.valid === false ? ' invalid' : ''}`)
      .attr('role', 'button')
      .attr('aria-label', (d) => `${d.badge}: ${d.archetype ?? 'persona'}${d.valid === false ? ' (failed validation)' : ''}`)
      .attr('tabindex', (_, i) => (i === active ? 0 : -1))
      .html((d) => badgeMarkup(esc(d.badge), d.jacket, bw, bh, d.valid !== false));
    badges.interrupt().attr('transform', (_, i) => tf(state === 'sorted' ? sortPos[i] : gridPos[i]));
    drawLabels(state === 'sorted' ? 1 : 0, false);
    wire();
  }

  function drawLabels(opacity: number, animate: boolean): void {
    const t = labelLayer
      .selectAll<SVGTextElement, { x: number; y: number; text: string }>('text')
      .data(labels)
      .join('text')
      .attr('class', 'cluster-label')
      .attr('x', (d) => d.x)
      .attr('y', (d) => d.y)
      .attr('text-anchor', (d) => (d.text.startsWith('No behavior') ? 'start' : 'middle'))
      .text((d) => d.text);
    if (animate) t.transition().delay(1200).duration(400).attr('opacity', opacity);
    else t.attr('opacity', opacity);
  }

  function show(i: number): void {
    const p = personas![i];
    active = i;
    badges.classed('active', (_, k) => k === i).attr('tabindex', (_, k) => (k === i ? 0 : -1));
    const where = [p.venue, p.era].filter(Boolean).map(esc).join(', ');
    readout.innerHTML =
      `<b>${esc(p.badge)}</b> ${esc(p.archetype ?? '')}${where ? `. ${where}.` : '.'}` +
      (p.voice ? ` <span class="voice">“${esc(p.voice)}”</span>` : '') +
      (p.valid === false ? ' <span class="hint">This bot failed validation and stays in the counts.</span>' : '') +
      ` <button type="button" class="link">Read ${esc(p.badge)}’s code</button>`;
    readout.querySelector('button')!.addEventListener('click', () => onRead(p.id));
  }

  function wire(): void {
    badges
      .on('mouseenter', (_, d) => show(index.get(d.id)!))
      .on('focus', (_, d) => show(index.get(d.id)!))
      .on('click', (_, d) => show(index.get(d.id)!))
      .on('keydown', (ev: KeyboardEvent, d) => {
        const i = index.get(d.id)!;
        const n = personas!.length;
        let j = -1;
        if (ev.key === 'ArrowRight' || ev.key === 'ArrowDown') j = (i + 1) % n;
        else if (ev.key === 'ArrowLeft' || ev.key === 'ArrowUp') j = (i - 1 + n) % n;
        else if (ev.key === 'Home') j = 0;
        else if (ev.key === 'End') j = n - 1;
        else if (ev.key === 'Enter' || ev.key === ' ') {
          ev.preventDefault();
          onRead(d.id);
          return;
        }
        if (j >= 0) {
          ev.preventDefault();
          (badges.nodes()[j] as SVGGElement).focus();
        }
      });
  }

  function go(to: 'grid' | 'sorted', animate: boolean): void {
    state = to;
    const target = to === 'sorted' ? sortPos : gridPos;
    updateButton();
    if (!animate) {
      badges.interrupt().attr('transform', (_, i) => tf(target[i]));
      drawLabels(to === 'sorted' ? 1 : 0, false);
      return;
    }
    if (reduced()) {
      // Reduced motion: a crossfade replaces the slide.
      layer.interrupt().transition().duration(220).attr('opacity', 0).on('end', () => {
        badges.attr('transform', (_, i) => tf(target[i]));
        drawLabels(to === 'sorted' ? 1 : 0, false);
        layer.transition().duration(320).attr('opacity', 1);
      });
      return;
    }
    const order = personas!.map((p, i) => ({ i, k: isNum(p.cluster) ? p.cluster : 99 }));
    const rank = new Map(order.sort((a, b) => a.k - b.k || a.i - b.i).map((o, r) => [o.i, r]));
    labelLayer.selectAll('text').interrupt().attr('opacity', 0);
    badges
      .interrupt()
      .transition()
      .delay((_, i) => (to === 'sorted' ? rank.get(i)! * 22 : 0))
      .duration(to === 'sorted' ? 1300 : 700)
      .ease(easeCubicInOut)
      .attr('transform', (_, i) => tf(target[i]));
    if (to === 'sorted') drawLabels(1, true);
  }

  let btn: HTMLButtonElement | null = null;
  function updateButton(): void {
    if (!btn) return;
    btn.textContent = state === 'sorted' ? 'Show the grid again' : 'Sort by behavior';
  }
  if (hasClusters) {
    btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'btn quiet';
    btn.addEventListener('click', () => go(state === 'sorted' ? 'grid' : 'sorted', true));
    actions.appendChild(btn);
    updateButton();
  }

  render();
  let raf = 0;
  new ResizeObserver(() => {
    cancelAnimationFrame(raf);
    raf = requestAnimationFrame(render);
  }).observe(field);

  // The one orchestrated motion: plays once, when the field is on screen.
  if (hasClusters) {
    let played = false;
    const io = new IntersectionObserver(
      (entries) => {
        if (played || !entries.some((e) => e.isIntersecting)) return;
        played = true;
        io.disconnect();
        const fontsReady = document.fonts ? document.fonts.ready : Promise.resolve();
        fontsReady.then(() => window.setTimeout(() => state === 'grid' && go('sorted', true), 900));
      },
      { threshold: 0.35 },
    );
    io.observe(field);
  }
}
