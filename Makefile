# ONE MIND — one-command reproduction of every table and figure from the saved bots (no model calls).
# Reproduction runs use their own IDs (the primary runs e1-main/e2-main are never overwritten) and are compared
# with the primary runs byte for byte (scripts/compare_runs.py).
E1 ?= e1-repro
E2 ?= e2-repro

.PHONY: test verify e1 e2 e3 aggregate compare reproduce site lint

lint:
	uv run ruff check .

test:
	uv run pytest -q

verify:
	uv run python scripts/verify_bots.py

e1:
	uv run python scripts/run_e1.py --run-id $(E1)
	uv run python scripts/analyze_e1.py --run-id $(E1)

e3: e1
	uv run python scripts/analyze_e3.py --e1-run $(E1)

e2:
	uv run python scripts/run_e2.py --run-id $(E2)
	uv run python scripts/analyze_e2.py --run-id $(E2)

aggregate:
	uv run python scripts/aggregate.py --e1-run e1-main --e2-run e2-main
	uv run python scripts/explorer_data.py --e1 e1-main --e2 e2-main

compare:
	uv run python scripts/compare_runs.py e1-main $(E1)
	uv run python scripts/compare_runs.py e2-main $(E2)

reproduce: test verify e3 e2 compare

site:
	cd site && npm install && npm run build
