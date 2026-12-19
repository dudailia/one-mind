// "Method, limits, and how to reproduce": short. Holds the verdict rules and the clustering method,
// which iteration 2 repeated in every caption. Repo links degrade to plain file paths while
// meta.json repo_url is empty.

import { botHref } from './badge';
import { PAPER_PDF } from './config';
import { dateOnly, rid, esc, fmt, modelPhrase, pct, signed, words } from './copy';
import { isCI, isNum, type E1, type E2, type FixComparison, type Meta, type Persona } from './data';
import { e1Disablements, e2Disablements } from './results';

/** Repo URL for a path, or null while meta.json repo_url is empty. */
export function repoLink(meta: Meta | null, path: string): string | null {
  const base = meta?.repo_url?.replace(/\/$/, '');
  if (!base) return null;
  if (!path) return base;
  // Directories (no file extension in the last segment, e.g. generation/raw, bots) use /tree/; files use /blob/.
  const isDir = !/\.[A-Za-z0-9]+$/.test(path.split('/').pop() ?? '');
  return `${base}/${isDir ? 'tree' : 'blob'}/main/${path}`;
}

export function initMethod(meta: Meta | null, nPersonas: number | null, e1: E1 | null = null, e2: E2 | null = null, personas: Persona[] = []): void {
  const el = document.getElementById('method-body')!;
  const hasRepo = !!repoLink(meta, '');
  /** A link when the repo URL is known; otherwise the file path as plain text. */
  const L = (path: string, text: string): string => {
    const href = repoLink(meta, path);
    return href ? `<a href="${esc(href)}">${esc(text)}</a>` : `${esc(text)}${text === path ? '' : ` (<span class="path">${esc(path)}</span>)`}`;
  };
  const P = (path: string): string => (hasRepo ? L(path, path) : `<span class="path">${esc(path)}</span>`);
  // Iteration 6 (critique round 3, MUST-2; lead's correction): the raised cap of 250 applies to all calls
  // together, so the total is the sum of the two fields and the cap is printed against it.
  const cu = meta?.calls_used;
  const scu = meta?.stretch_calls_used;
  const calls = isNum(cu) && isNum(meta?.call_cap)
    ? isNum(scu)
      ? ` Generation used ${cu} model calls for the pre-registered pools (cap ${meta!.call_cap}), then ${scu} exploratory calls, ${cu + scu} in all${isNum(meta?.stretch_call_cap) ? `, after the owner raised the cap to ${meta!.stretch_call_cap} for the exploratory pools (${L('DEVIATIONS.md', 'DEVIATIONS.md')}, D3)` : ''}.`
      : ` Generation used ${cu} model calls for the pre-registered pools (cap ${meta!.call_cap}).`
    : ' The number of model calls used is not available yet.';
  // Models from models_by_pool: the pre-registered generated pools are P and N; any other model is exploratory.
  const mbp = meta?.models_by_pool ?? {};
  const asList = (v: string | string[] | undefined): string[] => (Array.isArray(v) ? v : v ? [v] : []);
  const preModels = [...new Set([...asList(mbp.P), ...asList(mbp.N)])];
  const extraModels = [...new Set(Object.entries(mbp).filter(([k]) => k !== 'P' && k !== 'N').flatMap(([, v]) => asList(v)))].filter((m) => !preModels.includes(m));
  const month = meta?.generated_month;
  const modelsLimit = preModels.length
    ? `The pre-registered pools come from ${preModels.length === 1 ? `one model (${esc(preModels[0])})` : esc(preModels.join(' and '))}${month ? ` in one month (${esc(month)})` : ''}${extraModels.length ? `; the exploratory replication adds ${esc(extraModels.join(' and '))} pools` : ''}.`
    : `The bots come from Claude models${month ? ` in ${esc(month)}` : ''} (the model list is not available yet).`;
  // "No bot timed out ..." is said once here instead of under every chart (critique round 3, SHOULD-3).
  const d1 = e1Disablements(e1).trim();
  const d2 = e2Disablements(e2).trim();
  const allZero = /^No bot/.test(d1) && /^No bot/.test(d2);
  const disabled = allZero ? ' No bot timed out, raised an exception or failed to start on any test tape or in any seed.' : `${d1 ? ` ${d1}` : ''}${d2 ? ` ${d2}` : ''}`;
  const tapes = isNum(e1?.n_tapes) ? ` ${e1!.n_tapes}` : '';
  const boots = isNum(e1?.n_boot) ? ` (${e1!.n_boot.toLocaleString('en-US')} bootstrap resamples)` : '';
  const commit = meta?.prereg_commit;
  const locked = dateOnly(meta?.prereg_locked_at);
  const prereg = commit
    ? `The pre-registration, ${P('PREREGISTRATION.md')}, was committed as <span class="path">${esc(commit.slice(0, 12))}</span>${locked ? ` on ${esc(locked)}` : ''}, before any primary analysis ran on the full pools.`
    : `The pre-registration commit (${P('PREREGISTRATION.md')}) is not available yet.`;
  const n = nPersonas ? words(nPersonas) : 'The';
  // TODO-LEAD: meta.json repo_url drives every repository link below (and the footer); while it is empty,
  // paths render as plain text.

  const rules = [
    ['H1', e1?.verdicts?.H1?.rule],
    ['H2', e1?.verdicts?.H2?.rule],
    ['H3', e2?.verdicts?.H3?.rule],
    ['H3b', e2?.verdicts?.H3b?.rule],
  ].filter(([, r]) => r) as [string, string][];
  const clusterMethod = e1?.embedding_method;

  const fx = fixNote(meta?.fix_comparison, L, personas, [meta?.e1_run_id, meta?.e2_run_id]);
  el.innerHTML = `
    <p>${nPersonas ? `${n.charAt(0).toUpperCase() + n.slice(1)} persona cards` : 'The persona cards'} were written before any code was generated; each went to its own headless session in an empty folder. The pre-registered pools are ${modelPhrase(meta)}.${calls} Bots run in a sandbox with an allow-list of Python features; a bot that fails validation gets one automated retry, then stays in the counts as failed. Generated code is never edited.${disabled}</p>
    ${fx.main}
    <p>Every bot trades the same${tapes} pre-generated tapes; its behavior is its position change over each ${isNum(e1?.bin_size) ? words(e1!.bin_size) : 'ten'}-step stretch. The effective number of minds is the participation ratio of the eigenvalues λ of a pool's correlation matrix, <span class="formula">N<sub>eff</sub> = (Σλ)² / Σλ²</span>. Intervals resample tapes (and seeds in the shock test) with the bots fixed${boots}.${clusterMethod ? ` The piles in the opening figure come from ${esc(clusterMethod.split(';')[0]).replace(/ - /g, ' − ')}.` : ''} ${prereg}</p>
    ${rules.length ? `<details class="rules-d"><summary>How verdicts were assigned (the pre-registered rules, quoted)</summary><ul class="rules">${rules.map(([h, r]) => `<li><strong>${esc(h)}</strong>: ${esc(r)}.</li>`).join('')}</ul></details>` : '<p>The verdict rules are not available yet.</p>'}
    ${fx.note}
    <p>Limits. This is a simulation: one synthetic ticker, FLSH, no real money, no live trading, no real exchange data. ${modelsLimit} Nothing here shows that real markets behave this way. More in ${P('docs/limitations.md')}; the full method is in ${P('docs/paper.md')}${hasRepo ? ` (also as a ${L(PAPER_PDF, 'PDF')})` : ''}.</p>
    <p>To check a number: each figure names its data file (linked) and run; ${P('scripts/aggregate.py')} rebuilds every file from the saved results, next to the raw model outputs in ${P('generation/raw')} and the bots in ${P('bots')}${hasRepo ? '' : ' (paths in the project repository, not linked from this page yet)'}.</p>`;
}

