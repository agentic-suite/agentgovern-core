"""``agentgovern check``: errors, findings and breaking changes of the policy files (design/decide.md §9.6).

``agentgovern check [--strict] [--policy PATH] [--json]`` loads the policy root exactly as the engine
does (:func:`agentgovern.decide.policy.load.load`) and prints one line per item::

    .agentgovern/policy/rules.cedar:12:5: error policy_invalid: unexpected token `resource`
    .agentgovern/policy/tools.cedar:3:1: finding policy_findings: golden case "refund asks": ask -> deny ...
    .agentgovern/policy/policy.toml:5:1: note: shadow = true is read but not acted on until 0.1.0-M4; ...

Exit codes (PRD 19 §2, Q24):

* 0: clean. Notes do not count.
* 2 (USAGE): the policy would not load (``policy_invalid``, ``policy_unavailable``; a manifest
  ``schema`` this engine does not support is reported there as a breaking change), or a golden
  decision loosened (deny or ask became allow, deny became ask).
* 4 (FAIL_CLOSED): the load failed for agentgovern's own reasons only (``engine_unavailable``: the
  Cedar binding, the schema or a shipped file).
* 14 (LINT_FINDINGS): findings. A golden decision that tightened or now names another rule; a folder
  in the policy root that holds policy files (only top-level files are read in 0.1.0); a golden path
  that does not exist or replays nothing; a folder in the golden folder that holds ``*.json`` files
  (only the files directly in it are replayed); a rule that names ``Agentgovern::Tool::"x"`` but not
  ``Agentgovern::DeclaredTool::"x"`` for a tool ``x`` in ``tools.toml``, so it does not match the calls
  that carry x's declaration (§6.3, M3-CR-T49-1).

``--strict`` also counts the other entries of the policy root that the loader ignores as findings;
without it they are notes. ``shadow = true`` is always a note (Q28).

Golden replay (§10.3, §17) is a seam: ``replay(snapshot, path)`` gives a :class:`GoldenResult` per
case. ``cmd_check`` replays a manifest ``golden`` path with ``agentgovern.testing.golden.replay``
(3.21); only when that module or its ``replay`` is missing does the path give a note that it was not
replayed.
"""

from __future__ import annotations

import argparse
import importlib
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol, cast

from agentgovern.action import normalize_tool_name
from agentgovern.canonical import sorted_json
from agentgovern.decide.policy.load import Failed, Rule, Snapshot, load
from agentgovern.decide.policy.manifest import MANIFEST
from agentgovern.decide.policy.root import PolicyRoot, resolve_root
from agentgovern.decide.policy.tools import TOOLS
from agentgovern.decide.schema import DECLARED_TOOL, TOOL, quote
from agentgovern.decision import Outcome
from agentgovern.errors import ExitCode, resolve
from agentgovern.redact import redact_text

if TYPE_CHECKING:
    from agentgovern.decide.engine import Settings
    from agentgovern.decide.policy.load import Loaded, SchemaComposer

SCHEMA = "agentgovern.check.v1"
POLICY_FILES = (".cedar",)
POLICY_NAMES = (MANIFEST, "tools.toml")
GOLDEN_MODULE = "agentgovern.testing.golden"

Level = Literal["error", "finding", "note"]

#: How much an outcome holds an action back; a golden case whose rank drops has loosened (Q24).
_STRICTNESS: dict[Outcome, int] = {
    Outcome.ALLOW: 0,
    Outcome.REDACT: 1,
    Outcome.ASK: 2,
    Outcome.RATE_LIMIT: 3,
    Outcome.DENY: 4,
    Outcome.STOP: 5,
}


@dataclass(frozen=True)
class GoldenResult:
    """One replayed golden case: what the golden file expects and what the policy now decides."""

    case: str
    file: str
    expected: Outcome
    actual: Outcome
    expected_rule: str | None = None
    actual_rule: str | None = None
    expected_reason: str | None = None
    actual_reason: str | None = None

    @property
    def changed(self) -> bool:
        return (self.expected, self.expected_rule, self.expected_reason) != (
            self.actual,
            self.actual_rule,
            self.actual_reason,
        )

    @property
    def loosened(self) -> bool:
        return _STRICTNESS[self.actual] < _STRICTNESS[self.expected]


