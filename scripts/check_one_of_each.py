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
    "Criticality": "decision.py",
}

TOMLLIB_HOME = "config.py"
CEDARPY_HOME = "decide/cedar.py"  # the one module that imports the Cedar binding (design decide 5.5)
CLOCK_HOME = "clock.py"
CANONICAL_HOME = "canonical.py"
EXIT_HOME = "cli.py"
LAYOUT_HOME = "layout.py"  # identifier regex and private-directory creation live here
SIGN_DIR = "record/sign/"  # the one signing facility: Ed25519 lives only here (design ledger 2.2)

# Calls that read the wall or monotonic clock: only clock.py may make them. Matched on the last two
# parts of the call name AFTER import aliases are resolved (``import time as t`` -> ``time.time``).
CLOCK_CALLS: frozenset[str] = frozenset(
    {
        "datetime.now",
        "datetime.utcnow",
        "datetime.today",
        "date.today",
        "time.time",
        "time.time_ns",
        "time.monotonic",
        "time.monotonic_ns",
        "time.perf_counter",
        "time.perf_counter_ns",
    }
)

# The one identifier character class (layout.safe_identifier); a whole-pattern copy of it elsewhere
# is a second copy. Both spellings seen in the tree are listed. A longer pattern that merely embeds
# the class (a TOML key grammar, say) is not flagged.
IDENT_CLASSES: tuple[str, ...] = ("a-zA-Z0-9_-", "A-Za-z0-9_-")
RE_FUNCS: frozenset[str] = frozenset(
    {"compile", "match", "fullmatch", "search", "sub", "findall", "finditer", "split"}
)

# Ledger rules (design/ledger.md 2.2). ``hashlib.sha256`` lives in canonical.py and the signing key
# module; ledger lines are encoded by ``canonical`` through ``record/ledger/envelope.py``, never by
# ``json.dumps`` inside ``record/ledger/``.
SHA256_HOMES: frozenset[str] = frozenset({"canonical.py", "record/sign/keys.py"})
# Tolerated until they move to ``canonical.digest``: a registry id and an install file digest (M0).
SHA256_TOLERATED: frozenset[str] = frozenset({"registry.py", "install.py"})
LEDGER_DIR = "record/ledger/"
JSON_ENCODERS: frozenset[str] = frozenset(
    {"json.dump", "json.dumps", "json.JSONEncoder", "json.encoder.JSONEncoder"}
)

# Existing json.dumps(sort_keys=...) uses outside canonical.py that are tolerated for now.
# Modules allowed to call json.dumps(sort_keys=...) besides canonical.py. Empty: use
# canonical.sorted_json for any sorted JSON output.
SORT_KEYS_ALLOW: frozenset[str] = frozenset()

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


def _imported_roots(node: ast.AST) -> set[str]:
    """Top-level package names an import statement imports (absolute imports only)."""
    if isinstance(node, ast.Import):
        return {a.name.split(".")[0] for a in node.names}
    if isinstance(node, ast.ImportFrom) and node.level == 0:
        return {(node.module or "").split(".")[0]}
    return set()


#: Packages that only one module may import: package -> its home.
IMPORT_HOMES: dict[str, str] = {"tomllib": TOMLLIB_HOME, "cedarpy": CEDARPY_HOME}


def _check_declarations(tree: ast.AST, rel: str) -> Iterator[tuple[int, str]]:
    """Class definitions, and imports of a package that has one home (tomllib, cedarpy)."""
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            home = CLASS_HOMES.get(node.name)
            if home is not None and rel != home:
                yield node.lineno, f"class {node.name} defined outside {home}"
            continue
        if not isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        for root in sorted(_imported_roots(node)):
            home = IMPORT_HOMES.get(root)
            if home is not None and rel != home:
                yield node.lineno, f"{root} imported outside {home}"


def _aliases(tree: ast.AST) -> dict[str, str]:
    """Local name -> qualified name for every import (``import time as t``, ``from x import y as z``)."""
    out: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                out[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            for a in node.names:
                out[a.asname or a.name] = f"{node.module}.{a.name}"
    return out


def _resolve(name: str, aliases: dict[str, str]) -> str:
    head, _, rest = name.partition(".")
    full = aliases.get(head, head)
    return f"{full}.{rest}" if rest else full


def _literal_int(node: ast.expr | None) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, int) and not isinstance(node.value, bool)


def _mkdir_mode(node: ast.Call) -> ast.expr | None:
    """The mode argument of ``os.mkdir``/``os.makedirs``/``Path.mkdir``, if one is given."""
    for kw in node.keywords:
        if kw.arg == "mode":
            return kw.value
    name = _dotted(node.func)
    if name in {"os.mkdir", "os.makedirs"} and len(node.args) >= 2:
        return node.args[1]
    return None


def _is_private_mode(node: ast.expr | None) -> bool:
    return _literal_int(node) or (isinstance(node, ast.Name | ast.Attribute) and "MODE" in ast.unparse(node))


