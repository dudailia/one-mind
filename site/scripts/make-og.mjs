// Writes site/public/og.svg (1200x630), the share image: the hero's picture at thumbnail scale.
// Left: the forty plain-prompt bots in their behavior-cluster stacks (e1.json points); right: the forty persona
// badges (personas.json), standing on the same floor, with the same badge size and stack offset as the site.
// The headline comes from scripts/share-copy.mjs (same rule as the site). Every number is read from site/data.
// Rasterize to site/public/og.png with `node scripts/raster-og.mjs` (see DESIGN_NOTES.md, sprint round 1).
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { resolve } from 'node:path';
import { readData, shareCopy, words } from './share-copy.mjs';

const root = resolve(fileURLToPath(new URL('.', import.meta.url)), '..');
const data = readData(resolve(root, 'data'));
const { personas, e1, e2, meta } = data;
const copy = shareCopy(data);
if (!copy) {
  console.error('e1.json has no plain-prompt result; not writing og.svg (no headline before data).');
  process.exit(1);
}
const origin = /SITE_ORIGIN\s*=\s*'([^']*)'/.exec(readFileSync(resolve(root, 'src/config.ts'), 'utf8'))?.[1]?.replace(/^https?:\/\//, '') ?? '';
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);

const INK = '#1B2733';
const INK2 = '#55626E';
const PLAIN = '#6B7782';
const RULE = '#8A96A1';
const PLATE = '#F6F7F8';
const JACKET = { mustard: '#C79A2B', oxblood: '#8C3B3B', pine: '#2F6B57', cobalt: '#3555A3', plum: '#6C4A7E' };
const FRAME = { mustard: '#94711B', oxblood: '#8C3B3B', pine: '#2F6B57', cobalt: '#3555A3', plum: '#6C4A7E' };

// Same proportions as src/badge.ts.
const badge = (x, y, w, h, letters, jacket, silent = false) => {
  const inset = Math.max(3, w * 0.06);
  const top = Math.max(6, h * 0.2);
  const pw = w - inset * 2;
  const ph = h - top - inset;
  const fs = Math.min(ph * 0.62, pw / 2.45);
  const t = `<text x="${w / 2}" y="${(top + ph * 0.56).toFixed(1)}" text-anchor="middle" dominant-baseline="middle" font-size="${fs.toFixed(1)}" font-weight="700" letter-spacing="0.6" fill="${silent ? INK2 : INK}">${esc(letters)}</text>`;
  if (silent) {
    const sw = Math.max(1.5, w * 0.035);
    return `<g transform="translate(${x.toFixed(1)},${y.toFixed(1)})"><rect x="${sw / 2}" y="${sw / 2}" width="${w - sw}" height="${h - sw}" rx="2.5" fill="none" stroke="${FRAME[jacket] ?? PLAIN}" stroke-width="${sw.toFixed(1)}" stroke-dasharray="${(w * 0.09).toFixed(1)} ${(w * 0.06).toFixed(1)}"/>${t}</g>`;
  }
  const slotW = Math.max(6, w * 0.18);
  const slotH = Math.max(2, h * 0.055);
  return `<g transform="translate(${x.toFixed(1)},${y.toFixed(1)})"><rect width="${w}" height="${h}" rx="2.5" fill="${JACKET[jacket] ?? PLAIN}"/><rect x="${inset}" y="${top}" width="${pw}" height="${ph}" rx="1.5" fill="${PLATE}"/><rect x="${(w - slotW) / 2}" y="${((top - slotH) / 2).toFixed(1)}" width="${slotW}" height="${slotH.toFixed(1)}" rx="${(slotH / 2).toFixed(1)}" fill="${PLATE}" opacity="0.8"/>${t}</g>`;
};

