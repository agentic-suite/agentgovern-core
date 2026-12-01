.PHONY: setup lint typecheck test cov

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
