"""Duplicate-piece check (0.16, X-13, design base 13.2): every shared piece lives in one module.

Usage: python scripts/check_one_of_each.py [root]

Scans ``<root>/src/agentgovern`` with ``ast`` and prints one line per violation as
``path:line: message``. Exit 1 if there is any violation, else 0. A home module that does not
exist yet (for example ``config.py``) is not an error; the rule simply finds nothing.
"""

from __future__ import annotations

import ast
import sys
from collections.abc import Iterator
from pathlib import Path

PACKAGE = Path("src") / "agentgovern"

# Class name -> the one module (relative to the package) allowed to define it.
CLASS_HOMES: dict[str, str] = {
    "RunContext": "context.py",
    "Action": "action.py",
    "Decision": "decision.py",
    "ExitCode": "errors.py",
    "ReasonCode": "errors.py",
    "Config": "config.py",
    "Clock": "clock.py",
    "Redactor": "redact.py",
}

TOMLLIB_HOME = "config.py"
CLOCK_HOME = "clock.py"
CANONICAL_HOME = "canonical.py"
EXIT_HOME = "cli.py"

# Calls that read the wall or monotonic clock: only clock.py may make them.
CLOCK_CALLS: frozenset[str] = frozenset(
    {
        "datetime.now",
        "datetime.utcnow",
        "time.time",
        "time.monotonic",
        "time.monotonic_ns",
    }
)
# Names that become clock calls when imported bare (``from time import time``).
CLOCK_FROM_IMPORTS: dict[str, frozenset[str]] = {
    "time": frozenset({"time", "monotonic", "monotonic_ns"}),
}

# Existing json.dumps(sort_keys=...) uses outside canonical.py that are tolerated for now.
# TODO: move to canonical.py (cli.py prints a human-facing JSON document; socket.py mirrors the
# canonical encoding of design base 4.1 until the framing code calls canonical.py).
SORT_KEYS_ALLOW: frozenset[str] = frozenset({"service/socket.py", "cli.py"})

# Not enforced yet: design 13.2 also says a regex compiled in redact.py's rule table must not
# appear elsewhere (a second redactor). That needs the rule table to exist as data first; add the
# ``re.compile`` secret-pattern rule here when redact.py exposes its patterns.


def _dotted(node: ast.expr) -> str | None:
    """Return ``a.b.c`` for a Name/Attribute chain, else None."""
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return None


def _tail2(name: str) -> str:
    return ".".join(name.split(".")[-2:])


def _check_declarations(tree: ast.AST, rel: str) -> Iterator[tuple[int, str]]:
    """Class definitions and tomllib imports."""
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            home = CLASS_HOMES.get(node.name)
            if home is not None and rel != home:
                yield node.lineno, f"class {node.name} defined outside {home}"
        elif isinstance(node, ast.Import):
            if rel != TOMLLIB_HOME and any(a.name.split(".")[0] == "tomllib" for a in node.names):
                yield node.lineno, f"tomllib imported outside {TOMLLIB_HOME}"
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if rel != TOMLLIB_HOME and module.split(".")[0] == "tomllib":
                yield node.lineno, f"tomllib imported outside {TOMLLIB_HOME}"


def _bare_clock_names(tree: ast.AST) -> set[str]:
    """Local names bound by ``from time import time`` and friends."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            wanted = CLOCK_FROM_IMPORTS.get(node.module or "", frozenset())
            names.update(a.asname or a.name for a in node.names if a.name in wanted)
    return names


def _check_calls(tree: ast.AST, rel: str) -> Iterator[tuple[int, str]]:
    """Clock reads, json.dumps(sort_keys=...) and sys.exit(<int literal>)."""
    bare_clock = _bare_clock_names(tree)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = _dotted(node.func)
        if name is None:
            continue
        if rel != CLOCK_HOME and (_tail2(name) in CLOCK_CALLS or name in bare_clock):
            yield node.lineno, f"{name}() called outside {CLOCK_HOME}"
        if (
            rel != CANONICAL_HOME
            and rel not in SORT_KEYS_ALLOW
            and _tail2(name) == "json.dumps"
            and any(k.arg == "sort_keys" for k in node.keywords)
        ):
            yield node.lineno, f"json.dumps(sort_keys=...) used outside {CANONICAL_HOME}"
        if (
            rel != EXIT_HOME
            and name == "sys.exit"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, int)
        ):
            yield node.lineno, f"sys.exit with a literal exit code outside {EXIT_HOME}"


def _check_file(path: Path, rel: str) -> Iterator[tuple[int, str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    yield from _check_declarations(tree, rel)
    yield from _check_calls(tree, rel)


def scan(root: Path) -> list[str]:
    """Return one ``path:line: message`` per violation under ``root/src/agentgovern``."""
    package = root / PACKAGE
    if not package.is_dir():
        return []
    out: list[str] = []
    for path in sorted(package.rglob("*.py")):
        rel = path.relative_to(package).as_posix()
        out.extend(
            f"{(PACKAGE / rel).as_posix()}:{line}: {msg}" for line, msg in sorted(_check_file(path, rel))
        )
    return out


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    root = Path(args[0]) if args else Path.cwd()
    violations = scan(root)
    for line in violations:
        print(line)
    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main())
