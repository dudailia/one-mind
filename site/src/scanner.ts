// "Pick a bot, see its crowd": the v2 crowding scanner (Phase 19, research prototype), route #scanner and
// #scanner/<pool>/<id>. Data: site/data/scanner.json (v2/scripts/aggregate_v2.py, scanner()), about 650 KB, fetched
// only when this route opens. Persona cards (badges) come from personas.json, model names from v2.json / meta.json.
// Every number is read from those files. The explanation's behaviour sentences are printed from the data with bot keys
// shown under their display names; its crowding sentences are replaced by a caption built from the same fields
// (crowding, n_similar, mirror, n_mirror), so the page states each count once (critique v2-1, remove 3).
//
// Crowding (iteration 9, after the lead's change to v2/scan.py): the score counts SAME-SIDE bots only (correlation
// above +0.5). Bots below -0.5 trade against it; they are its counterparties and get a separate mirror score.

import { scaleLinear } from 'd3-scale';
import { badgeSvg, botHref } from './badge';
import { cap1, dataLink, esc, fmt, footDate, mname, notLoadedNote, signed, words, rid } from './copy';
import { didNotLoad, isNum, load, type Meta, type Persona } from './data';
import type { V2Data } from './v2';

interface ScanBot {
  key: string;
  pool: string;
  label?: string;
  summary?: string;
  /** True when the aggregate cut the summary (scanner.json, iteration 11b). */
  summary_truncated?: boolean;
  idle?: string;
  activity_frac?: number;
  passive_share?: number;
  holding_steps?: number;
  exposures?: Record<string, number>;
  crowding?: number;
  n_similar?: number;
  mirror?: number;
  n_mirror?: number;
  neighbours?: { key: string; corr: number }[];
  explanation?: string;
  trace?: number[];
}
interface Scanner {
  run_id?: string;
  built_at?: string | null;
  git_head?: string | null;
  pools?: string[] | null;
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
  v2: V2Data | null;
  byKey: Map<string, ScanBot>;
  ctx: ScannerContext;
  key: string;
  pool: string;
  q: string;
  sort: 'crowd' | 'pool';
  expanded: boolean;
  ro?: ResizeObserver;
} | null = null;

function nav(): string {
  return `<nav class="ex-nav" aria-label="Scanner"><a href="#part-2">Back to part 1</a><a href="#v2">Part 2: uncorrelated, not more resilient</a></nav>`;
}

const idOf = (key: string): string => key.slice(key.indexOf('/') + 1);
const isActive = (b: ScanBot): boolean => !b.idle;
/** "R07_critic" -> "R07 critic": the same recipe naming as the #v2 page. */
const recipeName = (id: string): string => id.replace(/_/g, ' ');
/** Rows shown on a phone before "Show all" (critique v2-1, fix 6: no inner scroll box on touch). */
const PHONE_ROWS = 8;

/** The pool as a reader names it: "persona replication (v1)" -> "Persona replication (part 1)";
 *  "v2 search: R01_persona_active" -> "Part 2 search batch R01 persona active". */
function poolTitle(label: string | undefined, pool: string): string {
  const l = label ?? pool;
  let m = /^v2 search: (.+)$/.exec(l);
  if (m) return `Part 2 search batch ${recipeName(m[1])}`;
  m = /^v2 final: (.+)$/.exec(l);
  // W and W2 share one label (the same recipe), so the pool id names which draw it is (iteration 10).
  if (m) return `Part 2 held-out pool ${pool}${pool === 'W2' ? ', second draw' : ''}, recipe ${recipeName(m[1])}`;
  return cap1(l.replace(/\s*\(v1\)$/, ' (part 1)'));
}
/** Short pool words for a bot's name: "persona replication", "persona, Sonnet". */
const poolShort = (b: ScanBot): string => (b.label ?? b.pool).replace(/\s*\(v1\)$/, '');
const isV2 = (b: ScanBot): boolean => /^v2 /.test(b.label ?? '');

/** Display name, one scheme everywhere (critique v2-1, fix 10). Card-pool bots: badge letters and card id, with the pool
 *  when it is not part 1's persona pool ("SPQ P40 (persona replication)"). Part 2 bots: "R01 persona active, bot 3". */