def _is_ident_regex(pattern: str) -> bool:
    """True for ``[a-zA-Z0-9_-]+`` with optional ``^``/``$`` anchors: the whole pattern, not a part."""
    core = pattern.removeprefix("^").removesuffix("$").removesuffix("\\Z")
    return core in {f"[{c}]+" for c in IDENT_CLASSES}


def _check_duplicates(tree: ast.AST, rel: str) -> Iterator[tuple[int, str]]:
    """A second identifier regex, a second private-directory creator, raise SystemExit(<int>)."""
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Raise)
            and isinstance(node.exc, ast.Call)
            and rel != EXIT_HOME
            and _dotted(node.exc.func) == "SystemExit"
            and _literal_int(node.exc.args[0] if node.exc.args else None)
        ):
            yield node.lineno, f"raise SystemExit with a literal exit code outside {EXIT_HOME}"
        if not isinstance(node, ast.Call) or rel == LAYOUT_HOME:
            continue
        name = _dotted(node.func) or ""
        first = node.args[0] if node.args else None
        if (
            name.startswith("re.")
            and name.split(".")[-1] in RE_FUNCS
            and isinstance(first, ast.Constant)
            and isinstance(first.value, str)
            and _is_ident_regex(first.value)
        ):
            yield node.lineno, f"identifier regex outside {LAYOUT_HOME}; use layout.safe_identifier"
        if (
            isinstance(node.func, ast.Attribute)
            and node.func.attr in {"mkdir", "makedirs"}
            and _is_private_mode(_mkdir_mode(node))
        ):
            yield node.lineno, f"private directory created outside {LAYOUT_HOME}; use the layout creator"


def _check_calls(tree: ast.AST, rel: str) -> Iterator[tuple[int, str]]:
    """Clock reads (aliases resolved), json.dumps(sort_keys=...) and sys.exit(<int literal>)."""
    aliases = _aliases(tree)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = _dotted(node.func)
        if name is None:
            continue
        if rel != CLOCK_HOME and _tail2(_resolve(name, aliases)) in CLOCK_CALLS:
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


def _imports_ed25519(node: ast.AST) -> bool:
    if isinstance(node, ast.Import):
        return any("ed25519" in a.name.lower() for a in node.names)
    if isinstance(node, ast.ImportFrom):
        return "ed25519" in (node.module or "").lower() or any(
            "ed25519" in a.name.lower() for a in node.names
        )
    return False


def _check_crypto(tree: ast.AST, rel: str) -> Iterator[tuple[int, str]]:
    """``ed25519`` only under record/sign/."""
    for node in ast.walk(tree):
        if (
            isinstance(node, (ast.Import, ast.ImportFrom))
            and not rel.startswith(SIGN_DIR)
            and _imports_ed25519(node)
        ):
            yield node.lineno, f"ed25519 imported outside {SIGN_DIR}"


def _is_new_sha256(call: ast.Call) -> bool:
    """``hashlib.new("sha256", ...)``, positionally or by ``name=``."""
    values = [*call.args[:1], *(k.value for k in call.keywords if k.arg == "name")]
    return any(
        isinstance(v, ast.Constant) and str(v.value).lower().replace("-", "") == "sha256" for v in values
    )


def _check_ledger(tree: ast.AST, rel: str) -> Iterator[tuple[int, str]]:
    """``hashlib`` SHA-256 outside its homes; a ``json`` encoder inside ``record/ledger/``."""
    aliases = _aliases(tree)
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.ImportFrom)
            and node.module == "hashlib"
            and node.level == 0
            and any(a.name == "sha256" for a in node.names)
            and not _sha256_allowed(rel)
        ):
            yield node.lineno, "hashlib.sha256 imported outside canonical.py and record/sign/keys.py"
        if not isinstance(node, ast.Call):
            continue
        name = _dotted(node.func)
        if name is None:
            continue
        resolved = _resolve(name, aliases)
        sha256 = resolved == "hashlib.sha256" or (resolved == "hashlib.new" and _is_new_sha256(node))
        if sha256 and not _sha256_allowed(rel):
            yield node.lineno, "hashlib.sha256 called outside canonical.py and record/sign/keys.py"
        if rel.startswith(LEDGER_DIR) and resolved in JSON_ENCODERS:
            yield (
                node.lineno,
                f"{_tail2(resolved)} in record/ledger/; encode ledger lines with canonical via envelope.py",
            )


def _sha256_allowed(rel: str) -> bool:
    return rel in SHA256_HOMES or rel in SHA256_TOLERATED


def _check_file(path: Path, rel: str) -> Iterator[tuple[int, str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    yield from _check_declarations(tree, rel)
    yield from _check_calls(tree, rel)
    yield from _check_duplicates(tree, rel)
    yield from _check_crypto(tree, rel)
    yield from _check_ledger(tree, rel)


def scan(root: Path) -> list[str]:
    """Return one ``path:line: message`` per violation under ``root/src/agentgovern``."""
    package = root / PACKAGE
    if not package.is_dir():
        # A mis-set root checks nothing; that must not read as clean.
        return [f"{root}: no {PACKAGE.as_posix()} directory; wrong root, nothing was checked"]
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
