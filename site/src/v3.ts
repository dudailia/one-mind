// Part 3, "does a newer model still think as one mind?": its own route, #v3, loaded on demand like #v2.
// Data: site/data/v3.json, written by v3/aggregate.py from run opus56 (exploratory; v3/DECLARATION.md was committed
// before any call). Every number is read from that file, and the heading follows its `reading` block, so a yes, a no and
// a mixed answer are built the same way.

import { badgeMarkup } from './badge';
import { andList, cap1, dataLink, dateOnly, esc, fmt, missing, mname, notLoadedNote, pct, rid, signed, tagEnd, words } from './copy';
import { didNotLoad, isNum, load, type CI } from './data';
import { intervalChart, type Row } from './results';
import { REPO_URL } from './config';

type Answer = 'yes' | 'no' | 'mixed';
interface Pool {
  n_bots: number;
  n_included: number;
  neff: number;
  neff_ci95: CI;
  neff_norm: number;
  neff_norm_ci95: CI;
  neff_w: number;
  neff_w_ci95: CI;
  kish: number;
  median_trade_steps: number;
  passive_share: number;
  stack_sizes: number[];
  stacks: string[][] | null;
}
interface Diff {
  point: number;
  ci95: CI;
}
type Measure = 'neff_norm' | 'neff_w';
interface PriceResponse {
  n_active: number;
  n_bins: number;
  threshold_abs_r: number;
  median_abs_r_after_move: number;
  share_detectable: number;
}
export interface V3Data {
  run_id: string;
  e1_run: string;
  generated_at?: string;
  generated_month: string;
  models: Record<string, string>;
  generation: {
    calls: number;
    cap: number;
    retries: number;
    limit_or_error_calls: number;
    calls_with_exact_model: number;
    cli_versions: string[];
    pools: Record<string, { asked: number; valid: number; failed: number }>;
  };
  pools: Record<string, Pool>;
  diffs: Record<string, Record<Measure, Diff>>;
  relabel: Record<string, Record<Measure, { diff: number; p: number; null95: CI }>>;
  reading: { still_one_mind: Record<string, Answer>; change: Record<string, Record<Measure, string>> };
  merged_plain: {
    n_included: number;
    neff: number;
    mean_corr_within_new: number;
    mean_corr_within_old: number;
    mean_corr_between: number;
    stacks: string[][];
  };
  bins_check?: Record<string, Record<string, number>>;
  heldout: { tapes: number[]; pools: Record<string, { price_response: PriceResponse }> };
}

const f1 = (v: number): string => fmt(v, 1);
const short = (m: string): string => m.replace(/^claude-opus-(\d)-(\d)$/, 'Opus $1.$2');
const file = (path: string, text: string): string => `<a href="${esc(`${REPO_URL}/blob/main/${path}`)}">${esc(text)}</a>`;

/** The heading: the declared answer for the plain request (yes / no / mixed), and the declared change when both measures agree. */
export function v3Title(d: V3Data): string {
  const a = d.reading.still_one_mind.N56;
  const c = d.reading.change['N56-N'];
  const closer = c.neff_norm === 'less diverse' && c.neff_w === 'less diverse';
  return a === 'yes' ? `a newer model, still one mind${closer ? ', and closer to it' : ''}` : a === 'no' ? 'a newer model, no longer one mind' : 'a newer model, one mind by one measure only';
}

/** One line for the story page's Part 3 entry. */
export function v3Line(d: V3Data): string {
  const n = d.pools.N56;
  const o = d.pools.N;
  return `Forty bots written by ${short(d.models.N56)} from the same plain request count as ${f1(n.neff)} minds in this simulator; ${short(d.models.N)}’s counted as ${f1(o.neff)} (exploratory, run ${rid(d.e1_run)}).`;
}

function changeText(d: V3Data, k: string, now: string, before: string): string {
  const c = d.reading.change[k];
  const r = d.relabel[k];
  const df = d.diffs[k];
  const same = c.neff_norm === c.neff_w;
  const verdict = same
    ? c.neff_norm === 'no clear change'
      ? 'no clear change on either measure'
      : `${c.neff_norm} on both measures`
    : `${c.neff_norm} by count, ${c.neff_w} when weighted by trading`;
  const one = (m: Measure, name: string, dg: number): string => `${name} ${signed(df[m].point, dg)} (95% interval over tapes ${fmt(df[m].ci95[0], dg)} to ${fmt(df[m].ci95[1], dg)}; relabeling p = ${r[m].p < 0.001 ? '<0.001' : fmt(r[m].p, r[m].p < 0.1 ? 3 : 2)})`.replace('= <', '< ');
  return `<p>${now} against ${before}: <strong>${verdict}</strong>. ${one('neff_norm', 'Minds per bot', 3)}; ${one('neff_w', 'activity-weighted minds', 1)}.</p>`;
}

