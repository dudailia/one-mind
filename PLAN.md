# ONE MIND — overnight plan

## Phase 0 — Setup and related work (~40 min)
- [x] Skeleton, `uv` project, ruff, pytest, CI (GitHub Actions: lint + tests), `.gitignore`.
- [x] Related work: AI/LLM-generated trading strategies; algorithmic herding and crowding; model monoculture as systemic risk (regulator and academic writing); agent-based market simulators; measures of strategy crowding and effective dimensionality.
- [x] `docs/related_work.md`: 8–15 sources actually opened, one line each on relevance and how ONE MIND differs. Five-sentence novelty statement; if someone already did exactly this, say so and sharpen the angle.

## Phase 1 — Market engine (~2 h)
- [ ] Fundamental value: GBM + Poisson jumps. Background liquidity: zero-intelligence traders and an Avellaneda–Stoikov market maker so every market has a floor of liquidity.
- [ ] Limit order book, matching, event log, position/size limits.
- [ ] Bot interface (keep it small and documented — it goes into every generation prompt):
  `class Strategy: def __init__(self, params: dict); def on_tick(self, obs: dict) -> list[dict]` where `obs` has mid, best bid/ask, spread, depth (5 levels), last 50 trade prices and signed volumes, own position, cash, step; orders are `{side, type: limit|market, price?, qty}`.
- [ ] Sandbox per `CLAUDE.md`.
- **Accept when:** property tests pass; a background-only run reports stylized facts honestly; 10k steps < 60 s.

## Phase 2 — Strategy pools (~1.5 h, ~80–100 `claude -p` calls)
- [ ] `generation/personas.yaml`: 40 persona cards — name of archetype, era, venue, horizon, risk appetite, beliefs about markets, one sentence of voice. Make them genuinely varied; write them before any generation and commit them.
- [ ] Pool **P** (persona): 40 fresh sessions, one per persona, identical template except the persona card.
- [ ] Pool **N** (neutral): 40 fresh sessions, identical neutral prompt ("write a profitable intraday strategy for this interface").
- [ ] Pool **C** (classic designs): 40 bots implemented from named literature designs (momentum, mean reversion, breakout, fundamental value, market making, pairs-free order-flow imbalance, etc.) with parameters spread across documented ranges. Note in the paper that these were coded by you from specs; their *designs* are human.
- [ ] Validation + the pre-registered retry rule. Save everything raw under `generation/raw/`.
- **Accept when:** three pools exist with pass/fail counts, call log and model name recorded; no generated file was edited.

## Phase 3 — Lock the pre-registration (~20 min)
- [ ] Fill the blanks in `PREREGISTRATION.md` using only pool sizes and pass rates (not behavior). Commit; record hash in `PROGRESS.md`.

## Phase 4 — Experiments
- [ ] **E1 Effective minds (open loop).** Run every valid bot against the same set of pre-generated market tapes (fixed seeds). Behavior vector = signed position changes over time. Correlation matrix per pool → `N_eff`, bootstrapped over tapes. Also hierarchical clustering and a 2D embedding for the site.
- [ ] **E2 Crash amplification (closed loop).** Markets where the active traders are pool P vs pool C (equal capital, same background liquidity). Identical exogenous shock (large sell meta-order at a fixed step). Metrics: max |price − fundamental| / fundamental, recovery time.
- [ ] **E3 Exploratory.** Code similarity (AST / token n-grams) vs behavior similarity; "hidden twins" (pairs from different personas with behavior correlation > 0.9); which persona traits survive into behavior.
- [ ] `scripts/aggregate.py` → tables with bootstrap 95% CIs, and `site/data/*.json` for the site.

## Phase 5 — The site (~3 h). Read `DESIGN.md` first.
- [ ] Plan tokens per `DESIGN.md`, review against the "generic defaults" list, revise, then build.
- [ ] Build, screenshot at 1440 px and 390 px, critique, fix. At least two critique passes.

