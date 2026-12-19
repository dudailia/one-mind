// "Does it replicate?" (exploratory, not pre-registered; run stretch from e1-stretch / e2-stretch).
// One compact module at the end of Results: a dot-and-interval strip of minds per bot for the new pools
// next to their reference rows, and the two honest headlines (the diversity ordering replicated; the
// sell-shock result did not). Every number and every model name comes from site/data/stretch.json.
// Twenty-bot pools are drawn in their own group: they compare only with the twenty-bot reference rows.

import { dataLink, esc, fmt, signed, tagEnd, words, rid } from './copy';
import { isCI, isNum, type CI } from './data';
import { intervalChart, type Row } from './results';

interface SPool {
  neff?: number;
  n_included?: number;
  neff_norm?: number;
  neff_norm_ci95?: CI;
}
interface SDiff {
  point?: number;
  ci95?: CI;
}
export interface Stretch {
  run_id?: string;
  exploratory?: boolean;
  model_names?: Record<string, string>;
  pools_present?: Record<string, number>;
  /** Reader-facing pool descriptions written by the aggregate; quoted prompt sentences are verbatim. */
  pool_labels?: Record<string, string>;
  replication?: { pools?: Record<string, SPool>; diffs?: Record<string, SDiff> };
  persona_reproducibility?: { same_persona_corr_mean?: number; same_persona_corr_median?: number; different_persona_corr_mean?: number; n_personas_both_active?: number };
  models?: { pools?: Record<string, SPool>; diffs?: Record<string, SDiff> };
  ablations?: { pools?: Record<string, SPool>; diffs?: Record<string, SDiff> };
  e2?: { minus_C?: Record<string, { max?: SDiff }> };
  source_runs?: Record<string, string>;
  /** Bots left out of a pool's minds count because their position never changed. */
  zero_variance_excluded?: Record<string, { n_bots?: number; excluded_zero_variance?: number }>;
}