class Replay(Protocol):
    """``replay(snapshot, golden path, settings=) -> one result per case``.

    ``settings`` are the ones ``check`` loaded with, so the store's posture, environment and
    vocabulary risk overrides apply to the replay as they do to the engine.
    """

    def __call__(
        self, snapshot: Snapshot, path: Path, /, *, settings: Settings | None = None
    ) -> Sequence[GoldenResult]: ...


@dataclass(frozen=True)
class Item:
    """One line of the report. ``file`` is relative to the policy root, or a shipped file's label."""

    level: Level
    code: str | None
    message: str
    file: str | None = None
    line: int | None = None
    column: int | None = None
    exit: ExitCode = ExitCode.OK


@dataclass(frozen=True)
class Report:
    root: PolicyRoot
    result: Loaded
    items: tuple[Item, ...]

    @property
    def exit_code(self) -> ExitCode:
        return resolve(i.exit for i in self.items)


# ---- the check ------------------------------------------------------------------------------------


def run_check(  # noqa: PLR0913 - one keyword per seam a test may inject
    root: PolicyRoot,
    settings: Settings,
    *,
    strict: bool = False,
    cwd: Path,
    replay: Replay | None = None,
    compose: SchemaComposer | None = None,
) -> Report:
    """Load ``root`` like the engine does and collect every error, finding and note."""
    result = load(root, settings, compose=compose)
    items = _load_items(result) + _extras(root, result, strict=strict)
    if isinstance(result, Snapshot):
        items += _manifest_notes(result)
        items += _plain_tool_rules(result)
        items += _golden(result, cwd=cwd, replay=replay, settings=settings)
    return Report(root, result, tuple(items))


def tool_references(policy: Mapping[str, Any]) -> tuple[frozenset[str], frozenset[str]]:
    """The ``Tool`` ids and the ``DeclaredTool`` ids a rule names, read from Cedar's JSON form of it.

    Every place counts: the scope (``==``, ``in``, ``is ... in``) and the conditions (a literal, a
    set, ``contains``), with Cedar's own reading of escapes. Annotations are text, so they are skipped.
    """
    tools: set[str] = set()
    declared: set[str] = set()
    stack: list[object] = [value for key, value in policy.items() if key != "annotations"]
    while stack:
        node = stack.pop()
        if isinstance(node, Mapping):
            kind, uid = node.get("type"), node.get("id")
            if isinstance(uid, str) and kind == TOOL:
                tools.add(uid)
            elif isinstance(uid, str) and kind == DECLARED_TOOL:
                declared.add(uid)
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return frozenset(tools), frozenset(declared)


def _plain_tool_rules(snap: Snapshot) -> list[Item]:
    """A finding per owner rule that names a declared tool only as ``Tool`` (§6.3, M3-CR-T49-1).

    A call that carries the declaration of a tool in ``tools.toml`` is that tool's ``DeclaredTool``,
    so a rule that names its ``Tool`` (in any spelling the tool name normalizes to, IN-2) and not its
    ``DeclaredTool`` does not match it.
    """
    if not snap.declared:
        return []
    index = {normalize_tool_name(name): name for name in snap.declared}
    items: list[Item] = []
    for rule in sorted(snap.rules.values(), key=lambda r: (r.file, r.line, r.column)):
        tools, declared = tool_references(rule.parsed)
        for tool in sorted(tools):
            name = index.get(normalize_tool_name(tool))
            if name is None or name in declared:
                continue
            plain, typed = f"{TOOL}::{quote(tool)}", f"{DECLARED_TOOL}::{quote(name)}"
            message = (
                f"rule {rule.id} names {plain}, but {quote(name)} is declared in {TOOLS}, so a call that "
                f"carries its declaration is {typed} and this rule does not match it; name {typed} too, "
                f"for example when {{ resource == {plain} || resource == {typed} }}"
            )
            where = (rule.file, rule.line, rule.column)
            items.append(
                Item("finding", "policy_findings", redact_text(message), *where, ExitCode.LINT_FINDINGS)
            )
    return items