## Phase 6 — Write-up and launch kit (~1 h)
- [ ] `README.md`: hero image of the site, the findings one sentence each with CIs (or "no effect detected"), one-command reproduction of the analysis from saved bots.
- [ ] `docs/paper.md` (4–6 pages), `docs/limitations.md`.
- [ ] `docs/linkedin_post.md` (≤ 1,300 characters, hook = most surprising honest finding, no hype words).
- [ ] `docs/video_script.md` (45–60 s vertical, over a screen recording of the hero and the crash replay).
- [ ] `docs/pitch.md`: one page, all claims labeled as hypotheses — who would pay to measure strategy monoculture (bot platforms, brokers with algo APIs, prop firms, exchanges), wedge, why now.

## Before you stop
Top of `PROGRESS.md`, **"Read this first"**: what works, headline numbers (or what is missing), calls used, open issues, five next steps.

---

# Stretch backlog (added by owner 2026-12-16, during the overnight run)
Start only after Phases 0–6 are done and the skeptic has reviewed them; then work through in order until finished or the usage
limit stops the session. **Everything below is exploratory or replication: label it that way everywhere; it never replaces or
reframes the pre-registered primary results.** `ONE_MIND_MAX_CALLS` may be raised to 250 for these phases only.

## Phase 7 — Replication and robustness
- [x] Replication batch: generate a second, independent pool P2 (40 fresh sessions, same personas, same template). Report N_eff for P2 next to P. Does the headline hold?
- [x] Model comparison: if `claude --help` shows model selection, generate 40-bot persona pools with each other available Claude model (e.g. a smaller and a larger one). Report N_eff per model. Record the exact model names from the output. — *Run as 20-bot pools on personas P01–P20 (call cap, D9); Fable retired because it was served by Opus (D10).*
- [x] Prompt ablations (20 bots each): persona as one line vs full card; with vs without "be original, avoid common strategies". Does instructing diversity actually buy diversity?
- [x] Sensitivity: rerun E1/E2 across tape regimes (calm, high volatility, trending, jumpy), three shock sizes, two market sizes. One table, honest about where the effect weakens or disappears.

## Phase 8 — Bot explorer
- [x] A page per bot: badge, persona card, raw generated code, behavior fingerprint (small multiples), nearest "twin" across personas with similarity score, what it did during the crash.
- [x] A "find your twin" view: pick any two bots, see behavior overlaid and code diffed side by side.

## Phase 9 — Interactive market mixer
- [x] Precompute a grid of closed-loop runs: share of AI-written bots from 0% to 100% in 10% steps × several seeds. On the site, a slider that shows crash depth and recovery time as the AI share rises, with CIs. All values precomputed from real runs.

## Phase 10 — Design polish
- [x] Three more designer → design-critic rounds on the whole site, 1440 px and 390 px, light and dark. Each round must remove at least one thing. — *Critique rounds 2, 3 and 4 with designer iterations 4, 5/5b, 6 and 7; each removed something (DESIGN_NOTES.md).*
- [x] Open Graph / social preview image for LinkedIn generated from real data, a favicon from the badge system, page titles and descriptions. — *og.png generated from real data (e1-fix/e2-fix); og:image becomes absolute only once SITE_ORIGIN is set (owner).*
- [x] Accessibility pass: keyboard path through every control, reduced-motion check, contrast check. Fix what fails.

