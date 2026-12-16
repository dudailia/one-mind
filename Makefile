# ONE MIND — one-command reproduction of every table and figure from the saved bots (no model calls).
E1 ?= e1-main
E2 ?= e2-main

.PHONY: test verify e1 e2 e3 aggregate reproduce site lint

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
	uv run python scripts/aggregate.py --e1-run $(E1) --e2-run $(E2)

reproduce: test verify e3 e2 aggregate

site:
	cd site && npm install && npm run build