function displayName(b: ScanBot, withBadge = true): string {
  const id = idOf(b.key);
  const p = personaOf(b);
  if (p) return `${withBadge ? `${p.badge} ` : ''}${id}${b.pool === 'P' ? '' : ` (${poolShort(b)})`}`;
  const m = /^(R\d+_[A-Za-z0-9_]+?)_s(\d+)$/.exec(id);
  if (m) return `${recipeName(m[1])}, bot ${Number(m[2])}`;
  // Held-out pools W and W2 (iteration 10): the bare id ("W03") does not say which pool it is.
  if (/^v2 final/.test(b.label ?? '')) return `${id} (held-out pool ${b.pool})`;
  if (!PART1.has(b.pool) && !isV2(b)) return `${id} (${poolShort(b)})`;
  return id;
}
/** Name markup with a 20 px pit badge for card-pool bots; the letters stay in the text for screen readers. */
function nameHtml(b: ScanBot): string {
  const p = personaOf(b);
  if (!p) return esc(displayName(b));
  return `${badgeSvg(esc(p.badge), p.jacket, 36, true, undefined, b.idle === 'zero_variance')}<span class="visually-hidden">${esc(p.badge)} </span>${esc(displayName(b, false))}`;
}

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
  const [data, v2] = await Promise.all([dataP, load<V2Data>('v2')]);
  const bots = data?.bots ?? [];
  if (!data || !bots.length) {
    el.innerHTML = `${nav()}<div class="ex-body"><h1 tabindex="-1">Pick a bot, see its crowd</h1>${!data && didNotLoad('scanner') ? notLoadedNote('The crowding scanner', 'scanner.json') : '<p class="missing"><strong>Not available yet: the crowding scanner.</strong> This page fills in once the aggregate script writes scanner.json. Nothing here is filled in by hand.</p>'}</div>`;
    state = null;
    return false;
  }
  const byKey = new Map(bots.map((b) => [b.key, b]));
  footDate(v2?.generated_at);
  // Truncated summaries (critique v2-2, fix 8): scanner.json's exact summary_truncated flag; the length check below is
  // only a fallback for an archive built without the flag.
  hasFlag = bots.some((b) => typeof b.summary_truncated === 'boolean');
  const lens = bots.map((b) => (b.summary ?? '').length);
  const maxLen = Math.max(0, ...lens);
  cutLen = maxLen > 0 && lens.filter((n) => n === maxLen).length > 1 ? maxLen : null;
  state = { root: el, data, v2, byKey, ctx, key: '', pool: '', q: '', sort: 'crowd', expanded: false };
  // Default (critique v2-1, fix 8): the most crowded bot written for a persona card, so the first view carries a badge.
  const most = (xs: ScanBot[]): ScanBot | undefined => xs.reduce<ScanBot | undefined>((a, b) => (!a || (b.crowding ?? 0) > (a.crowding ?? 0) ? b : a), undefined);
  const active = bots.filter(isActive);
  const top = most(active.filter((b) => personaOf(b))) ?? most(active) ?? bots[0];
  defaultKey = top.key;
  const k = key && byKey.has(key) ? key : top.key;
  state.key = k;

  const nTapes = data.scan_tapes?.length;
  const nActive = active.length;
  const thr = threshold(bots);
  const t = isNum(thr) ? fmt(thr, 1) : null;
  el.innerHTML = `${nav()}<div class="ex-body scan-page">
    <h1 tabindex="-1">Pick a bot, see its crowd</h1>
    <p class="ex-lede">A research prototype. Every bot in the archive was replayed on the same ${isNum(nTapes) ? `${words(nTapes)} ` : ''}scan tapes in this simulator. Pick one to see its crowd: the bots whose trading moves with it. Its crowding score is the share of all trading by the archive’s ${nActive} active bots that is done by bots on the same side as it${t ? ` (correlation above +${t})` : ''}, from 0 (none) to 100 (all of it). Bots whose trading moves against it${t ? ` (below −${t})` : ''} are its counterparties, not its crowd; they are counted separately, as its mirror score. Measured in this simulator only; it says nothing about real markets.</p>
    <p class="cap scan-archive">${archiveLine(data, v2)}</p>
    <div class="scan-grid">
      <article class="scan-detail" aria-labelledby="scan-h"></article>
      <div class="scan-pick" role="search" aria-labelledby="scan-pick-h">
        <h2 id="scan-pick-h" class="scan-pick-h">Pick another bot</h2>
        <label>Pool<select data-pool>${poolOptions(data)}</select></label>
        <label>Find a bot<input type="search" data-q autocomplete="off" spellcheck="false" placeholder="Id, badge or description"></label>
        <fieldset class="seg" data-g="sort"><legend>Order</legend>
          <label><input type="radio" name="scan-sort" value="crowd" checked><span>Most crowded first</span></label>
          <label><input type="radio" name="scan-sort" value="pool"><span>Archive order</span></label>
        </fieldset>
        <p class="scan-count" aria-live="polite"></p>
        <p class="visually-hidden" id="scan-list-hint">The list is one tab stop: the up and down arrow keys move through it, Home and End jump to its ends, and Enter opens a bot.</p>
        <ul class="scan-list collapsed" aria-describedby="scan-list-hint"></ul>
        <button type="button" class="scan-more" hidden></button>
      </div>
    </div>
    <p class="cap scan-models">${modelsLine(bots, ctx.meta, v2)}</p>
    <p class="cap">From ${dataLink('scanner.json')}, run ${rid(data.run_id ?? 'not recorded')}; scan tapes ${esc(rangeText(data.scan_tapes))}. A research prototype for this simulator: not a test, not pre-registered.</p>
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
  const ul = pick.querySelector<HTMLElement>('.scan-list')!;
  ul.addEventListener('keydown', onListKey);
  pick.querySelector<HTMLButtonElement>('.scan-more')!.addEventListener('click', () => {
    expand();
    const links = visibleLinks();
    links[Math.min(PHONE_ROWS, links.length - 1)]?.focus();
  });
  if (!key) history.replaceState(null, '', `#scanner/${k}`);
  renderList();
  select(k, false);
  return false;
}

