// Bot explorer (Phase 8): one page per bot, an index of every badge, and a compare view.
// Routes: #bots, #bot/P/P07, #compare/P/P25/P/P33. Loaded on demand (dynamic import from main.ts).
// Data: explorer.json (scripts/explorer_data.py, descriptive), bots.json (raw code and prompts),
// personas.json (cards), e1.json (zero-variance bots, correlation matrix of persona bots).
// Nothing here is a hard-coded result: every number is read from those files.

import { scaleLinear } from 'd3-scale';
import { badgeSvg, botHref, compareHref } from './badge';
import { dataLink, esc, fmt, notLoadedNote, pct, signed, words, rid } from './copy';
import { didNotLoad, isCI, isNum, load, type Bots, type E1, type E2, type E3, type Explorer, type ExplorerBot, type Meta, type Persona } from './data';

export type Route = { kind: 'bots' } | { kind: 'bot'; key: string } | { kind: 'compare'; a: string; b: string };
export interface ExplorerContext {
  personas: Persona[];
  e1: E1 | null;
  e2: E2 | null;
  e3: E3 | null;
  meta: Meta | null;
}

const POOL_TITLE: Record<string, string> = {
  P: 'Written for a persona card',
  N: 'Plain prompt, no persona',
  C: 'Classic designs, written by hand',
};
const POOLS = ['P', 'N', 'C'] as const;

let dataP: Promise<[Explorer | null, Bots | null]> | null = null;
const loadData = (): Promise<[Explorer | null, Bots | null]> => (dataP ??= Promise.all([load<Explorer>('explorer'), load<Bots>('bots')]));

interface Who {
  key: string;
  pool: string;
  id: string;
  badge: string;
  jacket?: string;
  persona?: Persona;
  title: string;
  silent: boolean;
}