/** Both models' plain bots as stacks on one floor, the picture of part 1's hero at the same badge size. */
function drawStacks(host: HTMLElement, groups: string[][], maxH: number, who: string): void {
  const W = host.clientWidth || 480;
  const n = groups.length;
  const gap = 6;
  const bw = Math.max(16, Math.min(54, (W - gap * (n - 1)) / Math.max(n, 5)));
  const bh = bw * 0.7;
  const off = Math.max(3.2, bh * 0.2);
  const H = Math.max(maxH - 1, 0) * off + bh + 34;
  const floor = H - 28;
  const step = n > 1 ? Math.min((W - bw - 8) / (n - 1), bw * 1.9) : 0;
  const lab = bw >= 26;
  let s = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="${esc(`${who}: ${n} stacks of bots that trade alike, sizes ${groups.map((g) => g.length).join(', ')}.`)}">`;
  s += `<line class="axis" x1="0" x2="${W}" y1="${floor + 0.5}" y2="${floor + 0.5}"/>`;
  groups.forEach((g, k) => {
    const x = 4 + k * step;
    for (let j = g.length - 1; j >= 0; j--) s += `<g class="badge" transform="translate(${x.toFixed(1)},${(floor - bh - j * off).toFixed(1)})">${badgeMarkup(j === 0 && lab ? g[0] : '', undefined, bw, bh)}</g>`;
    s += `<text x="${(x + bw / 2).toFixed(1)}" y="${floor + 19}" text-anchor="middle">${g.length === 1 && step > 48 ? 'alone' : step > 58 ? `${g.length} alike` : g.length}</text>`;
  });
  host.innerHTML = `${s}</svg>`;
}

export async function renderV3Page(el: HTMLElement): Promise<void> {
  const nav = `<nav class="ex-nav" aria-label="Part 3"><a href="#part-3">Back to part 1</a><a href="#v2">Read part 2</a></nav>`;
  el.innerHTML = `${nav}<p class="missing loading">Loading the part 3 data.</p>`;
  const d = await load<V3Data>('v3');
  if (!d) {
    document.title = 'ONE MIND, part 3';
    el.innerHTML = `${nav}<div class="ex-body v2-page"><h1 tabindex="-1">Part 3: does a newer model still think as one mind?</h1>${didNotLoad('v3') ? notLoadedNote('Part 3', 'v3.json') : missing('Part 3', 'v3.json', 'v3/aggregate.py')}</div>`;
    return;
  }
  const { N56, N, P56, P, P2, C } = d.pools;
  const oldM = short(d.models.N);
  const newM = short(d.models.N56);
  const g = d.generation;
  const a = d.reading.still_one_mind;
  const m = d.merged_plain;
  const title = v3Title(d);
  document.title = `ONE MIND, part 3: ${title}`;

  const rule: Record<Answer, string> = {
    yes: 'below the classic designs on both measures, which is what we had declared would count as yes',
    no: 'not below the classic designs on either measure, which is what we had declared would count as no',
    mixed: 'below the classic designs on one measure and not on the other, which we had declared would count as mixed',
  };
  const failed = g.pools.N56.failed + g.pools.P56.failed;
  const missingBots = 80 - g.pools.N56.valid - g.pools.P56.valid - failed;

  // The merged pool: stacks that hold bots of both models.
  const mix = m.stacks.map((s) => ({ nw: s.filter((x) => x.startsWith('new/')).length, od: s.filter((x) => x.startsWith('old/')).length }));
  const shared = mix.filter((x) => x.nw && x.od);
  const nwShared = shared.reduce((t, x) => t + x.nw, 0);
  const between = m.mean_corr_between;
  const [wo, wn, bt] = [m.mean_corr_within_old, m.mean_corr_within_new, between].map((v) => Math.round(v * 100));
  const near = (x: number, y: number): boolean => Math.abs(x - y) <= 2; // the printed averages differ by at most 0.02
  const mergedRead =
    near(bt, wo) && wn > bt
      ? `So a new bot is as close to an old bot as two old bots are to each other, but the new bots are closer still to one another: a related trader, written more uniformly.`
      : bt < Math.min(wo, wn)
        ? 'So the bots of each model are closer to one another than to the other model’s.'
        : 'So the bots are about as close across the two models as within them.';

  const pr = d.heldout.pools;
  const r = (k: string): PriceResponse => pr[k].price_response;
  const det = (k: string): string => `${Math.round(r(k).share_detectable * r(k).n_active)} of ${r(k).n_active}`;
  const ratio = r('N56').median_abs_r_after_move / r('N').median_abs_r_after_move;
  const strength = ratio >= 1.5 ? `about ${Math.round(ratio * 10) === 20 ? 'twice' : `${fmt(ratio, 1)} times`} as strong as ${esc(oldM)}’s` : ratio <= 1 / 1.5 ? `weaker than ${esc(oldM)}’s` : `about as strong as ${esc(oldM)}’s`;

  el.innerHTML = `${nav}<div class="ex-body v2-page v3-page">
    <h1 tabindex="-1">Part 3: ${esc(title)}${tagEnd(false)}</h1>
    <p class="v2-lead">In part 1, forty bots written by ${esc(oldM)} from one plain request behaved like ${f1(N.neff)} independent traders. We sent the same request to ${esc(newM)} forty times. In this simulator its bots behave like <strong>${f1(N56.neff)}</strong> (95% interval ${fmt(N56.neff_ci95[0], 2)} to ${fmt(N56.neff_ci95[1], 2)})${N56.n_included < N56.n_bots ? `, of the ${N56.n_included} that traded` : ''}, and like ${f1(N56.neff_w)} when each bot is weighted by how often it trades.</p>
    <p class="v2-lead">The forty classic designs count as ${f1(C.neff)} and ${f1(C.neff_w)}. ${esc(newM)}’s plain bots are ${rule[a.N56]}.</p>

    <section class="v2-sec v2-sec-first" aria-labelledby="v3-same-h">
      <div class="col"><h2 id="v3-same-h">The same request, two models</h2></div>
      <figure class="v3-stacks">
        <div><h3 class="side-title">${esc(oldM)}: ${f1(N.neff)} minds</h3><div class="chart" data-s="N"></div></div>
        <div><h3 class="side-title">${esc(newM)}: ${f1(N56.neff)} minds</h3><div class="chart" data-s="N56"></div></div>
        <figcaption class="cap">Each badge is one bot. Bots stand in one stack when their position changes correlate on average above 0.5. The stacks are one way to cut the forty; the count of minds uses every correlation. From ${dataLink('v3.json')}, runs ${rid('e1-fix')} and ${rid(d.e1_run)}.</figcaption>
      </figure>
      <div class="col prose">
        <p>Is it the same trader? Put all ${m.n_included} plain bots of both models in one pool and they count as ${f1(m.neff)} minds. Two bots correlate at ${fmt(m.mean_corr_within_old, 2)} on average within ${esc(oldM)}, ${fmt(m.mean_corr_within_new, 2)} within ${esc(newM)}, and ${fmt(between, 2)} across the two. ${mergedRead} ${shared.length ? `${nwShared === N56.n_included ? `All ${words(nwShared)}` : cap1(words(nwShared))} of ${esc(newM)}’s bots share a stack with at least one of ${esc(oldM)}’s.` : `No stack holds bots of both models.`}</p>
      </div>
    </section>

    <section class="v2-sec" aria-labelledby="v3-count-h">
      <div class="col"><h2 id="v3-count-h">Counted, and weighted by trading</h2></div>
      <div class="result"><div class="chart" data-c="count"></div><p class="cap">The numbers at the right are minds and the bots that traded. Dot and 95% interval over thirty market tapes, not over draws of bots. From ${dataLink('v3.json')}, runs ${rid('e1-fix')}, ${rid('e1-stretch')} and ${rid(d.e1_run)}.</p></div>
      <div class="result"><div class="chart" data-c="weighted"></div><p class="cap">Each bot counts by its share of the pool’s trading. The tick is the ceiling if the bots were uncorrelated. From ${dataLink('v3.json')}, runs ${rid('e1-activity')} and ${rid(d.run_id)}.</p></div>
      <div class="col prose">
        <h3 class="minor">Has it changed since ${esc(oldM)}?</h3>
        ${changeText(d, 'N56-N', `The plain request, ${esc(newM)}`, esc(oldM))}
        ${changeText(d, 'P56-P', `The forty personas, ${esc(newM)}`, esc(oldM))}
        <p>The tape intervals hold the forty bots fixed, so they are narrow. The relabeling test asks the harder question: how often would a random split of the same eighty bots differ this much? We call something a change only when both agree. For scale, two draws of persona bots from ${esc(oldM)} itself gave ${f1(P.neff)} of ${P.n_included} and ${f1(P2.neff)} of ${P2.n_included}.</p>
        ${d.bins_check ? `<p>Checked after the fact, at the two other time scales part 1 used, the plain bots count as ${f1(d.bins_check.N56['1'])} (${esc(newM)}) and ${f1(d.bins_check.N['1'])} (${esc(oldM)}) step by step, and ${f1(d.bins_check.N56['50'])} and ${f1(d.bins_check.N['50'])} over 50 steps.</p>` : ''}
        <p>The persona bots of ${esc(newM)} count as ${f1(P56.neff)} minds of ${P56.n_included}, and ${f1(P56.neff_w)} weighted by trading. ${a.P56 === 'yes' ? 'They are below the classic designs on both measures.' : a.P56 === 'no' ? 'By the rule above they are not one mind: they are not below the classic designs on either measure.' : 'By the rule above the answer for them is mixed.'}</p>
      </div>
    </section>

    <section class="v2-sec" aria-labelledby="v3-price-h">
      <div class="col"><h2 id="v3-price-h">Do their trades follow prices?</h2></div>
      <div class="result"><div class="chart" data-c="price"></div><p class="cap">Both over 10 steps; the median is over a pool’s active bots. Grey: random traders that never read prices, the noise baseline of part 2. Tapes ${d.heldout.tapes[0]}–${d.heldout.tapes[d.heldout.tapes.length - 1]}. From ${dataLink('v3.json')}, runs ${rid(d.run_id)}, ${rid('final')} and ${rid('noise-baseline')}.</p></div>
      <div class="col prose"><p>Yes. The link between trades and prices in ${esc(newM)}’s plain bots is ${strength}: ${fmt(r('N56').median_abs_r_after_move, 3)} against ${fmt(r('N').median_abs_r_after_move, 3)}, with random traders at ${fmt(r('Z').median_abs_r_after_move, 3)}. It is detectable in ${det('N56')} of the new plain bots and ${det('P56')} of the new persona bots that trade, against ${det('Z')} random traders. So the bots are not trading at random. But the figure does not show that they read prices: ${pct(N56.passive_share, 0)} of the new plain bots’ volume is passive, and a market maker’s quotes are filled by price moves whether or not it looks at them. The random traders send only market orders, so they do not measure that part. The pools were scored on the tapes of part 2’s held-out test, which are no longer fresh.</p></div>
    </section>

    <section class="v2-sec" aria-labelledby="v3-how-h">
      <div class="col prose"><h2 id="v3-how-h">How it was done, and what it cannot show</h2>
        <p>The design, the measures and the rule for the answer were ${file('v3/DECLARATION.md', 'written down and committed')} before the first call. It is an exploratory replication, not a pre-registered test. The prompts are part 1’s, byte for byte; the market tapes and the scoring code are the same, and the scoring had to reproduce part 1’s numbers before it reported new ones.</p>
        <p>${g.calls} calls of at most ${g.cap} were used${g.retries ? `, ${words(g.retries)} of them automatic second attempts after a bot broke a sandbox rule` : ''}${g.limit_or_error_calls ? `, ${words(g.limit_or_error_calls)} lost to usage limits or errors` : ''}. ${g.pools.N56.valid + g.pools.P56.valid} of 80 bots passed validation${failed ? `; ${words(failed)} failed twice and stay in the record` : ''}${missingBots > 0 ? `; ${words(missingBots)} were not generated` : ''}. ${g.calls_with_exact_model === g.calls ? 'Every output' : `${g.calls_with_exact_model} outputs`} reported ${mname(d.models.N56)} as the model. No bot was edited.${dateOnly(d.generated_at) ? ` Part 3’s data were generated on ${esc(dateOnly(d.generated_at))}.` : ''}</p>
        <ul>
          <li>The command-line tool that ran the sessions had moved from version 2.1.348 (read from the owner’s session files; part 1 did not log it) to ${esc(andList(g.cli_versions.map((x) => x.split(' ')[0])))}. A difference between the models could come from the tool around them.</li>
          <li>This is one draw of forty bots per request. Another forty would give somewhat different numbers.</li>
          <li>The crash test was not repeated, and nobody measured profit.</li>
          <li>It is a simulation. It says nothing about real markets, or about how traders really prompt.</li>
        </ul>
        <p>${file('v3/results/aggregate/tables_v3.md', 'All tables')}, ${`<a href="${REPO_URL}/tree/main/v3/bots">the bots</a>`} and ${`<a href="${REPO_URL}/tree/main/v3/generation/raw">every raw output</a>`} are in the repository.</p>
      </div>
    </section>
  </div>`;

  const who: Record<string, string> = {
    N56: `Plain request, ${newM}`,
    N: `Plain request, ${oldM}`,
    P56: `Personas, ${newM}`,
    P: `Personas, ${oldM}`,
    C: 'Classic designs',
    Z: 'Random traders',
  };
  const order = ['N56', 'N', 'P56', 'P', 'C'];
  const isNew = (k: string): boolean => k.endsWith('56');
  // Mark rule (site-wide): filled = pre-registered in part 1; hollow = exploratory. The activity-weighted counts and the
  // price responses are exploratory for every pool.
  const count: Row[] = order.map((k) => ({ label: who[k], point: d.pools[k].neff_norm, ci: d.pools[k].neff_norm_ci95, explo: isNew(k), value: `${f1(d.pools[k].neff)} of ${d.pools[k].n_included}` }));
  const weighted: Row[] = order.map((k) => ({ label: who[k], point: d.pools[k].neff_w, ci: d.pools[k].neff_w_ci95, ref: d.pools[k].kish, explo: true, value: `${f1(d.pools[k].neff_w)} of ${f1(d.pools[k].kish)}` }));
  const price: Row[] = [...order, 'Z'].map((k) => ({ label: who[k], point: r(k).median_abs_r_after_move, explo: k !== 'Z', secondary: k === 'Z', tag: k === 'Z' ? 'noise floor' : undefined, value: fmt(r(k).median_abs_r_after_move, 3) }));
  const q = (s: string): HTMLElement => el.querySelector<HTMLElement>(s)!;
  const aria = (t: string, rows: Row[]): string => `${t} ${rows.map((x) => `${x.label} ${x.value}`).join(', ')}.`;
  const draw = (): void => {
    const tall = Math.max(...N.stack_sizes, ...N56.stack_sizes);
    drawStacks(q('[data-s="N"]'), N.stacks ?? [], tall, oldM);
    drawStacks(q('[data-s="N56"]'), N56.stacks ?? [], tall, newM);
    intervalChart(q('[data-c="count"]'), count, { domain: [0, 1], tick: (v) => fmt(v, 1), labelWidth: 230, axis: 'Minds per bot that traded (N<sub>eff</sub>/n). 1 = every bot independent.', aria: aria('Minds per bot by pool.', count) });
    intervalChart(q('[data-c="weighted"]'), weighted, { domain: [0, Math.max(...weighted.flatMap((x) => [x.point, x.ref]).filter(isNum))], tick: (v) => fmt(v, 0), labelWidth: 230, axis: 'Activity-weighted minds.', aria: aria('Activity-weighted minds by pool, with the ceiling.', weighted) });
    intervalChart(q('[data-c="price"]'), price, { domain: [0, Math.max(...price.map((x) => x.point).filter(isNum))], tick: (v) => fmt(v, 2), compact: 28, labelWidth: 260, axis: 'Correlation of position change with the previous price move, median absolute value.', aria: aria('Price response by pool.', price) });
  };
  draw();
  const body = q('.v3-page');
  let lastW = body.clientWidth;
  const ro = new ResizeObserver(() => {
    if (!body.isConnected) return ro.disconnect();
    if (body.clientWidth === lastW) return;
    lastW = body.clientWidth;
    draw();
  });
  ro.observe(body);
}
