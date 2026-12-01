# Contributing

## Sign off every commit (DCO)

Every commit needs a `Signed-off-by:` line. Use `git commit -s`. CI fails any commit without one.

## Make targets

| Target | What it does |
|---|---|
| `make setup` | install dependencies from `uv.lock` |
| `make lint` | `ruff check` and `ruff format --check` |
| `make typecheck` | `mypy --strict` |
| `make test` | `pytest` |
| `make cov` | `pytest` with coverage (must stay at or above 95%) |
| `make check` | duplicate-piece check: each shared piece lives in exactly one module |
| `make generate` | regenerate committed generated files |

## Test first

Write the failing test, then the code that makes it pass. Tests name the requirement ids they
cover with `pytest.mark.req("X-n")`.

## Generated files

Completions, the man page, `docs/reference/*.md` and `schemas/` are generated. Never edit them by
hand: change the source (the registries and models), run `make generate`, and commit the result.
CI runs `make generate` and fails if anything changes.

## One of each

Put each shared piece in its home module only (see `scripts/check_one_of_each.py` for the list).
CI fails a second copy.