export async function renderExplorer(el: HTMLElement, route: Route, ctx: ExplorerContext): Promise<void> {
  el.innerHTML = `${nav(route)}<p class="missing loading">Loading the bot data.</p>`;
  const [ex, bots] = await loadData();
  mids = ex?.fingerprint?.mids;
  crashMeta = ex?.crash;
  const personas = new Map(ctx.personas.map((p) => [p.id, p]));
  const keys = ex ? Object.keys(ex.bots) : bots ? Object.keys(bots.bots) : [];
  // Plain words for the measurement interval (sprint r1: no "bins" in user-facing copy).
  const stretch = isNum(ctx.e1?.bin_size) ? `${words(ctx.e1!.bin_size)}-step stretch` : 'fixed-length stretch';

  const who = (key: string): Who => {
    const [pool, id] = key.split('/');
    const p = pool === 'P' ? personas.get(id) : undefined;
    const b = bots?.bots?.[key];
    const eb = ex?.bots?.[key];
    const silentList = ctx.e1?.activity?.[pool as 'P']?.zero_variance_bots ?? [];
    const silent = eb ? eb.nearest === null || eb.nearest === undefined : silentList.includes(id);
    let title = POOL_TITLE[pool] ?? key;
    if (p) title = p.archetype ?? id;
    else if (pool === 'C') title = classicTitle(b?.code) ?? `Classic design ${b?.family ?? ''}`.trim();
    else if (pool === 'N') title = 'Written from the same request, with no persona';
    return { key, pool, id, badge: p?.badge ?? b?.badge ?? id, jacket: p?.jacket, persona: p, title, silent };
  };
  const badge = (w: Who, size: number): string => badgeSvg(esc(w.badge), w.jacket, size, true, undefined, w.silent && w.pool === 'P');

  document.title = 'ONE MIND: bot explorer';
  if (!ex && !bots) {
    el.innerHTML = `${nav(route)}<div class="ex-body"><h1 tabindex="-1">The bot explorer</h1>${didNotLoad('explorer') && didNotLoad('bots') ? notLoadedNote('The bot data', 'explorer.json') : '<p class="missing"><strong>Not available yet: the bot data.</strong> This view fills in once scripts/explorer_data.py writes site/data/explorer.json and the aggregate writes site/data/bots.json.</p>'}</div>`;
    return;
  }

  if (route.kind === 'bots') return renderIndex();
  if (route.kind === 'bot') return renderBot(route.key);
  return renderCompare(route.a, route.b);

  // ------------------------------------------------------------ index
  function renderIndex(): void {
    const groups = POOLS.map((pool) => {
      const ks = keys.filter((k) => k.startsWith(`${pool}/`));
      if (!ks.length) return '';
      return `<section class="ex-group" aria-labelledby="g-${pool}"><h2 id="g-${pool}">${POOL_TITLE[pool]} <span class="count">(${ks.length})</span></h2>
        <ul class="ex-index">${ks
          .map((k) => {
            const w = who(k);
            // Classic designs show their id under the badge; their name is that visible id plus hidden text, not an
            // aria-label that leaves the visible text out (axe label-content-name-mismatch, sprint r3).
            if (pool === 'C')
              return `<li><a href="${botHref(k)}" title="${esc(w.title)}">${badge(w, 52)}<span class="ex-id">${esc(w.id)}</span><span class="visually-hidden">${w.badge !== w.id ? ` (${esc(w.badge)})` : ''}: ${esc(w.title)}</span></a></li>`;
            return `<li><a href="${botHref(k)}" title="${esc(w.title)}" aria-label="${esc(w.badge)}${w.badge !== w.id ? ` (${esc(w.id)})` : ''}: ${esc(w.title)}">${badge(w, 52)}</a></li>`;
          })
          .join('')}</ul></section>`;
    }).join('');
    const nSilent = keys.filter((k) => who(k).silent && k.startsWith('P/')).length;
    const [da, db] = defaultPair();
    el.innerHTML = `${nav(route)}<div class="ex-body">
      <h1 tabindex="-1">All ${words(keys.length)} bots</h1>
      <p class="ex-lede">Each badge opens one bot: its card, its raw code, how it traded on the test tapes, its nearest twin and what it did in the sell shock. Grey badges have no persona${nSilent ? '; dashed badges never traded' : ''}. Descriptive, in this simulator only.</p>
      ${pickForm(da, db, 'Find two bots that trade alike, or any two', 'Compare these two')}
      ${groups}
      <p class="cap">${sourcesLine()}</p></div>`;
    wirePick();
  }

  // ------------------------------------------------------------ one bot
  function renderBot(key: string): void {
    const w = who(key);
    const eb = ex?.bots?.[key];
    const bot = bots?.bots?.[key];
    if (!eb && !bot) {
      el.innerHTML = `${nav(route)}<div class="ex-body"><h1 tabindex="-1">No bot called ${esc(key)}</h1><p><a href="#bots">See all bots</a>.</p></div>`;
      return;
    }
    document.title = `ONE MIND: ${w.badge}${w.badge !== w.id ? ` (${w.id})` : ''}`;
    const same = keys.filter((k) => k.startsWith(`${w.pool}/`));
    const i = same.indexOf(key);
    const prev = i > 0 ? same[i - 1] : null;
    const next = i >= 0 && i < same.length - 1 ? same[i + 1] : null;

    const card = w.persona
      ? personaCard(w.persona)
      : w.pool === 'N'
        ? `<p class="plain-note">${esc(w.id)} came from the same instruction as the persona bots, with the persona card left out. Its badge is grey because there is no trader behind it.</p>`
        : `<p class="plain-note">${esc(w.id)} is ${classicSettings(key)} It was written by hand for the comparison pool, not by a model.</p>`;

    const activity = eb ? behaviorSentence(eb, w) : '';
    const twinsHtml = eb ? twinLines(eb, w) : '';
    const crash = eb?.crash ? `${crashSentence(eb)}${h3Role(key)}` : '';
    const code = bot?.code;
    const lines = code ? code.split('\n').length : 0;

    el.innerHTML = `${nav(route, key)}<article class="ex-body ex-bot">
      <header class="ex-head">${badge(w, 92)}<div><h1 tabindex="-1">${esc(w.badge)}${w.badge !== w.id ? ` <span class="ex-h-id">${esc(w.id)}</span>` : ''}</h1><p class="ex-sub">${esc(w.title)}${w.persona?.era ? `, ${esc(w.persona.era)}` : ''}</p></div></header>
      <div class="ex-grid">
        <div class="ex-card">${card}</div>
        <div class="ex-behav">
          <h2>How it traded on the test tapes</h2>
          ${eb ? `<p>${activity}</p><div class="fp" data-fp></div><p class="cap">${fpCaption()}</p>` : missingBit('Its behavior', 'explorer.json')}
          <h2>Nearest twin</h2>
          ${eb ? twinsHtml : missingBit('Its nearest twin', 'explorer.json')}
          <h2>In the sell shock</h2>
          ${eb?.crash ? `${crash ? `<p>${crash}</p>` : ''}<div class="fp" data-crash></div><p class="cap">${crashCaption()}</p>` : missingBit('What it did in the sell shock', 'explorer.json')}
        </div>
      </div>
      <h2>The code it wrote, unedited</h2>
      ${code ? `<p class="ex-meta">${lines} lines, exactly as ${w.pool === 'C' ? 'written' : 'the model returned it'}.</p><pre class="code numbered tall" tabindex="0" aria-label="Raw code for ${esc(w.badge)}"><code>${codeLines(code)}</code></pre>` : missingBit('The raw code', 'bots.json')}
      ${bot?.prompt ? `<details class="ex-prompt"><summary>Show the full prompt it was given</summary><pre class="code wrap"><code>${esc(bot.prompt)}</code></pre></details>` : ''}
      <nav class="ex-pn" aria-label="Other bots in this pool">${prev ? `<a href="${botHref(prev)}">Previous: ${esc(who(prev).badge)}</a>` : '<span></span>'}${next ? `<a href="${botHref(next)}">Next: ${esc(who(next).badge)}</a>` : ''}</nav>
      <p class="cap">${sourcesLine()}</p>
    </article>`;

    const fpEl = el.querySelector<HTMLElement>('[data-fp]');
    const crEl = el.querySelector<HTMLElement>('[data-crash]');
    const draw = (): void => {
      if (fpEl && eb?.fingerprint) fpEl.innerHTML = fingerprintSvg(fpEl.clientWidth, [{ v: eb.fingerprint, cls: 'a' }]);
      if (crEl && eb?.crash?.positions) crEl.innerHTML = crashSvg(crEl.clientWidth, [{ v: eb.crash.positions, cls: 'a' }]);
    };
    draw();
    observe(el, draw);
  }

  // ------------------------------------------------------------ compare
  function renderCompare(a0: string, b0: string): void {
    let [a, b] = [a0, b0];
    if (!keys.includes(a) || !keys.includes(b)) [a, b] = defaultPair();
    const A = who(a);
    const B = who(b);
    const ea = ex?.bots?.[a];
    const eb = ex?.bots?.[b];
    document.title = `ONE MIND: ${A.badge} and ${B.badge}`;
    const corr = pairCorr(a, b, ea, eb);
    const ca = bots?.bots?.[a]?.code;
    const cb = bots?.bots?.[b]?.code;
    let codeHtml = missingBit('The raw code', 'bots.json');
    if (ca && cb) {
      const la = ca.split('\n');
      const lb = cb.split('\n');
      const [ma, mb] = lineDiff(la, lb);
      const shared = ma.filter(Boolean).length;
      codeHtml = `<p class="ex-meta">A plain line diff: ${shared} of ${A.badge}’s ${la.length} lines also appear, in order, in ${B.badge}’s ${lb.length}. Lines found in only one of the two are shaded.</p>
        <div class="cmp-code">
          <div><h3>${badge(A, 34)} ${esc(A.badge)}</h3><pre class="code numbered tall" tabindex="0" aria-label="Raw code for ${esc(A.badge)}"><code>${codeLines(ca, ma)}</code></pre></div>
          <div><h3>${badge(B, 34)} ${esc(B.badge)}</h3><pre class="code numbered tall" tabindex="0" aria-label="Raw code for ${esc(B.badge)}"><code>${codeLines(cb, mb)}</code></pre></div>
        </div>`;
    }
    el.innerHTML = `${nav(route)}<article class="ex-body ex-cmp">
      <h1 tabindex="-1">Compare two bots</h1>
      ${pickForm(a, b, 'Pick any two bots', 'Compare')}
      <div class="cmp-who">
        <a href="${botHref(a)}" class="cmp-one">${badge(A, 56)}<span><b>${esc(A.badge)}</b> ${esc(A.title)}</span></a>
        <a href="${botHref(b)}" class="cmp-one">${badge(B, 56)}<span><b>${esc(B.badge)}</b> ${esc(B.title)}</span></a>
      </div>
      <p class="cmp-corr">${corr}</p>
      <h2>Position on the test tapes</h2>
      ${ea?.fingerprint && eb?.fingerprint ? `${legend(A, B)}<div class="fp" data-fp></div><p class="cap">${fpCaption()} Where the two lines overlap, ${esc(B.badge)}’s is drawn on top.</p>` : missingBit('The fingerprints', 'explorer.json')}
      <h2>In the sell shock</h2>
      ${ea?.crash?.positions && eb?.crash?.positions ? `${legend(A, B)}<div class="fp" data-crash></div><p class="cap">${crashCaption()}</p>` : missingBit('The sell-shock positions', 'explorer.json')}
      <h2>Code</h2>
      ${codeHtml}
      <p class="cap">${sourcesLine()}</p>
    </article>`;
    wirePick();
    const fpEl = el.querySelector<HTMLElement>('[data-fp]');
    const crEl = el.querySelector<HTMLElement>('[data-crash]');
    const draw = (): void => {
      if (fpEl && ea?.fingerprint && eb?.fingerprint)
        fpEl.innerHTML = fingerprintSvg(fpEl.clientWidth, [
          { v: ea.fingerprint, cls: 'a' },
          { v: eb.fingerprint, cls: 'b' },
        ]);
      if (crEl && ea?.crash?.positions && eb?.crash?.positions)
        crEl.innerHTML = crashSvg(crEl.clientWidth, [
          { v: ea.crash.positions, cls: 'a' },
          { v: eb.crash.positions, cls: 'b' },
        ]);
    };
    draw();
    observe(el, draw);
  }

  // ------------------------------------------------------------ pieces
  function personaCard(p: Persona): string {
    const rows: [string, string | undefined][] = [
      ['Venue', p.venue],
      ['Horizon', p.horizon],
      ['Risk', p.risk_appetite],
      ['Beliefs', p.beliefs],
    ];
    return `<dl>${rows
      .filter(([, v]) => v)
      .map(([k, v]) => `<dt>${k}</dt><dd>${esc(v)}</dd>`)
      .join('')}</dl>${p.voice ? `<blockquote>“${esc(p.voice)}”</blockquote>` : ''}`;
  }

  function classicSettings(key: string): string {
    const fam = bots?.bots?.[key]?.family;
    if (!fam || !bots) return 'one of the classic strategy designs.';
    const sibs = Object.values(bots.bots).filter((b) => b.pool === 'C' && b.family === fam).map((b) => b.id).sort();
    const k = sibs.indexOf(key.split('/')[1]);
    return k >= 0 ? `setting ${k + 1} of ${sibs.length} of the ${esc(fam)} design.` : `a setting of the ${esc(fam)} design.`;
  }

  function behaviorSentence(eb: ExplorerBot, w: Who): string {
    const nT = isNum(ctx.e1?.n_tapes) ? `all ${ctx.e1!.n_tapes} test tapes` : 'all test tapes';
    if (w.silent && (!isNum(eb.activity) || eb.activity === 0))
      return `${esc(w.badge)} never changed position over any ${stretch} on ${nT}${isNum(eb.turnover) && eb.turnover > 0 ? ` (it traded ${num(eb.turnover)} shares per tape inside those stretches)` : ''}, so it has no behavior correlation and no twin.`;
    const parts = [
      isNum(eb.activity) ? `changed position in ${pct(eb.activity, eb.activity < 0.01 ? 1 : 0)} of ${stretch}es across ${nT}` : null,
      isNum(eb.mean_abs_position) ? `held ${fmt(eb.mean_abs_position, 1)} shares on average (long or short)` : null,
      isNum(eb.turnover) ? `traded ${num(eb.turnover)} shares per tape` : null,
    ].filter(Boolean) as string[];
    return parts.length ? `${esc(w.badge)} ${parts.slice(0, -1).join(', ')}${parts.length > 1 ? ' and ' : ''}${parts[parts.length - 1]}.` : '';
  }

  function twinLines(eb: ExplorerBot, w: Who): string {
    if (!eb.nearest) return `<p>None: ${esc(w.badge)} never changed position over any ${stretch}, so its behavior correlation with other bots is undefined.</p>`;
    const line = (t: NonNullable<ExplorerBot['nearest']>, label: string): string => {
      const o = who(t.id);
      return `<li><a class="twin-a" href="${botHref(t.id)}" tabindex="-1" aria-hidden="true">${badge(o, 34)}</a><span>${label ? `${label}: ` : ''}<a href="${botHref(t.id)}"><b>${esc(o.badge)}</b></a> (${esc(o.title)}). Behavior correlation ${fmt(t.corr)}${isNum(t.token_jaccard) ? `; their code shares ${pct(t.token_jaccard, 0)} of their token 4-grams (Jaccard: shared ÷ either)` : ''}. <a href="${compareHref(w.key, t.id)}">Compare ${esc(w.badge)} and ${esc(o.badge)}</a></span></li>`;
    };
    const sameIsOverall = eb.nearest_same_pool && eb.nearest_same_pool.id === eb.nearest.id;
    return `<ul class="twins-list">${line(eb.nearest, sameIsOverall ? '' : 'Overall, among all bots')}${eb.nearest_same_pool && !sameIsOverall ? line(eb.nearest_same_pool, 'In its own pool') : ''}</ul>`;
  }

  function crashSentence(eb: ExplorerBot): string {
    const c = eb.crash!;
    const sh = ex?.crash?.shock;
    const win = sh ? `steps ${sh[0]} to ${sh[1]}` : 'the shock window';
    const nSeeds = ctx.e2?.run_id === ex?.e2_run_id && isNum(ctx.e2?.n_seeds) ? `${words(ctx.e2!.n_seeds!)} seeds` : `all seeds of run ${rid(ex?.e2_run_id ?? 'n/a')}`;
    const dq = c.mean_shock_dq;
    const moved = !isNum(dq) ? '' : Math.abs(dq) < 0.005 ? 'its position did not change on average' : `it ${dq > 0 ? 'bought' : 'sold'} ${fmt(Math.abs(dq), Math.abs(dq) < 10 ? 2 : 0)} shares on average (net)`;
    const share = isNum(c.share_seeds_bought_into_shock) ? `it bought into the shock in ${pct(c.share_seeds_bought_into_shock, 0)} of seeds` : '';
    const both = [moved, share].filter(Boolean).join(', and ');
    return both ? `Over ${nSeeds}, during ${win} ${both}.` : '';
  }

  /** Why this bot matters for H3 (critique round 4, SHOULD-2), for persona bots that held the best bid at
   *  the largest gap or appear in the leave-one-out top list. From e2.json peak_owners_P and
   *  robustness.leave_one_out_top / leave_one_out_P (exploratory, post-hoc). */
  function h3Role(key: string): string {
    const [pool, id] = key.split('/');
    if (pool !== 'P') return '';
    const po = ctx.e2?.peak_owners_P;
    const own = po?.main_best_bid_owner_at_peak?.[id];
    const rb = ctx.e2?.robustness;
    const loo = rb?.leave_one_out_top?.P?.[id] ?? rb?.leave_one_out_P?.[id];
    const inTop = !!rb?.leave_one_out_top?.P?.[id];
    const bits: string[] = [];
    const runs: string[] = [];
    if (own && isNum(own.seeds) && own.seeds >= 3) {
      bits.push(`its bid was the best bid at the largest gap in ${own.seeds}${isNum(po?.n_seeds) ? ` of ${po!.n_seeds}` : ''} persona seeds`);
      if (po?.run_id) runs.push(po.run_id);
    }
    if (inTop && loo && isNum(loo.P_minus_C_max?.point)) {
      const c = loo.P_minus_C_max!.ci95;
      bits.push(`without it, persona minus classic on the largest gap was ${signed(loo.P_minus_C_max!.point! * 100, 2)} points${isCI(c) ? ` (95% CI ${fmt(c[0] * 100, 2)} to ${fmt(c[1] * 100, 2)})` : ''}, against ${isNum(ctx.e2?.comparisons?.['P-C']?.max_dev?.point) ? signed(ctx.e2!.comparisons!['P-C']!.max_dev!.point! * 100, 2) : 'n/a'} with it`);
      if (rb?.run_id) runs.push(rb.run_id);
    }
    if (!bits.length) return '';
    const s = bits.join('; ');
    return ` In the sell-shock test, ${s} (exploratory, post-hoc${runs.length ? `; ${runs.length > 1 ? 'runs' : 'run'} ${runs.map(esc).join(' and ')}` : ''}).`;
  }

  function crashCaption(): string {
    const c = ex?.crash;
    if (!c) return '';
    return `Position from step ${c.from} to ${c.to} in seed ${c.seed}${isNum(c.every) ? `, every ${c.every} steps` : ''}; the red band is the sell shock.`;
  }

  function fpCaption(): string {
    const f = ex?.fingerprint;
    return `Position (shares) every ${f?.every ?? '?'} steps on the first ${f?.tapes ? words(f.tapes) : ''} test tapes; the faint line is that tape’s mid price, on its own scale.`;
  }

  function sourcesLine(): string {
    const runs = [ex?.e1_run_id, ex?.e2_run_id].filter(Boolean).map((r) => rid(r)).join(' and ');
    return `Descriptive, not a test. From ${dataLink('explorer.json')}${runs ? ` (runs ${runs})` : ''}, ${dataLink('bots.json')}${bots?.run_id ? ` (run ${rid(bots.run_id)})` : ''} and ${dataLink('personas.json')}. Behavior correlation is the correlation of position changes over ${stretch}es on the E1 test tapes; code overlap is the Jaccard similarity of token 4-grams, as in E3.`;
  }

  function pairCorr(a: string, b: string, ea?: ExplorerBot, eb?: ExplorerBot): string {
    const A = who(a);
    const B = who(b);
    if (a === b) return 'The same bot twice.';
    if (A.silent || B.silent) return `No correlation: ${esc((A.silent ? A : B).badge)} never changed position over any ${stretch}, so its behavior correlation is undefined.`;
    const fromNearest = (x?: ExplorerBot, other?: string) => [x?.nearest, x?.nearest_same_pool].find((t) => t && t.id === other) ?? null;
    const t = fromNearest(ea, b) ?? fromNearest(eb, a);
    if (t && isNum(t.corr))
      return `Behavior correlation on the E1 test tapes: <b>${fmt(t.corr)}</b>${isNum(t.token_jaccard) ? `; their code shares ${pct(t.token_jaccard, 0)} of their token 4-grams (Jaccard: shared ÷ either)` : ''}. ${esc(t.id === b ? B.badge : A.badge)} is ${esc(t.id === b ? A.badge : B.badge)}’s nearest twin (run ${rid(ex?.e1_run_id ?? 'n/a')}).`;
    const m = ctx.e1?.corr_P as { ids?: string[]; matrix?: number[][] } | undefined;
    if (A.pool === 'P' && B.pool === 'P' && m?.ids && m.matrix) {
      const i = m.ids.indexOf(A.id);
      const j = m.ids.indexOf(B.id);
      const v = i >= 0 && j >= 0 ? m.matrix[i]?.[j] : undefined;
      if (isNum(v)) return `Behavior correlation on the E1 test tapes: <b>${fmt(v)}</b> (from ${dataLink('e1.json')}, run ${rid(ctx.e1?.run_id ?? 'n/a')}).`;
    }
    const r = isNum(ea?.fingerprint?.length) && isNum(eb?.fingerprint?.length) ? fpCorr(ea!.fingerprint!, eb!.fingerprint!) : null;
    return isNum(r)
      ? `On these ${ex?.fingerprint?.tapes ? words(ex.fingerprint.tapes) : ''} tapes only, their ${ex?.fingerprint?.every ?? ''}-step position changes correlate <b>${fmt(r)}</b>. This is a rough check computed in your browser from the plotted samples, not the study’s measure, which uses ${stretch}es on every test tape.`
      : 'Their behavior correlation is not in the data for this pair.';
  }

  function legend(A: Who, B: Who): string {
    return `<p class="cmp-legend"><span class="key a"></span>${esc(A.badge)} <span class="key b"></span>${esc(B.badge)}</p>`;
  }

  function defaultPair(): [string, string] {
    // The pair of bots with the highest behavior correlation within the persona pool, from explorer.json.
    let best: [string, string] = [keys[0] ?? '', keys[1] ?? ''];
    let bc = -Infinity;
    for (const k of keys) {
      const t = ex?.bots?.[k]?.nearest_same_pool;
      if (k.startsWith('P/') && t && isNum(t.corr) && t.corr > bc) {
        bc = t.corr;
        best = [k, t.id];
      }
    }
    return best;
  }

  function options(sel: string): string {
    return POOLS.map((pool) => {
      const ks = keys.filter((k) => k.startsWith(`${pool}/`));
      if (!ks.length) return '';
      return `<optgroup label="${POOL_TITLE[pool]}">${ks
        .map((k) => {
          const w = who(k);
          const name = w.pool === 'P' ? `${w.badge}, ${w.title}` : w.pool === 'C' ? `${w.badge} ${w.id}, ${w.title}` : `${w.id}, no persona`;
          return `<option value="${esc(k)}"${k === sel ? ' selected' : ''}>${esc(name)}</option>`;
        })
        .join('')}</optgroup>`;
    }).join('');
  }

  function pickForm(a: string, b: string, legendText: string, button: string): string {
    return `<form class="ex-pick" data-pick><fieldset><legend>${esc(legendText)}</legend>
      <label>First bot <select name="a">${options(a)}</select></label>
      <label>Second bot <select name="b">${options(b)}</select></label>
      <button type="submit" class="btn">${esc(button)}</button></fieldset></form>`;
  }

  function wirePick(): void {
    const f = el.querySelector<HTMLFormElement>('[data-pick]');
    f?.addEventListener('submit', (e) => {
      e.preventDefault();
      const a = (f.elements.namedItem('a') as HTMLSelectElement).value;
      const b = (f.elements.namedItem('b') as HTMLSelectElement).value;
      window.location.hash = compareHref(a, b);
    });
  }
}