// ---- groups (as in src/hero.ts)
const silentIds = new Set(e1?.activity?.P?.zero_variance_bots ?? []);
const clusterOf = new Map((e1?.points ?? []).map((p) => [p.id, Number.isFinite(p.cluster) ? p.cluster : null]));
const groupsOf = (items) => {
  const m = new Map();
  items.forEach((it, i) => {
    const k = it.cluster !== null ? `c${it.cluster}` : `x${i}`;
    if (!m.has(k)) m.set(k, []);
    m.get(k).push(it);
  });
  return [...m.values()];
};
const nItems = (e1?.points ?? []).filter((p) => p.pool === 'N').map((p) => ({ label: p.id.replace(/^N\//, ''), cluster: clusterOf.get(p.id) })).sort((a, b) => a.label.localeCompare(b.label));
const pItems = personas.map((p) => ({ label: p.badge, jacket: p.jacket, cluster: clusterOf.get(`P/${p.id}`) ?? null, silent: silentIds.has(p.id) }));
const ng = groupsOf(nItems).sort((a, b) => b.length - a.length);
const pg = groupsOf(pItems);
const lone = pg.filter((g) => g.length === 1 && !g[0].silent);
const piles = pg.filter((g) => g.length > 1).sort((a, b) => b.length - a.length);
const silent = pg.filter((g) => g.length === 1 && g[0].silent);
const slots = [...lone, ...piles, ...silent];

// ---- geometry
const W = 1200;
const H = 630;
const M = 64;
const COLS = 8; // one more column than the site, so the field is five rows and the stacks fit under the headline
const gap = 72;
const sideW = (W - 2 * M - gap) / 2;
const pitch = sideW / COLS;
const bw = Math.min(64, pitch * 0.84);
const bh = bw * 0.7;
const gapY = bh * 0.45;
const rows = Math.ceil(slots.length / COLS);
const mP = piles.length ? piles[0].length : 1;
const mN = ng.length ? ng[0].length : 1;
const off = Math.max(bh * 0.18, Math.min(bh * 0.36, ((rows - 1) * (bh + gapY)) / Math.max(1, mN - mP)));
const floorY = 538;

let s = `<svg xmlns="http://www.w3.org/2000/svg" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}">
<style>@import url('https://fonts.googleapis.com/css2?family=Schibsted+Grotesk:wght@500;600;700&amp;display=swap'); text{font-family:'Schibsted Grotesk','Helvetica Neue',Arial,sans-serif}</style>
<rect width="${W}" height="${H}" fill="#E4E8EB"/>`;

// headline: one sentence per line when it is the short two-sentence form, otherwise wrapped at ~34 characters
const sentences = copy.headline.match(/[^.]+\.(\s|$)/g)?.map((x) => x.trim()) ?? [copy.headline];
let lines = sentences;
if (!copy.tight || sentences.length !== 2) {
  lines = [];
  let line = '';
  for (const w of copy.headline.split(' ')) {
    if ((line + ' ' + w).trim().length > 34) {
      lines.push(line.trim());
      line = w;
    } else line += ' ' + w;
  }
  lines.push(line.trim());
}
const fs = lines.length <= 2 ? 58 : 48;
lines.forEach((l, i) => {
  s += `<text x="${M}" y="${M + fs * 0.82 + i * fs * 1.06}" font-size="${fs}" font-weight="700" fill="${INK}" letter-spacing="${(-fs * 0.026).toFixed(1)}">${esc(l)}</text>`;
});

// floor
s += `<line x1="${M}" x2="${W - M}" y1="${floorY + 0.5}" y2="${floorY + 0.5}" stroke="${RULE}" stroke-width="1.5"/>`;

// left: plain-prompt stacks
const step = ng.length > 1 ? Math.min((sideW - bw) / (ng.length - 1), bw * 2.3) : 0;
ng.forEach((g, k) => {
  const x = M + k * step;
  for (let j = g.length - 1; j >= 0; j--) s += badge(x, floorY - bh - j * off, bw, bh, j === 0 ? g[0].label : '', null);
  s += `<text x="${x + bw / 2}" y="${floorY + 30}" text-anchor="middle" font-size="22" font-weight="600" fill="${INK}">${g.length} ${g.length === 1 ? 'bot' : 'bots'}</text>`;
});
s += `<text x="${M}" y="${floorY - bh - (mN - 1) * off - 16}" font-size="20" font-weight="600" fill="${INK}">The same request, ${words(nItems.length)} times</text>`;

// right: persona badges, stacks and never-traded bots in the bottom row
const px0 = M + sideW + gap;
const firstRow = slots.length - (rows - 1) * COLS;
const rowTop = (r) => floorY - bh - (rows - 1 - r) * (bh + gapY) - (r < rows - 1 ? (mP - 1) * off : 0);
const silentX = [];
slots.forEach((g, k) => {
  const cell = k < firstRow ? k : k + (COLS - firstRow);
  const c = cell % COLS;
  const r = Math.floor(cell / COLS);
  const x = px0 + c * pitch + (pitch - bw) / 2;
  for (let j = g.length - 1; j >= 0; j--) s += badge(x, rowTop(r) - j * off, bw, bh, g[j].label, g[j].jacket, g[j].silent);
  if (g.length > 1 && r === rows - 1) s += `<text x="${x + bw / 2}" y="${floorY + 26}" text-anchor="middle" font-size="16" fill="${INK2}">${g.length} alike</text>`;
  if (g[0].silent && r === rows - 1) silentX.push(x + bw / 2);
});
if (silentX.length) s += `<text x="${(silentX[0] + silentX[silentX.length - 1]) / 2}" y="${floorY + 26}" text-anchor="middle" font-size="16" fill="${INK2}">never traded</text>`;
s += `<text x="${px0}" y="${rowTop(0) - 16}" font-size="20" font-weight="600" fill="${INK}">${words(pItems.length).replace(/^./, (c) => c.toUpperCase())} requests, ${words(pItems.length)} trader personas</text>`;

const runs = [e1?.run_id, e2?.run_id].filter(Boolean).join(', ');
const by = copy.model ? `Bots written by ${copy.model}${copy.month ? `, ${copy.month}` : ''}. ` : '';
s += `<text x="${M}" y="${H - 26}" font-size="16" fill="${INK2}">In this simulator. ${esc(by)}Data: runs ${esc(runs)}.${origin ? ` ${esc(origin)}` : ''}</text>`;
s += '</svg>\n';
mkdirSync(resolve(root, 'public'), { recursive: true });
writeFileSync(resolve(root, 'public/og.svg'), s);
console.log(`wrote public/og.svg: "${copy.headline}" stacks ${ng.map((g) => g.length).join('/')}; persona stacks ${piles.map((g) => g.length).join('/') || 'none'}, never traded ${silent.length}`);