def _load_items(result: Loaded) -> list[Item]:
    if isinstance(result, Snapshot):
        return []
    items: list[Item] = []
    for e in result.errors:
        exit_code = ExitCode.FAIL_CLOSED if e.code == "engine_unavailable" else ExitCode.USAGE
        items.append(Item("error", e.code, e.message, e.file, e.line, e.column, exit_code))
    return items


def _extras(root: PolicyRoot, result: Loaded, *, strict: bool) -> list[Item]:
    items: list[Item] = []
    for name in result.extras:
        if name.endswith("/") and _holds_policy(root.path / name):
            message = f"{name} is not read: only the top-level files of the policy root are loaded"
            items.append(Item("finding", "policy_findings", message, name, exit=ExitCode.LINT_FINDINGS))
        elif strict:
            message = f"{name} is not a policy file and is not read (--strict)"
            items.append(Item("finding", "policy_findings", message, name, exit=ExitCode.LINT_FINDINGS))
        else:
            items.append(Item("note", None, f"{name} is not a policy file and is not read", name))
    return items


def _holds_policy(folder: Path) -> bool:
    try:
        return any(p.name in POLICY_NAMES or p.suffix in POLICY_FILES for p in folder.rglob("*"))
    except OSError:
        return False


def _manifest_notes(snap: Snapshot) -> list[Item]:
    manifest = snap.manifest
    items: list[Item] = []
    if snap.source == "preset":
        message = (
            f"no policy files: the {snap.policy.posture} preset applies "
            f"(default {manifest.default}; write {MANIFEST} and .cedar files to replace it)"
        )
        items.append(Item("note", None, message))
    if manifest.shadow:  # Q28: parsed and recorded as shadow_requested; enforced until 0.1.0-M4
        message = "shadow = true is read but not acted on until 0.1.0-M4; every decision is enforced"
        items.append(Item("note", None, message, MANIFEST, manifest.line_of("shadow"), 1))
    return items


def _golden(snap: Snapshot, *, cwd: Path, replay: Replay | None, settings: Settings) -> list[Item]:
    named = snap.manifest.golden
    if named is None:
        return []
    line = snap.manifest.line_of("golden")
    path = Path(named) if Path(named).is_absolute() else cwd / named
    if not path.exists():
        message = f"golden = {named!r} does not exist, so no golden decision was replayed"
        return [Item("finding", "policy_findings", message, MANIFEST, line, 1, ExitCode.LINT_FINDINGS)]
    if replay is None:
        message = f"the golden decisions in {named} were not replayed: this agentgovern has no golden runner"
        return [Item("note", None, message, MANIFEST, line, 1)]
    results = replay(snap, path, settings=settings)
    items = [_golden_item(snap, r) for r in results if r.changed]
    if not results:  # an empty folder, or golden files only in its subfolders: nothing was checked
        message = f"golden = {named!r} has no golden file (*.json) directly in it, so none was replayed"
        items.append(Item("finding", "policy_findings", message, MANIFEST, line, 1, ExitCode.LINT_FINDINGS))
    for sub in _golden_subfolders(path):
        shown = (Path(named) / sub).as_posix()
        message = f"{shown}/ is not replayed: only the *.json files directly in {named} are"
        items.append(Item("finding", "policy_findings", message, MANIFEST, line, 1, ExitCode.LINT_FINDINGS))
    return items


def _golden_subfolders(path: Path) -> list[str]:
    """The folders in a golden folder that hold ``*.json`` files: replay reads only the top level."""
    if not path.is_dir():
        return []
    found: list[str] = []
    for sub in sorted(p for p in path.iterdir() if p.is_dir() and not p.name.startswith(".")):
        try:
            holds = any(f.suffix == ".json" for f in sub.rglob("*"))
        except OSError:
            holds = True  # it cannot be read, so it is not known to hold none: report it
        if holds:
            found.append(sub.name)
    return found


def _golden_item(snap: Snapshot, r: GoldenResult) -> Item:
    by = f"rule {r.actual_rule}" if r.actual_rule else f"reason {r.actual_reason or 'none'}"
    message = f'golden case "{r.case}": {r.expected} -> {r.actual} ({by})'
    rule = _rule(snap, r.actual_rule)
    file, line, column = (rule.file, rule.line, rule.column) if rule else (r.file, None, None)
    if r.loosened:
        return Item("error", "policy_invalid", f"{message}; it loosened", file, line, column, ExitCode.USAGE)
    return Item("finding", "policy_findings", message, file, line, column, ExitCode.LINT_FINDINGS)