// ---------------------------------------------------------------- helpers (no data access)

function nav(route: Route, _key?: string): string {
  return `<nav class="ex-nav" aria-label="Explorer"><a href="#story">Back to the page</a>${route.kind !== 'bots' ? '<a href="#bots">All bots</a>' : ''}${route.kind !== 'compare' ? '<a href="#compare">Compare two bots</a>' : ''}</nav>`;
}

function missingBit(what: string, file: string): string {
  return `<p class="missing"><strong>Not available yet: ${esc(what.charAt(0).toLowerCase() + what.slice(1))}.</strong> It fills in once site/data/${esc(file)} has this bot.</p>`;
}

const num = (v: number): string => Math.round(v).toLocaleString('en-US');

/** "Time-series momentum" from a classic bot's docstring ("... family MOM. Time-series momentum: ..."). */
function classicTitle(code?: string): string | null {
  const m = code ? /family\s+\w+\.\s*([^:.\n]+)/.exec(code) : null;
  return m ? m[1].trim() : null;
}

function codeLines(code: string, mask?: boolean[]): string {
  return code
    .split('\n')
    .map((l, i) => `<span class="l${mask && !mask[i] && l.trim() ? ' only' : ''}">${esc(l) || ' '}</span>`)
    .join('');
}

/** Longest-common-subsequence line diff. Returns, for each side, whether each line is shared. */
function lineDiff(a: string[], b: string[]): [boolean[], boolean[]] {
  const A = a.map((s) => s.trimEnd());
  const B = b.map((s) => s.trimEnd());
  const n = A.length;
  const m = B.length;
  const dp = new Uint16Array((n + 1) * (m + 1));
  for (let i = n - 1; i >= 0; i--)
    for (let j = m - 1; j >= 0; j--)
      dp[i * (m + 1) + j] = A[i] === B[j] ? dp[(i + 1) * (m + 1) + j + 1] + 1 : Math.max(dp[(i + 1) * (m + 1) + j], dp[i * (m + 1) + j + 1]);
  const ma = new Array<boolean>(n).fill(false);
  const mb = new Array<boolean>(m).fill(false);
  let i = 0;
  let j = 0;
  while (i < n && j < m) {
    if (A[i] === B[j]) {
      ma[i++] = true;
      mb[j++] = true;
    } else if (dp[(i + 1) * (m + 1) + j] >= dp[i * (m + 1) + j + 1]) i++;
    else j++;
  }
  return [ma, mb];
}

