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
  /** As reported by `claude -p`. A list when meta.json mixes models (e.g. replication pools). */
  model?: string | string[];
  /** Forward-compatible: model per pool, if the aggregate writes it. */
  models_by_pool?: Partial<Record<string, string | string[]>>;
  generated_month?: string;
  calls_used?: number;
  call_cap?: number;
  /** Exploratory (stretch) generation calls; the raised cap stretch_call_cap applies to all calls together. */
  stretch_calls_used?: number;
  stretch_call_cap?: number;
  prereg_commit?: string;
  prereg_locked_at?: string;
  pools?: Partial<Record<Pool, { generated?: number; valid?: number; failed?: number }>>;
  repo_url?: string;
  e1_run_id?: string;
  e2_run_id?: string;
  /** Before/after the post-lock sandbox fix (DEVIATIONS.md). Written by the aggregate. */
  fix_comparison?: FixComparison;
}

export interface BeforeAfter<T = number> {
  before?: T;
  after?: T;
}
export interface FixComparison {
  runs?: { before?: string[]; after?: string[] };
  e1?: Partial<Record<Pool, BeforeAfter & { before_neff?: number; after_neff?: number }>>;
  /** Pools P/C/N/none: mean largest gap (fraction). "P-C": the H3 difference with its CI. */
  e2?: Partial<Record<Pool | 'none', BeforeAfter>> & { 'P-C'?: BeforeAfter<{ point?: number; ci95?: CI }> };
  verdicts?: Partial<Record<'H1' | 'H2' | 'H3' | 'H3b', BeforeAfter<string>>>;
  /** Optional: ids of the bots the bug silenced (the site counts them; without it, it says "some"). */
  silenced?: string[];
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
  n_boot_nan?: number;
}
export interface Diff {
  point?: number;
  ci95?: CI;
  ci_bonferroni?: CI;
  n_boot_nan?: number;
}

// Outcome labels of onemind/verdicts.py. The site shows them verbatim and never re-derives them.
export type DirectionalOutcome = 'supported' | 'opposite' | 'no difference detected';
export type H2Outcome = 'supported' | 'contradicted' | 'inconclusive';
export type H3Summary = 'supported on both' | 'supported on one (H3)' | 'supported on one (H3b)' | 'supported on neither';

/** H1, H3, H3b. */
export interface Verdict {
  rule?: string;
  ci95?: CI;
  outcome?: DirectionalOutcome;
  supported?: boolean | null;
  ci_bonferroni?: CI;
  supported_bonferroni?: boolean | null;
}
/** H2, equivalence form with a margin in N_eff/n. */
export interface VerdictH2 {
  rule?: string;
  ci95?: CI;
  margin?: number;
  outcome?: H2Outcome;
  supported?: boolean | null;
  ci_excludes_0?: boolean | null;
  direction?: 'P more diverse than N' | 'P less diverse than N' | 'none detected';
  ci_bonferroni?: CI;
  supported_bonferroni?: boolean | null;
}

/** One pre-registered sensitivity analysis: same shape as the primary pools/diffs. */
export interface Sensitivity {
  pools?: Partial<Record<Pool, PoolE1>>;
  diffs?: Partial<Record<'C-P' | 'P-N' | 'C-N', Diff>>;
  threshold_frac_bins?: number;
  threshold_frac_tapes?: number;
  kept?: Partial<Record<Pool, string[]>>;
  dropped?: Partial<Record<Pool, string[]>>;
}
export interface ActivityE1 {
  n_bots?: number;
  zero_variance_bots?: string[];
  bots_disabled_on_any_tape?: string[];
  timeouts_total?: number;
  exceptions_total?: number;
  init_failures_total?: number;
  passive_share?: number | null;
  /** Share of 10-step bins in which the bot's position changed, per bot id. */
  frac_active_bins?: Record<string, number>;
}