/** The footer, on every route (sprint r3: sub-routes no longer build the story page, which used to write it). */
export function initFoot(meta: Meta | null): void {
  const hasRepo = !!repoLink(meta, '');
  const L = (path: string, text: string): string => {
    const href = repoLink(meta, path);
    return href ? `<a href="${esc(href)}">${esc(text)}</a>` : esc(text);
  };
  const foot = document.getElementById('foot')!;
  const when = dateOnly(meta?.generated_at);
  foot.innerHTML = `<p>One Mind is a simulation study by Ilia Duda. Every number on this page is read at load time from the site's data files${when ? `, generated on ${esc(when)}` : ''}<span class="foot-v2"></span>, from the runs named in each caption. Synthetic ticker FLSH. No real companies, people, money or exchange data. Also here: <a href="#bots">every bot’s page</a>, the exploratory <a href="#mixer">market mixer</a>, <a href="#v2">part 2: uncorrelated, not more resilient</a> and the <a href="#scanner">crowding scanner</a>.${hasRepo ? ` Source: ${L('', 'repository')}; the paper as a ${L(PAPER_PDF, 'PDF')}.` : ''}</p>`;
}

/** The post-lock sandbox fix, from meta.json fix_comparison: one short sentence for the main column
 *  (iteration 6, SHOULD-7: a deviation that cut the primary H3 effect belongs in the body) and the
 *  before → after detail as a margin note. */
