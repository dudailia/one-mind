# ONE MIND — progress log

## READ THIS FIRST (updated 2026-12-28; keep current)
**Part 1 is public (2026-12-28).** `dudailia/one-mind` is public after a clean scan of the full history (gitleaks: no
leaks in 164 commits; own scan of every blob and commit message: no tokens, IDs or phone numbers; the commit email was
already public in the owner's other repositories). https://one-mind-lac.vercel.app is live; Vercel builds from `site/`
with `npm run build` on every push to main (commit b2da82b: CI green, deployment ready, og.png identical to the
repository's). The OG image carries the page's persona title ("most rarely trade"). `docs/POST_NOW.md` is post A word for
word. Logged-out link check: every site and repository link opens; SSRN (2), IEEE and IMF citations refuse automated clients.
**Owner action left for Part 1: post it.**

**Part 3 is done and public (2026-12-28, exploratory): claude-opus-5-6 is still one mind, and closer to it.** Declared in
`v3/DECLARATION.md` (commit 6b85677, pushed before the first call). 88 of 100 calls, every output `claude-opus-5-6`, 80/80
bots valid (8 automatic retries). Runs `e1-opus56` (v1 tapes) and `opus56` (held-out tapes, scores); every number is in
`v3/results/aggregate/tables_v3.md`.
- Plain request N56: N_eff **2.12** [2.07, 2.17] of 40 (Opus 5.5: 3.63), activity-weighted 2.10 (3.57), stacks 39 + 1.
  Declared answer: yes. Less diverse than Opus 5.5 on both measures (relabeling p < 0.001).
- Personas P56: 30.8 of 39 by count, 6.8 weighted (Opus 5.5: 27.9 of 37, 5.4): no clear change. Declared answer: no.
- Trades vs previous price move: N56 0.347, N 0.174, noise 0.007. Partly mechanical (98.9% passive volume).
- Skeptic review `reviews/part-3.md`: pass with fixes, all applied. Deviations: `v3/DEVIATIONS_v3.md`.
- Site `#v3`, README Part 3, post draft `docs/linkedin_part3.md`; checker `uv run python -m v3.check_copy`.
**Owner actions left:** post part 1 (`docs/POST_NOW.md`), later part 3. Nothing else is pending.

**Earlier (owner request 2026-12-19): design upgrade sprint of the live site, three designer → critic rounds, done.**
The site is live at https://one-mind-lac.vercel.app and redeploys on every push to main. No number changed (rendered number sets on /, #v2, #scanner, bot pages compared before/after:
identical except the hero CI 3.54–3.73 now printed under the figure; `make numbers`, `check_v2_copy.py` pass).
- Hero: one encoding (equal badges, one floor; plain pool as stacks 24/10/4/1/1, persona pool with its 3- and 2-stacks);
  data-gated headline "Ask an AI for a trading bot forty times. You get about four." (printed only when N_eff and both CI
  bounds round to the same integer); one number (3.6) on the first screen, source line with run e1-fix under the floor;
  sentence explaining five stacks (one clustering cut) vs 3.6 (all correlations); collapse is the only motion
  (reduced motion: crossfade); "bins" gone from copy; OG image redrawn as the same picture (absolute og:image/og:url).
- Lone-bot readout now says what the cut guarantees ("its average correlation with each stack is below 0.5"): SPQ/P40
  correlates 0.577 with P39 yet stands alone under average linkage (critique sprint 3).
- Engineering: self-hosted fonts (OFL), per-route data loading, CLS 0 everywhere; axe WCAG 2.1 AA 0 violations
  (5 routes × 2 widths × light/dark/reduced); keyboard reaches all controls with visible focus; Lighthouse behind gzip:
  / 98/100/100/100 mobile, #v2 96, #scanner 91 (desktop 100 on all); no overflow or console errors at 1440/1024/768/390/360
  in Chromium, Firefox and WebKit (WebKit only via the Playwright Docker image: native WebKit segfaults on macOS 26).
- Records: `site/CRITIQUE.md` (Sprint rounds 1–3, final with open issues), `site/DESIGN_NOTES.md` (Sprint rounds 1–3,
  Lighthouse table), screenshots `site/screenshots/sprint-before/` vs `site/screenshots/sprint-after/` (same names,
  three engines), plus `sprint-r1..r3/`, `critique-sprint-1..3/`.
- Open, owner's call (see CRITIQUE.md "Sprint round 3 (final)"): persona side reads as diverse on the first screen while
  the activity caveat is below the fold; "Ask an AI" generalizes one model; data-fails state draws never-traded bots solid.
**Latest (owner request 2026-12-17, exploratory, run `noise-baseline`, commit 2449fd1): how close is W to pure noise?**
40 random traders that never read prices, each matched to one W bot's activity and trade sizes (`v2/scripts/noise_baseline.py`),
replayed on the 30 held-out tapes and scored like W: N_eff_w **39.01** (ceiling 39.11). W 25.47 = **65%** of noise (W2 83%,
X13 61%, C 17%). The same traders with fresh random numbers per replay are all idled by the noise guard (N_eff_w 0).
Price response on held-out tapes (median |r| of 10-step position change with the previous bin's return): C 0.182, X13
0.118, W 0.093, W2 0.060, P 0.053, noise 0.007; detectable 100/95/85/95/85/2.5%. W is far from noise on price response
but about half of C above noise (49%). Part 2 copy (addendum title + summary + new §7, all three LinkedIn posts,
README Part 2, pitch, v2/README) now leads with "uncorrelated on paper, not more resilient in the crash test";
`check_v2_copy.py` passes (posts 1225/1246/1295 chars). Site #v2 page: designer iteration 12 committed (same lead, data-driven h1;
Z row in the pools chart; held-out price-response chart with the noise floor; story entry; build exit 0, JS 88.7 KB gz).
No design-critic round for iteration 12 yet (optional). Owner actions left: push, deploy, post. H4/H5 labels unchanged (not pre-registered).

**v2 in progress ("the diversity engine", owner request 2026-12-16 evening; PLAN.md Phases 14–21).** v1 is frozen
(no v1 result, bot, run or pre-registration changes). v2 lives in `v2/`. Owner authorized `ONE_MIND_MAX_CALLS = 700`
for v2 (D12). v2 COMPLETE (Phases 14–21). Result (pre-registered, run `final`): R17's fresh 40-bot pool W N_eff_w 25.47 vs C 6.82, P 5.29; H4, H5 supported and robust; W2 32.52. DV3 (resume bug, found by the skeptic): the search's choice of R17 is not established; declared sensitivity pool X13 (fresh R13) 23.61 vs C, so the conclusion holds. Caveats in every write-up: diversity by construction (critic optimizes correlation), weak price response (W2 weakest), closed loop no better than C, CIs over tapes. Skeptic re-review: pass with notes, all applied. Calls 647/700. Docs: `docs/paper_addendum_v2.md`, `docs/linkedin_part2.md`, `docs/pitch.md` (Part 2), README Part 2; site pages #v2 and #scanner (iteration 11b; two design-critic rounds v2-1, v2-2). Owner actions left: push the repo and deploy the site (not allowed in this session), then post. Details in the "v2" section below.

**Latest (pre-posting robustness check, owner request; exploratory, run `e1-activity`, commit ff2fe77):** does the
persona-vs-plain gap survive removing or down-weighting rarely trading bots? **Per bot, yes; weighted by trading, it
shrinks a lot.** Dropping the bottom 25% by activity, or keeping bots with ≥10/50/100 trade-steps per tape, keeps
P − N in N_eff/n at +0.608 to +0.665 (removes 10/11/19/24 P bots, 0 N bots except the 10 in bottom25). But
activity-weighted N_eff is P 5.4, N 3.6, C 6.7 (P − N +1.8 [1.7, 1.9]; P − C −1.4 [−1.7, −1.2]); by volume 6.0 / 3.4 /
8.1. So "27.9 vs 3.6" overstates what the market sees: the persona bots that trade are unlike each other, but trading
is concentrated in about 8.8 bots' worth. README, site hero, all three LinkedIn variants now lead with the plain-prompt
finding (3.6 minds, robust to every filter: all N bots trade constantly), give the weighted counts, and describe H3 as
driven by one bot (P40) and a simulator weakness. `make numbers` checks every number in the README findings and posts
against `results/aggregate/tables.md` (passes; the site hero text was checked the same way from a rendered page).
Pre-registered verdicts unchanged. Logged in DEVIATIONS.md ("Pre-posting robustness check").

**State:** every phase in PLAN.md is done except the parts that need the owner. Core Phases 0–6 are done and
skeptic-reviewed. Stretch Phases 7–13 are done, apart from Phase 11's `make reproduce`, which is marked partial in
PLAN. The Phase 13 skeptic review (`reviews/phase-13.md`) was a pass with fixes, and every fix was applied except N1,
which would touch binding sandbox code. Phase 10 had three critique rounds with designer iterations up to 7. A
post-lock **sandbox bug** (numpy lazy imports refused in cold processes, which silenced P04 and P35) was fixed in
201fa62. **e1-fix / e2-fix are the primary results.** They were re-run by *extending* the pre-registered exclusions
rule, which covers engine errors (this bug raised none); that is a recorded deviation (DEVIATIONS.md, D11). e1-main /
e2-main are kept and compared.

**What works:** simulator + sandbox (365 tests pass, 3 slow reproduction tests with `--runslow`; ruff clean; CI config
passes in a clean clone), 120 primary bots + 140 stretch bots (byte-identical to raw output), locked pre-registration,
E1–E3 primary + exploratory runs, aggregate tables (`results/aggregate/tables.md`), site data, paper PDF
(`docs/paper.pdf`, `make paper`), figures (`docs/figures/`), launch kit (3 LinkedIn variants, video script + shot list,
pitch, customer discovery, `writeup/`).

**Headline numbers (bots written by claude-opus-5-5 in December 2026, in this simulator):**
- Lead finding: 40 plain-prompt bots behave like 3.6 minds (any filter or weighting). Persona bots 27.9 of 37 by count,
  5.4 weighted by activity (C 6.7; exploratory, e1-activity).
- E1 (e1-fix): N_eff P 27.85 of 37 (N_eff/n 0.753), N 3.63 of 40 (0.091), C 14.59 of 40 (0.365). H1 **opposite**
  (C − P −0.388 [−0.392, −0.376]); H2 **contradicted** (P − N +0.662 [0.650, 0.665]).
- E2 (e2-fix): mean max |mid−F|/F P 0.113, C 0.023, N 0.029, none 0.015. H3/H3b **supported on both**
  (P − C +0.090 [0.055, 0.128]). Without P40 −0.000 [−0.003, 0.003] (e2-loo-fix); P40 owns the best bid at the peak in
  35/50 seeds, 88.7% of summed max dev (e2-peaks-fix). Window mean: P slightly closer to F (−0.002 [−0.003, −0.001]).
- Stretch (exploratory, run `stretch`): P2 replication N_eff/n 0.686 (E1 ordering replicates); the large E2 effect
  did **not** recur (P2 − C +0.003 [0.001, 0.006], ~4% of P's; the sign rule would still say "supported"); PS (Sonnet) 0.754 vs P[1–20] 0.950; PH (Haiku) 0.937; A1 one-line persona
  0.716; A2 card + "be original" 0.983; A3 neutral + "be original" 0.269 vs N[1–20] 0.177.
- Mixer (exploratory, `mixer-twin`): N share raises median crash depth slowly (0.022 → 0.031); P cells irregular, driven
  by P40; 22 runaway runs (price runs away before the shock or without it) + 8 shock-only, all with P40; but 2 of 50
  A1 stretch markets (no P40) ran away the same way, so it is a simulator weakness (mid-following MM), not one bot.

**Calls used:** 228 of 250 (82 core + 146 stretch). PF retired (Fable requests served by Opus, D10).

**Open issues:** `SITE_ORIGIN` / `meta.repo_url` need the deploy URL (push and deploy are blocked for the agent by the
permission rules, so the owner must do them); the A–S market maker follows the mid, so far-away resting orders can
make prices run away in thin books (simulator weakness, disclosed: mixer, A1, thin-market sensitivity); `make reproduce`
does not chain the exploratory reruns (PLAN Phase 11, marked partial).

**Next five steps:** (1) owner: read README + docs/paper.pdf; (2) optional: one more skeptic glance at the final site
copy vs `results/aggregate/tables.md` (the design critic's round 4 audit found every number matching); (3) owner: push, deploy, set SITE_ORIGIN and repo_url, `npm run og`; (4) run CI on the
remote; (5) optional: chain exploratory reruns into a `make exploratory` target with -repro ids and compare.

**Before posting anything (owner):** push the repo and deploy the site first (the posts point readers to them; the
agent cannot push or deploy under the permission rules); run `make numbers` (checks the posts and README findings
against `results/aggregate/tables.md`).

## Where to pick up
Phase 2 generation DONE (P 40/40, N 40/40 valid; 82/120 calls). Phase 1 skeptic review passed with fixes (`reviews/phase-1.md`).
Site iteration 1 committed.
Pre-registration LOCKED; primary runs e1-main/e2-main DONE (results in Phase 4 section). Next: rerun determinism
comparison → analyze_e3 → exploratory E2 diagnostics → aggregate → skeptic phase 4 → designer iteration 2.

## Team (`.claude/agents/`)
researcher · persona-writer · test-engineer · designer · skeptic · design-critic.
Lead (main session) owns engine, generator, experiments, aggregation, and all git commits.
Subagents never run `claude -p` and never touch `generation/raw/` or `bots/`.

## Decisions log (ambiguities resolved; simpler defensible option)
- D1. Headless isolation for generation calls: `claude -p --safe-mode --tools "" --output-format json --no-session-persistence --model <fixed>`,
  run in a fresh empty temp dir, prompt on stdin, `ANTHROPIC_API_KEY` unset. `--safe-mode` disables CLAUDE.md, skills, plugins,
  hooks and MCP (so no user/project context leaks into the "independent" session); `--bare` is not usable because it requires an
  API key. `claude --help` (checked 2026-12-16) lists no `--max-turns` flag; with `--tools ""` there are no tools, so the session is one turn.
- D2. Smoke-test calls count toward `ONE_MIND_MAX_CALLS` and appear in the call log.
- D3. Owner authorization (2026-12-16, mid-run message): `ONE_MIND_MAX_CALLS` may be raised to **250 for the stretch phases
  (7–13) only**. Core phases (0–6) stay under the default cap of 120. Stretch work is exploratory/replication and never replaces
  or reframes the pre-registered primary results. Owner asked to keep working through the stretch backlog after Phases 0–6 and
  the skeptic review, until finished or the usage limit stops the session.
- D4. Custom agents in `.claude/agents/` are not hot-loaded into an already-running session. In this session each one runs as a
  general-purpose subagent told to read and follow its definition file (write scope restated in the prompt; tool restriction
  is therefore by instruction, not enforced). A resumed or new session loads them natively.

- D9. Stretch generation budget (250-call cap, 82 used by core → 168 left): P2 replication 40 bots (all personas); model
  pools PS (claude-sonnet-5-5), PH (claude-haiku-5-5), PF (claude-fable-5-2) at 20 bots each on personas P01–P20 (the same
  20 the ablations use), compared with P and P2 restricted to P01–P20; ablations A1–A3 20 each. Planned 160 calls + up to
  8 retries; if the cap is reached, the remaining jobs are reported as not generated. Full model names, not aliases.
  Stretch generation validates with the final sandbox (fresh process). Everything stretch is exploratory/replication.
  Note (Phase 13 skeptic N2): P2 and A1–A3 were requested with the alias `opus`, not the full name; every one of those
  calls reported `claude-opus-5-5`, so there was no effect, but it departs from this decision.
- D10. **PF is not a Fable pool.** Calls 86, 87 and 94 requested `--model claude-fable-5-2`; the JSON `modelUsage` of all three
  reports `claude-opus-5-5`. The CLI fell back without an error. PF was retired after these 3 bots (they stay in the raw log
  and in `bots/PF/`, labelled "requested Fable, served Opus" and excluded from the model comparison). The generator now stops
  any model pool whose served model differs from the requested one (exit 4) and refuses `--pools PF`. The model comparison
  is Opus (P) vs Sonnet (PS) vs Haiku (PH). Restarted 10:30 UTC: `generation/raw/run_stretch2.log` (P2 PS PH A1 A2 A3).
- D11. **Post-lock sandbox import bug** (DEVIATIONS.md): fixed in 201fa62; primary experiments re-run as e1-fix / e2-fix,
  which are the primary results from then on (pre-fix e1-main / e2-main kept and shown alongside). The stretch generator
  had imported the old sandbox, so it was stopped right after a completed bot (10:38:30 UTC) and restarted with the fix
  (`generation/raw/run_stretch3.log`). One call it had just started (PH, claude-haiku-5-5) was killed after ~2 s and
  never logged; it is not in calls.jsonl. No stretch attempt had failed because of the bug (the two invalid attempts so
  far are `global` statements). The mixer run started on the old engine was stopped and discarded before it wrote output.
- D12. **v2 call budget and layout (owner, 2026-12-16 evening):** `ONE_MIND_MAX_CALLS = 700` authorized for v2 in total
  (read as 700 v2 calls; v1's 228 are not counted). v2 keeps its own call log `v2/generation/raw/calls.jsonl`, so the v1
  raw log is not touched; the cap is checked against that log. The search may use at most 520 of the 700. v2 code is the
  package `v2/` (engine, tape, metrics, generator, scanner); v1's binding paths (`onemind/`, `bots/P|N|C`, the run and
  analysis scripts, `experiments/`) are not edited, so v1's guards and results stay valid.
- D5. Engine calibration (background only, no pool bots): ZI rate 8/step, fundamental weight 0.3, ZI order lifetime 40
  steps; Avellaneda–Stoikov MM with a *known* sigma (3 ticks/step) because an estimated sigma made the MM's inventory
  skew explode into crash spirals. Bot limits: max_position 100, max_order_qty 10, 10 orders/step (fixed before generation;
  they are stated in the prompt). Shock calibration: 2000 shares over 100 steps (~93% filled, ~-1.4% dislocation with
  background only); larger shocks empty the bid side and go partly unfilled.
- D6. Bot interface leniency: orders may omit `type` (inferred from presence of price), qty/price may be numeric strings;
  malformed orders are dropped and counted, not fatal. Unfilled limit orders live one step (no cancel API).
- D7. Sandbox hardening after test-engineer found 5 bugs (2026-12-16, during P/N generation): bots now get a numpy
  *namespace* (public non-module attributes + random/linalg/fft) instead of the real module (escape via
  np.ma.core.builtins); BotTimeout is a BaseException and re-fires; order dicts/strings must be exact builtin types;
  global RNG seeded per bot before __init__; unseeded default_rng/RandomState/seed draw from the engine-seeded global RNG.
  The generator process that was already running validates with the pre-fix sandbox. **Rule fixed before seeing
  outcomes:** after generation, every bot is re-validated under the final sandbox; a bot that fails is treated as failing
  validation at its last attempt (attempt 1 -> the automated retry runs with the new error; attempt 2 -> failed).
  At the time of the fix, all 8 finished P/N bots and all 40 C bots pass the final sandbox.

Plan: uv project (py3.12), ruff, pytest+hypothesis, GH Actions CI (lint + tests), .gitignore. Related work by `researcher`
subagent in parallel with Phase 1.
- [x] Skeleton, CI (`.github/workflows/ci.yml`; not run on GitHub: no remote configured, push is not allowed).
- [x] `docs/related_work.md` (15 sources, researcher agent). Closest prior work: Tabasi et al. 2026 (effective population of
  LLM agents; personas don't restore diversity) and Ross et al. 2026. Our angle: code-written-once bots, executed position
  changes in an order book, pre-registered vs a classic-design pool. Our N_eff (participation ratio) ≠ Tabasi's N_eff.

## Phase 1 — Market engine
Plan: own LOB (`onemind/book.py`), market (`market.py`: GBM+jumps fundamental, ZI flow, A–S market maker, ledger, limits),
sandbox (`sandbox.py`), open-loop tapes (`tape.py`), metrics (`metrics.py`).
- [x] Engine + sandbox + tapes + metrics. 180 tests (`uv run pytest -q`, ~3.5 s), written by test-engineer; 5 real bugs
  found and fixed (D7).
- [x] Background stylized facts: `results/bg-facts/facts.json` (`scripts/background_facts.py`). Fat tails: yes (excess
  kurtosis 10–35, jump-driven). Volatility clustering: short-lived (ac1 |r| ≈ 0.25 at 10-step sampling, ≈ 0 at lag 10).
  Return autocorrelation: positive and rising with horizon (+0.06 / +0.11 / +0.31 at 1 / 10 / 50-step sampling) — NOT
  realistic; prices lag a diffusing fundamental, so trend-following is favored in this simulator. Goes in limitations.
- [x] Speed: 10k steps 0.56 s background-only; 4.9 s with 40 pool-C bots.
- [x] Skeptic review → `reviews/phase-1.md` (pass with fixes). Responses:
  - M1 normalizer: one definition everywhere (n = valid bots with nonzero behavior variance); prereg + code agree.
  - M2 sparse bots: pre-registered "active bots only" (>= 5% active bins) sensitivity; activity per bot reported.
  - M3 open-loop MM correlation: pre-registered closed-loop N_eff from E2 no-shock runs; maker/taker volumes recorded
    (BotStats.maker_qty/taker_qty) and passive share reported per pool in E1 and E2.
  - M4 H3 confound: H3b (excess over same-seed no-shock twin) added as co-primary.
  - M5 framing: disclosed in prereg and limitations (H2 compares persona framing vs neutral framing).
  - M6 tests for tape/metrics: done (tests/test_tape.py 45, tests/test_metrics.py 36). It found the laddered-quote
    under-fill bug in tape.replay; fixed with a single price-time queue per side. Suite: 258 passed.
  - M7 scope: prereg "Scope of inference" section.
  - m1 C design leans against H1: disclosed in prereg. m3 ZI random stream now independent of book state (fixed; bg-facts
    re-run, shock re-checked: 95% filled, -1.3%). m4 capacity rounding: disclosed, totals reported. m5 over-blocking: static
    rules kept as at generation, disclosed. m6 laddered under-fill: disclosed. m7 bg-facts re-run from committed code.
    m8 docstring fixed; CI never run (no remote; push denied) — noted.

## Phase 2 — Strategy pools
Plan: personas (persona-writer, committed ec455a8 before generation) → prompts committed (894e96e) → smoke call → P+N
interleaved generation → C written from literature (7bac260) → validation + retry rule → re-validation under final sandbox.
- [x] personas.yaml, prompts, generator, pool C.
- [x] P and N generation: **P 40/40 valid, N 40/40 valid, 0 failed**; 82 of 120 calls used (1 smoke + 80 first attempts + 1 retry;
  one invalid first attempt N11 (nonlocal ban) retried -> valid — see `generation/raw/status.json`). All calls reported
  model `claude-opus-5-5`. Generation 05:55–07:29 UTC 2026-12-16.
- [x] D7 re-validation under the final sandbox (`scripts/revalidate.py`, output `generation/revalidation.json`):
  P 40/40, N 40/40, C 40/40 valid. No bot changes status.
- [x] Skeptic phase-2 review (`reviews/phase-2.md`): pass with fixes. Responses:
  M1 three-way outcome labels for all tests, H2 equivalence margin 0.05 (`onemind/verdicts.py`, tests/test_verdicts.py);
  M2 binding "Primary analysis" section; runners refuse overrides for e1-main/e2-main/-rerun; analyzers check saved
  config == yaml, clean tree, seeds, and analyse with the saved config. m1 sensitivities labelled pre-registered;
  m2 resample counts/seeds in prereg; m3 10-step bins stated; m4 recovery text matches code (search from the peak);
  m5 E2 keeps init-failed bots as zero columns + E1 gets the 2 s init budget; also fixed: init timeouts (BotTimeout is a
  BaseException) would have crashed instantiate_bots/E1 instead of counting; m6 budgets in prereg + determinism re-runs
  e1-rerun/e2-rerun; m7 engine-error rule made explicit; m8 drop-mostly-disabled sensitivity added; m9 n_boot_nan
  reported; m10 documented; m11 Bonferroni CIs reported; m12 DEVIATIONS entries; m13 lock line format below matches
  aggregate.py; m14 dead seed line removed.
- [x] Skeptic re-check (pre-lock, `reviews/phase-2.md`): "fix first" with R1–R7; all fixed (see DEVIATIONS.md,
  second pre-lock round): analysis-time tree guard + analysis commit recorded (R1); runner refuses unless LOCKED/clean,
  never overwrites (R2); tree state at start and end (R3); ci() NaN-safe (R4); lock line below (R5); per-pool timeout
  counts, closed-loop n_boot_nan, H2 "small positive difference" phrase, presentation code declared non-binding (R6);
  `scripts/compare_runs.py` + `make compare` (R7). R8 (site copy uses the old H2 rule; H3b missing on the site) is assigned
  to designer iteration 2. Also found by the test suite: price overflow bug, fixed.
- [x] `scripts/verify_bots.py`: 80/80 byte-identical to code extracted from raw stdout; sha256 over generated bot files
  `12bcdedcc220fa0f9af4af4ad7761d475b758c610d0222af22165299678823f8`.

## Phase 3 — Pre-registration
- [x] PREREGISTRATION.md locked at commit `0a1b797faa9dec5c411a07f1c2e87adf88909f78` (2026-12-16) with sha256 `6c78c8d0b5704cdea43580cdf33ac9b885573fa4a2d949ad1bfa32977e01d80b`.
  Locked before any primary run; no behavior of pools P or N had been computed.

## Phase 4 — Primary results (run IDs e1-main, e2-main; code commit b598368; analysis guards passed)
- E1 (open loop, 30 tapes, bin 10): N_eff/n — P 0.750 [0.741, 0.752] (n=36; 4 zero-variance), N 0.091 [0.088, 0.093]
  (n=40), C 0.365 [0.358, 0.371] (n=40). Raw N_eff: P 27.0, N 3.6, C 14.6. Shuffled null ≈ 0.997 for all pools.
  **H1: opposite** (C − P = −0.385 [−0.389, −0.375]: persona bots are MORE diverse than classic designs).
  **H2: contradicted** (P − N = +0.659 [0.650, 0.662]: personas add diversity; the neutral prompt collapses).
  All four pre-registered sensitivities keep signs. No timeouts/exceptions/init failures in any pool.
  N bots are almost all passive quoters (passive share 0.995); P median bot active in only 5% of bins.
- E2 (closed loop, 50 seeds): mean max |mid−F|/F — P 0.165, C 0.023, N 0.029, none 0.015.
  **H3: supported** (P − C = +0.142 [0.097, 0.191]); **H3b: supported** (+0.143 [0.100, 0.189]); "supported on both";
  both survive Bonferroni. Closed-loop N_eff/n: P 0.612, C 0.278, N 0.160 (same ordering as E1).
- Open check (exploratory, post-hoc): when one book side is empty, mid = the other side's best price, which understates
  dislocation; C has more empty-bid steps (82 of 1200 in the seed-5000 window vs P 11, N 0) and fills less of the shock
  (1572 vs P 1856, N 2000). Exploratory check done (`scripts/e2_diagnostics.py`, run e2-diag; paths identical to e2-main):
  peak always on a two-sided step; P − C positive under every price measure (mid +0.142, VWAP +0.060 [0.037, 0.086], last
  trade +0.413).
- Skeptic phase-4 (`reviews/phase-4.md`): pass with fixes. M1: the E2 effect is almost entirely one bot, P40 (1970s exchange
  floor specialist): without it P − C = +0.003 [0.0001, 0.0067] (`scripts/e2_robustness.py`, run e2-loo); the spike lasts ~1
  step (median steps >5%: 1); spike-robust P − C +0.039 (5-step median), time-average −0.001. Mechanism: P40's deep
  volatility-spaced bids become the best bid when the shock empties the book (`scripts/e2_replay.py`, run e2-replay,
  typical seed 5012). The stop-loss reading is withdrawn. M2: H1 gap rests on rarely-trading P bots (e1-subsets). M3: N's
  collapse is smaller in the closed loop (N_eff 6.4 of 40). All in DEVIATIONS.md and tables.md.
- Determinism: e1-rerun, e2-rerun identical to main runs (`results/determinism/`).
- E3 (exploratory): one hidden twin pair (P25 × P33, corr 0.98, token Jaccard 0.13: different code, same behavior);
  code similarity barely predicts behavior similarity in P (Spearman 0.09 token, 0.12 AST); persona horizon predicts
  activity (Spearman −0.54) and turnover (−0.59).
- D8. Large arrays (`e1_positions_*.npy`, `e2_*.npz`, ~125 MB) are not committed; they regenerate deterministically
  (`make reproduce`), and `results/<run>/MANIFEST.sha256` pins their hashes.

## Phase 4 commands (after the lock)
```
uv run python scripts/run_e1.py --run-id e1-main && uv run python scripts/analyze_e1.py --run-id e1-main
uv run python scripts/analyze_e3.py --e1-run e1-main
# do NOT commit binding files (onemind/, run_e*/analyze_e*, experiments/, bots/, PREREGISTRATION.md) while a primary run is going
uv run python scripts/run_e2.py --run-id e2-main && uv run python scripts/analyze_e2.py --run-id e2-main
uv run python scripts/aggregate.py --e1-run e1-main --e2-run e2-main
```

## Phase 0 detail

## v2 (the diversity engine)
- **Phase 14 DONE.** `v2/PREREGISTRATION_v2.md` LOCKED at commit 3fdb76a3ce98c945d30d3b098e53a57cd2689e9e, sha256 0277e209120a561f8aacaee7540c2c8cf461a98d9b4f4cc76b0403f9e8dd52b4. Skeptic pre-lock review
  `reviews/phase-14.md` (verdict "block" on the draft; blocker B1 and majors M1–M5 plus minors addressed before the lock).
  The lock also freezes the v2 engine (price band, trade-clamped market-maker anchor, clamped midpoint; Phase 15 code),
  `v2/sandbox2.py` (explicit seeds salted per replay), metrics, replay code, generator, recipe builder, shared lists and
  recipes R01–R10. Binding paths: `v2/binding.py`. Seeds: search 7000–7019, critic 7900–7902, held-out 9000–9029,
  held-out closed loop 9500–9549. Decision: the engine fix was implemented and tested before the lock (skeptic M1) rather
  than after it, so that no v1 pool runs on the v2 engine before its parameters are frozen.
- **Phase 15 DONE** (exploratory, runs `e2-v1fixed`, `e2-v1band`; seeds 5000–5049 as v1 E2). Locked v2 engine: the
  persona pool's crash effect is gone (P − C max dev +0.0016 [−0.0028, 0.0058]; v1 +0.090) and P without P40 is the
  same, but pool N's market becomes volatile (N max dev 0.066, 49/50 seeds > 0.05, mostly without the shock). Cause
  (4-seed decomposition): the market-maker anchor clamp lags fast genuine moves that 40 active correlated bots exploit;
  the band contains it. Band-only variant: C 0.023, N 0.029, none 0.015 (= v1), P 0.035, P − C +0.012 [0.009, 0.014].
  The locked engine is kept for every pre-registered v2 analysis (open-loop primary essentially unaffected: background
  tapes identical to v1 to 4 decimals); the closed-loop secondary will also be shown under the band-only variant,
  labelled exploratory (v2/DEVIATIONS_v2.md).
- Phase 16 DONE (recipes R01–R10 in the lock).
- **Phase 17 round 1 DONE** (227 search calls incl. 47 usage-limit replies, DV1 in v2/DEVIATIONS_v2.md: a generator
  bug counted limit replies as failed attempts; fixed, 23 slots regenerated). Search-tape scores
  (`v2/results/search/leaderboard.md`): R07 critic 0.669 (SE 0.095), R05 horizon 0.627, R06 sequential 0.607, R09
  persona+constraints 0.545, … R02 plain+activity 0.211, R10 crowd-aware 0.183 (telling the model to avoid the crowd's
  designs gave the least diverse pool). Reference on search tapes: C N_eff_w 7.34 (floor: median activity 1475), P 5.29,
  N 3.49. Every recipe met the activity floor.
- **Phase 17 round 2 DONE** (R11–R15 by recipe-designer; search 319/520): R13 critic strict 0.842 (SE 0.044), R11 critic
  + horizon 0.839, R12 seq + horizon 0.716, R07 0.669, R14 0.642, R15 0.630.
- **Phase 17 DONE.** Round 3 (R16–R20, 80/80 valid; search 443/520 incl. 70 usage-limit replies in total): R17 critic
  tight 0.844 (SE 0.051), R16 0.684, R18 0.544, R20 0.538, R19 0.420. Winner by the locked rule (highest S; all 20
  eligible, 257 calls left): **R17_critic_tight**, S 0.844 — R13 0.842 and R11 0.839 are within noise of it.
  winner.json committed at b927b94 before any held-out data. DV2 (W2 seed :final2 in gen.py) logged.
- **Phases 19–21 DONE:** scanner (`onemind scan`, archive 700 bots), site pages, addendum/posts/pitch, skeptic review + re-review (reviews/phase-21.md); DV3 + X13 (run final-x13), price-response diagnostic.
- **Phase 18 DONE** (W 40/40, W2 40/40; runs final, final-cl, final-cl-band, final-explore-search; see v2/results/aggregate/tables_v2.md). Original plan:
  `ONE_MIND_MAX_CALLS=700 uv run python -m v2.gen run --phase final --recipes <winner> --pool W --slots 40`, then W2 if
  its worst case fits (gen.py needs the ":final2" recipe seed for pool W2: log as DV2), `final_eval.py --run-id final`,
  `final_closed_loop.py --run-id final-cl` and `--run-id final-cl-band --variant band_only`, `aggregate_v2.py`.
  Resume generation: `ONE_MIND_MAX_CALLS=700 uv run python -m v2.gen run --phase search --workers 4 --recipes <ids>`
  (completed slots skipped). Scoring: `v2/scripts/score_search.py score <ids>`, `leaderboard --round N`, `select`.
