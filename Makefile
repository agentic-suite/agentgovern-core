.PHONY: setup lint typecheck test cov generate check-schemas

PYTHON ?= 3.11

setup:
	uv sync --python $(PYTHON)

lint:
	uv run ruff check .
	uv run ruff format --check .

typecheck:
	uv run mypy

test:
	uv run pytest

cov:
	uv run pytest --cov --cov-report=term-missing

generate:
	uv run python -c "from agentgovern.cli import write_generated_assets; write_generated_assets('.')"
	uv run python -c "from agentgovern.schemas import write_schemas; write_schemas('.')"
	uv run python scripts/gen_compat.py

.PHONY: check
check:
	uv run python scripts/check_one_of_each.py

# Schema stewardship (1.17, RE-35): shipped schemas are immutable; a change is a new .vN file plus a
# changelog entry. BASE defaults to the integration branch, then main.
check-schemas:
	uv run python scripts/check_schema_changes.py $(if $(BASE),--base $(BASE),)

# Decide latency benchmark, gate G4 (3.19): writes tests/results/bench/decide-<os>-<arch>-py<ver>.json and
# fails when the p99 of a whole decision is 100 ms or more. Only the CI job's results file counts for G4.
.PHONY: bench
bench:
	uv run python scripts/bench_decide.py
