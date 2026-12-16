# Skeptic review: Phase 2 (strategy pools) and pre-lock state of Phase 3 (pre-registration)

Reviewer: skeptic (independent). Date: 2026-12-16. HEAD `bda1816`, working tree has an uncommitted fill of
`PREREGISTRATION.md` (reviewed as the candidate lock text).

## What I checked and how (evidence)

| Check | Command / method | Result |
|---|---|---|
| Byte identity bots/P,N vs raw | `uv run python scripts/verify_bots.py` | 80/80, sha256 `12bcdedc…8823f8` (matches PROGRESS) |
| Independent byte identity (does not trust status.json or `extract_code`) | own script: last call per bot in `calls.jsonl` → stdout JSON `result` → own fence regex → compare with `bots/<pool>/<id>.py` | 80/80 identical, every reply has exactly one code block, 80 files in bots/P+N |
| Hand edits | `git log --diff-filter=M -- bots generation/raw` | bots/P,N added once in `bda1816`, never modified; `calls.jsonl` only appended (1 line at `894e96e` → 82 at `bda1816`) |
| Prompt hashes | re-rendered all 81 attempt-1 prompts from committed `generation/prompts/*.txt` + `personas.yaml` with `generate.build_prompt`, compared to `prompt_sha256` | 81/81 match; N11 retry prompt re-rendered from `retry.txt` + a1 code + a1 error also matches; prompt files on disk hash to the logged sha |
| Templates at generation time | `git show 894e96e:<file>` sha vs HEAD | `interface.txt`, `persona.txt`, `neutral.txt`, `retry.txt`, `personas.yaml` unchanged |
| P vs N prompt | unified diff of rendered P01 vs N | Differ only in the framing line + card; interface block identical and present once in each; 1 distinct N prompt, 40 distinct P prompts, P ids = persona ids |
| Calls / cap / model | parsed `calls.jsonl` | 82 calls (1 smoke, 40 P a1, 40 N a1, 1 N a2) ≤ 120; all `models_reported == ["claude-opus-5-5"]`; all exit 0, no errors, no rate limits; identical cmd on every call |
| Isolation (D1) | stdout JSON of every call; `claude --help` | flags exist; `permission_denials` empty, 0 web searches, all `end_turn`; constant ~2.4k-token system overhead across all P and N calls (no CLAUDE.md / project context leaking) |
| Retry rule | status.json + N11 files; validated `N11_a1` code under final sandbox | one retry, fresh session, prompt = original + failed code + error; a1 also fails under the final sandbox (`global/nonlocal`), so D7 changes nothing |
| D7 re-validation | `uv run python scripts/revalidate.py` | P 40/40, N 40/40, C 40/40; output byte-identical to committed `generation/revalidation.json` |
| Ordering | commit times vs `started_at` | personas `05:49:44Z` < smoke `05:55:20Z` < prompts commit `05:56:57Z` < first P call `05:56:59Z`; C committed `05:58:14Z` |
| Pre-lock behavior | `results/_test_*` metas and `e1_bots.json`; grep of tests/scripts | only dummy pools A/B (pool hashes recorded) and C; no P/N run, no P/N use in tests; validation logs record only valid/error, not order counts |
| Tests | `uv run pytest -q` | 258 passed |
| RNG seeding hazards | grep `np.random` in bots | only P26, P34 use `np.random`, neither seeds it; no N or C bot uses it; E1 per-bot seeds are `(tape, "pool/id")` |

Disclosure about my own actions: I ran `scripts/revalidate.py` (as allowed; output byte-identical) and, by mistake,
`uv run python scripts/make_pool_c.py --help`, which ignores `--help` and rewrote `bots/C`. `git status` shows no diff,
so pool C regenerates byte-identically from the committed script (incidentally confirming C is deterministic). No other
writes outside this file.

No blocker found. Phase 2 is clean. The findings below are things to fix in the pre-registration text and analysis code
**before** the lock; once the lock commit exists, changing them becomes a deviation.

## Major

