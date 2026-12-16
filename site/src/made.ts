// "How they were made": one persona card next to the raw, unedited code it produced,
// and the hidden twins from e3.json (exploratory).

import { badgeSvg } from './badge';
import { classicPool, esc, fmt, missing, pct, source, tag, words } from './copy';
import { isNum, load, type Bots, type E1, type E3, type Meta, type Persona, type Personas, type Twin } from './data';

export interface MadeApi {
  showPersona: (id: string, scroll?: boolean) => void;
}

export function initMade(personasDoc: Personas | null, e3: E3 | null, meta: Meta | null, plainIds: string[] = [], e1: E1 | null = null): MadeApi {
  const personas = personasDoc?.personas ?? [];
  const byId = new Map(personas.map((p) => [p.id, p]));
  const intro = document.getElementById('made-intro')!;
  const grid = document.getElementById('made-grid')!;
  const twinsEl = document.getElementById('twins')!;

  const pools = meta?.pools;
  const nP = personas.length;
  const counts =
    isNum(pools?.P?.valid) && isNum(pools?.P?.generated)
      ? pools!.P!.valid === pools!.P!.generated
        ? ` All ${words(pools!.P!.generated!)} persona bots passed validation.`
        : ` Of the ${words(pools!.P!.generated!)} persona bots, ${words(pools!.P!.valid!)} passed validation; failures stay in the counts, shown greyed.`
      : '';
  intro.innerHTML = `
    <p>Each persona card went to a fresh, independent session with one instruction: write this trader's strategy as one block of Python against a fixed interface. The code is what came back, unedited.${counts} A second pool got the same request with no persona (under “No persona” in the list); a third holds ${classicPool(e1)}.</p>`;

  if (!nP) {
    grid.innerHTML = missing('The persona cards', 'personas.json', 'scripts/aggregate.py');
  }

  // ---- persona card + code
  let bots: Bots | null | undefined;
  let botsPromise: Promise<Bots | null> | null = null;
  const getBots = (): Promise<Bots | null> => {
    if (!botsPromise) botsPromise = load<Bots>('bots').then((b) => (bots = b));
    return botsPromise;
  };

  let current = '';
  const cardEl = document.createElement('div');
  cardEl.className = 'persona-card';
  const codeEl = document.createElement('div');
  codeEl.className = 'code-pane';

  if (nP) {
    const left = document.createElement('div');
    const pick = document.createElement('div');
    pick.className = 'persona-pick';
    pick.innerHTML = `
      <label for="persona-select">Bot</label>
      <select id="persona-select"><optgroup label="Persona bots">${personas.map((p) => `<option value="P/${esc(p.id)}">${esc(p.badge)}, ${esc(p.archetype ?? p.id)}</option>`).join('')}</optgroup>${
        plainIds.length ? `<optgroup label="No persona (plain request)">${plainIds.map((id) => `<option value="N/${esc(id)}">${esc(id)}, no persona</option>`).join('')}</optgroup>` : ''
      }</select>`;
    left.append(pick, cardEl);
    grid.append(left, codeEl);
    const sel = pick.querySelector('select')!;
    sel.addEventListener('change', () => showPersona(sel.value));
    // Code is large; fetch it only when the section approaches the viewport.
    const io = new IntersectionObserver(
      (e) => {
        if (e.some((x) => x.isIntersecting)) {
          io.disconnect();
          getBots().then(() => renderCode());
        }
      },
      { rootMargin: '600px' },
    );
    io.observe(grid);
  }

  function renderCard(p: Persona): void {
    const rows: [string, string | undefined][] = [
      ['Era', p.era],
      ['Venue', p.venue],
      ['Horizon', p.horizon],
      ['Risk', p.risk_appetite],
      ['Beliefs', p.beliefs],
    ];
    cardEl.innerHTML = `
      <div class="card-badge">${badgeSvg(esc(p.badge), p.jacket, 80, p.valid !== false, `Badge ${esc(p.badge)}`)}</div>
      <h4>${esc(p.archetype ?? p.id)}</h4>
      <dl>${rows
        .filter(([, v]) => v)
        .map(([k, v]) => `<dt>${k}</dt><dd>${esc(v)}</dd>`)
        .join('')}</dl>
      ${p.voice ? `<blockquote>“${esc(p.voice)}”</blockquote>` : ''}
      ${p.valid === false ? '<p class="status">This bot failed validation after one automated retry. It stays in every count.</p>' : p.valid === true ? '' : '<p class="status">Validation status not available yet.</p>'}`;
  }

  function renderPlainCard(id: string): void {
    cardEl.innerHTML = `
      <div class="card-badge">${badgeSvg(esc(id), undefined, 80, true, `Badge ${esc(id)}, no persona`)}</div>
      <h4>No persona</h4>
      <p class="plain-note">${esc(id)} came from the same instruction as the persona bots, with the persona card left out. Its pit badge is grey because there is no trader behind it.</p>`;
  }

  function renderCode(): void {
    if (!current) return;
    const [pool, id] = current.split('/');
    const name = pool === 'P' ? byId.get(id)?.badge ?? id : id;
    if (bots === undefined) {
      codeEl.innerHTML = `<h4>Code written for ${esc(name)}</h4><p class="missing">Loading the raw code.</p>`;
      return;
    }
    const bot = bots?.bots?.[current];
    if (!bots || !bot || !bot.code) {
      codeEl.innerHTML = `<h4>Code written for ${esc(name)}</h4>${missing('The raw code for this bot', 'bots.json', 'generation and validation')}`;
      return;
    }
    const lines = bot.code.split('\n').length;
    codeEl.innerHTML = `
      <h4>Code written for ${esc(name)}, ${lines} lines, unedited</h4>
      <pre class="code" tabindex="0" aria-label="Raw generated code for ${esc(name)}"><code>${esc(bot.code)}</code></pre>
      ${bot.prompt ? `<details><summary>Show the full prompt</summary><pre class="code"><code>${esc(bot.prompt)}</code></pre></details>` : ''}
      <p class="cap">${source('bots.json', bots)}</p>`;
  }

  function showPersona(key: string, scroll = false): void {
    const k = key.includes('/') ? key : `P/${key}`;
    const [pool, id] = k.split('/');
    if (pool === 'P') {
      const p = byId.get(id);
      if (!p) return;
      renderCard(p);
    } else if (pool === 'N' && plainIds.includes(id)) {
      renderPlainCard(id);
    } else return;
    current = k;
    const sel = document.getElementById('persona-select') as HTMLSelectElement | null;
    if (sel) sel.value = k;
    renderCode();
    if (scroll) {
      getBots().then(() => renderCode());
      document.getElementById('made')!.scrollIntoView({ behavior: 'auto', block: 'start' });
      (document.getElementById('persona-select') as HTMLElement | null)?.focus({ preventScroll: true });
    }
  }

  const codeSim = (t: Twin): string =>
    isNum(t.token_jaccard)
      ? `; their code shares ${pct(t.token_jaccard, 0)} of its tokens (Jaccard ${fmt(t.token_jaccard)})`
      : isNum(t.code_similarity)
        ? `; code similarity ${fmt(t.code_similarity)}`
        : '';

  // ---- hidden twins (exploratory): folded into this section as one sentence, the pair and a button
  const twins = (e3?.twins ?? []).filter((t) => byId.has(t.a) && byId.has(t.b));
  twins.sort((x, y) => (y.corr ?? 0) - (x.corr ?? 0));
  const thr = isNum(e3?.twin_threshold) ? fmt(e3!.twin_threshold!) : null;
  const holders = new Set(e1?.subsets?.buy_and_hold_like?.P ?? []);
  const lc = (s?: string): string => (s ? s.charAt(0).toLowerCase() + s.slice(1) : '');

  if (!e3) {
    twinsEl.innerHTML = missing('The hidden twins', 'e3.json', 'experiment E3');
  } else if (twins.length === 0) {
    twinsEl.innerHTML = `<p class="twin-line">${tag(false)}. No pair of different personas produced bots whose trading correlates above ${thr ?? 'the threshold'}. ${source('e3.json', e3)}</p>`;
  } else {
    let k = 0;
    let showCode = false;
    const renderTwin = (): void => {
      const t = twins[k];
      const a = byId.get(t.a)!;
      const b = byId.get(t.b)!;
      const both = holders.has(a.id) && holders.has(b.id);
      const what = both
        ? ` What they share: both buy their position limit at the start of every tape and then hold${codeSim(t)}.`
        : `${codeSim(t).replace(/^; t/, ' T')}.`;
      const one = (p: Persona): string => `
        <div class="one">
          ${badgeSvg(esc(p.badge), p.jacket, 64, p.valid !== false, `Badge ${esc(p.badge)}`)}
          <p>${esc(p.archetype ?? p.id)}${p.era ? `, ${esc(p.era)}` : ''}</p>
        </div>`;
      twinsEl.innerHTML = `
        <div class="twin-row"><p class="twin-line">${tag(false)}. ${twins.length === 1 ? 'One pair of' : `${words(twins.length)} pairs of`} hidden twins. ${esc(a.badge)} (${esc(lc(a.archetype))}) and ${esc(b.badge)} (${esc(lc(b.archetype))}) have nothing in common on their cards, yet their bots' trading correlates ${fmt(t.corr)}.${what}</p>
        <div class="twin-pair">
          ${one(a)}
          <div class="twin-link" aria-hidden="true"><svg viewBox="0 0 72 40" preserveAspectRatio="none"><path d="M4 6 V30 H68 V6" fill="none" stroke="var(--signal)" stroke-width="3" vector-effect="non-scaling-stroke"/></svg></div>
          ${one(b)}
        </div></div>
        <div class="twin-actions">
          <button type="button" class="btn quiet" data-act="code" aria-expanded="${showCode}">${showCode ? 'Hide their code' : 'Compare their code'}</button>
          ${twins.length > 1 ? '<button type="button" class="btn quiet" data-act="next">Show the next twins</button>' : ''}
        </div>
        <div class="twin-code" ${showCode ? '' : 'hidden'}></div>
        <p class="cap">Correlation of position changes on the E1 test tapes; code overlap is the Jaccard similarity of token sets. ${source('e3.json', e3)}</p>`;
      twinsEl.querySelector('[data-act="next"]')?.addEventListener('click', () => {
        k = (k + 1) % twins.length;
        renderTwin();
      });
      twinsEl.querySelector('[data-act="code"]')!.addEventListener('click', () => {
        showCode = !showCode;
        renderTwin();
      });
      if (showCode) {
        const box = twinsEl.querySelector('.twin-code') as HTMLElement;
        box.innerHTML = '<p class="missing">Loading the raw code.</p>';
        getBots().then((bs) => {
          const pane = (p: Persona): string => {
            const code = bs?.bots?.[`P/${p.id}`]?.code;
            return code
              ? `<div class="code-pane"><h4>${esc(p.badge)}</h4><pre class="code" tabindex="0"><code>${esc(code)}</code></pre></div>`
              : `<div class="code-pane"><h4>${esc(p.badge)}</h4>${missing('This code', 'bots.json', 'generation and validation')}</div>`;
          };
          box.innerHTML = pane(a) + pane(b);
        });
      }
    };
    renderTwin();
  }

  const first = twins[0]?.a ?? personas[0]?.id;
  if (first) showPersona(first);
  return { showPersona };
}
