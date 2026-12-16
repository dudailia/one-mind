# ONE MIND — project rules for Claude Code

## The idea
Everyone is now asking AI to write their trading bots. If thousands of "different" traders all get their code from the same model, are they really different, or is the market quietly turning into one mind?

We test this directly:
1. Write 40 trader persona cards (a Chicago pit trader in 1998, a Seoul retail momentum trader, a pension-fund risk officer, a crypto market maker...).
2. For each persona, open a **fresh, independent Claude session** in headless mode (`claude -p`) and ask it to write that trader's strategy against a fixed interface. Do the same 40 times with a neutral prompt and no persona.
3. Put the bots in a simulated market and measure how many *effectively independent minds* the 40 bots really are, and whether a market full of them crashes harder than a market of classic strategy designs.

Headline metric: **effective number of minds** = participation ratio of the eigenvalues of the bots' behavior-correlation matrix, `N_eff = (Σλ)² / Σλ²`. 40 truly independent bots → close to 40. One bot copied 40 times → 1.

Deliverables: the simulator, the generated bots (raw, unedited), a pre-registered study, a visually exceptional interactive site, a short paper, launch materials.

Owner: Ilia Duda (quant / fintech, Northeastern). Every line must survive a 45-minute technical interview.

## No API keys
- There is **no** `ANTHROPIC_API_KEY` in this project. If it is set in the environment, unset it in scripts that call `claude -p`, so calls run on the logged-in subscription rather than API billing.
- The only model calls are the strategy-generation calls through `claude -p`. The market simulation itself is deterministic Python and costs nothing to rerun.
- Before writing the generator, run `claude --help` and check the real flags for headless mode, output format, model selection and turn limits. Do not guess flags.
- Each generation call runs in its own empty temp directory, as a fresh session, with a prompt that asks for one Python code block and no tool use. Record: persona, full prompt, raw output, model name reported in the output, timestamp, duration.
- Hard cap from env `ONE_MIND_MAX_CALLS` (default 120). Sleep between calls; on a rate-limit or usage-limit message, back off and retry later rather than failing the phase. Never exceed the cap.

## Honesty (outranks "make it impressive")
- Generated strategy code is **never edited by hand or by you**. If a bot fails validation, the pre-registered rule applies (one automated retry with the error message, then mark it failed and keep it in the counts).
- `PREREGISTRATION.md` is committed, and its hash recorded in `PROGRESS.md`, before any primary analysis is run on the full pools. Deviations go in `DEVIATIONS.md`. A null result gets the same prominence as a positive one.
- Every number on the site, README, paper and post is produced by a script from saved results and carries a run ID.
- This is a simulation. Never claim live trading, real money, real exchange data, or that findings transfer to real markets. Say "in this simulator" and "bots written by <model name> in December 2026".
- Synthetic ticker `FLSH`. No real companies or living people in personas or headlines; personas are archetypes.

## Engineering
- Python 3.11+, `uv`, `pytest`, `hypothesis`, `ruff`, numpy, pandas, pydantic, pyarrow, scikit-learn.
- Order book: own implementation, price-time priority, integer ticks; property tests for share and cash conservation, no crossed book, FIFO.
- Bot sandbox: AST allow-list (only `math` and a provided `np`; no imports, `open`, `exec`, `eval`, `getattr` on dunders, attribute access to `__*__`); per-tick time budget; exceptions disable that bot and are counted. Position and order-size limits are enforced by the engine, not trusted to bots.
- Determinism: every run seeded; same seed → byte-identical outputs; tested.
- Layout: `onemind/` (engine, sandbox, metrics), `generation/` (personas, prompts, raw outputs), `bots/` (validated bot files, auto-generated), `experiments/*.yaml`, `results/<run_id>/`, `scripts/`, `site/`, `docs/`.
- Commit after every finished task. Keep `PROGRESS.md` current. If blocked ~30 min, document it, take the simpler path, continue.
- Save progress often: the session may pause on a usage limit and be resumed with `claude --continue`. `PROGRESS.md` must always say exactly where to pick up.

## Tools
- Web search / fetch for related work; cite only what you opened.
- If a browser or Playwright MCP is available, use it for visual QA of the site (see `DESIGN.md`).
- If a frontend-design skill or plugin is installed, use it for the site in addition to `DESIGN.md`.

## Workflow
Follow `PLAN.md` phase by phase; do not advance until acceptance criteria are met or the gap is documented.