**M1. H2's verdict turns a non-rejection into "supported" — `scripts/analyze_e1.py:79-85`, `PREREGISTRATION.md:39-41`.**
`"supported": bool(lo <= 0)`. If the P−N CI is wide, e.g. [−0.10, +0.25], H2 counts as "supported" and the write-up would
headline "personas don't buy diversity" on what is really absence of evidence. That is the pattern CLAUDE.md's
"null result" rule exists to stop.
Fix (before lock): rewrite H2 as a three-way pre-registered reading: CI entirely below 0, so "P less diverse than N";
CI includes 0, so "no difference detected (CI […])"; CI entirely above 0, so "personas add diversity". Report the CI
width as well. If you want a "P is no more diverse" claim, pre-register an equivalence margin now, for example upper CI
bound < +0.05 in N_eff/n, and claim equivalence only when it is met. Change the `verdicts["H2"]` keys to match, and make
`aggregate.py` print the three-way label, not "supported".

**M2. The prereg does not pin the analysis code or the run IDs, so the analysis is not determined by "doc + committed code" — `PREREGISTRATION.md:1-3, 52-65`.**
The doc lists parameters but never says that `scripts/run_e1.py`, `analyze_e1.py`, `run_e2.py`, `analyze_e2.py`,
`onemind/{metrics,tape,market,sandbox}.py` and `experiments/e1.yaml`, `e2.yaml` at the lock commit are the analysis. It
also never names the primary runs (`e1-main`, `e2-main`). The runners accept `--n-tapes/--steps/--pools/--n-seeds`
overrides (`run_e1.py:66-71`, `run_e2.py:86-89`). The analyzers read the *current* yaml (`analyze_e1.py:62`,
`analyze_e2.py:36`), not the config saved in the run's meta. Nothing stops an analyst from running a "primary" with
different parameters, or with a dirty tree (`run_meta` records `git_dirty` but nothing checks it).
Fix: add a "Primary analysis" paragraph: exact commands (as in PROGRESS "Phase 4 commands"), run IDs, and the rule that
the code and configs at the lock commit are binding and any later change to them goes in DEVIATIONS.md. In
`analyze_e1/e2`, assert that `meta["config"]` equals the yaml, that `meta["git_dirty"]` is false and that seeds/steps
match, for run IDs `e1-main` and `e2-main`. Optionally make `run_e1/run_e2` refuse those run IDs unless
PREREGISTRATION.md says LOCKED and its sha matches PROGRESS.

## Minor

**m1. Pre-registered sensitivities are labelled "exploratory" in code and output — `analyze_e1.py:97`, `aggregate.py:240`.**
The prereg (`PREREGISTRATION.md:67-74`) lists bin sizes 1 and 50, and active-only, as *pre-registered* sensitivity
analyses. `aggregate.py` prints every `sensitivity` entry, active_only included, as "exploratory". Fix: label them
"pre-registered sensitivity (does not change verdicts)".

**m2. Unspecified resample counts and seeds for secondary analyses.** In code: bin-1/bin-50 use 2000 resamples with
seeds 8 and 57 (`analyze_e1.py:103`); active-only uses 2000 with seed 108 (`:113`); shuffled null seeds are 11–15
(`:92`); closed-loop N_eff uses seed 14 (`analyze_e2.py:93`). The prereg gives only "2,000" for the closed-loop analysis
and nothing for the rest. Fix: write these numbers into the prereg.

**m3. Active-only threshold: bin size not stated — `analyze_e1.py:107-110`.** "Nonzero behavior in ≥5% of bins" is
computed on the primary 10-step bins, and the same kept set is used for every bin size. Say so in
`PREREGISTRATION.md:68-69`.

**m4. Recovery-time definition differs from the text — `onemind/metrics.py:134-137` vs `PREREGISTRATION.md:64-66`.**
The code searches for the 50-step run only from the post-shock peak onward. Searching from the shock start, as the text
says, would often return 0. Runs that start after window step 950 count as censored. Fix: state "first 50-step run at or
after the peak of the deviation; censored if none begins by step 950 of the window".

**m5. E2 `__init__` failures are handled differently from E1 and are not in the prereg — `onemind/market.py:477-489`,
`scripts/run_e2.py:43-49, 101-109`.** In E1 a failed init gives a zero column (as pre-registered). In E2 the bot is
dropped from the market: slots become n−1 while capacity is still scaled by n. If this happens on only some seeds,
`np.stack(pos)` fails on ragged shapes, or columns stop lining up for closed-loop N_eff. E2 init also has a 2 s
wall-clock budget, while E1 init (`run_e1.py:43`) has none. Fix: in E2 keep failed bots as inert zero-position slots
with a fixed column per bot id, apply the same init budget in both experiments, and write the rule into the prereg.