let defaultKey = '';

function threshold(bots: ScanBot[]): number | null {
  // The correlation cut is printed in each explanation ("correlation above 0.5"); read it from there.
  for (const b of bots) {
    const m = /correlation above \+?([0-9.]+)/.exec(b.explanation ?? '');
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

/** "R01 to R10" when the recipe numbers are contiguous, else a list. */
function recipeRange(ids: string[]): string {
  const nums = ids.map((r) => /^R(\d+)/.exec(r)?.[1]).map(Number);
  const sorted = [...ids].sort();
  if (ids.length > 2 && nums.every(Number.isFinite)) {
    const ns = [...nums].sort((a, b) => a - b);
    if (ns.every((v, i) => i === 0 || v === ns[i - 1] + 1)) return `${/^R\d+/.exec(sorted[0])![0]} to ${/^R\d+/.exec(sorted[sorted.length - 1])![0]}`;
  }
  return sorted.map((r) => /^R\d+/.exec(r)?.[0] ?? recipeName(r)).join(', ');
}

/** What the archive holds and which run it is (critique v2-1, misleads 5 and 6; lead item 5). */
function archiveLine(d: Scanner, v2: V2Data | null): string {
  const bots = d.bots ?? [];
  const pools = d.pools?.length ? d.pools : [...new Set(bots.map((b) => b.pool))];
  const labelOf = (p: string): string => bots.find((b) => b.pool === p)?.label ?? p;
  const p1 = pools.filter((p) => PART1.has(p));
  const search = pools.filter((p) => /^v2 search/.test(labelOf(p)));
  const fin = pools.filter((p) => /^v2 final/.test(labelOf(p)));
  const rep = pools.filter((p) => !p1.includes(p) && !search.includes(p) && !fin.includes(p));
  const searchIds = search.map((p) => /^v2 search: (.+)$/.exec(labelOf(p))?.[1] ?? p);
  const parts: string[] = [];
  if (p1.length) parts.push(`part 1’s ${words(p1.length)} ${p1.length === 1 ? 'pool' : 'pools'}`);
  if (rep.length) parts.push(`${words(rep.length)} part 1 replication ${rep.length === 1 ? 'pool' : 'pools'}`);
  if (search.length) parts.push(`${words(search.length)} part 2 search ${search.length === 1 ? 'batch' : 'batches'} (${esc(recipeRange(searchIds))})`);
  if (fin.length) parts.push(`the held-out test’s ${words(fin.length)} fresh ${fin.length === 1 ? 'pool' : 'pools'}`);
  const holds = parts.length ? ` It holds ${parts.length > 1 ? `${parts.slice(0, -1).join(', ')} and ${parts[parts.length - 1]}` : parts[0]}, ${bots.length} bots in all.` : '';
  // Search recipes that v2.json has scored but the archive has not scanned.
  const scored = (v2?.search?.recipes ?? []).map((r) => r.recipe).filter((r) => typeof r === 'string');
  const missingR = scored.filter((r) => !searchIds.includes(r));
  const best = [...(v2?.search?.recipes ?? [])].filter((r) => isNum(r.score)).sort((p, q) => q.score! - p.score!)[0]?.recipe;
  const bestMissing = best && missingR.includes(best) ? `, including the search’s current top scorer (${esc(recipeName(best))})` : '';
  const notYet = missingR.length ? ` Not scanned yet: search ${missingR.length === 1 ? 'recipe' : 'recipes'} ${esc(recipeRange(missingR))}${bestMissing}.` : '';
  const finalNote = v2 && !v2.final && !fin.length ? ' The held-out pools do not exist yet.' : '';
  const when = d.built_at
    ? `built ${esc(d.built_at.slice(0, 10))}${d.git_head ? ` at commit ${esc(d.git_head)}` : ''}`
    : 'a provisional archive with no build date or commit recorded';
  return `Archive run ${rid(d.run_id ?? 'not recorded')}, ${when}.${holds}${notYet}${finalNote}`;
}

function modelsLine(bots: ScanBot[], meta: Meta | null, v2: V2Data | null): string {
  const by = meta?.models_by_pool ?? {};
  const one = (v: unknown): string | null => (typeof v === 'string' ? v : Array.isArray(v) && v.length === 1 ? String(v[0]) : null);
  const main = one(by.P) ?? one(meta?.model);
  const month = meta?.generated_month;
  const others = [...new Set(bots.map((b) => b.pool))]
    .map((p) => ({ p, m: one(by[p]) }))
    .filter((x) => x.m && x.m !== main);
  const label = (p: string): string => poolShort(bots.find((b) => b.pool === p) ?? { key: p, pool: p });
  const oth = others.length ? ` The ${others.map((x) => `“${esc(label(x.p))}” pool by ${esc(x.m)}`).join(', the ')}.` : '';
  const v2m = v2Models(v2);
  const v2txt = v2m && v2m !== main ? ` Part 2’s search batches by ${esc(v2m)}${v2?.generated_month ? ` in ${esc(v2.generated_month)}` : ''}.` : '';
  return `${main ? `Bots written by ${mname(main)}${month ? ` in ${esc(month)}` : ''}` : 'Bots written by Claude models'}, except the classic designs, which were written by hand.${oth}${v2txt}`;
}

/** The model(s) v2.json reports for part 2's bots. */
function v2Models(v2: V2Data | null): string | null {
  const r = (v2?.models_reported ?? []).filter((m) => typeof m === 'string' && m);
  if (r.length) return r.join(' and ');
  return v2?.model ?? null;
}

function poolOptions(d: Scanner): string {
  const bots = d.bots ?? [];
  const pools = [...new Set(bots.map((b) => b.pool))];
  const med = d.median_crowding_by_pool ?? {};
  const label = (p: string): string => bots.find((b) => b.pool === p)?.label ?? p;
  const opt = (p: string): string => {
    const n = bots.filter((b) => b.pool === p).length;
    return `<option value="${esc(p)}">${esc(poolTitle(label(p), p))} (${n}${isNum(med[p]) ? `, median crowding ${fmt(med[p], 1)}` : ''})</option>`;
  };
  const g1 = pools.filter((p) => PART1.has(p));
  const g3 = pools.filter((p) => /^v2 search/.test(label(p)));
  const g4 = pools.filter((p) => /^v2 final/.test(label(p)));
  const g2 = pools.filter((p) => !g1.includes(p) && !g3.includes(p) && !g4.includes(p));
  const group = (name: string, ps: string[]): string => (ps.length ? `<optgroup label="${esc(name)}">${ps.map(opt).join('')}</optgroup>` : '');
  return `<option value="">All pools (${bots.length})</option>${group('Part 1 pools', g1)}${group('Part 1 replication pools (exploratory)', g2)}${group('Part 2 search batches', g3)}${group('Part 2 held-out pools', g4)}`;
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
      return `${b.key} ${displayName(b)} ${b.label ?? ''} ${b.summary ?? ''} ${p?.badge ?? ''}`.toLowerCase().includes(q);
    });
  }
  if (sort === 'crowd') list = [...list].sort((a, b) => Number(isActive(b)) - Number(isActive(a)) || (b.crowding ?? 0) - (a.crowding ?? 0));
  const ul = root.querySelector<HTMLElement>('.scan-list')!;
  root.querySelector<HTMLElement>('.scan-count')!.textContent = list.length === 1 ? 'One bot' : list.length ? `${list.length} bots; the number is the crowding score` : 'No bot matches. Clear the search or pick another pool.';
  ul.innerHTML = list
    .map((b) => {
      const right = isActive(b) ? fmt(b.crowding, 1) : 'idle';
      return `<li><a href="#scanner/${esc(b.key)}" tabindex="-1"${b.key === state!.key ? ' aria-current="true"' : ''}><span class="sl-name">${nameHtml(b)}</span><span class="sl-sum">${esc(b.summary ? sum(b) : poolTitle(b.label, b.pool))}</span><span class="sl-c">${esc(right)}</span></a></li>`;
    })
    .join('');
  // A search or a pool filter shows every match; the phone collapse applies to the unfiltered list only.
  const collapse = !state.expanded && !q && list.length > PHONE_ROWS;
  ul.classList.toggle('collapsed', collapse);
  const more = root.querySelector<HTMLButtonElement>('.scan-more')!;
  more.hidden = !collapse;
  more.textContent = `Show all ${list.length} bots`;
  setRoving();
}

