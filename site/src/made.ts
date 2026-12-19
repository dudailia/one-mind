// "How they were made": one persona card next to the raw, unedited code it produced,
// and the hidden twins from e3.json (exploratory).

import { badgeSvg, botHref, compareHref } from './badge';
import { cap1, classicPool, esc, fmt, missing, pct, source, tag, words } from './copy';
import { isNum, load, whenNear, type Bots, type CodeVsBehavior, type E1, type E3, type Meta, type Persona, type Personas, type Pool } from './data';

export interface MadeApi {
  showPersona: (id: string, scroll?: boolean) => void;
}

export function initMade(
  personasDoc: Personas | null,
  e3: E3 | null,
  meta: Meta | null,
  plainIds: string[] = [],
  e1: E1 | null = null,
  topBot: string | null = null,
): MadeApi {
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
  const nAll = (meta?.pools?.P?.generated ?? 0) + (meta?.pools?.N?.generated ?? 0) + (meta?.pools?.C?.generated ?? 0);
  intro.innerHTML = `
    <p>Each persona card went to a fresh, independent session with one instruction: write this trader's strategy as one block of Python against a fixed interface. The code is what came back, unedited.${counts} A second pool got the same request with no persona (under “No persona” in the list); a third holds ${classicPool(e1)}. ${nAll ? `<a href="#bots">All ${nAll} bots</a> have a page with their code and how they traded.` : '<a href="#bots">Every bot</a> has a page with its code and how it traded.'}${e3Sentence(e3)}</p>`;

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
    whenNear(grid, () => getBots().then(() => renderCode()), 600);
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
      <a class="card-badge" href="${botHref(`P/${p.id}`)}" aria-label="Open ${esc(p.badge)}’s page">${badgeSvg(esc(p.badge), p.jacket, 80, p.valid !== false)}</a>
      <h3>${esc(p.archetype ?? p.id)}</h3>
      <dl>${rows
        .filter(([, v]) => v)
        .map(([k, v]) => `<dt>${k}</dt><dd>${esc(v)}</dd>`)
        .join('')}</dl>
      ${p.voice ? `<blockquote>“${esc(p.voice)}”</blockquote>` : ''}
      ${p.valid === false ? '<p class="status">This bot failed validation after one automated retry. It stays in every count.</p>' : p.valid === true ? '' : '<p class="status">Validation status not available yet.</p>'}
      <p class="card-more"><a href="${botHref(`P/${p.id}`)}">How ${esc(p.badge)} traded, and its nearest twin</a></p>`;
  }

  function renderPlainCard(id: string): void {
    cardEl.innerHTML = `
      <a class="card-badge" href="${botHref(`N/${id}`)}" aria-label="Open ${esc(id)}’s page">${badgeSvg(esc(id), undefined, 80, true)}</a>
      <h3>No persona</h3>
      <p class="plain-note">${esc(id)} came from the same instruction as the persona bots, with the persona card left out. Its pit badge is grey because there is no trader behind it.</p>
      <p class="card-more"><a href="${botHref(`N/${id}`)}">How ${esc(id)} traded, and its nearest twin</a></p>`;
  }

  function renderCode(): void {
    if (!current) return;
    const [pool, id] = current.split('/');
    const name = pool === 'P' ? byId.get(id)?.badge ?? id : id;
    if (bots === undefined) {
      codeEl.innerHTML = `<h3>Code written for ${esc(name)}</h3><p class="missing">Loading the raw code.</p>`;
      return;
    }
    const bot = bots?.bots?.[current];
    if (!bots || !bot || !bot.code) {
      codeEl.innerHTML = `<h3>Code written for ${esc(name)}</h3>${missing('The raw code for this bot', 'bots.json', 'generation and validation')}`;
      return;
    }
    const lines = bot.code.split('\n').length;
    codeEl.innerHTML = `
      <h3>Code written for ${esc(name)}, ${lines} lines, unedited</h3>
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

  // ---- the closest pair (exploratory): one sentence, the two badges and a link to the compare view.
  // Critique round 2, MUST-1: no claim about what their cards share; the cards' beliefs are quoted so
  // the reader can judge. The bracket is ink, not Signal: these are not clones.
  const twins = (e3?.twins ?? []).filter((t) => byId.has(t.a) && byId.has(t.b));
  twins.sort((x, y) => (y.corr ?? 0) - (x.corr ?? 0));
  const thr = isNum(e3?.twin_threshold) ? fmt(e3!.twin_threshold!) : null;
  const holders = new Set(e1?.subsets?.buy_and_hold_like?.P ?? []);

  if (!e3) {
    twinsEl.innerHTML = missing('The closest pair of persona bots', 'e3.json', 'experiment E3');
  } else if (twins.length === 0) {
    twinsEl.innerHTML = `<p class="twin-line">${tag(false)}. No pair of different personas produced bots whose trading correlates above ${thr ?? 'the threshold'}. ${source('e3.json', e3)}</p>`;
  } else {
    let k = 0;
    const renderTwin = (): void => {
      const t = twins[k];
      const a = byId.get(t.a)!;
      const b = byId.get(t.b)!;
      const both = holders.has(a.id) && holders.has(b.id);
      // Iteration 5 (page length): the archetypes replace the quoted beliefs; they are shorter and still let
      // the reader see what the two cards have in common without the page claiming it.
      const who = (p: Persona): string => {
        const ctx = [p.era, p.archetype ? p.archetype.charAt(0).toLowerCase() + p.archetype.slice(1) : ''].filter(Boolean).map((x) => esc(x)).join(', ');
        return `<a href="${botHref(`P/${p.id}`)}">${esc(p.badge)}</a>${ctx ? ` (${ctx})` : ''}`;
      };
      const code = isNum(t.token_jaccard) ? `Of the four-token sequences in either file, ${pct(t.token_jaccard, 0)} appear in both` : isNum(t.code_similarity) ? `Their code similarity is ${fmt(t.code_similarity)}` : '';
      const hold = both ? 'both bots buy their position limit at the start of every tape and then hold' : '';
      const tail = code && hold ? `${code}; ${hold}` : code || (hold ? cap1(hold) : '');
      const rank = twins.length === 1 ? 'The closest pair' : k === 0 ? `The closest of ${words(twins.length)} pairs above ${thr ?? 'the threshold'}` : `Pair ${k + 1} of ${twins.length}`;
      const one = (p: Persona): string => `
        <a class="one" href="${botHref(`P/${p.id}`)}">
          ${badgeSvg(esc(p.badge), p.jacket, 56, p.valid !== false)}
          <span><span class="visually-hidden">${esc(p.badge)} </span>${esc(p.archetype ?? p.id)}</span>
        </a>`;
      twinsEl.innerHTML = `
        <div class="twin-row"><p class="twin-line">${tag(false)}. ${rank} of persona bots: ${who(a)} and ${who(b)}, whose trading correlates ${fmt(t.corr)} (position changes on the test tapes).${tail ? ` ${tail}.` : ''} <span class="src">${source('e3.json', e3)}</span></p>
        <div class="twin-side"><div class="twin-pair">
          ${one(a)}
          <div class="twin-link" aria-hidden="true"><svg viewBox="0 0 72 40" preserveAspectRatio="none"><path d="M4 6 V30 H68 V6" fill="none" stroke="var(--ink-2)" stroke-width="2" vector-effect="non-scaling-stroke"/></svg></div>
          ${one(b)}
        </div>
        <div class="twin-actions">
          <a class="btn quiet" href="${compareHref(`P/${a.id}`, `P/${b.id}`)}">Compare their code and trading</a>
          ${twins.length > 1 ? '<button type="button" class="btn quiet" data-act="next">Show the next pair</button>' : ''}
        </div></div></div>
        `;
      twinsEl.querySelector('[data-act="next"]')?.addEventListener('click', () => {
        k = (k + 1) % twins.length;
        renderTwin();
      });
    };
    renderTwin();
  }

  // Default: the persona bot whose removal moves the sell-shock result most (critique round 2, SHOULD-4),
  // read from e2.json; otherwise the first persona.
  const first = (topBot && byId.has(topBot) ? topBot : null) ?? personas[0]?.id;
  if (first) showPersona(first);
  return { showPersona };
}

