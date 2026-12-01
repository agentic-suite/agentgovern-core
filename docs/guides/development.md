# Development guide

For people changing agentgovern-core. Short rules are also in [CONTRIBUTING.md](../../CONTRIBUTING.md). Design: [design/base.md](../design/base.md) §13.

## Setup

You need [uv](https://docs.astral.sh/uv/) and Python 3.11, 3.12 or 3.13.

```
make setup
```

This runs `uv sync --python 3.11` (override with `make setup PYTHON=3.12`). Dependencies come from the hash-pinned `uv.lock`.

## Make targets

| Target | What it runs |
|---|---|
| `make setup` | `uv sync` |
| `make lint` | `ruff check .` and `ruff format --check .` |
| `make typecheck` | `mypy` (strict, over `src` and `tests`) |
| `make test` | `pytest` |
| `make cov` | `pytest --cov --cov-report=term-missing` |
| `make generate` | regenerates the generated files (below) |
| `make check` | `python scripts/check_one_of_each.py` |

## Test first

Write the failing test, then the code that makes it pass. Do not add behaviour a test does not cover.

## The `req` marker

Every test names the PRD 05 requirement ids it covers. Put it at the top of the test module:

```python
pytestmark = pytest.mark.req("X-3")
```

The marker is registered in `tests/conftest.py`, and `--strict-markers` is on. [PRD 11](../prd/11-traceability.md) lists which test files cover which requirement; keep it in step when you add or move a marker.

## Coverage gate

`pytest --cov` measures branch coverage of `agentgovern` and fails below 95% (`fail_under` in `pyproject.toml`). Use `make cov` to see the missing lines.

## One of each

`make check` runs `scripts/check_one_of_each.py`. It parses every file under `src/agentgovern/` and prints `path:line: message` for each breach. Exit 1 if there is any. It fails when:

| Rule | Allowed only in |
|---|---|
| a class named `RunContext`, `Action`, `Decision`, `ExitCode`, `ReasonCode`, `Config`, `Clock` or `Redactor` is defined | its home module: `context.py`, `action.py`, `decision.py`, `errors.py` (`ExitCode`, `ReasonCode`), `config.py`, `clock.py`, `redact.py` |
| `tomllib` is imported | `config.py` |
| `datetime.now`, `datetime.utcnow`, `time.time`, `time.monotonic` or `time.monotonic_ns` is called | `clock.py` |
| `json.dumps(..., sort_keys=...)` is called | `canonical.py` |
| `sys.exit(<number>)` is called | `cli.py` |

Use the home module instead: `canonical.sorted_json` for sorted JSON, `Clock` for time, `config.parse_toml` for TOML text.

Not enforced yet: a regex copied from `redact.py`'s rules into another module.

## Generated files

These are generated. Never edit them by hand.

- `share/completions/*` and `share/man/man1/agentgovern.1`
- `docs/reference/exit-codes.md` and `docs/reference/reason-codes.md`
- `schemas/*.json`

Change the registry or the model, run `make generate`, and commit the result. CI runs `make generate` and fails if any file changes or a new file appears.

## Sign off every commit

Use `git commit -s`. Every commit needs a `Signed-off-by: Name <email>` line (the DCO). CI fails any commit without one.

## CI

`.github/workflows/ci.yml` runs on pull requests and on pushes to `main` and `feat-v0.1.0`. Every action is pinned by commit SHA and installs from `uv.lock` with `uv sync --locked`.

| Job | What |
|---|---|
| `lint` | `ruff check` and `ruff format --check` |
| `types` | `mypy`, and `mypy scripts/check_one_of_each.py` |
| `test` | `pytest --cov` on Python 3.11, 3.12, 3.13, each on ubuntu and macOS |
| `one-of-each` | `scripts/check_one_of_each.py` |
| `generated` | `make generate`, then fails on any diff or untracked file |
| `dco` | every commit in the range has `Signed-off-by` |
| `secrets` | gitleaks (checksum-verified download) over the repository history |
| `no-network` | runs the tests inside a network-less namespace; a skeleton until M15 |