/** Roving tabindex (critique v2-1, fix 7): only one list link is in the tab order, the chosen bot's if listed. */
function setRoving(focusEl?: HTMLAnchorElement): void {
  if (!state) return;
  const links = [...state.root.querySelectorAll<HTMLAnchorElement>('.scan-list a')];
  const target = focusEl ?? links.find((a) => a.getAttribute('aria-current') === 'true' && a.offsetParent !== null) ?? visibleLinks()[0];
  links.forEach((a) => a.setAttribute('tabindex', a === target ? '0' : '-1'));
}

function visibleLinks(): HTMLAnchorElement[] {
  if (!state) return [];
  // Rows hidden by the phone collapse have no layout box.
  return [...state.root.querySelectorAll<HTMLAnchorElement>('.scan-list a')].filter((a) => a.getClientRects().length > 0);
}

function expand(): void {
  if (!state) return;
  state.expanded = true;
  state.root.querySelector('.scan-list')?.classList.remove('collapsed');
  const more = state.root.querySelector<HTMLButtonElement>('.scan-more');
  if (more) more.hidden = true;
}

function onListKey(e: KeyboardEvent): void {
  if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key)) return;
  const cur = (e.target as HTMLElement).closest<HTMLAnchorElement>('.scan-list a');
  if (!cur) return;
  e.preventDefault();
  let links = visibleLinks();
  let i = links.indexOf(cur);
  if ((e.key === 'ArrowDown' && i === links.length - 1) || e.key === 'End') {
    const all = state!.root.querySelectorAll('.scan-list a').length;
    if (all > links.length) {
      expand();
      links = visibleLinks();
    }
  }
  if (e.key === 'ArrowDown') i = Math.min(links.length - 1, i + 1);
  else if (e.key === 'ArrowUp') i = Math.max(0, i - 1);
  else if (e.key === 'Home') i = 0;
  else i = links.length - 1;
  const next = links[i];
  if (!next) return;
  setRoving(next);
  next.focus();
}

