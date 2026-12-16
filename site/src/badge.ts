// The pit badge: a jacket-colored field with a light plastic plate and a punched clip slot.
// Badges are drawn as SVG. Letters are always ink on the light plate (contrast ~15:1).

import type { Jacket } from './data';

export const JACKETS: Jacket[] = ['mustard', 'oxblood', 'pine', 'cobalt', 'plum'];
export const jacketVar = (j: string | undefined): string =>
  JACKETS.includes(j as Jacket) ? `var(--${j})` : 'var(--plain)';

/** Dashed frame of a never-traded badge: a per-mode frame tint of the jacket that keeps 3:1 against the
 *  page ground (iteration 5; plum, oxblood, pine and cobalt were about 2.1-2.5:1 on Night, mustard 2.1:1 on Fog). */
const frameVar = (j: string | undefined): string => (JACKETS.includes(j as Jacket) ? `var(--${j}-frame)` : 'var(--plain)');

/** Inner SVG markup for a badge of size w x h with its top-left at (0, 0).
 *  silent = a persona bot that never traded: the jacket colour stays on a dashed frame, the plate is hollow. */
export function badgeMarkup(letters: string, jacket: string | undefined, w: number, h: number, valid = true, silent = false): string {
  const inset = Math.max(3, w * 0.06);
  const top = Math.max(6, h * 0.2);
  const pw = w - inset * 2;
  const ph = h - top - inset;
  const slotW = Math.max(6, w * 0.18);
  const slotH = Math.max(2, h * 0.055);
  const fs = Math.min(ph * 0.62, pw / 2.45);
  const fill = valid ? jacketVar(jacket) : 'var(--rule-soft)';
  const dash = valid ? '' : ` stroke="var(--rule)" stroke-dasharray="3 2" stroke-width="1"`;
  if (silent) {
    const sw = Math.max(1.5, w * 0.035);
    return `
    <rect class="focus-ring" x="-3.5" y="-3.5" width="${w + 7}" height="${h + 7}" rx="4"></rect>
    <rect x="${sw / 2}" y="${sw / 2}" width="${w - sw}" height="${h - sw}" rx="2.5" fill="var(--ground)" stroke="${frameVar(jacket)}" stroke-width="${sw.toFixed(1)}" stroke-dasharray="${(w * 0.09).toFixed(1)} ${(w * 0.06).toFixed(1)}"></rect>
    <text class="letters" x="${w / 2}" y="${top + ph * 0.56}" text-anchor="middle" dominant-baseline="middle" font-size="${fs.toFixed(1)}">${letters}</text>`;
  }
  return `
    <rect class="focus-ring" x="-3.5" y="-3.5" width="${w + 7}" height="${h + 7}" rx="4"></rect>
    <rect x="0" y="0" width="${w}" height="${h}" rx="2.5" fill="${fill}"${dash}></rect>
    <rect x="${inset}" y="${top}" width="${pw}" height="${ph}" rx="1.5" fill="var(--plate)"></rect>
    <rect x="${(w - slotW) / 2}" y="${(top - slotH) / 2}" width="${slotW}" height="${slotH}" rx="${slotH / 2}" fill="var(--plate)" opacity="0.8"></rect>
    <text class="letters" x="${w / 2}" y="${top + ph * 0.56}" text-anchor="middle" dominant-baseline="middle" font-size="${fs.toFixed(1)}">${letters}</text>`;
}

/** Standalone <svg> badge. */
export function badgeSvg(letters: string, jacket: string | undefined, w: number, valid = true, label?: string, silent = false): string {
  const h = Math.round(w * 0.7);
  const aria = label ? `role="img" aria-label="${label}"` : 'aria-hidden="true"';
  return `<svg class="badge-solo${valid ? '' : ' invalid'}" width="${w}" height="${h}" viewBox="-4 -4 ${w + 8} ${h + 8}" ${aria}><g class="badge${valid ? '' : ' invalid'}${silent ? ' silent' : ''}">${badgeMarkup(letters, jacket, w, h, valid, silent)}</g></svg>`;
}

/** Route of a bot's page in the explorer ("P/P40" -> "#bot/P/P40"). */
export const botHref = (key: string): string => `#bot/${key}`;
export const compareHref = (a: string, b: string): string => `#compare/${a}/${b}`;

/** Deterministic 0..1 hash of a string (for the loose grid's small offsets). */
export function hash01(s: string, salt = 0): number {
  let h = 2166136261 ^ salt;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return ((h >>> 0) % 10000) / 10000;
}