## Phase 11 — Paper and reproducibility
- [x] Turn docs/paper.md into an arXiv-style PDF (LaTeX or Typst) with figures generated by scripts.
- [~] `make reproduce`: one command rebuilds every table and figure from saved bots. A test confirms outputs match committed results. — *Partly: `make reproduce` reruns E1–E3 and compares them file by file with the primary runs (slow test `tests/test_reproduction.py`); `make aggregate paper` rebuilds every table, figure and the PDF from saved results; the exploratory reruns are separate commands (each script's docstring) and are not chained or compared automatically.*
- [x] Raise test coverage on engine, sandbox and metrics; CI green. — *onemind/ coverage 100%; CI config passes in a clean local clone, not yet run on a CI service (no remote).*

## Phase 12 — Launch and YC materials
- [x] Three LinkedIn post variants (finding-first, story-first, visual-first), each ≤ 1,300 characters, honest.
- [x] A 60-second video script plus a shot list referencing exact site states.
- [x] docs/customer_discovery.md: the types of companies that might pay for strategy-monoculture measurement, 10 interview questions that test whether the problem is real, and what answers would kill the idea. All labeled as hypotheses.
- [x] A short project write-up I could adapt for a personal-site page, in its own folder in this repo. Do not touch any other repo.

## Phase 13 — Final skeptic pass
- [x] Skeptic reviews all stretch work with the same checklist as the morning audit. Fix what it finds. Update "Read this first". — *reviews/phase-13.md: pass with fixes; fixes applied (N1 not applied: binding sandbox code).*

---

# ONE MIND v2 — "the diversity engine" (added by owner 2026-12-16, after v1 was frozen)
**v1 is frozen:** no v1 result, bot, run, or pre-registration changes. v2 lives in `v2/` (code, recipes, bots, raw
generation log, results, docs). `ONE_MIND_MAX_CALLS = 700` for v2 (its own call log, `v2/generation/raw/calls.jsonl`).
Question: can an automated search find a way of prompting one model that yields bots that are both active and genuinely
different, beating the classic pool C on activity-weighted N_eff on held-out data?

## Phase 14 — v2 pre-registration (before any v2 generation)
- [x] `v2/PREREGISTRATION_v2.md`. Primary metric: activity-weighted N_eff (by trades) of a fresh 40-bot pool generated with the winning recipe, on held-out tapes. Hypothesis: it exceeds pool C and pool P, by the same CI rule as v1. Activity floor: the winning pool's median activity ≥ the classic pool's median.
- [x] New seeds for search tapes and held-out tapes. Held-out tapes are never touched during the search. The final pool is generated fresh after the search ends; no search bot counts toward the final result.
- [x] Commit, record the hash. — *Locked at 3fdb76a after a skeptic pre-lock review (reviews/phase-14.md).*

## Phase 15 — Fix the simulator weakness first
- [x] Exchange-style price band (limit up / limit down) and a market maker that does not anchor on a single far-away order. Tests for both.
- [x] Re-run v1's E2 under the fixed engine as an exploratory comparison. v1's primary results stay exactly as they are. — *Runs `e2-v1fixed` (locked engine) and `e2-v1band` (band-only variant); the anchor clamp destabilizes pool N's market (v2/DEVIATIONS_v2.md).*

## Phase 16 — Recipe space
- [x] 8–12 reproducible generation recipes in `v2/recipes/`, each as code plus template (persona + activity requirement; taxonomy draw; observation focus; sequential "unlike these"; critic loop; horizon / holding-period constraints; …).

## Phase 17 — Search
- [x] Round 1: 16 bots per recipe on search tapes. Score: activity-weighted N_eff/n with the activity floor.
- [x] Keep the top 4; a `recipe-designer` subagent proposes mutations and combinations (sees only recipes and search-tape scores, never held-out data). Rounds 2 and 3.
- [x] Log every recipe, score and bot. At most 520 calls for the search.

## Phase 18 — Final evaluation
- [x] Winning recipe → fresh 40 bots → held-out tapes, plus the closed-loop shock test on the fixed engine. Compare against P, N and C with CIs. If the winner does not beat C, say so plainly.

## Phase 19 — Crowding scanner (research prototype)
- [x] `onemind scan path/to/strategy.py`: sandboxed run on the standard tapes → behavior fingerprint, nearest neighbours among all archived bots, crowding score with a plain-English explanation. Library API, CLI, tests.
- [x] Site page: interactive demo over precomputed scans of archived bots ("pick a bot, see its crowd"), labelled as a research prototype.

## Phase 20 — Site and launch
- [ ] "Part 2: can we fix it?" page in the existing design system; two designer → design-critic rounds.
- [x] Paper addendum, three part-2 LinkedIn variants (≤ 1,300 characters, honest), updated pitch with the scanner as the wedge (claims labelled as hypotheses).

## Phase 21 — Skeptic review of v2
- [ ] Overfitting to search tapes, any held-out leak into the search, the recipe-designer seeing what it shouldn't, cherry-picked recipes, numbers not traceable to tables. Fix, then update "Read this first".
