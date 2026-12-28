import './styles.css';
import { FIXTURES, load, whenNear, type E1, type E2, type E3, type FixComparison, type Meta, type Personas, type Replay } from './data';
import { initHero } from './hero';
import { initMade } from './made';
import { initCrash } from './crash';
import { initResults } from './results';
import { renderStretch, replicationPointer, type Stretch } from './stretch';
import { initFoot, initMethod } from './method';
import { footDate, looShare, nPrimary, setPrimaryCount } from './copy';
import type { ExplorerContext, Route } from './explorer';
import { storyOutcome } from './outcome';
import type { V2Data } from './v2';
import type { V3Data } from './v3';

async function main(): Promise<void> {
  // The script has started: the inline 4 s fallback in index.html no longer reveals the static shell; the hero shows once
  // the data has written it (or written its "did not load" state).
  document.documentElement.classList.add('booted');
  if (import.meta.env.DEV && FIXTURES) {
    const b = document.createElement('div');
    b.className = 'fixture-banner';
    b.textContent = 'FIXTURE DATA (dev only). Every value is synthetic layout filler, not a result.';
    document.body.appendChild(b);
  }
  if (import.meta.env.DEV && new URLSearchParams(window.location.search).get('mock')) {
    const b = document.createElement('div');
    b.className = 'fixture-banner';
    b.textContent = `FIXTURE MOCK (dev only): ${new URLSearchParams(window.location.search).get('mock')}. Those values are synthetic layout filler, not results.`;
    document.body.appendChild(b);
  }

  // Sprint r3 (lead's Lighthouse on /#v2: CLS up to 0.95, and the route downloaded the story's bots.json and replays):
  // the story page is built only when it is shown. On a sub-route (#v2, #scanner, #bot/...) the inline script in
  // index.html has already hidden <main> before the first paint (html.sub), so nothing above the route moves, and
  // the story's sections (and their lazy data) wait until the reader goes back to the story.
  // The four files below were requested by the inline script in index.html (vite.config.ts); every route reads them.
  const [meta, personas, e1, e2] = await Promise.all([load<Meta>('meta'), load<Personas>('personas'), load<E1>('e1'), load<E2>('e2')]);
  setPrimaryCount(nPrimary(e1, e2));
  initFoot(meta);
  const list = personas?.personas ?? [];
  const ctx: ExplorerContext = { personas: list, e1, e2, e3: null, meta };

  let storyP: Promise<void> | null = null;
  const story = (): Promise<void> => (storyP ??= initStory(ctx, personas));
  initRouter(ctx, story);
}

/** Builds the story page: the hero first (written before e3 is awaited, so the headline and dek do not wait on data
 *  the first screen does not show), then the sections. Replays, bots.json, stretch and v2 load when their section
 *  nears the viewport (whenNear ignores sections that are not rendered). */
