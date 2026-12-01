"""Schema stewardship check (1.17, RE-35, design/ledger.md §12.3).

Usage: python scripts/check_schema_changes.py [--base REF] [--root DIR]

Compares ``<root>/schemas/*.json`` in the working tree with the same files at the merge base of
``REF`` and ``HEAD``. A schema is *shipped* once it is committed at that base. Rules:

* A shipped schema is immutable: editing or removing it fails, with or without a changelog.
  The comparison is of bytes, so a line-ending change is an edit.
  The change is a new version file (``...v<N+1>.json``), never an edit (RE-30).
* Shipped conformance vectors (any file under ``schemas/vectors/``) are immutable the same way;
  new vector files are free.
* A schema's ``$id`` is its file name without ``.json``, and ``v<N>`` differs from ``v<N-1>`` in
  more than ``$id``.
* Every schema in the tree has ``CHANGELOG.<id>.md`` holding an entry ``## v<N> - <release>``
  for its own version followed by at least one ``- `` bullet. A changelog without a schema fails.
* A new version needs its predecessor: ``v3`` without ``v2`` is a gap.

Prints one line per problem. Exit 0 clean, 1 on any problem, 2 when the base cannot be resolved.
Standard library only, so CI can run it without installing the package.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

SCHEMA_RE = re.compile(r"\A(?P<id>agentgovern\..+\.v(?P<n>[1-9][0-9]*))\.json\Z")
CHANGELOG_RE = re.compile(r"\ACHANGELOG\.(?P<id>agentgovern\..+\.v[1-9][0-9]*)\.md\Z")
ENTRY_RE = re.compile(r"^## v(?P<n>[1-9][0-9]*) - \S.*$", re.MULTILINE)
#: Conformance vectors: shipped files here are immutable too.
VECTORS = "schemas/vectors/"
#: Tried in order when ``--base`` is not given: the integration branch, then main.
DEFAULT_BASES = ("origin/feat-v0.1.0", "feat-v0.1.0", "origin/main", "main")


class BaseRefError(RuntimeError):
    """The base git ref cannot be resolved (usage error, exit 2)."""


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],  # noqa: S607
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )


def default_base(root: Path) -> str:
    """The first of :data:`DEFAULT_BASES` that exists in the repository."""
    for ref in DEFAULT_BASES:
        if _git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").returncode == 0:
            return ref
    raise BaseRefError(f"none of {', '.join(DEFAULT_BASES)} exists; pass --base REF")


def _merge_base(root: Path, ref: str) -> str:
    if _git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").returncode != 0:
        raise BaseRefError(f"base ref {ref!r} does not exist (a shallow clone needs fetch-depth: 0)")
    found = _git(root, "merge-base", ref, "HEAD")
    return found.stdout.strip() if found.returncode == 0 and found.stdout.strip() else ref


def _blob(root: Path, spec: str) -> bytes:
    """The raw bytes of ``spec``: stewardship compares bytes, not decoded text."""
    return subprocess.run(["git", "show", spec], cwd=root, capture_output=True, check=False).stdout  # noqa: S607


def _shipped(root: Path, base: str) -> dict[str, bytes]:
    """Map path to bytes at ``base``: the top-level schemas of ``schemas/`` and every vector."""
    names = _git(root, "ls-tree", "-r", "-z", "--name-only", base, "schemas/").stdout.split("\0")
    out: dict[str, bytes] = {}
    for rel in names:
        if rel.startswith(VECTORS) or SCHEMA_RE.match(rel.removeprefix("schemas/")):
            out[rel] = _blob(root, f"{base}:{rel}")
    return out


def _load(path: Path) -> dict[str, Any] | None:
    """The schema document, or None when the file is not a JSON object."""
    try:
        doc = json.loads(path.read_bytes())
    except ValueError:
        return None
    return doc if isinstance(doc, dict) else None


def _shipped_problems(root: Path, shipped: dict[str, bytes]) -> list[str]:
    problems: list[str] = []
    for rel, content in sorted(shipped.items()):
        path = root / rel
        vector = rel.startswith(VECTORS)
        name = rel if vector else rel.removeprefix("schemas/").removesuffix(".json")
        if not path.is_file():
            kind = "vector" if vector else "schema"
            problems.append(f"{name}: shipped {kind} removed; published files stay (deprecate, never delete)")
        elif path.read_bytes() == content:
            continue
        elif vector:
            problems.append(f"{name}: shipped vector edited; add a new vector file instead")
        else:
            family, _, old = name.rpartition(".v")
            problems.append(
                f"{name}: shipped schema edited; a published schema is immutable. "
                f"Restore it and add the change as {family}.v{int(old) + 1}.json "
                "with a changelog entry"
            )
    return problems


def _content_problems(schema_id: str, version: int, path: Path) -> list[str]:
    """``$id`` equals the file name, and ``vN`` is not a copy of ``vN-1``."""
    doc = _load(path)
    if doc is None or doc.get("$id") != schema_id:
        found = None if doc is None else doc.get("$id")
        return [f"{schema_id}: $id must be {schema_id!r} (the file name), found {found!r}"]
    previous_id = f"{schema_id.rsplit('.v', 1)[0]}.v{version - 1}"
    previous = path.with_name(f"{previous_id}.json")
    if version > 1 and previous.is_file():
        before = _load(previous)
        if before is not None and {**before, "$id": schema_id} == doc:
            return [f"{schema_id}: same as {previous_id} apart from $id; a new version needs a change"]
    return []


def _changelog_problems(schema_id: str, version: int, path: Path) -> list[str]:
    if not path.is_file():
        return [f"{schema_id}: missing changelog schemas/{path.name}"]
    text = path.read_text(encoding="utf-8")
    for match in ENTRY_RE.finditer(text):
        if int(match.group("n")) != version:
            continue
        rest = text[match.end() :].lstrip("\n")
        following = ENTRY_RE.search(rest)
        body = rest[: following.start()] if following else rest
        if any(line.startswith("- ") and line[2:].strip() for line in body.splitlines()):
            return []
        return [f"{schema_id}: changelog entry '## v{version}' has no '- ' bullet"]
    return [f"{schema_id}: changelog schemas/{path.name} has no '## v{version} - <release>' entry"]


def check(root: Path, base: str) -> list[str]:
    """Every stewardship violation of the tree at ``root`` against ``base``; empty when clean."""
    shipped = _shipped(root, _merge_base(root, base))
    schemas_dir = root / "schemas"
    current = (
        {p.name: p for p in schemas_dir.iterdir() if SCHEMA_RE.match(p.name)} if schemas_dir.is_dir() else {}
    )
    problems = _shipped_problems(root, shipped)

    for name in sorted(current):
        match = SCHEMA_RE.match(name)
        assert match is not None  # noqa: S101 - filtered above
        schema_id, version = match.group("id"), int(match.group("n"))
        family = schema_id.rsplit(".v", 1)[0]
        if version > 1 and f"{family}.v{version - 1}.json" not in current:
            problems.append(f"{schema_id}: version gap, {family}.v{version - 1}.json does not exist")
        problems.extend(_content_problems(schema_id, version, current[name]))
        problems.extend(_changelog_problems(schema_id, version, schemas_dir / f"CHANGELOG.{schema_id}.md"))

    if schemas_dir.is_dir():
        for path in sorted(schemas_dir.iterdir()):
            found = CHANGELOG_RE.match(path.name)
            if found and f"{found.group('id')}.json" not in current:
                problems.append(f"{found.group('id')}: changelog without a schema ({path.name})")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Fail on a schema change without a version bump and changelog."
    )
    parser.add_argument("--base", help="git ref the PR targets (default: the integration branch, then main)")
    parser.add_argument("--root", default=".", help="repository root (default: current directory)")
    args = parser.parse_args(argv)
    root = Path(args.root)
    try:
        base = args.base or default_base(root)
        problems = check(root, base)
    except BaseRefError as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    for line in problems:
        print(line)
    if problems:
        print(f"{len(problems)} schema stewardship problem(s) against {base} (RE-35).", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