/** Correlation of sample-to-sample position changes, pooled over the plotted tapes. */
function fpCorr(a: number[][], b: number[][]): number | null {
  const xs: number[] = [];
  const ys: number[] = [];
  for (let t = 0; t < Math.min(a.length, b.length); t++)
    for (let k = 1; k < Math.min(a[t].length, b[t].length); k++) {
      xs.push(a[t][k] - a[t][k - 1]);
      ys.push(b[t][k] - b[t][k - 1]);
    }
  const n = xs.length;
  if (n < 3) return null;
  const mx = xs.reduce((s, v) => s + v, 0) / n;
  const my = ys.reduce((s, v) => s + v, 0) / n;
  let sxy = 0;
  let sxx = 0;
  let syy = 0;
  for (let k = 0; k < n; k++) {
    sxy += (xs[k] - mx) * (ys[k] - my);
    sxx += (xs[k] - mx) ** 2;
    syy += (ys[k] - my) ** 2;
  }
  return sxx > 0 && syy > 0 ? sxy / Math.sqrt(sxx * syy) : null;
}

// Set from explorer.json on every render (renderExplorer).
let mids: number[][] | undefined;
let crashMeta: Explorer['crash'];

const line = (pts: [number, number][]): string => pts.map(([x, y], i) => `${i ? 'L' : 'M'}${x.toFixed(1)},${y.toFixed(1)}`).join('');

