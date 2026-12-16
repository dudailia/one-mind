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

  const [meta, personas, e1, e2, e3, rP, rC, rN] = await Promise.all([
    load<Meta>('meta'),
    load<Personas>('personas'),
    load<E1>('e1'),
    load<E2>('e2'),
    load<E3>('e3'),
    load<Replay>('replay_P'),
    load<Replay>('replay_C'),
    load<Replay>('replay_N'),
  ]);
  const list = personas?.personas ?? [];

  const made = initMade(personas, e3, meta);
  initHero(personas, e1, meta, (id) => made.showPersona(id, true));
  initCrash({ P: rP, C: rC, N: rN }, e2, list);
  initResults(e1, e2, e3, meta);
  initMethod(meta, list.length || null);
}

main();
