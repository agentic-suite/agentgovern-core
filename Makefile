.PHONY: setup lint typecheck test cov generate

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

.PHONY: check
check:
	uv run python scripts/check_one_of_each.py