/** One sentence from e3.json (exploratory), moved here from Results (critique round 2, removal #2):
 *  what the card predicted and whether similar code meant similar behavior. */
function e3Sentence(e3: E3 | null): string {
  if (!e3) return '';
  const cvbAny = e3.code_vs_behavior as Record<string, unknown> | undefined;
  const perPool = cvbAny && ('P' in cvbAny || 'N' in cvbAny || 'C' in cvbAny);
  const cvb = (perPool ? (cvbAny as Partial<Record<Pool, CodeVsBehavior>>).P : (cvbAny as CodeVsBehavior | undefined)) ?? undefined;
  const rho = cvb?.spearman_token_vs_behavior ?? cvb?.spearman;
  const find = (t: string, f: string) => (e3.traits ?? []).find((x) => x.trait === t && x.feature === f);
  const hor = find('horizon', 'activity')?.spearman;
  const risk = find('risk', 'activity')?.spearman;
  const parts: string[] = [];
  if (isNum(hor)) parts.push(`the card’s time horizon ${strength(hor) === 'negligible' ? 'did not predict' : `${strength(hor) === 'weak' ? 'weakly ' : ''}predicted`} how often a bot traded (Spearman ${fmt(hor)})`);
  if (isNum(risk)) parts.push(`its risk appetite ${strength(risk) === 'negligible' ? 'predicted almost nothing' : `${strength(risk) === 'weak' ? 'weakly ' : ''}predicted it`} (${fmt(risk)})`);
  if (isNum(rho))
    parts.push(
      strength(rho) === 'negligible'
        ? `similar code did not mean similar behavior (${fmt(rho)}${isNum(cvb?.n_pairs) ? `, ${cvb!.n_pairs} pairs` : ''})`
        : `bots with more similar code behaved ${rho > 0 ? 'more' : 'less'} alike, ${strength(rho)}ly (${fmt(rho)})`,
    );
  if (!parts.length) return '';
  const body = parts.length === 1 ? parts[0] : `${parts.slice(0, -1).join('; ')}, and ${parts[parts.length - 1]}`;
  // Iteration 6 (critique round 3, SHOULD-5): the last sentence of the intro paragraph, in body type, with its
  // source in caption style (it was a Newsreader margin note opening with a large "Exploratory." run-in).
  return ` Among the persona bots (exploratory), ${body}. <span class="src">${source('e3.json', e3)}</span>`;
}

function strength(r: number): string {
  const a = Math.abs(r);
  if (a < 0.1) return 'negligible';
  if (a < 0.3) return 'weak';
  if (a < 0.5) return 'moderate';
  return 'strong';
}