/** Exploratory, post-hoc (run e1-subsets): N_eff/n of P bots above an activity threshold vs size-matched C subsets. */
export interface SubsetRow {
  n_P?: number;
  P_bots?: string[];
  P_neff_norm?: number;
  n_C_eligible?: number;
  C_sizematched_median?: number;
  C_sizematched_95?: CI;
  C_frac_subsets_at_or_above_P?: number;
}
export interface Subsets extends Stamped {
  exploratory?: boolean;
  post_hoc?: boolean;
  median_activity?: Partial<Record<Pool, number>>;
  thresholds?: Record<string, SubsetRow>;
  buy_and_hold_like?: Partial<Record<Pool, string[]>>;
  C_within_family_mean_corr?: Record<string, number>;
}
export interface WeightedNeff {
  neff_w?: number;
  kish_ceiling?: number;
  ratio?: number;
  neff_w_ci95?: CI;
}
export interface ActivityRobustness {
  run_id?: string;
  exploratory?: boolean;
  median_trade_steps_per_tape?: Record<string, number>;
  weighted?: Record<string, WeightedNeff>;
  weighted_diffs?: Record<string, { neff_w_point?: number; neff_w_ci95?: CI }>;
  weighted_volume?: Record<string, WeightedNeff>;
}
export interface E1 extends Stamped {
  bin_size?: number;
  n_tapes?: number;
  steps?: number;
  n_boot?: number;
  pools?: Partial<Record<Pool, PoolE1>>;
  diffs?: Partial<Record<'C-P' | 'P-N' | 'C-N', Diff>>;
  verdicts?: { H1?: Verdict; H2?: VerdictH2 };
  sensitivity?: Partial<Record<'bin1' | 'bin50' | 'active_only' | 'drop_mostly_disabled', Sensitivity>>;
  activity?: Partial<Record<Pool, ActivityE1>>;
  points?: { id: string; pool: Pool; x?: number | null; y?: number | null; cluster?: number | null }[];
  embedding_method?: string;
  subsets?: Subsets;
  /** Exploratory, post-hoc (run e1-activity): activity filters and activity-weighted N_eff. */
  activity_robustness?: ActivityRobustness;
  /** Behavior correlation matrix of the persona bots (rounded), ids in matrix order. */
  corr_P?: { ids?: string[]; matrix?: number[][] };
}

export interface PoolE2 {
  max_dev_mean?: number;
  max_dev_median?: number;
  excess_max_dev_mean?: number;
  recovery_median?: number;
  recovery_censored?: number;
  per_seed_max_dev?: number[];
  bots_disabled_total?: number;
  bot_timeouts_total?: number;
  bot_exceptions_total?: number;
  bots_init_failed_total?: number;
}
export interface E2 extends Stamped {
  n_seeds?: number;
  shock?: { step?: number; total_qty?: number; duration?: number };
  window?: number;
  pools?: Partial<Record<Pool | 'none', PoolE2>>;
  comparisons?: Record<string, { max_dev?: Diff; recovery_steps?: Diff; excess_max_dev?: Diff }>;
  verdicts?: { H3?: Verdict; H3b?: Verdict; H3_summary?: H3Summary };
  /** Pre-registered sensitivity: N_eff measured inside the E2 crash markets themselves. */
  closed_loop_neff?: {
    pools?: Partial<Record<Pool, PoolE1>>;
    diffs?: Partial<Record<'C-P' | 'P-N' | 'C-N', Diff>>;
    passive_mix?: Partial<Record<Pool, { maker_qty?: number; taker_qty?: number; passive_share?: number }>>;
  };
  per_seed_max_dev_by_seed?: Partial<Record<Pool | 'none', [number, number][]>>;
  /** Exploratory, post-hoc diagnostics (labelled so on the site). */
  diagnostics?: Diagnostics;
  /** Exploratory, post-hoc (run e2-loo): spike-robust measures and leave-one-out. */
  robustness?: Robustness;
  /** Exploratory, post-hoc (run e2-peaks): who held the best bid at each persona seed's largest gap. */
  peak_owners_P?: {
    run_id?: string;
    n_seeds?: number;
    all_identical_to_source?: boolean;
    /** Owner id ("P40", "MM", "none") -> seeds in which it held the best bid at the peak, and those seeds' share of the summed largest gaps. */
    main_best_bid_owner_at_peak?: Record<string, { seeds?: number; share_of_summed_max_dev?: number }>;
  };
}

