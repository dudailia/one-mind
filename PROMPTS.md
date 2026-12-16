# Prompts to paste into Claude Code

## 1. Overnight build (in the repo root, first session)

You are the sole engineer on ONE MIND tonight and I am asleep. Read `CLAUDE.md`, `PLAN.md`, `PREREGISTRATION.md` and `DESIGN.md` in full before anything else.

By morning I want: a working simulator, three validated strategy pools with the raw generation log, a locked pre-registration, E1–E3 run, a site that a designer would screenshot, and an honest write-up.

How to work:
- Execute `PLAN.md` phase by phase. Plan each phase briefly in `PROGRESS.md`, build, test, commit, tick the box.
- Never wait for me. On an ambiguous decision, take the simpler defensible option, write it in `PROGRESS.md`, continue.
- There is no API key. Model calls happen only in Phase 2, through `claude -p` on my subscription, within `ONE_MIND_MAX_CALLS`. Check `claude --help` before writing the generator. If you hit a usage limit, back off and retry; if the limit lasts, move on to work that does not need model calls and come back.
- Use subagents for parallel work (related-work reading, tests, the site) when it helps.
- Use web search for related work and a browser/Playwright MCP for screenshot QA if available.
- The honesty rules in `CLAUDE.md` outrank "make it impressive". A clean null result on a beautiful site is a success. An edited bot or a cherry-picked number is a failure.
- Commit often and keep `PROGRESS.md` exact, so a resumed session (`claude --continue`) knows where to pick up.

Before stopping, write "Read this first" at the top of `PROGRESS.md`. Start with Phase 0.

## 1b. If the session stopped overnight
Read `PROGRESS.md` and `git log --oneline -20`, then continue `PLAN.md` from where it says to pick up. Same rules as before.

## 2. Morning audit (new session: run `claude` without --continue)

You are a skeptical reviewer, not the author. Read `PROGRESS.md`, `PREREGISTRATION.md` and its locked commit, `DEVIATIONS.md`, `generation/`, `scripts/aggregate.py`, and the README, paper, site copy and LinkedIn draft.

Check and report with file and line references:
1. Was the pre-registration committed before the primary analysis on full pools? Compare git timestamps with result timestamps.
2. Is every file in `bots/` byte-identical to the code extracted from `generation/raw/`? Write a script that proves it.
3. Does every number in README, paper, site and post regenerate from saved results? Re-run `aggregate.py` and diff.
4. Bugs that could create the effect: bots seeing the fundamental value, look-ahead in observations, tapes reused unequally across pools, the C pool given unequal capital or limits, correlation computed on raw positions where it should be position changes, clipped/disabled bots inflating similarity.
5. Undisclosed deviations, dropped bots, exploratory results presented as primary.
6. Wording that implies real markets, real money, or results beyond this simulator and this model.

Fix clear bugs, log each fix, re-run what is affected, update the write-up and site data. List anything that needs my judgment instead of deciding it.

## 3. Launch polish (after the audit passes)

Using only audited results: rewrite the hero headline so it states the real finding in plain words; tighten the LinkedIn draft to its strongest honest hook; record a 15-second GIF of the hero merge and one of the crash replay (Playwright if available); add a "Reproduce in one command" block; run a final screenshot critique pass at 390 px. Then draft short, non-spammy notes for three audiences: market-microstructure researchers, AI-safety people who study model monoculture, fintech founders.
