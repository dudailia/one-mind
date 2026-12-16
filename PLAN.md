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