export type RobustMeasure = 'max' | 'max_median5' | 'max_mean10' | 'p99' | 'p95' | 'mean' | 'steps_above_5pct';
export interface LooEntry {
  mean_max?: number;
  mean_max_median5?: number;
  delta_mean_max?: number;
  P_minus_C_max?: Diff;
  P_minus_C_max_median5?: Diff;
}
export interface Robustness extends Stamped {
  exploratory?: boolean;
  post_hoc?: boolean;
  robust_measures?: {
    per_pool_mean?: Partial<Record<Pool | 'none', Partial<Record<RobustMeasure, number>>>>;
    per_pool_median?: Partial<Record<Pool | 'none', Partial<Record<RobustMeasure, number>>>>;
    comparisons?: Partial<Record<'P-C' | 'N-C', Partial<Record<RobustMeasure, Diff>>>>;
    peak_in_shock_period?: Partial<Record<Pool | 'none', number>>;
  };
  leave_one_out_P?: Record<string, LooEntry>;
  largest_drop_when_removed?: Partial<Record<Pool, string[]>>;
  leave_one_out_top?: Partial<Record<Pool, Record<string, LooEntry>>>;
}

export interface DiagPool {
  max_dev_mid?: number;
  max_dev_two_sided?: number;
  max_dev_last_trade?: number;
  max_dev_vwap?: number;
  one_sided_steps_mean?: number;
  no_bid_steps_mean?: number;
  shock_filled_mean?: number;
  taker_sell_total_mean?: number;
  top_taker_sellers?: { bot: string; taker_sell_mean?: number; share?: number; net_change_mean?: number }[];
  top5_share_of_taker_selling?: number;
}
export interface Diagnostics extends Stamped {
  exploratory?: boolean;
  post_hoc?: boolean;
  per_pool?: Partial<Record<Pool | 'none', DiagPool>>;
  comparisons_P_C?: Partial<Record<'max_dev_mid' | 'max_dev_two_sided' | 'max_dev_last_trade' | 'max_dev_vwap', Diff & { n_pairs?: number }>>;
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
  bot_badges?: string[];
  bot_jackets?: (string | null)[];
  price_units?: string;
  bot_dq?: [number, number][][];
  /** Dominant owner per ladder level: bot id ("P40"), "MM" (background market maker) or "ZI" (background traders). */
  bid_owners?: string[][];
  ask_owners?: string[][];
  owner_badges?: Record<string, string>;
  trade_min?: (number | null)[];
  trade_max?: (number | null)[];
  trade_qty?: number[];
  replay_run_id?: string;
  selection?: string;
  exploratory_replay?: boolean;
}

export interface Twin {
  a: string;
  b: string;
  corr?: number;
  code_similarity?: number;
  token_jaccard?: number;
  ast_jaccard?: number;
}
export interface CodeVsBehavior {
  n_pairs?: number;
  spearman?: number;
  spearman_token_vs_behavior?: number;
  spearman_ast_vs_behavior?: number;
  mean_token_jaccard?: number;
  mean_ast_jaccard?: number;
  /** [token_jaccard, ast_jaccard, behavior_corr] (current) or [code_sim, behavior_corr] (older schema). */
  pairs?: number[][];
}
export interface E3 extends Stamped {
  exploratory?: boolean;
  twins?: Twin[];
  twin_threshold?: number;
  code_vs_behavior?: CodeVsBehavior | Partial<Record<Pool, CodeVsBehavior>>;
  traits?: { trait: string; feature: string; spearman?: number; n?: number }[];
}

// ---------------------------------------------------------------- bot explorer (scripts/explorer_data.py)
export interface ExplorerTwin {
  id: string; // "P/P39"
  corr?: number;
  token_jaccard?: number;
}
export interface ExplorerBot {
  activity?: number;
  mean_abs_position?: number;
  turnover?: number;
  fingerprint?: number[][];
  nearest?: ExplorerTwin | null;
  nearest_same_pool?: ExplorerTwin | null;
  crash?: { positions?: number[]; mean_shock_dq?: number; share_seeds_bought_into_shock?: number };
}
export interface Explorer extends Stamped {
  e1_run_id?: string;
  e2_run_id?: string;
  descriptive?: boolean;
  fingerprint?: { tapes?: number; every?: number; mids?: number[][] };
  crash?: { seed?: number; from?: number; to?: number; every?: number; shock?: [number, number] };
  bots: Record<string, ExplorerBot>;
}

// ---------------------------------------------------------------- market mixer (exploratory)
export interface MixerCell {
  ai_pool: 'P' | 'N';
  share: number;
  n_ai?: number;
  n_seeds?: number;
  censored?: number;
  max?: { mean?: number; ci95?: CI };
  max_median5?: { mean?: number; ci95?: CI };
  recovery?: { mean?: number; ci95?: CI };
  /** runs_with_<bot id> / max_without_<bot id>_runs (P cells only; may be null). */
  [k: string]: unknown;
}
export interface Mixer extends Stamped {
  exploratory?: boolean;
  seeds?: number[];
  cells?: MixerCell[];
}

