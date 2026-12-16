import './styles.css';
import { FIXTURES, load, whenNear, type E1, type E2, type E3, type FixComparison, type Meta, type Mixer, type Personas, type Replay } from './data';
import { initHero } from './hero';
import { initMade } from './made';
import { initCrash } from './crash';
import { initResults } from './results';
import { renderStretch, type Stretch } from './stretch';
import { initMethod } from './method';
import { looShare, nPrimary, setPrimaryCount } from './copy';
import type { ExplorerContext, Route } from './explorer';

async function main(): Promise<void> {
  if (import.meta.env.DEV && FIXTURES) {
    const b = document.createElement('div');
    b.className = 'fixture-banner';
    b.textContent = 'FIXTURE DATA (dev only). Every value is synthetic layout filler, not a result.';
    document.body.appendChild(b);
  }

  // Replays, bots.json, explorer.json and mixer.json load lazily (critique round 2, SHOULD-11).
  const [meta, personas, e1, e2, e3] = await Promise.all([
    load<Meta>('meta'),
    load<Personas>('personas'),
    load<E1>('e1'),
    load<E2>('e2'),
    load<E3>('e3'),
  ]);
  if (import.meta.env.DEV && meta && !meta.fix_comparison) {
    // Dev only (?mock=fix_comparison): lay out the before/after note before the aggregate writes it.
    const fc = await load<FixComparison>('fix_comparison');
    if (fc) meta.fix_comparison = fc;
  }
  setPrimaryCount(nPrimary(e1, e2));
  const list = personas?.personas ?? [];

  const plainIds = (e1?.points ?? [])
    .filter((p) => p.pool === 'N')
    .map((p) => p.id.replace(/^N\//, ''))
    .sort();
  initMade(personas, e3, meta, plainIds, e1, looShare(e2)?.bot ?? null);
  initHero(personas, e1, e2, meta);
  initCrash((k) => load<Replay>(`replay_${k}`), e2, list);
  initMixer(list, e2?.window, e2?.n_seeds);
  initResults(e1, e2, e3, list);
  whenNear(document.getElementById('results')!, () => {
    load<Stretch>('stretch').then((st) => renderStretch(document.getElementById('results-body')!, st));
  });
  initMethod(meta, list.length || null, e1, e2, list);

  initRouter({ personas: list, e1, e2, e3, meta });
}

/** The market mixer renders nothing until site/data/mixer.json exists (no placeholder numbers). */
function initMixer(list: Personas['personas'], windowSteps?: number, nSeeds?: number): void {
  const host = document.getElementById('mixer')!;
  whenNear(document.getElementById('crash')!, () => {
    Promise.all([load<Mixer>('mixer'), load<Stretch>('stretch')]).then(([mx, st]) => {
      if (!mx || !Array.isArray(mx.cells) || !mx.cells.length) return;
      // Shock-independent runaways in the A1 prompt-variant pool (no P40 in it), from stretch.json.
      const a1 = (st?.e2 as { pools?: Record<string, { runaway?: { seeds_pre_or_twin_above?: number[] } }> } | undefined)?.pools?.A1?.runaway?.seeds_pre_or_twin_above;
      const other = Array.isArray(a1) ? { pool: 'A1', label: st?.pool_labels?.A1, runs: a1.length, of: nSeeds } : null;
      import('./mixer').then((m) => m.renderMixer(host, mx, list, windowSteps, other));
    });
  });
}

// ---------------------------------------------------------------- hash routes for the bot explorer
// #bots, #bot/P/P07, #compare/P/P25/P/P33. Anything else is the story page (and may be a section anchor).

function parse(hash: string): Route | null {
  const h = decodeURIComponent(hash.replace(/^#/, ''));
  if (h === 'bots') return { kind: 'bots' };
  let m = /^bot\/([PNC])\/([A-Za-z0-9_-]+)$/.exec(h);
  if (m) return { kind: 'bot', key: `${m[1]}/${m[2]}` };
  m = /^compare\/([PNC])\/([A-Za-z0-9_-]+)\/([PNC])\/([A-Za-z0-9_-]+)$/.exec(h);
  if (m) return { kind: 'compare', a: `${m[1]}/${m[2]}`, b: `${m[3]}/${m[4]}` };
  if (h === 'compare') return { kind: 'compare', a: '', b: '' };
  return null;
}

function initRouter(ctx: ExplorerContext): void {
  const mainEl = document.getElementById('main')!;
  const ex = document.getElementById('explorer')!;
  const storyTitle = document.title;
  let inExplorer = false;
  let storyScroll = 0;
  let explorerMod: Promise<typeof import('./explorer')> | null = null;

  const go = async (): Promise<void> => {
    const r = parse(window.location.hash);
    if (!r) {
      if (inExplorer) {
        inExplorer = false;
        ex.hidden = true;
        ex.innerHTML = '';
        mainEl.hidden = false;
        document.title = storyTitle;
        const id = window.location.hash.slice(1);
        const target = id && id !== 'story' ? document.getElementById(id) : null;
        if (target) target.scrollIntoView();
        else window.scrollTo(0, storyScroll);
      }
      return;
    }
    if (!inExplorer) storyScroll = window.scrollY;
    inExplorer = true;
    mainEl.hidden = true;
    ex.hidden = false;
    if (!explorerMod) explorerMod = import('./explorer');
    const mod = await explorerMod;
    await mod.renderExplorer(ex, r, ctx);
    window.scrollTo(0, 0);
    ex.querySelector<HTMLElement>('h1')?.focus({ preventScroll: true });
  };
  window.addEventListener('hashchange', () => void go());
  void go();
}

main();