async function initStory(ctx: ExplorerContext, personas: Personas | null): Promise<void> {
  const { meta, e1, e2 } = ctx;
  const list = ctx.personas;
  initHero(personas, e1, e2, meta);
  const e3 = await load<E3>('e3');
  ctx.e3 = e3;
  if (import.meta.env.DEV && meta && !meta.fix_comparison) {
    // Dev only (?mock=fix_comparison): lay out the before/after note before the aggregate writes it.
    const fc = await load<FixComparison>('fix_comparison');
    if (fc) meta.fix_comparison = fc;
  }

  const plainIds = (e1?.points ?? [])
    .filter((p) => p.pool === 'N')
    .map((p) => p.id.replace(/^N\//, ''))
    .sort();
  initMade(personas, e3, meta, plainIds, e1, looShare(e2)?.bot ?? null);
  initCrash((k) => load<Replay>(`replay_${k}`), e2, list);
  initResults(e1, e2, e3, list);
  whenNear(document.getElementById('results')!, () => {
    load<Stretch>('stretch').then((st) => {
      const body = document.getElementById('results-body')!;
      renderStretch(body, st);
      const ptr = replicationPointer(st);
      if (ptr) document.querySelector('.h3-explo')?.insertAdjacentHTML('beforeend', ptr);
      // The market mixer has its own page (iteration 6, MUST-1); one sentence and a link stay here.
      const link = document.createElement('p');
      link.className = 'mixer-link';
      link.innerHTML = 'Exploratory: a <a href="#mixer">market mixer</a> varies the share of AI-written bots (separate page).';
      body.appendChild(link);
    });
  });
  initMethod(meta, list.length || null, e1, e2, list);
  // Part 2 entry: while the held-out test has not run, a status line (critique v2-1, fix 3); once v2.json has a `final`
  // block, a one-line outcome generated from it (iteration 10, outcome.ts). Loaded only near the section.
  const part2 = document.getElementById('part-2');
  if (part2) {
    whenNear(part2, () => {
      load<V2Data>('v2').then((v2) => {
        const el = document.getElementById('part2-status');
        footDate(v2?.generated_at);
        if (!el || !v2) return;
        const line = storyOutcome(v2);
        if (line) {
          el.innerHTML = line;
          el.classList.add('v2-outcome');
        } else if (!v2.final) el.textContent = 'The held-out test has not run yet.';
        else return;
        el.hidden = false;
      });
    });
  }
  // Part 3 entry: one line generated from v3.json; the heading asks the question and the line answers it.
  const part3 = document.getElementById('part-3');
  if (part3) {
    whenNear(part3, () => {
      void Promise.all([load<V3Data>('v3'), import('./v3')]).then(([v3, mod]) => {
        const el = document.getElementById('part3-status');
        if (!el || !v3) return;
        el.innerHTML = mod.v3Line(v3);
        el.classList.add('v2-outcome');
        el.hidden = false;
      });
    });
  }
}

// ---------------------------------------------------------------- hash routes for the bot explorer
// #bots, #bot/P/P07, #compare/P/P25/P/P33, #mixer (the exploratory market mixer, its own page since
// iteration 6). Anything else is the story page (and may be a section anchor).

type AnyRoute = Route | { kind: 'mixer' } | { kind: 'v2' } | { kind: 'v3' } | { kind: 'scanner'; key: string | null };

function parse(hash: string): AnyRoute | null {
  const h = decodeURIComponent(hash.replace(/^#/, ''));
  if (h === 'bots') return { kind: 'bots' };
  if (h === 'mixer') return { kind: 'mixer' };
  if (h === 'v2') return { kind: 'v2' };
  if (h === 'v3') return { kind: 'v3' };
  if (h === 'scanner') return { kind: 'scanner', key: null };
  const sc = /^scanner\/([A-Za-z0-9_-]+\/[A-Za-z0-9_-]+)$/.exec(h);
  if (sc) return { kind: 'scanner', key: sc[1] };
  let m = /^bot\/([PNC])\/([A-Za-z0-9_-]+)$/.exec(h);
  if (m) return { kind: 'bot', key: `${m[1]}/${m[2]}` };
  m = /^compare\/([PNC])\/([A-Za-z0-9_-]+)\/([PNC])\/([A-Za-z0-9_-]+)$/.exec(h);
  if (m) return { kind: 'compare', a: `${m[1]}/${m[2]}`, b: `${m[3]}/${m[4]}` };
  if (h === 'compare') return { kind: 'compare', a: '', b: '' };
  return null;
}

function initRouter(ctx: ExplorerContext, story: () => Promise<void>): void {
  const mainEl = document.getElementById('main')!;
  const ex = document.getElementById('explorer')!;
  const root = document.documentElement;
  const storyTitle = document.title;
  let inExplorer = false;
  let storyBuilt = false;
  let storyScroll = 0;
  let explorerMod: Promise<typeof import('./explorer')> | null = null;
  let mixerMod: Promise<typeof import('./mixer')> | null = null;
  let v2Mod: Promise<typeof import('./v2')> | null = null;
  let v3Mod: Promise<typeof import('./v3')> | null = null;
  let scanMod: Promise<typeof import('./scanner')> | null = null;

  const go = async (): Promise<void> => {
    const r = parse(window.location.hash);
    if (!r) {
      const first = !storyBuilt;
      storyBuilt = true;
      if (inExplorer || first) {
        const wasExplorer = inExplorer;
        inExplorer = false;
        ex.hidden = true;
        ex.innerHTML = '';
        root.classList.remove('sub');
        mainEl.hidden = false;
        document.title = storyTitle;
        await story();
        if (wasExplorer || window.location.hash.length > 1) {
          const id = window.location.hash.slice(1);
          const target = id && id !== 'story' ? document.getElementById(id) : null;
          if (target) target.scrollIntoView();
          else window.scrollTo(0, storyScroll);
        }
        // Sections that waited while <main> was hidden check their distance again (whenNear).
        window.dispatchEvent(new Event('scroll'));
      }
      return;
    }
    if (!inExplorer && storyBuilt) storyScroll = window.scrollY;
    inExplorer = true;
    root.classList.add('sub');
    mainEl.hidden = true;
    ex.hidden = false;
    if (r.kind === 'scanner') {
      if (!scanMod) scanMod = import('./scanner');
      const sm = await scanMod;
      // When only the chosen bot changed, keep the reader's scroll position and focus (the module moves focus).
      if (await sm.renderScanner(ex, r.key, { personas: ctx.personas, meta: ctx.meta })) return;
    } else if (r.kind === 'v2') {
      if (!v2Mod) v2Mod = import('./v2');
      const vm = await v2Mod;
      ex.innerHTML = '';
      await vm.renderV2Page(ex, { personas: ctx.personas, e1: ctx.e1, e2: ctx.e2, meta: ctx.meta });
    } else if (r.kind === 'v3') {
      if (!v3Mod) v3Mod = import('./v3');
      const v3m = await v3Mod;
      ex.innerHTML = '';
      await v3m.renderV3Page(ex);
    } else if (r.kind === 'mixer') {
      if (!mixerMod) mixerMod = import('./mixer');
      const mm = await mixerMod;
      await mm.renderMixerPage(ex, { personas: ctx.personas, e2: ctx.e2 });
    } else {
      if (!explorerMod) explorerMod = import('./explorer');
      const mod = await explorerMod;
      await mod.renderExplorer(ex, r, ctx);
    }
    window.scrollTo(0, 0);
    ex.querySelector<HTMLElement>('h1')?.focus({ preventScroll: true });
  };
  // The skip link (critique round 4, SHOULD-8): on sub-pages it moves focus to the page's heading instead of
  // navigating back to the story page's results.
  const skip = document.querySelector<HTMLAnchorElement>('a.skip');
  skip?.addEventListener('click', (e) => {
    if (!inExplorer) return;
    e.preventDefault();
    ex.querySelector<HTMLElement>('h1')?.focus();
  });
  const syncSkip = (): void => {
    if (skip) skip.textContent = inExplorer ? 'Skip to the content' : 'Skip to the results';
  };
  window.addEventListener('hashchange', () => void go().then(syncSkip));
  void go().then(syncSkip);
}

main();
