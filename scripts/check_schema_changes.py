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
* A Cedar schema (``schemas/<id>.cedarschema``, design/decide.md §10.3, Q30) follows the same rules,
  except that a shipped one may grow within its version: adding an entity, attribute, action, action
  group or applies-to type keeps ``vN``. Removing or retyping any of them needs ``v<N+1>``. Its first
  line is ``// <id>``.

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

SCHEMA_RE = re.compile(r"\A(?P<id>agentgovern\..+\.v(?P<n>[1-9][0-9]*))\.(?P<ext>json|cedarschema)\Z")
CEDAR = "cedarschema"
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
        elif rel.endswith(f".{CEDAR}"):
            problems.extend(_cedar_problems(name.removesuffix(f".{CEDAR}"), content, path.read_bytes()))
        else:
            family, _, old = name.rpartition(".v")
            problems.append(
                f"{name}: shipped schema edited; a published schema is immutable. "
                f"Restore it and add the change as {family}.v{int(old) + 1}.json "
                "with a changelog entry"
            )
    return problems


_COMMENT = re.compile(r"//[^\n]*")
_ENTITY = re.compile(r"\bentity\s+(\w+)\s*(?:enum\s*\[([^\]]*)\])?\s*;")
_TYPE = re.compile(r"\btype\s+(\w+)\s*=\s*\{([^}]*)\}")
_ATTR = re.compile(r"(\w+)(\??)\s*:\s*([\w:<>]+)")
_ACTION = re.compile(r'\baction\s+"([^"]+)"\s*(?:in\s*\[([^\]]*)\])?\s*(?:appliesTo\s*\{([^}]*)\})?\s*;')
_APPLIES = re.compile(r"(principal|resource)\s*:\s*\[([^\]]*)\]|(context)\s*:\s*(\w+)")
_QUOTED = re.compile(r'"([^"]*)"')


def cedar_facts(text: str) -> set[str]:
    """What a Cedar schema declares, one fact per entity, enum member, attribute with its type,
    action, action group and applies-to type. Comments are ignored, so only declarations count."""
    body = _COMMENT.sub("", text)
    facts: set[str] = set()
    for name, members in _ENTITY.findall(body):
        facts.add(f"entity {name}")
        facts.update(f"entity {name} member {m}" for m in _QUOTED.findall(members))
    for name, fields in _TYPE.findall(body):
        facts.update(f"type {name}.{attr}{opt}: {kind}" for attr, opt, kind in _ATTR.findall(fields))
    for name, groups, applies in _ACTION.findall(body):
        facts.add(f"action {name}")
        facts.update(f"action {name} in {g}" for g in _QUOTED.findall(groups))
        for role, types, ctx_role, ctx_type in _APPLIES.findall(applies):
            if ctx_role:
                facts.add(f"action {name} context {ctx_type}")
            else:
                facts.update(f"action {name} {role} {t.strip()}" for t in types.split(",") if t.strip())
    return facts


def _decode(content: bytes) -> str:
    return content.decode("utf-8", errors="replace")


def _cedar_problems(schema_id: str, shipped: bytes, current: bytes) -> list[str]:
    """A shipped Cedar schema may only grow: every fact it declared is still declared (Q30)."""
    family, _, old = schema_id.rpartition(".v")
    before = cedar_facts(_decode(shipped))
    lost = sorted(before - cedar_facts(_decode(current))) if before else ["every declaration"]
    return [
        f"{schema_id}: shipped Cedar schema lost `{fact}`; removing or retyping needs "
        f"{family}.v{int(old) + 1}.{CEDAR} with a changelog entry"
        for fact in lost
    ]


def _cedar_content_problems(schema_id: str, version: int, path: Path) -> list[str]:
    """The first line names the id, and ``vN`` declares something other than ``vN-1``."""
    text = _decode(path.read_bytes())
    if text.split("\n", 1)[0] != f"// {schema_id}":
        return [f"{schema_id}: the first line must be '// {schema_id}'"]
    previous_id = f"{schema_id.rsplit('.v', 1)[0]}.v{version - 1}"
    previous = path.with_name(f"{previous_id}.{CEDAR}")
    unchanged = previous.is_file() and cedar_facts(_decode(previous.read_bytes())) == cedar_facts(text)
    if version > 1 and unchanged:
        return [f"{schema_id}: same as {previous_id} apart from its name; a new version needs a change"]
    return []


def _content_problems(schema_id: str, version: int, path: Path) -> list[str]:
    """``$id`` equals the file name, and ``vN`` is not a copy of ``vN-1``."""
    if path.name.endswith(f".{CEDAR}"):
        return _cedar_content_problems(schema_id, version, path)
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
        schema_id, version, ext = match.group("id"), int(match.group("n")), match.group("ext")
        family = schema_id.rsplit(".v", 1)[0]
        if version > 1 and f"{family}.v{version - 1}.{ext}" not in current:
            problems.append(f"{schema_id}: version gap, {family}.v{version - 1}.{ext} does not exist")
        problems.extend(_content_problems(schema_id, version, current[name]))
        problems.extend(_changelog_problems(schema_id, version, schemas_dir / f"CHANGELOG.{schema_id}.md"))

    if schemas_dir.is_dir():
        for path in sorted(schemas_dir.iterdir()):
            found = CHANGELOG_RE.match(path.name)
            if found and not {f"{found.group('id')}.json", f"{found.group('id')}.{CEDAR}"} & set(current):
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