export function renderStretch(host: HTMLElement, st: Stretch | null): void {
  if (!st) return; // nothing on the page until the file exists; this module is optional and exploratory
  const rp = st.replication?.pools ?? {};
  const rd = st.replication?.diffs ?? {};
  const mp = st.models?.pools ?? {};
  const ap = st.ablations?.pools ?? {};
  const mn = st.model_names ?? {};
  const pc = st.pools_present ?? {};
  const nn = (p?: SPool): number | undefined => p?.neff_norm;
  const sents: string[] = [];

  // What was generated (counts and model names from the file).
  const intro: string[] = [];
  if (isNum(pc.P2) && mn.P2) intro.push(`the same ${words(pc.P2)} persona cards in ${words(pc.P2)} new sessions of ${esc(mn.P2)}`);
  const others = (['PS', 'PH'] as const).filter((k) => mn[k]).map((k) => esc(mn[k]));
  if (others.length && isNum(pc.PS ?? pc.PH)) intro.push(`cards 1 to ${pc.PS ?? pc.PH} with ${others.join(' and ')}`);
  const nAbl = ['A1', 'A2', 'A3'].filter((k) => isNum(pc[k])).length;
  if (nAbl) intro.push(`${words(nAbl)} prompt variants`);
  let introText = '';
  if (intro.length) introText = `New pools, generated after the pre-registered analysis: ${intro.join('; ')}.`;

  // 1. Diversity ordering: replicated only if the new persona pool is above classic and plain-prompt with CIs clear of 0.
  const P = nn(rp.P);
  const P2 = nn(rp.P2);
  const Cn = nn(rp.C);
  const Nn = nn(rp.N);
  const cp2 = rd['C - P2'];
  const p2n = rd['P2 - N'];
  if (isNum(P2) && isNum(P) && isNum(Cn) && isNum(Nn) && isCI(cp2?.ci95) && isCI(p2n?.ci95)) {
    const held = cp2!.ci95![1] < 0 && p2n!.ci95![0] > 0;
    sents.push(
      held
        ? `The diversity ordering replicated: the new persona sessions scored ${fmt(P2)} minds per bot (the pre-registered pool ${fmt(P)}), still far above classic designs (${fmt(Cn)}) and the plain prompt (${fmt(Nn)}).`
        : `The diversity ordering did not fully replicate: the new persona sessions scored ${fmt(P2)} minds per bot (the pre-registered pool ${fmt(P)}; classic designs ${fmt(Cn)}, plain prompt ${fmt(Nn)}).`,
    );
  }

  // 2. Sell shock: new persona pool minus classic, against the pre-registered pool's difference.
  const mc = st.e2?.minus_C;
  const d2 = mc?.P2?.max;
  const d1 = mc?.P?.max;
  if (isNum(d2?.point) && isNum(d1?.point)) {
    const ci = (c?: CI): string => (isCI(c) ? ` [${fmt(c[0] * 100, 2)}, ${fmt(c[1] * 100, 2)}]` : '');
    // Skeptic phase 13 (M1): never "did not replicate" while the interval is above 0. Say how much of the
    // pre-registered effect recurred, from the data, and whether the interval excludes 0.
    const smaller = isCI(d2!.ci95) && isCI(d1!.ci95) && d2!.ci95[1] < d1!.ci95[0];
    const ratio = d1!.point! !== 0 ? (d2!.point! / d1!.point!) * 100 : NaN;
    const share = isNum(ratio) ? `, about ${fmt(ratio, 0)}% of the pre-registered pool's ${signed(d1!.point! * 100, 2)}` : `, against ${signed(d1!.point! * 100, 2)} for the pre-registered pool`;
    const c2 = isCI(d2!.ci95) ? d2!.ci95 : null;
    const tail = c2 ? (c2[0] > 0 ? '; the interval is above zero, so the effect shrank rather than vanished' : c2[1] < 0 ? '; the interval is below zero' : '; the interval includes zero') : '';
    sents.push(
      `${smaller ? 'The large sell-shock effect did not recur' : 'On the sell shock'}: new persona bots minus classic designs on the largest gap was ${signed(d2!.point! * 100, 2)} points${ci(d2!.ci95)}${share}${tail}.`,
    );
  }

  // 3. The plain prompt told to be original (20-bot pools).
  const N20 = nn(ap['N[1-20]']);
  const A3 = nn(ap.A3);
    const labels = st.pool_labels ?? {};
  // The added prompt sentence, verbatim from pool_labels (the quoted part of the A3 or A2 label).
  const quoted = /["“]([^"”]+)["”]/.exec(labels.A3 ?? labels.A2 ?? '')?.[1] ?? null;
  const personaRows = [ap['P[1-20]'], mp.PS, mp.PH, ap.A1, ap.A2].map(nn).filter(isNum);
  if (isNum(N20) && isNum(A3)) {
    const minP = personaRows.length ? Math.min(...personaRows) : null;
    const below = minP !== null && A3 < minP ? (A3 < minP / 2 ? ', still far below any persona pool' : ', still below every persona pool') : '';
    sents.push(
      `Adding ${quoted ? `“${esc(quoted)}”` : 'a request for originality'} to the plain prompt ${A3 > N20 ? 'raised' : A3 < N20 ? 'lowered' : 'left'} it ${A3 === N20 ? `at ${fmt(A3)}` : `from ${fmt(N20)} to ${fmt(A3)}`} minds per bot${below} (twenty-bot pools).`,
    );
  }

  if (!sents.length) return;

  const wrap = document.createElement('div');
  wrap.className = 'result minor stretch';
  wrap.id = 'results-replicate';
  const pr = st.persona_reproducibility;
  const repro =
    isNum(pr?.same_persona_corr_mean) && isNum(pr?.different_persona_corr_mean)
      ? ` The same card in two sessions gave bots whose trading correlated ${fmt(pr!.same_persona_corr_mean)} on average${isNum(pr!.same_persona_corr_median) ? ` (median ${fmt(pr!.same_persona_corr_median)})` : ''}, two different cards ${fmt(pr!.different_persona_corr_mean)}.`
      : '';
  // Bots that never changed position are left out of each pool's count (critique round 4, MUST-3), from
  // stretch.json zero_variance_excluded; every pool with exclusions is named.
  const zv = st.zero_variance_excluded ?? {};
  const zName: Record<string, string> = {
    PH: mn.PH ? `${esc(mn.PH)} bots` : 'bots in the third-model pool',
    PS: mn.PS ? `${esc(mn.PS)} bots` : 'bots in the second-model pool',
    P: 'pre-registered persona bots',
    P2: 'new-session persona bots',
    'P[1-20]': 'pre-registered persona bots on cards 1 to 20',
    A1: 'one-line persona bots',
    A2: 'persona + “be original” bots',
    A3: 'plain prompt + “be original” bots',
    N: 'plain-prompt bots',
    'N[1-20]': 'plain-prompt bots N01 to N20',
    C: 'classic designs',
  };
  const shown = ['P', 'P2', 'C', 'N', 'P[1-20]', 'PS', 'PH', 'A1', 'A2', 'N[1-20]', 'A3'];
  const zParts = shown
    .filter((k) => isNum(zv[k]?.excluded_zero_variance) && zv[k]!.excluded_zero_variance! > 0)
    .sort((a, b) => zv[b]!.excluded_zero_variance! / (zv[b]!.n_bots ?? 1) - zv[a]!.excluded_zero_variance! / (zv[a]!.n_bots ?? 1))
    .map((k) => `${zv[k]!.excluded_zero_variance}${isNum(zv[k]!.n_bots) ? ` of ${zv[k]!.n_bots}` : ''} ${zName[k] ?? esc(k)}`);
  const zNone = shown.filter((k) => zv[k] && zv[k]!.excluded_zero_variance === 0).length;
  const zeroNote = zParts.length ? ` Bots that never changed position are left out of each pool, as in the main persona pool: ${zParts.join(', ')}${zNone ? '; none in the other pools' : ''}.` : '';
  const runs = st.source_runs ? Object.values(st.source_runs).filter(Boolean).map(rid).join(' and ') : '';
  wrap.innerHTML = `<div class="col"><h3 class="minor">Does it replicate?${tagEnd(false).replace('exploratory', 'exploratory, not pre-registered')}</h3><p class="lede">${sents.join(' ')}</p></div>
    <div class="chart"></div><details class="g20-d" hidden><summary>Show the twenty-bot pools</summary><div class="chart g20-chart"></div></details>
    <p class="cap">${introText} Hollow: new pools (exploratory). Tick: the pre-registered bots, for reference. Twenty-bot pools use persona cards 1 to 20 and compare only with the twenty-bot rows: minds per bot rise as a pool shrinks.${zeroNote}${quoted ? ` “Be original” rows add the sentence “${esc(quoted)}” to the prompt.` : ''}${repro} These pools do not replace the pre-registered results above. From ${dataLink('stretch.json')}${st.run_id ? `, run ${rid(st.run_id)}` : ''}${runs ? ` (source runs ${runs})` : ''}.</p>`;
  host.appendChild(wrap);

  const row = (label: string, p?: SPool): Row => ({
    label,
    point: p?.neff_norm,
    ci: p?.neff_norm_ci95,
    explo: true,
    value: isNum(p?.neff) ? `${fmt(p!.neff!, 1)} of ${p!.n_included ?? '?'}` : 'n/a',
  });
  const rows: Row[] = [];
  // Row labels come from pool_labels (iteration 5b). For the compact rows a trailing parenthetical is dropped
  // (when the label is long; the group heading says the same) and a quoted prompt sentence is shortened to “be original”; the full
  // sentence is quoted verbatim in the caption.
  const lab = (k: string, fallback: string): string => {
    const t = labels[k];
    if (!t) return fallback;
    // The page's own words (critique round 4, SHOULD-6): "neutral prompt" is the plain prompt everywhere else.
    const short = t.replace(/["“][^"”]+["”]/, '“be original”').replace(/neutral prompt/gi, 'plain prompt');
    return cap(short.length > 32 ? short.replace(/\s*\([^)]*\)\s*$/, '') : short);
  };
  // Pre-registered rows re-plotted here are references (iteration 6, SHOULD-8): reference weight (hollow,
  // grey) and a "pre-registered" tag, so the new pools are the visible data. Their label is cut before the
  // first comma or parenthesis (the tag and the group heading carry the rest).
  // Iteration 7 (critique round 4, MUST-1): one mark rule for the whole page. Pre-registered reference rows are a
  // short ink tick (no dot, no bar); the new, exploratory pools are hollow dots with grey bars.
  const ref = (r: Row): Row => ({ label: r.label.replace(/\s*[,(].*$/, ''), ref: r.point, value: r.value, secondary: true, tag: 'pre-registered' });
  const g40 = [
    rp.P && ref(row(lab('P', 'Persona card'), rp.P)),
    rp.P2 && row(lab('P2', 'Persona card, new sessions'), rp.P2),
    rp.C && ref(row(lab('C', 'Classic designs'), rp.C)),
    rp.N && ref(row(lab('N', 'Plain prompt'), rp.N)),
  ].filter(Boolean) as Row[];
  if (g40.length) rows.push({ label: `${isNum(pc.P) ? cap(words(pc.P)) : 'Forty'} bots per pool`, header: true }, ...g40);
  const g20 = [
    ap['P[1-20]'] && ref(row(lab('P[1-20]', `Persona card, ${mn.P ?? 'original model'}`), ap['P[1-20]'])),
    mp.PS && row(lab('PS', `Persona card, ${mn.PS ?? 'second model'}`), mp.PS),
    mp.PH && row(lab('PH', `Persona card, ${mn.PH ?? 'third model'}`), mp.PH),
    ap.A1 && row(lab('A1', 'Persona as one line'), ap.A1),
    ap.A2 && row(lab('A2', 'Persona card + “be original”'), ap.A2),
    ap['N[1-20]'] && ref(row(lab('N[1-20]', 'Plain prompt'), ap['N[1-20]'])),
    ap.A3 && row(lab('A3', 'Plain prompt + “be original”'), ap.A3),
  ].filter(Boolean) as Row[];
  const n20 = pc.PS ?? pc.A1;
  if (g20.length) rows.push({ label: `${isNum(n20) ? cap(words(n20)) : 'Twenty'} bots per pool, cards 1 to ${isNum(n20) ? n20 : 20}`, header: true }, ...g20);

  const el = wrap.querySelector<HTMLElement>('.chart')!;
  const det = wrap.querySelector<HTMLDetailsElement>('.g20-d')!;
  const el20 = wrap.querySelector<HTMLElement>('.g20-chart')!;
  // Phones (under 700 px): the twenty-bot group sits behind a details element (critique round 4, SHOULD-10).
  const split = rows.findIndex((r, i) => i > 0 && r.header);
  const opts = (rs: Row[]) => ({
    domain: [0, 1] as [number, number],
    tick: (v: number) => fmt(v, 1),
    compact: 22,
    labelWidth: 250,
    axis: 'Minds per bot (minds ÷ bots included), 95% CI.',
    aria: `Minds per bot in the replication pools: ${rs.filter((r) => !r.header).map((r) => `${r.label} ${fmt(r.point ?? r.ref)}`).join(', ')}.`,
  });
  const render = (): void => {
    const narrow = window.innerWidth < 700 && split > 0;
    det.hidden = !narrow;
    if (!narrow) return intervalChart(el, rows, opts(rows));
    intervalChart(el, rows.slice(0, split), opts(rows.slice(0, split)));
    if (det.open) intervalChart(el20, rows.slice(split), opts(rows.slice(split)));
  };
  det.addEventListener('toggle', () => det.open && render());
  render();
  let lastW = el.clientWidth;
  new ResizeObserver(() => {
    if (el.clientWidth === lastW) return;
    lastW = el.clientWidth;
    render();
  }).observe(el);
}

const cap = (s: string): string => s.charAt(0).toUpperCase() + s.slice(1);

/** One sentence for the end of the H3 exploratory paragraph (critique round 3, SHOULD-8): the same cards in
 *  new sessions, persona minus classic on the largest gap, against the pre-registered pool. From stretch.json. */
export function replicationPointer(st: Stretch | null): string {
  const d2 = st?.e2?.minus_C?.P2?.max;
  const d1 = st?.e2?.minus_C?.P?.max;
  const n = st?.pools_present?.P2;
  if (!isNum(d2?.point) || !isNum(d1?.point)) return '';
  return ` With the same cards in ${isNum(n) ? `${words(n)} ` : ''}new sessions the difference was ${signed(d2!.point! * 100, 2)} points, against ${signed(d1!.point! * 100, 2)} here (exploratory; see <a href="#results-replicate">Does it replicate?</a>).`;
}
