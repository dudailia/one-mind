import './styles.css';
import { FIXTURES, load, type E1, type E2, type E3, type Meta, type Personas, type Replay } from './data';
import { initHero } from './hero';
import { initMade } from './made';
import { initCrash } from './crash';
import { initResults } from './results';
import { initMethod } from './method';

async function main(): Promise<void> {
  if (import.meta.env.DEV && FIXTURES) {
    const b = document.createElement('div');
    b.className = 'fixture-banner';
    b.textContent = 'FIXTURE DATA (dev only). Every value is synthetic layout filler, not a result.';
    document.body.appendChild(b);
  }

  const [meta, personas, e1, e2, e3, rP, rC, rN, rNone] = await Promise.all([
    load<Meta>('meta'),
    load<Personas>('personas'),
    load<E1>('e1'),
    load<E2>('e2'),
    load<E3>('e3'),
    load<Replay>('replay_P'),
    load<Replay>('replay_C'),
    load<Replay>('replay_N'),
    load<Replay>('replay_none'),
  ]);
  const list = personas?.personas ?? [];

  const plainIds = (e1?.points ?? [])
    .filter((p) => p.pool === 'N')
    .map((p) => p.id.replace(/^N\//, ''))
    .sort();
  const made = initMade(personas, e3, meta, plainIds, e1);
  initHero(personas, e1, e2, meta, (key) => made.showPersona(key, true));
  initCrash({ P: rP, C: rC, N: rN, none: rNone }, e2, list);
  initResults(e1, e2, e3, list);
  initMethod(meta, list.length || null, e1, e2);
}

main();
