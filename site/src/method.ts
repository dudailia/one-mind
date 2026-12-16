// "Method, limits, and how to reproduce": short. Holds the verdict rules and the clustering method,
// which iteration 2 repeated in every caption. Repo links degrade to plain file paths while
// meta.json repo_url is empty.

import { cap1 as cap, dateOnly, esc, modelPhrase, words } from './copy';
import { isNum, type E1, type E2, type Meta } from './data';

/** Repo URL for a path, or null while meta.json repo_url is empty. */
export function repoLink(meta: Meta | null, path: string): string | null {
  const base = meta?.repo_url?.replace(/\/$/, '');
  if (!base) return null;
  return path ? `${base}/blob/main/${path}` : base;
}

export function initMethod(meta: Meta | null, nPersonas: number | null, e1: E1 | null = null, e2: E2 | null = null): void {
  const el = document.getElementById('method-body')!;
  const hasRepo = !!repoLink(meta, '');
  /** A link when the repo URL is known; otherwise the file path as plain text. */
  const L = (path: string, text: string): string => {
    const href = repoLink(meta, path);
    return href ? `<a href="${esc(href)}">${esc(text)}</a>` : `${esc(text)}${text === path ? '' : ` (<span class="path">${esc(path)}</span>)`}`;
  };
  const P = (path: string): string => (hasRepo ? L(path, path) : `<span class="path">${esc(path)}</span>`);
  const calls =
    isNum(meta?.calls_used) && isNum(meta?.call_cap)
      ? ` Generation has used ${meta!.calls_used} model calls so far, against a hard cap of ${meta!.call_cap}.`
      : ' The number of model calls used is not available yet.';
  const commit = meta?.prereg_commit;
  const locked = dateOnly(meta?.prereg_locked_at);
  const prereg = commit
    ? `The pre-registration, ${P('PREREGISTRATION.md')}, was committed as <span class="path">${esc(commit.slice(0, 12))}</span>${locked ? ` on ${esc(locked)}` : ''}, before any primary analysis ran on the full pools.`
    : `The pre-registration commit (${P('PREREGISTRATION.md')}) is not available yet.`;
  const n = nPersonas ? words(nPersonas) : 'The';

  const rules = [
    ['H1', e1?.verdicts?.H1?.rule],
    ['H2', e1?.verdicts?.H2?.rule],
    ['H3', e2?.verdicts?.H3?.rule],
    ['H3b', e2?.verdicts?.H3b?.rule],
  ].filter(([, r]) => r) as [string, string][];
  const clusterMethod = e1?.embedding_method;

  el.innerHTML = `
    <p>${nPersonas ? `${n.charAt(0).toUpperCase() + n.slice(1)} persona cards` : 'The persona cards'} were written before any code was generated; each went to its own headless session in an empty folder. ${cap(modelPhrase(meta))}.${calls} Bots run in a sandbox with an allow-list of Python features; a bot that fails validation gets one automated retry, then stays in the counts as failed. Generated code is never edited.</p>
    <p>Every bot trades the same pre-generated tapes; its behavior is its position change per 10-step bin. The effective number of minds is the participation ratio of the eigenvalues λ of a pool's correlation matrix, <span class="formula">N<sub>eff</sub> = (Σλ)² / Σλ²</span>. Intervals resample tapes (and seeds in the shock test) with the bots fixed.${clusterMethod ? ` The piles in the opening figure come from ${esc(clusterMethod.split(';')[0])}.` : ''} ${prereg}</p>
    ${rules.length ? `<details class="rules-d"><summary>How verdicts were assigned (the pre-registered rules, quoted)</summary><ul class="rules">${rules.map(([h, r]) => `<li><strong>${esc(h)}</strong>: ${esc(r)}.</li>`).join('')}</ul></details>` : '<p>The verdict rules are not available yet.</p>'}
    <p>Limits. This is a simulation: one synthetic ticker, FLSH, no real money, no live trading, no real exchange data. The bots come from one model in one month; nothing here shows that real markets behave this way. More in ${P('docs/limitations.md')}; the full method is in ${P('docs/paper.md')}.</p>
    <p>To check a number${hasRepo ? '' : ' (paths are relative to the project repository, which is not linked from this page yet)'}: read the rules in ${P('PREREGISTRATION.md')} and the deviations in ${P('DEVIATIONS.md')}; open the raw model outputs in ${P('generation/raw')} and the bots in ${P('bots')}; rebuild every number with ${P('scripts/aggregate.py')}. Each figure names its data file and run.</p>`;

  const foot = document.getElementById('foot')!;
  const when = dateOnly(meta?.generated_at);
  foot.innerHTML = `<p>ONE MIND is a simulation study by Ilia Duda. Every number on this page is read at load time from the site's data files${meta?.run_id ? `, generated from run ${esc(meta.run_id)}` : ''}${when ? ` on ${esc(when)}` : ''}. Synthetic ticker FLSH. No real companies, people, money or exchange data.${hasRepo ? ` Source: ${L('', 'repository')}.` : ''}</p>`;
}
