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

## Phase 0 — Setup and related work
Plan: uv project (py3.12), ruff, pytest+hypothesis, GH Actions CI (lint + tests), .gitignore. Related work by `researcher`
subagent in parallel with Phase 1.
