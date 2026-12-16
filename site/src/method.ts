// "Method, limits, and how to reproduce": short, linked to the repo.

import { dateOnly, esc, modelPhrase, words } from './copy';
import { isNum, type Meta } from './data';

/** Repo link. The lead sets meta.json repo_url; until then links are relative to the repo root. */
export function repoLink(meta: Meta | null, path: string): string {
  const base = meta?.repo_url?.replace(/\/$/, '');
  return base ? `${base}/blob/main/${path}` : `../${path}`;
}

export function initMethod(meta: Meta | null, nPersonas: number | null): void {
  const el = document.getElementById('method-body')!;
  const L = (path: string, text: string): string => `<a href="${esc(repoLink(meta, path))}">${esc(text)}</a>`;
  const calls =
    isNum(meta?.calls_used) && isNum(meta?.call_cap)
      ? ` The whole generation used ${meta!.calls_used} model calls against a hard cap of ${meta!.call_cap}.`
      : ' The number of model calls used is not available yet.';
  const commit = meta?.prereg_commit;
  const locked = dateOnly(meta?.prereg_locked_at);
  const prereg = commit
    ? `The ${L('PREREGISTRATION.md', 'pre-registration')} was committed as <code>${esc(commit)}</code>${locked ? ` on ${esc(locked)}` : ''}, before any primary analysis ran on the full pools.`
    : `The ${L('PREREGISTRATION.md', 'pre-registration')} commit is not available yet.`;
  const n = nPersonas ? words(nPersonas) : 'The';
  el.innerHTML = `
    <p>${nPersonas ? `${n.charAt(0).toUpperCase() + n.slice(1)} persona cards` : 'The persona cards'} were written before any code was generated. Each went to its own fresh, headless session in an empty folder, with no tools and no shared history. The same instruction without a persona produced a second pool, and a third pool holds classic strategy designs written by hand. These are ${modelPhrase(meta)}.${calls} Every bot runs in a sandbox with an allow-list of Python features; a bot that fails validation gets one automated retry with the error message, then stays in the counts as failed. Generated code is never edited.</p>
    <p>To count minds, every bot trades the same set of pre-generated market tapes. Its behavior is the series of its position changes. The correlation matrix of those series across a pool has eigenvalues λ; the effective number of minds is their participation ratio, <span class="formula">N<sub>eff</sub> = (Σλ)² / Σλ²</span>. Intervals come from bootstrap resampling over tapes. ${prereg}</p>
    <p>Limits. This is a simulation: one synthetic ticker, FLSH, no real money, no live trading, no real exchange data. The bots come from one model in one month; another model, another prompt or another month could behave differently, and nothing here shows that real markets behave this way. The ${L('docs/limitations.md', 'limitations')} page lists the rest, and the ${L('docs/paper.md', 'paper')} has the full method.</p>
    <p>To check a number yourself:</p>
    <ol>
      <li>Read the ${L('PREREGISTRATION.md', 'pre-registered rules')} and any ${L('DEVIATIONS.md', 'deviations')} from them.</li>
      <li>Open the raw model outputs in ${L('generation/raw', 'generation/raw')} and the validated bots in ${L('bots', 'bots')}.</li>
      <li>Rebuild every number on this page from saved results with ${L('scripts/aggregate.py', 'scripts/aggregate.py')}; each figure here names the file and run it came from.</li>
    </ol>`;

  const foot = document.getElementById('foot')!;
  const when = dateOnly(meta?.generated_at);
  foot.innerHTML = `<p>ONE MIND is a simulation study by Ilia Duda. Every number on this page is read at load time from the site's data files${meta?.run_id ? `, generated from run ${esc(meta.run_id)}` : ''}${when ? ` on ${esc(when)}` : ''}. Synthetic ticker FLSH. No real companies, people, money or exchange data. Source: ${L('', 'repository')}.</p>`;
}
