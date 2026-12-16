// Loads site/data/*.json (contract: site/data/SCHEMA.md). Every loader resolves to null when the
// file is missing or unreadable; sections then render an honest "not available yet" state.

export type Jacket = 'mustard' | 'oxblood' | 'pine' | 'cobalt' | 'plum';
export type Pool = 'P' | 'N' | 'C';
export type CI = [number, number];

interface Stamped {
  run_id?: string;
  generated_at?: string;
}

export interface Meta extends Stamped {
  model?: string;
  generated_month?: string;
  calls_used?: number;
  call_cap?: number;
  prereg_commit?: string;
  prereg_locked_at?: string;
  pools?: Partial<Record<Pool, { generated?: number; valid?: number; failed?: number }>>;
  repo_url?: string;
  e1_run_id?: string;
  e2_run_id?: string;
}

export interface Persona {
  id: string;
  badge: string;
  jacket: Jacket;
  archetype?: string;
  era?: string;
  venue?: string;
  horizon?: string;
  risk_appetite?: string;
  beliefs?: string;
  voice?: string;
  valid?: boolean | null;
  cluster?: number | null;
  x?: number | null;
  y?: number | null;
}
export interface Personas extends Stamped {
  personas: Persona[];
}

export interface Bot {
  pool: Pool;
  id: string;
  badge?: string;
  valid?: boolean;
  code?: string;
  prompt?: string;
  family?: string | null;
}
export interface Bots extends Stamped {
  bots: Record<string, Bot>;
}

export interface PoolE1 {
  n_bots?: number;
  n_included?: number;
  neff?: number;
  neff_ci95?: CI;
  neff_norm?: number;
  neff_norm_ci95?: CI;
  mean_corr?: number;
  null_neff_norm?: number;
}
export interface Diff {
  point?: number;
  ci95?: CI;
}
export interface Verdict {
  supported?: boolean | null;
  personas_add_diversity?: boolean | null;
  ci95?: CI;
  rule?: string;
}
export interface E1 extends Stamped {
  bin_size?: number;
  n_tapes?: number;
  steps?: number;
  n_boot?: number;
  pools?: Partial<Record<Pool, PoolE1>>;
  diffs?: Partial<Record<'C-P' | 'P-N' | 'C-N', Diff>>;
  verdicts?: { H1?: Verdict; H2?: Verdict };
}

export interface PoolE2 {
  max_dev_mean?: number;
  max_dev_median?: number;
  recovery_median?: number;
  recovery_censored?: number;
  per_seed_max_dev?: number[];
}
export interface E2 extends Stamped {
  n_seeds?: number;
  shock?: { step?: number; total_qty?: number; duration?: number };
  window?: number;
  pools?: Partial<Record<Pool | 'none', PoolE2>>;
  comparisons?: Record<string, { max_dev?: Diff; recovery_steps?: Diff }>;
  verdicts?: { H3?: Verdict };
}

export interface Replay extends Stamped {
  seed?: number;
  pool?: Pool;
  shock_step?: number;
  shock_end?: number;
  tick?: number;
  t: number[];
  mid: number[];
  f: number[];
  bids?: [number, number][][];
  asks?: [number, number][][];
  bot_ids?: string[];
  bot_dq?: [number, number][][];
}

export interface Twin {
  a: string;
  b: string;
  corr?: number;
  code_similarity?: number;
}
export interface E3 extends Stamped {
  exploratory?: boolean;
  twins?: Twin[];
  twin_threshold?: number;
  code_vs_behavior?: { spearman?: number; n_pairs?: number; pairs?: [number, number][] };
  traits?: { trait: string; feature: string; spearman?: number; n?: number }[];
}

// Dev-only fixtures. `import.meta.env.DEV` is statically false in a production build, so the
// minifier removes this branch and the fixture path never reaches site/dist.
export const FIXTURES: boolean =
  import.meta.env.DEV && new URLSearchParams(window.location.search).has('fixtures');

function url(name: string): string {
  if (import.meta.env.DEV && FIXTURES) return `/fixtures/${name}.json`;
  return `${import.meta.env.BASE_URL}data/${name}.json`;
}

const cache = new Map<string, Promise<unknown>>();

export function load<T>(name: string): Promise<T | null> {
  if (!cache.has(name)) {
    cache.set(
      name,
      fetch(url(name), { cache: 'no-cache' })
        .then((r) => {
          if (!r.ok) return null;
          const type = r.headers.get('content-type') ?? '';
          // A dev server answers unknown paths with index.html; treat that as missing.
          if (type.includes('text/html')) return null;
          return r.json();
        })
        .catch(() => null),
    );
  }
  return cache.get(name) as Promise<T | null>;
}

export const isNum = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v);
export const isCI = (v: unknown): v is CI =>
  Array.isArray(v) && v.length === 2 && isNum(v[0]) && isNum(v[1]);