**m6. Wall-clock timeouts break "same seed → byte-identical" and could differ by pool — `MarketConfig.tick_budget_s =
0.25`, `sandbox.py:238-256`.** With 7 parallel workers, a slow P/N bot can be disabled on one run and not on another.
The prereg does not mention the budgets. Fix: state them (0.25 s/tick, 2 s init) in the prereg. Report timeout counts
per pool next to N_eff. Re-run `e1-main`/`e2-main` once, compare hashes of the outputs, and record the result.

**m7. "Exclusions: only runs where the engine raised an error" has no implementation — `PREREGISTRATION.md:84-85`.**
An engine exception inside `pool.map` aborts the whole run. Nothing excludes a single seed or tape. Fix: either say
"none expected; an engine error aborts and is fixed and logged as a deviation", or catch per job, record the failure
and exclude that seed or tape from every pool (paired).

**m8. Disabled or saturated bots push N_eff toward n.** A bot disabled early, or pinned at ±max_position, contributes a
nearly independent, near-zero series and adds roughly one "mind". This is pre-registered and only partly covered by
active-only, but the direction is unequal if pools crash or saturate at different rates. Fix (optional, pre-lock only):
add a sensitivity that drops bots disabled on more than half the tapes, and report per-pool disablement next to every
N_eff (already planned in `activity`).

**m9. `ci()` silently drops NaN resamples — `onemind/metrics.py:109-113`.** Report the count of non-finite resamples
per pool in the summaries.

**m10. Zero-variance criterion is inconsistent: point estimate vs bootstrap — `metrics.py:37` (`sd > 0`) vs `:71`
(relative 1e-12).** The effect is negligible, but use one rule.

**m11. Multiple comparisons are not addressed.** Four primary tests (H1, H2, H3, H3b) at 95% with no correction. One
sentence in the prereg ("no multiplicity correction; each read at its own 95% CI") avoids a review complaint.