def _rule(snap: Snapshot, rule_id: str | None) -> Rule | None:
    if rule_id is None:
        return None
    return snap.rules.get(rule_id) or snap.gate.get(rule_id)


# ---- output ---------------------------------------------------------------------------------------


def _shown(root: PolicyRoot, file: str | None, cwd: Path) -> str:
    """Where an item is, as the owner would open it: relative to ``cwd`` when the root is below it."""
    if file is not None and file.startswith("agentgovern:"):
        return file
    path = root.path if file is None else root.path / file
    try:
        return path.absolute().relative_to(cwd.absolute()).as_posix()
    except ValueError:
        return path.as_posix()


def render(report: Report, *, cwd: Path) -> str:
    lines: list[str] = []
    for item in report.items:
        where = _shown(report.root, item.file, cwd)
        if item.line is not None:
            where += f":{item.line}:{item.column or 1}"
        label = item.level if item.code is None else f"{item.level} {item.code}"
        lines.append(f"{where}: {label}: {item.message}")
    lines.append(_summary(report, cwd))
    return "\n".join(lines) + "\n"


def _summary(report: Report, cwd: Path) -> str:
    root = _shown(report.root, None, cwd)
    result = report.result
    if isinstance(result, Failed):
        errors = sum(1 for i in report.items if i.level == "error")
        return f"{root}: the policy does not load ({_n(errors, 'error')}); every call is denied {result.code}"
    errors = sum(1 for i in report.items if i.level == "error")
    findings = sum(1 for i in report.items if i.level == "finding")
    policy = result.policy
    return (
        f"{root}: policy {policy.version} ({policy.hash}), {_n(len(result.rules), 'rule')}; "
        f"{_n(errors, 'error')}, {_n(findings, 'finding')}"
    )


def _n(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def document(report: Report, *, cwd: Path) -> dict[str, Any]:
    result = report.result
    return {
        "schema": SCHEMA,
        "root": _shown(report.root, None, cwd),
        "explicit": report.root.explicit,
        "loaded": isinstance(result, Snapshot),
        "source": result.source if isinstance(result, Snapshot) else None,
        "policy": result.policy.model_dump(mode="json"),
        "rules": sorted(result.rules) if isinstance(result, Snapshot) else [],
        "exit": int(report.exit_code),
        "items": [
            {
                "level": i.level,
                "code": i.code,
                "message": i.message,
                "file": i.file,
                "path": None if i.file is None else _shown(report.root, i.file, cwd),
                "line": i.line,
                "column": i.column,
            }
            for i in report.items
        ],
    }


# ---- the command ----------------------------------------------------------------------------------


def golden_replay() -> Replay | None:
    """The golden runner's ``replay``, when the installed agentgovern has one (3.21)."""
    try:
        module = importlib.import_module(GOLDEN_MODULE)
    except ModuleNotFoundError:
        return None
    found = getattr(module, "replay", None)
    return cast("Replay", found) if callable(found) else None


def cmd_check(args: argparse.Namespace) -> int:
    """``agentgovern check [--strict] [--policy PATH] [--json]``."""
    from agentgovern import layout  # noqa: PLC0415 - lazy: the CLI stays light
    from agentgovern.decide.engine import load_settings  # noqa: PLC0415

    env = dict(os.environ)
    cwd = Path.cwd()
    flag = Path(args.home) if getattr(args, "home", None) else None
    store = layout.resolve_store(flag=flag, env=env, cwd=cwd, home=Path.home()).path
    settings = load_settings(store, env)
    root = PolicyRoot(Path(args.policy), "env") if args.policy else resolve_root(store=store, env=env)
    report = run_check(root, settings, strict=bool(args.strict), cwd=cwd, replay=golden_replay())
    if args.json:
        print(sorted_json(document(report, cwd=cwd)))
    else:
        print(render(report, cwd=cwd), end="")
    return int(report.exit_code)
