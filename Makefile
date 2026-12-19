# ONE MIND — one-command reproduction of every table and figure from the saved bots (no model calls).
# Reproduction runs use their own IDs (the primary runs e1-fix/e2-fix are never overwritten) and are compared
# with the primary runs byte for byte (scripts/compare_runs.py).
E1 ?= e1-repro
E2 ?= e2-repro
REPO_URL ?= https://github.com/dudailia/one-mind

.PHONY: test verify e1 e2 e3 aggregate compare reproduce site lint figures paper numbers

lint:
	uv run ruff check .

# Every number in the README findings and the LinkedIn posts must be in results/aggregate/tables.md.
numbers:
	uv run python scripts/check_numbers.py
	uv run python scripts/check_posts.py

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
	uv run python scripts/aggregate.py --e1-run e1-fix --e2-run e2-fix --repo-url $(REPO_URL)
	uv run python scripts/explorer_data.py --e1 e1-fix --e2 e2-fix

compare:
	uv run python scripts/compare_runs.py e1-fix $(E1)
	uv run python scripts/compare_runs.py e2-fix $(E2)

reproduce: test verify e3 e2 compare

# Figures and paper from saved results (primary and exploratory runs).
figures:
	uv run python scripts/figures.py

paper: figures
	uv run python scripts/build_paper.py

site:
	cd site && npm install && npm run build