**m12. Disclosure gaps in DEVIATIONS.md.** Generation-time facts that should be in DEVIATIONS:
(a) the generator process ran code from `894e96e` (old sandbox, old `generate.py`). The sandbox (`18bccb0`) and
`generate.py` (`f32cc26`) changed during the run; D7 covers the sandbox, and the core prompt construction is verified
identical.
(b) The smoke call ran 1.5 min before the prompts commit; its prompt hash matches the committed template.
(c) Pool C was committed at `05:58:14Z`, about 1 min *after* P/N generation began (first P bot done about
`05:57:31Z`). "Written before generation" (caller's summary, PLAN wording) is not supported by commit time. "Committed
before any behavioral data" is supported. No behavior existed, but say it precisely.

**m13. Lock line format must match `aggregate.py:63`.** `prereg_info()` uses the regex
``PREREGISTRATION\.md locked at commit `<hex>`.*?sha256 `<64hex>` ``. If PROGRESS uses another format, `prereg_*` is
silently `None` on the site. Use exactly that format.

**m14. `run_e2.py:42` is dead code.** The pool-keyed `np.random.seed` is overwritten by `instantiate_bots` and then by
`Market.__init__`. Harmless; delete it or comment it to avoid interview questions.

## Things checked and not found (possible fake effects)

- No route to the fundamental: `Market.snapshot()` has no F, the tape stores F for diagnostics only, and replay passes
  only the copied snapshot plus own position and cash.
- No look-ahead: the snapshot at t is taken before the bot turn. Shadow fills use only step-t arrivals, generated after
  the bot turn of step t, same as in the closed loop.
- Paired treatment: the same tape seeds and the same bootstrap indices for all pools in E1. The same seeds,
  ZI stream (independent of book state), bot-turn permutation and global RNG seed in E2. Capacity 100/10 per bot for all
  pools at n=40. Behavior is position *changes* (`metrics.py:23-30`).
- C's parameter spread fixed before behavior: `make_pool_c.py` committed once at `7bac260`. The only pre-lock C
  behavior seen was the disclosed one-tape N_eff, and the bin size chosen after it is disclosed.

## Verdict: **pass with fixes**

Phase 2 is clean: provenance, byte identity, prompts, the retry rule, the call cap and isolation all verify
independently. Do not lock until M1 and M2 are fixed in the prereg text and code. m1–m7 and m11–m13 are cheap and should
go in the same pre-lock commit. After the lock, any of these changes is a deviation.

### PLAN.md acceptance checklist

Phase 2
- personas.yaml: 40 varied cards, committed before any generation: **met** (`ec455a8`, 05:49Z < first call 05:55Z)
- Pool P: 40 fresh sessions, identical template except the card: **met** (81/81 prompt hashes re-rendered; fresh temp
  dir and no-persistence per call)
- Pool N: 40 fresh sessions, identical neutral prompt: **met** (1 distinct prompt hash)
- Pool C: 40 bots from named literature designs, parameters spread: **met**; the paper says C was coded by the author:
  **met** (`docs/paper.md:57`)
- Validation and pre-registered retry rule; everything raw under generation/raw/: **met** (N11 retried once; D7
  re-validation 120/120, reproduced)
- Accept: three pools with pass/fail counts: **met**; call log and model name recorded: **met** (82 calls, all
  `claude-opus-5-5`); no generated file edited: **met** (independent hash check plus git history)

Phase 3
- Blanks filled using only pool sizes and pass rates: **met in working tree (uncommitted)**. Fills are model, counts and
  re-validation outcome only; no behavior used.
- Committed and hash recorded in PROGRESS.md: **not met** (still DRAFT; do after M1/M2)
- Analysis fully determined by doc and committed code: **not met** (M1, M2, m2–m7)
- No primary analysis before the lock: **met so far** (no `e1-main`/`e2-main`; `_test_*` used dummy pools A/B only)

## Re-check (pre-lock)

Reviewer: skeptic. HEAD `76fdf96`, tree clean. `uv run pytest -q`: 272 passed; `ruff check`: clean. No primary run
made, nothing run on bots/P or bots/N. Disclosure: a numpy-npz determinism probe I ran with the repo as cwd wrote
`x1.npz`/`x2.npz` to the repo root; I deleted them and `git status --untracked-files=all` is empty again. (Side result:
numpy 2.5.5 `savez_compressed` is byte-stable across runs, and untracked files at the repo root do not trip `git_dirty`.)

### Verified fixed
- **M1**: `onemind/verdicts.py` gives three-way directional labels and the H2 equivalence rule (margin 0.05; supported if
  hi < 0.05, contradicted if lo >= 0.05, else inconclusive). `analyze_e1/e2` and `aggregate.py` print `outcome`, and
  tests cover the edges. The margin is coherent: a one-sided non-superiority test read off a two-sided 95% CI, which is
  conservative compared with TOST at 90%. The same number appears in the prereg and the code, and no P/N data exists
  anywhere: the only result dirs are `_test_*` (pools A/B) and `bg-facts`, and there are no `e1_positions_{P,N}` or
  `e2_{P,N}` files. The summary records `margin`, so a later change would show.
- **M2 (partly, see R1 and R2)**: the binding section is in the prereg. Overrides are refused for all four IDs. The
  analyzers refuse a primary run if the saved config differs from the yaml, if `git_dirty` was set, or if the seeds
  differ. I checked that the guard will *not* wrongly block the real run: the JSON round-trip of both yamls equals
  `yaml.safe_load`, the seed lists match, and `results/` is outside the checked paths. The Makefile does not pass
  `--config`.
- **m2 (seeds equal code)**: bin1/bin50 = 7+1/7+50 = 8/57. active_only = 7+101 = 108. drop_mostly_disabled = 7+202 = 209.
  Closed-loop = 13+1 = 14. Null = 11+range(5) = 11–15. Primary: 10,000 resamples with seed 7 (E1), 10,000 with seed 13
  (E2). All match.
- **m1, m3, m7, m8, m10, m11, m12, m14**: fixed as described.
- **m4**: `crash_metrics` searches from `peak_i`, reports steps since the shock, is censored at 1000, and uses the
  pre-shock window 500–1499.
- **m5**: E2 columns are fixed per bot id via `names.index`. Capacity uses `len(classes)`. E1 init now goes through
  `call_with_budget`. `BotTimeout` is caught in both experiments.
- **m6**: budgets now in the text.
- **m9**: done for E1 (E2: see R6).

### Remaining (all in binding files, so fix in the lock commit)
- **R1 (major) The analysis-time code state is neither guarded nor recorded.** `scripts/analyze_e1.py:70-75`,
  `scripts/analyze_e2.py:42-44`, `onemind/verdicts.py:60-77`. `check_primary_meta` only checks the *run-time*
  `meta["git_dirty"]`. After a clean `e1-main` run, you can edit `H2_MARGIN`, `ACTIVITY_THRESHOLD` or a seed offset with
  a dirty tree and re-run `analyze_e1 --run-id e1-main`. It passes, and `primary_check.git_commit` then reports the
  *run* commit as if it were the analysis code. Fix: for primary IDs, call `runmeta.git_dirty(ROOT)` at analysis time and
  refuse if it is dirty. Record the analysis `git_commit` in the summary. Require
  `git diff --quiet <meta.git_commit> HEAD -- onemind scripts experiments bots`.
- **R2 (major, cheap) Nothing enforces "after the lock", and primary results can be overwritten.**
  `verdicts.py:52-57`, `run_e1.py:71,80`, `run_e2.py:93,101`. At `76fdf96` (clean tree, prereg DRAFT),
  `run_e1.py --run-id e1-main` followed by its analysis would pass every guard. `mkdir(exist_ok=True)` silently
  overwrites an earlier `e1-main`, together with its meta and commit. Fix: for primary IDs, refuse unless
  `PREREGISTRATION.md` contains `Status: **LOCKED**` and the tree is clean at *start*, and refuse if
  `results/<id>/*_meta.json` already exists.
- **R3 (minor) `git_commit` and `git_dirty` are read only at the end of the run** (`run_meta` is called after
  `pool.map`, `run_e1.py:95`, `run_e2.py:128`). A commit by another agent during a long run gets recorded with a clean
  tree, even though different code ran. Capture both at start and at end, and refuse on mismatch. (An edit during the run
  correctly blocks; that only costs a re-run.)
- **R4 (minor) `ci()` crashes on all-NaN input**: `onemind/metrics.py:103-107` raises `IndexError` when it gets an
  all-NaN array. A pool reduced to ≤1 bot gives an all-NaN bootstrap (reproduced on synthetic data), so if
  `active_only` or `drop_mostly_disabled` leaves a pool with ≤1 bot, `analyze_e1` dies before it writes
  `e1_summary.json`. Unlikely, but this is the binding code. Return `(nan, nan)`.
- **R5 (minor) m13 not actually done.** PROGRESS.md has no lock line ("format below" points at nothing). At lock, write
  exactly ``PREREGISTRATION.md locked at commit `<hex>` … sha256 `<64hex>` `` (the regex in `aggregate.py:63`).
- **R6 (minor) Some promised reports are not produced by any script.** Per-pool *timeout* counts (prereg "Bot
  budgets") are lumped into disablement: `analyze_e1.py:148`, `analyze_e2.py:61`; add `timeouts_total` per pool. The E2
  closed-loop summary lacks `n_boot_nan` (`analyze_e2.py:114`). The phrase "a small positive difference, below the
  margin" is not emitted anywhere (`aggregate.py:238` prints only `outcome`); `aggregate.py` is on the binding list, so
  emit it now or treat presentation text as non-binding.
- **R7 (minor) The re-run comparison is unspecified** (`PREREGISTRATION.md:118-120`). `*_meta.json` always differs
  (`created_at`, `elapsed_s`) and summaries contain `run_id`. State which files are compared: the array contents of
  `e1_positions_*`, `e1_mids`, `e2_*.npz`, plus `e1_stats`, `e1_tapes`, `e2_stats` and `e2_replay_*` JSON. Better,
  commit a small `scripts/compare_runs.py`.
- **R8 (major for publication, not lock-blocking; `site/` is not binding) The site still uses the old H2 rule.**
  `site/src/copy.ts:174-197`: a CI spanning 0 gets status `supported` and the text "which is the pre-registered support
  rule for H2"; a CI of (0.01, 0.04) gets "H2 … not supported". Both contradict the locked rule.
  `site/src/results.ts:176` has the old rule as fallback text. `h1Copy`/`h3Copy` derive their status from the CI instead
  of `verdicts.*.outcome`, the `Verdict` type in `data.ts:74` has no `outcome`, and H3b is absent. Fix before any
  publication.
- Cosmetic: the `crash_metrics` docstring (`metrics.py:127-129`) still says the search starts "from the shock start".

### Verdict: **fix first**
R1 and R2 are about 15 lines in `verdicts.py`, `run_e*.py` and `analyze_e*.py`, all binding files. Afterwards they would
be deviations. Put R3–R7 in the same commit. After that: ready to lock. R8 can follow the lock.

Phase 3 checklist update: blanks filled from counts only: **met**. Analysis determined by doc + committed code: **met
after R1/R2/R4/R7**. Committed + hash in PROGRESS: **not met** (pending; mind R5). No primary analysis before the lock:
**met** (verified: no P/N outputs exist).