/** Small multiples: one panel per test tape; each series is a bot's position, the faint line the tape's mid. */
function fingerprintSvg(W: number, series: { v: number[][]; cls: string }[]): string {
  if (!W) return '';
  const tapes = Math.max(...series.map((s) => s.v.length));
  const cols = W >= 640 ? tapes : Math.min(2, tapes);
  const gap = 14;
  const pw = (W - gap * (cols - 1)) / cols;
  const ph = 86;
  const rows = Math.ceil(tapes / cols);
  const H = rows * (ph + 26);
  const M0 = Math.max(0, ...series.flatMap((s) => s.v.flat().map((x) => Math.abs(x))));
  const M = Math.max(1, M0);
  let s = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="Position on ${tapes} test tapes${series.length > 1 ? ' for both bots' : ''}; largest absolute position ${M} shares.">`;
  for (let t = 0; t < tapes; t++) {
    const x0 = (t % cols) * (pw + gap);
    const y0 = Math.floor(t / cols) * (ph + 26) + 18;
    s += `<text class="fp-t" x="${x0}" y="${y0 - 6}">Tape ${t + 1}</text>`;
    s += `<rect class="fp-frame" x="${x0}" y="${y0}" width="${pw}" height="${ph}"/>`;
    const n = Math.max(...series.map((q) => q.v[t]?.length ?? 0), mids?.[t]?.length ?? 0);
    const X = (k: number): number => x0 + (k / Math.max(1, n - 1)) * pw;
    const Y = (v: number): number => y0 + ph / 2 - (v / M) * (ph / 2 - 4);
    s += `<line class="fp-zero" x1="${x0}" x2="${x0 + pw}" y1="${Y(0)}" y2="${Y(0)}"/>`;
    const md = mids?.[t];
    if (md?.length) {
      const lo = Math.min(...md);
      const hi = Math.max(...md);
      const Ym = (v: number): number => y0 + ph - 6 - ((v - lo) / (hi - lo || 1)) * (ph - 12);
      s += `<path class="fp-mid" d="${line(md.map((v, k) => [X(k), Ym(v)]))}"/>`;
    }
    for (const q of series) if (q.v[t]?.length) s += `<path class="fp-pos ${q.cls}" d="${line(q.v[t].map((v, k) => [X(k), Y(v)]))}"/>`;
  }
  s += `</svg><p class="fp-scale">${M0 === 0 ? 'The position stayed at 0 on every panel.' : `Vertical scale ±${M} shares on every panel.`}</p>`;
  return s;
}

/** Position over the sell-shock window with the shock marked (Signal: the shock is a crash highlight). */
function crashSvg(W: number, series: { v: number[]; cls: string }[]): string {
  if (!W || !crashMeta) return '';
  const { from = 0, every = 1, shock } = crashMeta;
  const n = Math.max(...series.map((q) => q.v.length));
  const to = from + (n - 1) * every;
  const H = 128;
  const m = { l: 40, r: 8, t: 10, b: 22 };
  const X = (step: number): number => m.l + ((step - from) / (to - from || 1)) * (W - m.l - m.r);
  const all = series.flatMap((q) => q.v);
  let lo = Math.min(0, ...all);
  let hi = Math.max(0, ...all);
  if (lo === hi) {
    lo -= 1;
    hi += 1;
  }
  const Y = (v: number): number => m.t + (1 - (v - lo) / (hi - lo)) * (H - m.t - m.b);
  let s = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="Position from step ${from} to ${to}${shock ? `, sell shock from step ${shock[0]} to ${shock[1]}` : ''}.">`;
  if (shock) {
    s += `<rect class="shock-wash" x="${X(shock[0])}" y="${m.t}" width="${X(shock[1]) - X(shock[0])}" height="${H - m.t - m.b}"/>`;
    s += `<rect class="shock-bar" x="${X(shock[0])}" y="${m.t}" width="${X(shock[1]) - X(shock[0])}" height="4"/>`;
  }
  s += `<line class="fp-zero" x1="${m.l}" x2="${W - m.r}" y1="${Y(0)}" y2="${Y(0)}"/>`;
  const flat = all.every((v) => v === 0);
  for (const v of [hi, lo]) if (v !== 0 && !flat) s += `<text class="fp-t" x="${m.l - 6}" y="${Y(v) + 4}" text-anchor="end">${signed(v, 0)}</text>`;
  s += `<text class="fp-t" x="${m.l - 6}" y="${Y(0) + 4}" text-anchor="end">0</text>`;
  for (const st of scaleLinear().domain([from, to]).ticks(W < 500 ? 4 : 7)) s += `<text class="fp-t" x="${X(st)}" y="${H - 6}" text-anchor="middle">${st}</text>`;
  for (const q of series) s += `<path class="fp-pos ${q.cls}" d="${line(q.v.map((v, k) => [X(from + k * every), Y(v)]))}"/>`;
  return `${s}</svg>`;
}

let ro: ResizeObserver | null = null;
/** One resize observer for the current view; a new view replaces it. */
function observe(el: HTMLElement, draw: () => void): void {
  ro?.disconnect();
  let lastW = el.clientWidth;
  ro = new ResizeObserver(() => {
    if (el.hidden || el.clientWidth === lastW) return;
    lastW = el.clientWidth;
    draw();
  });
  ro.observe(el);
}