function fixNote(fc: FixComparison | undefined, L: (path: string, text: string) => string, personas: Persona[], current: (string | undefined)[]): { main: string; note: string } {
  if (!fc) return { main: '', note: '' };
  const POOL: Record<string, string> = { P: 'persona bots', C: 'classic designs', N: 'plain-prompt bots' };
  const arrow = (a: string, b: string): string => (a === b ? `${a} (unchanged)` : `${a} → ${b}`);
  const parts: string[] = [];
  // A pool is "unchanged" only if both minds per bot (2 dp) and minds (1 dp) print the same (iteration 5:
  // persona bots went 27.0 -> 27.9 minds while minds per bot stayed 0.75, which iteration 4 called unchanged).
  const changed: string[] = [];
  const same: string[] = [];
  for (const k of ['P', 'C', 'N'] as const) {
    const v = fc.e1?.[k];
    if (!isNum(v?.before) || !isNum(v?.after)) continue;
    const hasN = isNum(v!.before_neff) && isNum(v!.after_neff);
    const normSame = fmt(v!.before) === fmt(v!.after);
    const nSame = !hasN || fmt(v!.before_neff, 1) === fmt(v!.after_neff, 1);
    if (normSame && nSame) same.push(`${POOL[k]} ${fmt(v!.after)}`);
    else
      changed.push(
        `${POOL[k]} ${normSame ? fmt(v!.after) : `${fmt(v!.before)} → ${fmt(v!.after)}`}${hasN && !nSame ? ` (${fmt(v!.before_neff, 1)} → ${fmt(v!.after_neff, 1)} minds)` : ''}`,
      );
  }
  const e1p = [...changed, ...(same.length ? [`${same.length > 1 ? `${same.slice(0, -1).join(', ')} and ${same[same.length - 1]}` : same[0]} unchanged`] : [])];
  if (e1p.length) parts.push(`minds per bot, ${e1p.join(', ')}`);
  const pc = fc.e2?.['P-C'];
  let h3Short = '';
  if (isNum(pc?.before?.point) && isNum(pc?.after?.point)) {
    h3Short = `H3 effect ${signed(pc!.before!.point! * 100, 1)} → ${signed(pc!.after!.point! * 100, 1)} points`;
    const ci = (c: unknown): string => (isCI(c) ? ` [${fmt(c[0] * 100, 1)}, ${fmt(c[1] * 100, 1)}]` : '');
    parts.push(`persona minus classic largest gap ${signed(pc!.before!.point! * 100, 1)}${ci(pc!.before!.ci95)} → ${signed(pc!.after!.point! * 100, 1)}${ci(pc!.after!.ci95)} points`);
  } else if (isNum(fc.e2?.P?.before) && isNum(fc.e2?.P?.after)) {
    parts.push(`mean largest gap in persona markets ${pct(fc.e2!.P!.before, 1)} → ${pct(fc.e2!.P!.after, 1)}`);
  }
  const vs = (['H1', 'H2', 'H3', 'H3b'] as const)
    .map((h) => {
      const v = fc.verdicts?.[h];
      return v?.before && v?.after ? `${h} ${arrow(esc(v.before), esc(v.after))}` : '';
    })
    .filter(Boolean);
  const allSame = (['H1', 'H2', 'H3', 'H3b'] as const).every((h) => !fc.verdicts?.[h] || fc.verdicts[h]!.before === fc.verdicts[h]!.after);
  if (vs.length)
    parts.push(
      allSame
        ? `verdicts unchanged (${(['H1', 'H2', 'H3', 'H3b'] as const).filter((h) => fc.verdicts?.[h]?.after).map((h) => `${h} ${esc(fc.verdicts![h]!.after!)}`).join(', ')})`
        : `verdicts ${vs.join(', ')}`,
    );
  const sil = fc.silenced?.filter(Boolean) ?? [];
  const silBadges = sil.map((id) => {
    const p = personas.find((q) => q.id === id.replace(/^P\//, ''));
    return p ? `<a href="${botHref(`P/${p.id}`)}">${esc(p.badge)}</a>` : esc(id);
  });
  const who = sil.length ? `${words(sil.length)} persona ${sil.length === 1 ? 'bot' : 'bots'} (${silBadges.join(', ')})` : 'some persona bots';
  const runs = fc.runs?.before?.length && fc.runs?.after?.length ? `Runs ${fc.runs.before.map(rid).join(', ')} → ${fc.runs.after.map(rid).join(', ')}.` : '';
  const fromRerun = !!fc.runs?.after?.length && current.every((r) => r && fc.runs!.after!.includes(r));
  const shortBits = [h3Short, vs.length ? (allSame ? 'verdicts unchanged' : `verdicts ${vs.join(', ')}`) : '', L('DEVIATIONS.md', 'DEVIATIONS.md')].filter(Boolean);
  const main = `<p>A sandbox bug found after the pre-registration silenced ${who}; ${fromRerun ? 'every primary number on this page comes from the re-run after the fix' : 'the experiments were re-run after the fix'} (${shortBits.join('; ')}).</p>`;
  const note = parts.length || runs ? `<p class="fix-note">${parts.length ? `Before → after the fix: ${parts.join('; ')}.` : ''} ${runs}</p>` : '';
  return { main, note };
}