// Dev-only fixtures. `import.meta.env.DEV` is statically false in a production build, so the
// minifier removes this branch and the fixture path never reaches site/dist.
export const FIXTURES: boolean =
  import.meta.env.DEV && new URLSearchParams(window.location.search).has('fixtures');

function url(name: string): string {
  // Dev only: ?mock=mixer,fix_comparison loads just those files from site/fixtures/mock/ on top of the
  // real data, to lay out sections whose data does not exist yet. Stripped from production builds.
  if (import.meta.env.DEV) {
    const mock = (new URLSearchParams(window.location.search).get('mock') ?? '').split(',');
    if (mock.includes(name)) return `/fixtures/mock/${name}.json`;
  }
  if (import.meta.env.DEV && FIXTURES) {
    // ?fixtures=<variant> swaps in e1/e2 from site/fixtures/<variant>/ (verdict-outcome variants);
    // everything else comes from the base fixture set.
    const v = new URLSearchParams(window.location.search).get('fixtures');
    if (v && /^[a-z0-9-]+$/.test(v) && (name === 'e1' || name === 'e2')) return `/fixtures/${v}/${name}.json`;
    return `/fixtures/${name}.json`;
  }
  return `${import.meta.env.BASE_URL}data/${name}.json`;
}

const cache = new Map<string, Promise<unknown>>();

/** The response of a download the inline script in index.html started before this module loaded, or null. */
function started(name: string): Promise<Response | null> {
  if (import.meta.env.DEV) return Promise.resolve(null);
  const pre = (window as unknown as { __omData?: Record<string, Promise<Response | null> | undefined> }).__omData;
  const p = pre?.[name];
  if (!p) return Promise.resolve(null);
  delete pre![name];
  return p;
}
/** Files that were requested and did not arrive (network error, HTTP error, not JSON). Sprint r3, critique item 1:
 *  the page says a file "did not load" instead of claiming the experiment has not run. */
const notLoaded = new Set<string>();
export const didNotLoad = (name: string): boolean => notLoaded.has(name.replace(/\.json.*$/, ''));

export function load<T>(name: string): Promise<T | null> {
  if (!cache.has(name)) {
    cache.set(
      name,
      // A request already started by the inline script in index.html (vite.config.ts, startHeroData) is used once;
      // if it failed, fetch again. The dev server always refetches.
      started(name)
        .then((r) => r ?? fetch(url(name), import.meta.env.DEV ? { cache: 'no-cache' } : undefined))
        .then((r) => {
          if (!r.ok) return null;
          const type = r.headers.get('content-type') ?? '';
          // A dev server answers unknown paths with index.html; treat that as missing.
          if (type.includes('text/html')) return null;
          return r.text().then((t) => {
            try {
              return JSON.parse(t);
            } catch {
              // Python's json.dumps writes bare NaN / Infinity for undefined values (v2.json: self_agreement of bots
              // that never traded). They are not JSON; read them as null (= missing) rather than losing the file.
              return JSON.parse(t.replace(/:\s*-?(?:NaN|Infinity)\b/g, ': null'));
            }
          });
        })
        .catch(() => null)
        .then((v) => {
          if (v === null) notLoaded.add(name);
          return v;
        }),
    );
  }
  return cache.get(name) as Promise<T | null>;
}

export const isNum = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v);
export const isCI = (v: unknown): v is CI =>
  Array.isArray(v) && v.length === 2 && isNum(v[0]) && isNum(v[1]);

/** Runs cb once the element is within `margin` px below the viewport or anywhere above it. Unlike a plain
 *  IntersectionObserver this also fires after a jump past the element (anchor links, End key). */
export function whenNear(el: Element, cb: () => void, margin = 1200): void {
  let done = false;
  const check = (): void => {
    if (done) return;
    // Not rendered (the story is hidden while a sub-page is shown): wait; the router re-checks on return.
    if (!el.getClientRects().length) return;
    if (el.getBoundingClientRect().top < window.innerHeight + margin) {
      done = true;
      window.removeEventListener('scroll', check);
      window.removeEventListener('resize', check);
      cb();
    }
  };
  window.addEventListener('scroll', check, { passive: true });
  window.addEventListener('resize', check, { passive: true });
  requestAnimationFrame(check);
}
