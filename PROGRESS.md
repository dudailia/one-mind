# ONE MIND — progress log

## Where to pick up
Phase 0 in progress. See phase sections below; unchecked boxes are open.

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

## Phase 0 — Setup and related work
Plan: uv project (py3.12), ruff, pytest+hypothesis, GH Actions CI (lint + tests), .gitignore. Related work by `researcher`
subagent in parallel with Phase 1.