function select(key: string, fromLink: boolean): void {
  if (!state) return;
  state.key = key;
  const b = state.byKey.get(key);
  const art = state.root.querySelector<HTMLElement>('.scan-detail')!;
  state.root.querySelectorAll('.scan-list a[aria-current]').forEach((a) => a.removeAttribute('aria-current'));
  const cur = [...state.root.querySelectorAll<HTMLAnchorElement>('.scan-list a')].find((a) => a.getAttribute('href') === `#scanner/${key}`);
  cur?.setAttribute('aria-current', 'true');
  setRoving();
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
  // Part 2 bots: the model v2.json reports for its generation calls.
  const v2 = state?.v2 ?? null;
  const v2m = v2Models(v2);
  if (isV2(b) && v2m) return `Written by ${esc(v2m)}${v2?.generated_month ? ` in ${esc(v2.generated_month)}` : ''}.`;
  return '';
}

/** Keys inside a data sentence shown under their display names ("R02_plain_active/R02_plain_active_s11" ->
 *  "R02 plain active, bot 11"). Only the names change; every number stays as written by the aggregate. */
function withNames(text: string): string {
  return text.replace(/[A-Za-z0-9_]+\/[A-Za-z0-9_]+/g, (k) => {
    const o = state?.byKey.get(k);
    if (!o) return k;
    // Inside a sentence the pool is named in words, not in a second pair of brackets.
    const n = displayName(o);
    return n.endsWith(')') ? n.replace(/ \((.+)\)$/, ' from the $1 pool') : n;
  });
}

