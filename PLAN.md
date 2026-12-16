# ONE MIND — overnight plan

## Phase 0 — Setup and related work (~40 min)
- [ ] Skeleton, `uv` project, ruff, pytest, CI (GitHub Actions: lint + tests), `.gitignore`.
- [ ] Related work: AI/LLM-generated trading strategies; algorithmic herding and crowding; model monoculture as systemic risk (regulator and academic writing); agent-based market simulators; measures of strategy crowding and effective dimensionality.
- [ ] `docs/related_work.md`: 8–15 sources actually opened, one line each on relevance and how ONE MIND differs. Five-sentence novelty statement; if someone already did exactly this, say so and sharpen the angle.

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
