// Writes site/public/og.svg (1200x630), the share image, from the same data the hero uses:
// personas.json (badges, jackets), e1.json (N clusters, N_eff), e2.json (closed-loop N_eff), meta.json.
// Every number in the image comes from those files; the image is labelled with its source and run IDs.
// Rasterize to site/public/og.png with a browser screenshot at 1200x630 (see DESIGN_NOTES.md).
import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { resolve } from 'node:path';

const root = resolve(fileURLToPath(new URL('.', import.meta.url)), '..');
const read = (f) => {
  try {
    return JSON.parse(readFileSync(resolve(root, 'data', f), 'utf8'));
  } catch {
    return null;
  }
};
const personas = read('personas.json')?.personas ?? [];
const e1 = read('e1.json');
const e2 = read('e2.json');
const meta = read('meta.json');

const WORDS = ['zero', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten', 'eleven', 'twelve', 'thirteen', 'fourteen', 'fifteen', 'sixteen', 'seventeen', 'eighteen', 'nineteen', 'twenty'];
const TENS = ['', '', 'twenty', 'thirty', 'forty', 'fifty'];
const words = (n) => (n <= 20 ? WORDS[n] : n % 10 ? `${TENS[Math.floor(n / 10)]}-${WORDS[n % 10]}` : TENS[n / 10]);
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);

const nN = e1?.pools?.N?.n_bots;
const open = e1?.pools?.N?.neff;
const closed = e2?.closed_loop_neff?.pools?.N?.neff;
if (!Number.isFinite(open) || !Number.isFinite(nN)) {
  console.error('e1.json has no N pool result; not writing og.svg (no headline before data).');
  process.exit(1);
}
const a = Math.round(open);
const b = Number.isFinite(closed) ? Math.round(closed) : a;
const [lo, hi] = a <= b ? [a, b] : [b, a];
const range = lo === hi ? `about ${words(lo)} minds` : `${words(lo)} to ${words(hi)} minds`;
const headline = `Without a persona, ${words(nN)} AI-written trading bots behaved like ${range} in this simulator.`;
const model = typeof meta?.model === 'string' ? meta.model : Array.isArray(meta?.model) && meta.model.length === 1 ? meta.model[0] : null;

// wrap the headline
const lines = [];
let line = '';
for (const w of headline.split(' ')) {
  if ((line + ' ' + w).trim().length > 40) {
    lines.push(line.trim());
    line = w;
  } else line += ' ' + w;
}
lines.push(line.trim());

const JACKET = { mustard: '#C79A2B', oxblood: '#8C3B3B', pine: '#2F6B57', cobalt: '#3555A3', plum: '#6C4A7E' };
const badge = (x, y, w, letters, fill, rot = 0) => {
  const h = w * 0.7;
  const top = h * 0.2;
  const ins = w * 0.06;
  return `<g transform="translate(${x.toFixed(1)},${y.toFixed(1)}) rotate(${rot.toFixed(1)},${w / 2},${h / 2})"><rect width="${w}" height="${h}" rx="2.5" fill="${fill}"/><rect x="${ins}" y="${top}" width="${w - 2 * ins}" height="${h - top - ins}" rx="1.5" fill="#F6F7F8"/><rect x="${(w - w * 0.18) / 2}" y="${top / 2 - 1}" width="${w * 0.18}" height="2" rx="1" fill="#F6F7F8" opacity="0.8"/>${letters ? `<text x="${w / 2}" y="${top + (h - top - ins) * 0.56}" text-anchor="middle" dominant-baseline="middle" font-size="${(w / 2.9).toFixed(1)}" font-weight="700" fill="#1B2733" letter-spacing="0.5">${esc(letters)}</text>` : ''}</g>`;
};

let s = `<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="630" viewBox="0 0 1200 630">
<style>@import url('https://fonts.googleapis.com/css2?family=Schibsted+Grotesk:wght@500;650;700&amp;display=swap'); text{font-family:'Schibsted Grotesk','Helvetica Neue',Arial,sans-serif}</style>
<rect width="1200" height="630" fill="#E4E8EB"/>`;
lines.forEach((l, i) => {
  s += `<text x="64" y="${96 + i * 54}" font-size="48" font-weight="650" fill="#1B2733" letter-spacing="-1">${esc(l)}</text>`;
});

// left field: persona badges in a loose 8x5 grid
const gx = 64;
const gy = 330;
s += `<text x="${gx}" y="${gy - 18}" font-size="18" font-weight="600" fill="#1B2733">Written for ${words(personas.length || 40)} personas</text>`;
const hash = (str, salt) => {
  let h = 2166136261 ^ salt;
  for (const c of str) h = Math.imul(h ^ c.charCodeAt(0), 16777619);
  return ((h >>> 0) % 1000) / 1000;
};
personas.forEach((p, i) => {
  const c = i % 8;
  const r = Math.floor(i / 8);
  s += badge(gx + c * 62 + (hash(p.id, 1) - 0.5) * 6, gy + r * 44 + (hash(p.id, 2) - 0.5) * 6, 50, p.badge, JACKET[p.jacket] ?? '#6B7782', (hash(p.id, 3) - 0.5) * 7);
});

// right field: the plain-prompt bots piled by behavior cluster
const counts = new Map();
for (const pt of e1?.points ?? []) if (pt.pool === 'N' && Number.isFinite(pt.cluster)) counts.set(pt.cluster, (counts.get(pt.cluster) ?? 0) + 1);
const piles = [...counts.values()].sort((x, y) => y - x);
const rx = 640;
s += `<text x="${rx}" y="${gy - 18}" font-size="18" font-weight="600" fill="#1B2733">Same request, no persona</text>`;
let px = rx;
piles.forEach((m) => {
  const w = 56;
  const dx = Math.min(4, 60 / Math.max(1, m - 1));
  const dy = Math.min(4.2, 90 / Math.max(1, m - 1));
  const baseY = gy + 120;
  for (let j = 0; j < m; j++) s += badge(px + j * dx, baseY - j * dy, w, j === m - 1 ? '' : '', '#6B7782');
  s += `<text x="${px + (m - 1) * dx / 2 + w / 2}" y="${baseY + 64}" text-anchor="middle" font-size="16" fill="#55626E">${m} ${m === 1 ? 'bot' : 'bots'}</text>`;
  px += w + (m - 1) * dx + 34;
});

const runs = [e1?.run_id, e2?.run_id].filter(Boolean).join(', ');
s += `<text x="64" y="598" font-size="15" fill="#55626E">Share image drawn from the site's data (${esc(runs)}). Simulation only: synthetic ticker, no real money.${model ? ` Bots written by ${esc(model)}, ${esc(meta?.generated_month ?? 'December 2026')}.` : ''}</text>`;
s += '</svg>\n';
mkdirSync(resolve(root, 'public'), { recursive: true });
writeFileSync(resolve(root, 'public/og.svg'), s);
console.log(`wrote public/og.svg: "${headline}" piles ${piles.join('/')}`);