let cutLen: number | null = null;
let hasFlag = false;
/** A bot's summary as stored, with "…" when the aggregate cut it. */
const sum = (b: ScanBot): string => {
  const t = b.summary ?? '';
  const cut = hasFlag ? b.summary_truncated === true : cutLen !== null && t.length >= cutLen;
  return cut ? `${t.trimEnd()}…` : t;
};

const sideWord = (c: number): string => (c >= 0 ? 'trades with it' : 'trades against it');

function detailHtml(b: ScanBot): string {
  const p = personaOf(b);
  const badge = p ? badgeSvg(esc(p.badge), p.jacket, 64, true, undefined, b.idle === 'zero_variance') : '';
  let summary = '';
  if (b.summary) {
    if (p) summary = `Written for the persona card “${esc(sum(b))}”.`;
    else if (isV2(b)) summary = `Its own one-line description: “${esc(sum(b))}”`;
    else summary = esc(sum(b));
  } else if (b.pool === 'N' || /plain/i.test(b.label ?? '')) summary = 'Written from a plain request with no persona; it carries no description.';
  const page = PART1.has(b.pool) ? ` <a href="${botHref(b.key)}">Open its page in the bot explorer</a>.` : '';
  const active = isActive(b);
  const nb = (b.neighbours ?? []).filter((n) => state!.byKey.has(n.key));
  // The explanation's behaviour sentences; its crowding sentences become the caption under the rug.
  const expl = withNames((b.explanation ?? '').split(/\s*Crowding score\b/)[0]);
  // The same persona card written in another session (critique v2-1, fix 8: "the scanner's best story").
  let sameCard = '';
  if (p) {
    const hits = nb.map((n, i) => ({ n, i, o: state!.byKey.get(n.key)! })).filter(({ o }) => o.key !== b.key && personaOf(o)?.id === p.id);
    if (hits.length) {
      const one = (h: (typeof hits)[number]): string => `neighbour ${h.i + 1} (${esc(poolShort(h.o))} pool, correlation ${esc(signed(h.n.corr, 2))})`;
      const list = hits.length === 1 ? one(hits[0]) : `${hits.slice(0, -1).map(one).join(', ')} and ${one(hits[hits.length - 1])}`;
      sameCard = `<p class="scan-same">Its own persona card, written again in ${hits.length === 1 ? 'another session' : 'other sessions'}, is ${list}.</p>`;
    }
  }
  const isDefault = b.key === defaultKey;
  return `${isDefault ? `<p class="cap scan-default">Opened on the most crowded bot written for a persona card.</p>` : ''}<div class="scan-head">${badge}<div><h2 id="scan-h" tabindex="-1">${esc(displayName(b))}</h2><p class="ex-meta">${esc(poolTitle(b.label, b.pool))}. ${writtenBy(b)}</p></div></div>
    ${summary ? `<p class="scan-sum">${summary}${page}</p>` : page ? `<p class="scan-sum">${page.trim()}</p>` : ''}
    <p class="scan-expl">${esc(expl)}</p>
    ${sameCard}
    ${active ? `<figure class="scan-fig"><div class="scan-crowd"></div><figcaption class="cap scan-crowd-cap"></figcaption></figure>` : `<p class="missing"><strong>Not scored as an active strategy (${esc(IDLE[b.idle ?? ''] ?? b.idle ?? '')}).</strong> Idle bots get no crowding score and no neighbours.</p>`}
    ${active && nb.length ? `<h3 class="scan-h3">The ${nb.length === 1 ? 'bot' : `${words(nb.length)} bots`} most tied to it, with it or against it</h3><p class="cap scan-nb-cap">Ranked by the size of the correlation of their trading with this bot’s, either sign. Each panel: this bot’s position (ink) and the other bot’s (blue) over the first scan tape, in shares, on one scale. One tape only; the correlation uses all scan tapes.</p><ul class="scan-nb">${nb
      .map((n) => {
        const o = state!.byKey.get(n.key)!;
        const own = p && o.key !== b.key && personaOf(o)?.id === p.id ? '; its own persona card' : '';
        return `<li><div class="nb-trace" data-k="${esc(n.key)}"></div><div class="nb-text"><a href="#scanner/${esc(n.key)}">${nameHtml(o)}</a> <span class="nb-c${n.corr < 0 ? ' neg' : ''}">correlation ${esc(signed(n.corr, 2))}, ${sideWord(n.corr)}${own}</span><span class="nb-l">${esc(poolTitle(o.label, o.pool))}${o.summary ? `: ${esc(sum(o))}` : ''}</span></div></li>`;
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
  const nZero = all.filter((c) => c === 0).length;
  const thr = threshold(state!.data.bots ?? []);
  const t = isNum(thr) ? fmt(thr, 1) : null;
  let s = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="${esc(`Crowding score ${fmt(v, 1)} against ${all.length} active bots, from 0 to ${fmt(max, 1)}; ${nZero} bots score 0.`)}">`;
  for (const c of all) s += `<line class="rug" x1="${x(c)}" x2="${x(c)}" y1="14" y2="34"/>`;
  // The pile at zero would be one hairline (critique v2-1, fix 10): a heavier tick and its count.
  if (nZero > 1) s += `<line class="rug-zero" x1="${x(0)}" x2="${x(0)}" y1="14" y2="34"/><text class="zero-n" x="${x(0) + 5}" y="11">${nZero} at 0</text>`;
  s += `<line class="rug-me" x1="${x(v)}" x2="${x(v)}" y1="6" y2="40"/>`;
  s += `<line class="axis" x1="${m.l}" x2="${W - m.r}" y1="40" y2="40"/>`;
  for (const tk of x.ticks(5)) s += `<text x="${x(tk)}" y="54" text-anchor="${x(tk) < 16 ? 'start' : x(tk) > W - 16 ? 'end' : 'middle'}">${fmt(tk, 0)}</text>`;
  host.innerHTML = `${s}</svg>`;
  const domTop = x.domain()[1];
  const ns = b.n_similar;
  const nm = b.n_mirror;
  const same = isNum(ns) ? `${ns === 0 ? 'no active bot trades' : ns === 1 ? 'one active bot trades' : `${ns} active bots trade`} on the same side as it${t ? ` (correlation above +${t})` : ''}, weighted by how much they trade` : 'the count of same-side bots is not in the data';
  const mirror = isNum(nm)
    ? nm === 0
      ? ` None trades against it${t ? ` (below −${t})` : ''}.`
      : ` ${nm === 1 ? 'One trades' : `${nm} trade`} against it${t ? ` (below −${t})` : ''}: mirror score ${fmt(b.mirror, 1)} of 100, not counted as crowd.`
    : '';
  const rank = below >= others ? 'No other active bot in the archive scores higher.' : below === 0 ? `None of the other ${others} active bots scores lower.` : `${below} of the other ${others} active bots score lower.`;
  cap.innerHTML = `Crowding score ${fmt(v, 1)} of 100: ${same}.${mirror} ${rank} Faint ticks: every active bot; ink tick: this one; ${nZero} of the ${all.length} active bots score exactly 0. The scale stops at ${fmt(domTop, 0)} because no bot scores higher.`;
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
    const ob = host.dataset.k ? state!.byKey.get(host.dataset.k) : undefined;
    const who = ob ? ` and ${displayName(ob)}` : '';
    let s = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="${esc(`Position over the first scan tape: ${displayName(b)}${who}.`)}">`;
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
  // End labels anchored inward, so "−0.8" keeps its minus sign at the left edge (critique v2-1, fix 6).
  const [lo, hi] = x.domain();
  for (const t of [lo, 0, hi]) s += `<text x="${x(t)}" y="${H - 4}" text-anchor="${t === lo ? 'start' : t === hi ? 'end' : 'middle'}">${esc(t === 0 ? '0' : signed(t, 1))}</text>`;
  host.innerHTML = `${s}</svg>`;
}
