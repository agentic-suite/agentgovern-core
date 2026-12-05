"""``agentgovern policy init --from-tools``: policy from declared tools (design/decide.md §14, BX-3).

``agentgovern policy init --from-tools <module:object> [--posture <p>] [--policy PATH] [--check]
[--dry-run]``

1. **Read the tools.** ``module`` is imported with the working directory on ``sys.path`` and ``object``
   is read: a list of tools, or a callable that returns one. This runs the user's code, in the CLI
   process only, never in the daemon or a hook. Anything that goes wrong there is ``tools_unresolved``.
2. **Classify them.** Each tool's declaration comes from :func:`agentgovern.tool.declaration_of`. A
   tool with no declaration and no MCP annotation is ``unknown``.
3. **Write, in the policy root:**

   * ``tools.toml``: one ``[tools.<name>]`` table per tool with its action class, data class, human
     gate, credential reference, declared action (when there is one), source and declaration digest.
     Unknown tools are listed with ``action_class = "unknown"``. The loader composes every other name
     into the schema as the ``DeclaredTool`` enum (§6.3, Q12).
   * ``tools.cedar``: one rule per declared tool, ``@id("tools.<name>")`` with
     ``@reason_code("policy_match")``, permitting that tool. Money, irreversible and external_send
     tools still ask, because the shipped gate set asks for them (§11). Unknown tools get no rule, so
     the engine denies them (``unknown_action``). The rules have their own file and id prefix, apart
     from the posture's ``<preset>.<name>`` rules.
   * ``policy.toml`` and ``posture.cedar``, the posture scaffold of ``--posture`` (§12,
     :func:`agentgovern.decide.posture.scaffold`; default: the config posture), only when the root has
     no ``policy.toml``, with ``shadow = true`` (Q28). A ``posture.cedar`` already there with other
     bytes is ``init_conflict``. A root that has a ``policy.toml`` keeps it; a different ``--posture``
     is then only a note.

4. **Name** every tool that is still ``unknown``.

**Re-runs** never change an existing rule. A new tool gets its entry in ``tools.toml`` and its rule
appended to ``tools.cedar``; so does a tool that was ``unknown`` and now has a declaration, since no
rule could name it before. A reclassified tool gets its entry updated (the classes come from the code)
and the rule it would now get is shown, not written. Three changes are held instead of written, and
stay pending: a reclassification that lowers risk needs a signed policy change (D-84, signing is
0.1.0-M4); a tool that lost its declaration keeps its entry, because taking it out of the schema would
refuse the rule that names it; and a tool that a rule names as ``Agentgovern::Tool::"<name>"`` is not
declared, because its calls would then be its ``DeclaredTool`` and that rule would stop matching them
(M3-CR-T49-1). ``--check`` writes nothing and exits 14 when anything is pending (Q28). A run that
stopped after ``tools.toml`` and before ``tools.cedar`` leaves :data:`PENDING`, and the next run
writes the rules it owed (M3-CR-T49-5).

**Safety.** The root is read as the loader reads it: a policy-named entry that is not a regular file
(a link, a folder) is refused with ``policy_unavailable``, never followed. Before anything is written,
the files as they would be after the change are loaded the way the engine loads them
(:func:`agentgovern.decide.policy.load.load`). A change after which the policy
would not load is refused with ``policy_invalid`` and nothing is written. Files are written owner-only
(0600; a new root 0700): the manifest first, then the posture rules, the inventory and the tool rules,
so every step on the way loads too. The command prints the exact change first; ``--dry-run`` and
``--check`` stop there.
"""

from __future__ import annotations

import argparse
import difflib
import importlib
import json
import os
import re
import sys
import tempfile
import warnings
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any, Literal, TypeGuard

from agentgovern.action import normalize_tool_name
from agentgovern.canonical import bytes_digest
from agentgovern.config import parse_toml
from agentgovern.decide import cedar
from agentgovern.decide.policy.annotations import ID_PATTERN
from agentgovern.decide.policy.check import tool_references
from agentgovern.decide.policy.load import RULES_SUFFIX, Failed, load
from agentgovern.decide.policy.manifest import MANIFEST, POSTURES, ManifestError, parse_manifest
from agentgovern.decide.policy.root import PolicyRoot, resolve_root
from agentgovern.decide.policy.split import Statement, split
from agentgovern.decide.policy.tools import TOOLS, ToolsError, declared_tools
from agentgovern.decide.schema import DECLARED_TOOL, TOOL, quote
from agentgovern.errors import AgentgovernError, ExitCode, resolve
from agentgovern.layout import is_safe_identifier, make_private_dir, resolve_store, write_file_atomic
from agentgovern.redact import redact_text
from agentgovern.tool import UNKNOWN, ActionClass, DeclarationRefused, ToolDeclaration, declaration_of
from agentgovern.tool import _lowers as _lowers_risk  # D-84: the one rule for what lowers risk (R-7)

if TYPE_CHECKING:
    from agentgovern.decide.engine import Settings

RULES = "tools.cedar"
RULE_PREFIX = "tools."
#: The tools whose rules a run is about to append, written before ``tools.toml`` and removed after
#: ``tools.cedar``. A run stopped between the two leaves it, so the next run writes the rules it owed
#: (M3-CR-T49-5). Its name starts with ``.``, so the loader never reads it.
PENDING = ".policy-init-pending.json"
REASON_CODE = "policy_match"
MAX_RULE_ID = 64

#: The keys of a ``tools.toml`` entry, in the order they are written. ``credential`` and ``action`` are
#: left out when the declaration has none (TOML has no null).
FIELDS = ("action_class", "data_class", "human_gate", "credential", "action", "source", "digest")
#: The keys a change is reported by; ``digest`` follows from them.
_CLASS_FIELDS = FIELDS[:-1]

_RULE_ID = re.compile(ID_PATTERN, re.ASCII)
_NOT_IN_ID = re.compile(r"[^a-z0-9._-]")
_CONTROL = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f]")
_WHY_LIMIT = 240

_INVENTORY_HEADER = """\
# Declared tools, written by `agentgovern policy init --from-tools`.
# The classes come from the code: a re-run updates them from the declarations. A tool with
# action_class = "unknown" has no declaration, so every call to it is denied; declare it with
# @agentgovern.tool or govern_tools, then run the command again.
"""

_RULES_HEADER = """\
// One rule per declared tool, written by `agentgovern policy init --from-tools`.
// A re-run adds the rules of new tools and never changes a rule here, so edit them freely.
// The shipped human-gate set still asks for money, irreversible and external_send tools.
"""

Kind = Literal["added", "declared", "reclassified", "refused", "held", "removed", "unknown", "note"]


# ---- errors -------------------------------------------------------------------------------------


def _unresolved(what: str, next_step: str) -> AgentgovernError:
    return AgentgovernError("tools_unresolved", what=what, now="Nothing was written", next_step=next_step)


def _invalid(what: str, next_step: str) -> AgentgovernError:
    return AgentgovernError("policy_invalid", what=what, now="Nothing was written", next_step=next_step)


def _why(exc: BaseException) -> str:
    """``Type: message`` on one line, short: the user's own error, for the operator."""
    message = " ".join(str(exc).split())
    text = f"{type(exc).__name__}: {message}" if message else type(exc).__name__
    return text if len(text) <= _WHY_LIMIT else text[: _WHY_LIMIT - 3] + "..."


_FIX_IMPORT = "Run the command from the directory that holds the module, or fix the error, then run it again"
_FIX_SHAPE = "Point --from-tools at a list of tools, or at a function that returns one"


# ---- reading <module:object> ----------------------------------------------------------------------


def _parse_spec(spec: str) -> tuple[str, str]:
    module, sep, attr = spec.partition(":")
    dotted = (module, attr)
    if not sep or not all(part and all(p.isidentifier() for p in part.split(".")) for part in dotted):
        raise _unresolved(
            f"--from-tools needs module:object, not {spec!r}",
            "Name the module and its tool list, for example --from-tools app.tools:TOOLS",
        )
    return module, attr


@contextmanager
def _on_path(directory: Path) -> Iterator[None]:
    """``directory`` first on ``sys.path`` while the user's module is imported and read."""
    entry = str(directory)
    sys.path.insert(0, entry)
    try:
        yield
    finally:
        sys.path.remove(entry)


def _import(module: str) -> ModuleType:
    try:
        return importlib.import_module(module)
    except (Exception, SystemExit) as exc:  # the user's code: any failure is theirs to fix
        raise _unresolved(f"The module {module} could not be imported ({_why(exc)})", _FIX_IMPORT) from None


def _attribute(found: ModuleType, module: str, attr: str) -> object:
    value: object = found
    try:
        for part in attr.split("."):
            value = getattr(value, part)
    except AttributeError:
        raise _unresolved(f"The module {module} has no attribute {attr}", _FIX_SHAPE) from None
    except Exception as exc:  # a module __getattr__ is user code too
        raise _unresolved(f"Reading {module}:{attr} failed ({_why(exc)})", _FIX_IMPORT) from None
    return value


def _is_list(value: object) -> TypeGuard[Sequence[object]]:
    return isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray)


def _as_list(value: object, spec: str) -> list[object]:
    if _is_list(value):
        return list(value)
    if not callable(value) or isinstance(value, str | bytes | bytearray):
        raise _unresolved(
            f"{spec} is {type(value).__name__}, not a list of tools or a callable that returns one",
            _FIX_SHAPE,
        )
    try:
        made = value()
    except (Exception, SystemExit) as exc:  # the user's code
        raise _unresolved(f"Calling {spec}() failed ({_why(exc)})", _FIX_IMPORT) from None
    if not _is_list(made):
        raise _unresolved(f"{spec}() returned {type(made).__name__}, not a list of tools", _FIX_SHAPE)
    return list(made)


def resolve_tools(spec: str, cwd: Path) -> list[object]:
    """The tools ``module:object`` names, read with ``cwd`` on ``sys.path``. Runs the user's code."""
    module, attr = _parse_spec(spec)
    with _on_path(cwd):
        found = _import(module)
        return _as_list(_attribute(found, module, attr), spec)


def tool_name(tool_obj: object) -> str | None:
    """The name a tool is called by: ``name`` (LangChain, MCP), else ``__name__`` (a function)."""
    name = getattr(tool_obj, "name", None) or getattr(tool_obj, "__name__", None)
    return name if isinstance(name, str) and name else None


# ---- the inventory --------------------------------------------------------------------------------


@dataclass(frozen=True)
class Entry:
    """One ``tools.toml`` entry: a tool's name and its classes as resolved from its declaration."""

    name: str
    action_class: str = UNKNOWN
    data_class: str = UNKNOWN
    human_gate: str = "default"
    credential: str | None = None
    action: str | None = None
    source: str = "default"
    digest: str = ""
    #: The code's declaration lowered risk and was refused (``declaration_unsigned``); not written.
    refused: bool = field(default=False, compare=False)

    @classmethod
    def of(cls, name: str, declaration: ToolDeclaration) -> Entry:
        return cls(
            name=name,
            action_class=declaration.action_class,
            data_class=declaration.data_class,
            human_gate=declaration.human_gate,
            credential=declaration.credential,
            action=declaration.action,
            source=declaration.source,
            digest=declaration.digest,
            refused=bool(declaration.refused),
        )

    @classmethod
    def from_table(cls, name: str, table: Mapping[str, Any]) -> Entry:
        """An entry as ``tools.toml`` holds it; a value of another type is read as its text."""

        def text(key: str) -> str | None:
            value = table.get(key)
            return value if value is None or isinstance(value, str) else str(value)

        defaults = cls(name)
        return cls(
            name=name,
            action_class=text("action_class") or defaults.action_class,
            data_class=text("data_class") or defaults.data_class,
            human_gate=text("human_gate") or defaults.human_gate,
            credential=text("credential"),
            action=text("action"),
            source=text("source") or defaults.source,
            digest=text("digest") or "",
        )

    @property
    def declared(self) -> bool:
        """The loader's reading: every class but ``unknown`` puts the tool in the schema."""
        return self.action_class != UNKNOWN

    def table(self) -> dict[str, str]:
        """The keys and values written for this entry, in order."""
        out: dict[str, str] = {}
        for key in FIELDS:
            value = getattr(self, key)
            if value is not None:
                out[key] = value
        return out

    def label(self) -> str:
        parts = [self.action_class]
        if self.data_class != UNKNOWN:
            parts.append(f"{self.data_class} data")
        if self.human_gate == "required":
            parts.append("human gate required")
        return ", ".join(parts)


def inventory(tools: Sequence[object], *, source: str = "the tool list") -> tuple[Entry, ...]:
    """One entry per tool, sorted by name. ``tools_unresolved`` for a nameless or repeated tool."""
    entries: dict[str, Entry] = {}
    ids: dict[str, str] = {}
    for number, tool_obj in enumerate(tools, start=1):
        name = tool_name(tool_obj)
        if name is None:
            raise _unresolved(f"Tool {number} in {source} has no name (no name or __name__)", _FIX_SHAPE)
        try:
            name.encode("utf-8")
        except UnicodeEncodeError:
            raise _unresolved(
                f"Tool {number} in {source} has a name that is not valid text", _FIX_SHAPE
            ) from None
        if name in entries:
            raise _unresolved(f"Two tools in {source} are named {name!r}", "Give every tool its own name")
        rid = rule_id(name)
        if rid in ids:
            raise _unresolved(
                f"The tools {ids[rid]!r} and {name!r} in {source} would get the same rule id {rid}",
                "Rename one of them",
            )
        ids[rid] = name
        try:
            with warnings.catch_warnings():  # a refused declaration is reported on its line instead
                warnings.simplefilter("ignore", DeclarationRefused)
                declaration = declaration_of(tool_obj)
        except Exception as exc:  # a tool object is user code
            raise _unresolved(
                f"The declaration of tool {name!r} could not be read ({_why(exc)})", _FIX_SHAPE
            ) from None
        entries[name] = Entry.of(name, declaration)
    return tuple(entries[name] for name in sorted(entries))


def _toml_string(text: str) -> str:
    """``text`` as a TOML basic string: quote, backslash and control characters escaped."""
    out = []
    for ch in text:
        if ch in '"\\':
            out.append("\\" + ch)
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append(f"\\u{ord(ch):04x}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def _table_text(entry: Entry) -> str:
    key = entry.name if is_safe_identifier(entry.name) else _toml_string(entry.name)
    lines = [f"[tools.{key}]", *(f"{k} = {_toml_string(v)}" for k, v in entry.table().items())]
    return "\n".join(lines) + "\n"


def inventory_text(entries: Sequence[Entry]) -> str:
    """A new ``tools.toml`` for ``entries``."""
    return _INVENTORY_HEADER + "".join("\n" + _table_text(e) for e in entries)


# ---- rules --------------------------------------------------------------------------------------


def rule_id(name: str) -> str:
    """``tools.<name>`` when that is a valid rule id; otherwise a lower-case form of the name with a
    short digest of the exact name, so the id is valid, stable and unique per name."""
    plain = RULE_PREFIX + name
    if _RULE_ID.fullmatch(plain):
        return plain
    suffix = "-" + bytes_digest(name.encode("utf-8")).removeprefix("sha256:")[:8]
    room = MAX_RULE_ID - len(RULE_PREFIX) - len(suffix)
    return RULE_PREFIX + _NOT_IN_ID.sub("_", name.lower())[:room] + suffix


def rule_text(name: str) -> str:
    """The rule written for a declared tool (§14)."""
    return (
        f"@id({quote(rule_id(name))}) @reason_code({quote(REASON_CODE)})\n"
        f"permit (principal, action, resource == {DECLARED_TOOL}::{quote(name)});\n"
    )


def _parsed_rules(files: Mapping[str, bytes]) -> Iterator[tuple[str, Statement, Mapping[str, Any]]]:
    """Each rule in the root's ``.cedar`` files, in file order: file, statement and Cedar's JSON form.

    Each statement is parsed alone, so one broken rule hides no other; the load check reports it.
    """
    for name in sorted(files):
        if not name.endswith(RULES_SUFFIX):
            continue
        try:
            text = files[name].decode("utf-8")
        except UnicodeDecodeError:
            continue
        for stmt in split(text):
            try:
                doc = cedar.parse_json(stmt.text)
            except cedar.CedarLoadError:
                continue
            for policy in doc.get("staticPolicies", {}).values():
                yield name, stmt, policy


def _rule_id_of(policy: Mapping[str, Any]) -> str | None:
    rid = (policy.get("annotations") or {}).get("id")
    return rid if isinstance(rid, str) else None


def _rules_in(files: Mapping[str, bytes]) -> dict[str, tuple[str, str]]:
    """Every rule id in the root's ``.cedar`` files: ``id -> (file, rule text)``, first one wins."""
    found: dict[str, tuple[str, str]] = {}
    for name, stmt, policy in _parsed_rules(files):
        rid = _rule_id_of(policy)
        if rid is not None:
            found.setdefault(rid, (name, stmt.text))
    return found


def _plain_tools_in(files: Mapping[str, bytes]) -> dict[str, tuple[str, str, str]]:
    """Per normalized tool name (IN-2), the first rule that names that tool's plain ``Tool`` entity:
    ``(rule, file:line:column, the id as the rule writes it)``. Read from Cedar's JSON of each rule."""
    found: dict[str, tuple[str, str, str]] = {}
    for name, stmt, policy in _parsed_rules(files):
        rid = _rule_id_of(policy)
        label = "a rule" if rid is None else f"rule {rid}"
        for tool in sorted(tool_references(policy)[0]):
            found.setdefault(normalize_tool_name(tool), (label, f"{name}:{stmt.line}:{stmt.column}", tool))
    return found


# ---- the plan -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Line:
    """What happens to one tool. ``pending`` lines are changes not written (``--check`` exits 14)."""

    kind: Kind
    tool: str
    message: str
    detail: str = ""
    code: str | None = None
    pending: bool = False
    exit: ExitCode = ExitCode.OK


@dataclass(frozen=True)
class Write:
    """One file of the policy root, before and after."""

    name: str
    old: bytes | None
    new: bytes

    @property
    def action(self) -> str:
        return "create" if self.old is None else "modify"


@dataclass(frozen=True)
class Plan:
    root: PolicyRoot
    source: str
    writes: tuple[Write, ...]
    lines: tuple[Line, ...]
    creates_root: bool = False
    #: The tools whose rules this plan appends to ``tools.cedar``, in order (the pending marker).
    rules: tuple[str, ...] = ()
    #: Rules an earlier run owed that this plan holds back with their tool; the marker keeps them.
    owed: tuple[str, ...] = ()

    @property
    def pending(self) -> bool:
        """Anything to write, or a change held back."""
        return bool(self.writes) or any(line.pending for line in self.lines)

    @property
    def exit_code(self) -> ExitCode:
        return resolve(line.exit for line in self.lines)


def _read_root(path: Path) -> dict[str, bytes] | None:
    """The top-level policy files of the root, by name; None when nothing is at the root's path.

    The root is read as the loader reads it (``policy/load.py``): names that start with ``.`` and names
    that are not policy file names are skipped, and a policy-named entry that is not a regular file
    itself (``lstat``: a link, a folder, a fifo) is refused, never followed. The loader denies every
    call for such an entry, so a plan checked through it would not be the policy that loads.
    """
    if not path.exists():
        if not path.is_symlink():
            return None
        what = f"The policy root {path} is a link to nothing"  # a dangling link: there, not usable
    elif not path.is_dir():
        what = f"The policy root {path} exists and is not a directory"
    else:
        what = ""
    if what:
        raise AgentgovernError(
            "init_conflict",
            what=what,
            now="Nothing was written",
            next_step="Move it aside, or name another root with --policy",
        )
    files: dict[str, bytes] = {}
    try:
        for entry in sorted(os.scandir(path), key=lambda e: e.name):
            name = entry.name
            if name.startswith(".") or not (name in (MANIFEST, TOOLS) or name.endswith(RULES_SUFFIX)):
                continue
            if not entry.is_file(follow_symlinks=False):
                raise _not_regular(name, path, "so agentgovern does not read it and denies every call")
            files[name] = Path(entry.path).read_bytes()
    except OSError as exc:
        raise _unreadable(path, exc) from None
    return files


def _not_regular(name: str, root: Path, why: str = "so agentgovern does not read it") -> AgentgovernError:
    return AgentgovernError(
        "policy_unavailable",
        what=f"{name} in the policy root {root} is not a regular file (a link, a folder or another kind), "
        + why,
        now="Nothing was written",
        next_step=f"Put the file itself in place of {name}, or move {name} aside, then run this again",
    )


def _unreadable(root: Path, exc: OSError) -> AgentgovernError:
    return AgentgovernError(
        "policy_unavailable",
        what=f"The policy root {root} could not be read ({type(exc).__name__})",
        now="Nothing was written",
        next_step="Check that the directory and its files can be read, then run the command again",
    )


def _read_pending(root: Path) -> tuple[str, ...]:
    """The tools a run that stopped early owed a rule (:data:`PENDING`); none when there is no marker."""
    path = root / PENDING
    try:
        if not path.is_symlink() and not path.exists():
            return ()
        if path.is_symlink() or not path.is_file():
            raise _not_regular(PENDING, root)
        data = path.read_bytes()
    except OSError as exc:
        raise _unreadable(root, exc) from None
    try:
        parsed = json.loads(data.decode("utf-8"))
    except ValueError:  # not UTF-8 or not JSON
        parsed = None
    names = parsed.get("rules") if isinstance(parsed, dict) else None
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise _invalid(
            f"{PENDING} in the policy root is not the list of tools policy init writes there",
            f"Move {PENDING} aside, check that {RULES} has a rule for each declared tool, then run this "
            "again",
        )
    return tuple(names)


def _pending_bytes(names: Sequence[str]) -> bytes:
    return (json.dumps({"rules": list(names)}, ensure_ascii=True) + "\n").encode("utf-8")


def _old_entries(data: bytes | None) -> tuple[dict[str, Entry], dict[str, Any]]:
    """The entries ``tools.toml`` holds now, read as the loader reads it, and the parsed document."""
    if data is None:
        return {}, {}
    try:
        declared_tools(data)
    except ToolsError as exc:
        problem = exc.problems[0]
        where = TOOLS if problem.line is None else f"{TOOLS}:{problem.line}:{problem.column}"
        raise _invalid(
            f"{where} cannot be read ({problem.message})",
            f"Fix {TOOLS}, or move it aside, then run this again",
        ) from None
    parsed = parse_toml(data.decode("utf-8"))
    tables: Mapping[str, Mapping[str, Any]] = parsed.get("tools", {})
    return {name: Entry.from_table(name, table) for name, table in tables.items()}, parsed


def _sane(entry: Entry) -> ToolDeclaration:
    """``entry`` as a declaration the D-84 rule can compare: a value it does not know reads as none."""
    from agentgovern.action import load_vocabulary  # noqa: PLC0415

    classes = {c.value for c in ActionClass}
    action = entry.action
    if action is not None:
        domain, _, verb = action.partition(".")
        action = action if load_vocabulary().is_known(domain, verb) else None
    return ToolDeclaration(
        action_class=entry.action_class if entry.action_class in classes else UNKNOWN,
        data_class=entry.data_class,
        human_gate=entry.human_gate,
        action=action,
    )


def lowers(before: Entry, after: Entry) -> bool:
    """D-84: ``after`` lowers risk below ``before`` (the rule tool.py applies to declarations)."""
    now = _sane(after)
    merged = {
        "action_class": now.action_class,
        "data_class": now.data_class,
        "human_gate": now.human_gate,
        "action": now.action,
    }
    return _lowers_risk(_sane(before), merged)


def _diff(old: str, new: str, old_label: str, new_label: str) -> str:
    def lines(text: str) -> list[str]:
        return (text if not text or text.endswith("\n") else text + "\n").splitlines(keepends=True)

    return "".join(difflib.unified_diff(lines(old), lines(new), fromfile=old_label, tofile=new_label))


def _same_rule(a: str, b: str) -> bool:
    return a.split() == b.split()


class _Planner:
    def __init__(self, files: Mapping[str, bytes], source: str, owed: Sequence[str] = ()) -> None:
        self.source = source
        self.rules = _rules_in(files)
        self.plain_tools = _plain_tools_in(files)
        self.lines: list[Line] = []
        self.updates: dict[str, Entry] = {}
        self.additions: list[Entry] = []
        self.new_rules: list[str] = []
        #: The tools an earlier run declared and stopped before writing their rules (:data:`PENDING`).
        self.owed = frozenset(owed)
        #: Owed rules this run holds back with its tool; the marker keeps them for the next run.
        self.still_owed: list[str] = []

    def is_owed(self, name: str) -> bool:
        """An earlier run owes the rule of ``name`` and nothing has written one with its id since."""
        return name in self.owed and name not in self.new_rules and rule_id(name) not in self.rules

    def owed_rule(self, entry: Entry) -> None:
        self.new_rules.append(entry.name)
        message = (
            f"{entry.label()}; an earlier run stopped before writing its rule; rule {rule_id(entry.name)}"
        )
        self.lines.append(Line("added", entry.name, message))

    def owed_rules(self, after: Mapping[str, Entry]) -> None:
        """The owed rules not written yet, for tools ``tools.toml`` declares after this run.

        A tool whose change this run holds keeps its rule owed; a tool that is no longer declared, or
        whose rule id is taken, owes nothing any more.
        """
        held = {line.tool for line in self.lines if line.pending}
        for name in sorted(self.owed):
            entry = after.get(name)
            if entry is None or not entry.declared or not self.is_owed(name):
                continue
            if name in held:
                self.still_owed.append(name)
            else:
                self.owed_rule(entry)

    def named_as_tool(self, entry: Entry) -> Line | None:
        """The hold for a tool this run would declare while a rule names its plain ``Tool`` (§6.3).

        Once the tool is in the inventory a call that carries its declaration is its ``DeclaredTool``,
        so that rule would stop matching it without a word: an owner's deny would no longer apply
        (M3-CR-T49-1). The tool stays out of the inventory until the rule no longer names its ``Tool``.
        """
        found = self.plain_tools.get(normalize_tool_name(entry.name))
        if found is None:
            return None
        rule, where, tool = found
        plain, typed = f"{TOOL}::{quote(tool)}", f"{DECLARED_TOOL}::{quote(entry.name)}"
        return Line(
            "held",
            entry.name,
            f"is not declared in {TOOLS}: {rule} ({where}) names {plain}, and the calls of a declared "
            f"tool are {typed}, so that rule would stop matching them; take {plain} out of the rule, run "
            f"this again, then name {typed} in it",
            pending=True,
            exit=ExitCode.LINT_FINDINGS,
        )

    def add_rule(self, kind: Kind, entry: Entry, message: str) -> None:
        rid = rule_id(entry.name)
        taken = self.rules.get(rid)
        if taken is not None:
            note = f"rule {rid} already exists in {taken[0]}, so no rule was added"
        else:
            self.new_rules.append(entry.name)
            note = f"rule {rid}"
        self.lines.append(Line(kind, entry.name, f"{message}; {note}"))

    def tool(self, entry: Entry, before: Entry | None) -> None:
        rid = rule_id(entry.name)
        if entry.declared and (before is None or not before.declared):  # it would join the schema
            held = self.named_as_tool(entry)
            if held is not None:
                self.lines.append(held)
                return
        if before is None:
            self.additions.append(entry)
            if entry.declared:
                self.add_rule("added", entry, entry.label())
        elif before.table() == entry.table():
            if entry.declared and self.is_owed(entry.name):
                self.owed_rule(entry)
        elif not before.declared:
            self.updates[entry.name] = entry
            self.add_rule("declared", entry, f"{UNKNOWN} -> {entry.label()}")
        elif not entry.declared:
            which = f" ({rid})" if rid in self.rules else ""
            self.lines.append(
                Line(
                    "held",
                    entry.name,
                    f"has no declaration now ({UNKNOWN}), so every call to it is denied (unknown_action); "
                    f"{TOOLS} keeps it as {before.label()}, because a rule that names a tool missing from "
                    f"the schema does not load{which}: remove the rule and the entry by hand, or declare "
                    "the tool again",
                    pending=True,
                    exit=ExitCode.LINT_FINDINGS,
                )
            )
            return
        elif lowers(before, entry):
            self.lines.append(
                Line(
                    "refused",
                    entry.name,
                    f"{before.label()} -> {entry.label()} lowers risk, which needs a signed policy change "
                    f"(0.1.0-M4); {TOOLS} keeps {before.label()}",
                    code="declaration_unsigned",
                    pending=True,
                    exit=ExitCode.FAIL_CLOSED,
                )
            )
        else:
            self.updates[entry.name] = entry
            self.lines.append(self._reclassified(before, entry))
        if entry.refused:
            self.lines.append(
                Line(
                    "note",
                    entry.name,
                    "a declaration in the code lowers risk and was refused (declaration_unsigned); "
                    f"the tool stays {entry.label()}",
                    code="declaration_unsigned",
                )
            )
        if not entry.declared:
            self.lines.append(
                Line(
                    "unknown",
                    entry.name,
                    "has no declaration, so every call to it is denied (unknown_action); declare it with "
                    "@agentgovern.tool or govern_tools, then run this again",
                )
            )

    def _reclassified(self, before: Entry, entry: Entry) -> Line:
        old, new = before.table(), entry.table()
        changes = [
            f"{k} {old.get(k, 'none')} -> {new.get(k, 'none')}"
            for k in _CLASS_FIELDS
            if old.get(k) != new.get(k)
        ]
        rid = rule_id(entry.name)
        generated = rule_text(entry.name)
        existing = self.rules.get(rid)
        detail = ""
        if existing is None and self.is_owed(entry.name):
            self.new_rules.append(entry.name)
            note = f"rule {rid}: an earlier run stopped before writing it, so it is written now"
        elif existing is None:
            note = f"there is no rule {rid}; the rule it would get is shown, not written"
            detail = _diff("", generated, "/dev/null", f"{rid} (not written)")
        elif _same_rule(existing[1], generated):
            note = f"rule {rid} stays as it is"
        else:
            note = f"rule {rid} in {existing[0]} is not written over; the rule it would get is shown"
            detail = _diff(existing[1], generated, f"{existing[0]} ({rid})", f"{rid} (not written)")
        message = f"{', '.join(changes)}; {TOOLS} updated; {note}"
        return Line("reclassified", entry.name, message, detail)

    def removed(self, names: Sequence[str]) -> None:
        for name in names:
            self.lines.append(
                Line(
                    "removed",
                    name,
                    f"is not in {self.source} any more; its entry and its rule stay as they are",
                )
            )


def _form_error() -> AgentgovernError:
    return _invalid(
        f"{TOOLS} is not in the form policy init writes: one [tools.<name>] table per tool",
        f"Put each tool in its own [tools.<name>] table, or move {TOOLS} aside, then run this again",
    )


def _header_name(line: str) -> str | None:
    """The tool a ``[tools.<name>]`` header line opens, read by the TOML parser itself."""
    try:
        parsed = parse_toml(line)
    except ValueError:
        return None
    tools = parsed.get("tools")
    if set(parsed) != {"tools"} or not isinstance(tools, dict) or len(tools) != 1:
        return None
    ((name, table),) = tools.items()
    return name if table == {} else None


def _spans(lines: Sequence[str]) -> dict[str, tuple[int, int]]:
    """Per tool, the ``[start, end)`` lines of its table; comments and blank lines after it are left."""
    headers = [i for i, line in enumerate(lines) if line.lstrip().startswith("[")]
    spans: dict[str, tuple[int, int]] = {}
    for k, start in enumerate(headers):
        name = None if lines[start].lstrip().startswith("[[") else _header_name(lines[start].strip())
        end = headers[k + 1] if k + 1 < len(headers) else len(lines)
        while end > start + 1 and (not lines[end - 1].strip() or lines[end - 1].lstrip().startswith("#")):
            end -= 1
        if name is not None:
            spans.setdefault(name, (start, end))
    return spans


def _patched_inventory(
    old: bytes | None, parsed: Mapping[str, Any], updates: Mapping[str, Entry], additions: Sequence[Entry]
) -> str:
    """``tools.toml`` with the updated tables replaced in place and the new ones appended; the rest of
    the file, comments included, is kept as written. Checked by parsing it back."""
    if old is None:
        return inventory_text(additions)
    lines = old.decode("utf-8").splitlines(keepends=True)
    spans = _spans(lines)
    if any(name not in spans for name in updates):
        raise _form_error()
    for name in sorted(updates, key=lambda n: spans[n][0], reverse=True):
        start, end = spans[name]
        lines[start:end] = [_table_text(updates[name])]
    text = "".join(lines)
    if additions and text and not text.endswith("\n"):
        text += "\n"
    text += "".join("\n" + _table_text(e) for e in additions)
    expected = {k: v for k, v in parsed.items() if k != "tools"}
    tables = dict(parsed.get("tools", {}))
    tables.update({e.name: e.table() for e in (*updates.values(), *additions)})
    expected["tools"] = tables  # never empty: the plan patches only when it updates or adds an entry
    try:
        written = parse_toml(text)
    except ValueError:  # tomllib.TOMLDecodeError: the owner's form cannot take a new table
        raise _form_error() from None
    if written != expected:
        raise _form_error()
    return text


def _patched_rules(old: bytes | None, names: Sequence[str]) -> str:
    text = _RULES_HEADER if old is None else old.decode("utf-8")
    if text and not text.endswith("\n"):
        text += "\n"
    return text + "".join("\n" + rule_text(name) for name in names)


def _check_loads(root: PolicyRoot, files: Mapping[str, bytes], settings: Settings) -> None:
    """Refuse the plan when the files after it would not load the way the engine loads them."""
    with tempfile.TemporaryDirectory() as tmp:
        for name, data in files.items():
            (Path(tmp) / name).write_bytes(data)
        result = load(PolicyRoot(Path(tmp), "env"), settings)
    if not isinstance(result, Failed):
        return
    first = result.errors[0]
    where = first.file or "the policy"
    if first.line is not None:
        where += f":{first.line}:{first.column or 1}"
    more = len(result.errors) - 1
    also = f" (and {more} more)" if more else ""
    raise _invalid(
        f"The policy in {root.path} would not load after this change: {where}: {first.message}{also}",
        "Run agentgovern check to see every error, fix them, then run this again",
    )


def plan(
    root: PolicyRoot, entries: Sequence[Entry], *, settings: Settings, posture: str | None, source: str
) -> Plan:
    """What ``policy init`` would write for ``entries``. Reads the root; writes nothing.

    A root with no ``policy.toml`` gets the scaffold of ``posture`` (the config posture when None)
    with ``shadow = true``; a root that has one keeps it, whatever ``posture`` says.
    """
    current = _read_root(root.path)
    files = dict(current or {})
    notes: list[Line] = []
    if MANIFEST not in files:
        files.update(_scaffold(files, posture or settings.posture))
    elif posture is not None:
        notes.extend(_posture_note(files[MANIFEST], posture))
    old_entries, parsed = _old_entries(files.get(TOOLS))
    planner = _Planner(files, source, () if current is None else _read_pending(root.path))
    planner.lines.extend(notes)
    for entry in entries:
        planner.tool(entry, old_entries.get(entry.name))
    planner.removed(sorted(set(old_entries) - {e.name for e in entries}))
    planner.owed_rules({**old_entries, **planner.updates})

    after = dict(files)
    if planner.updates or planner.additions:
        after[TOOLS] = _patched_inventory(
            files.get(TOOLS), parsed, planner.updates, planner.additions
        ).encode("utf-8")
    if planner.new_rules:
        after[RULES] = _patched_rules(files.get(RULES), planner.new_rules).encode("utf-8")
    before = current or {}
    order = [n for n in after if n not in (TOOLS, RULES)] + [TOOLS, RULES]
    writes = tuple(
        Write(name, before.get(name), after[name])
        for name in order
        if name in after and after[name] != before.get(name)
    )
    if writes:
        _check_loads(root, after, settings)
    return Plan(
        root,
        source,
        writes,
        tuple(planner.lines),
        creates_root=current is None,
        rules=tuple(planner.new_rules),
        owed=tuple(planner.still_owed),
    )


def _scaffold(files: Mapping[str, bytes], posture: str) -> dict[str, bytes]:
    """``policy.toml`` and ``posture.cedar`` of ``posture`` for a root with no manifest (§12), with
    ``shadow = true`` (Q28). A file already there with other bytes is the owner's: ``init_conflict``."""
    from agentgovern.decide.posture import scaffold  # noqa: PLC0415 - posture diff is not needed here

    made = scaffold(posture, shadow=True)
    for name, data in made.items():
        if name in files and files[name] != data:
            raise AgentgovernError(
                "init_conflict",
                what=f"The policy root has no {MANIFEST}, and its {name} differs from the {posture} preset",
                now="Nothing was written",
                next_step=f"Write {MANIFEST} next to your {name}, or move {name} aside, then run this again",
            )
    return made


def _posture_note(manifest: bytes, chosen: str) -> list[Line]:
    """A note when ``--posture`` names another posture than the root's manifest, which is kept."""
    try:
        written = parse_manifest(manifest.decode("utf-8")).posture
    except (UnicodeDecodeError, ManifestError):
        return []  # the load check reports what is wrong with it
    if written == chosen:
        return []
    shown = "no posture" if written is None else f"posture {written}"
    return [
        Line(
            "note",
            "",
            f"the policy root already has {MANIFEST} ({shown}), so --posture {chosen} is not applied; "
            "agentgovern posture diff compares the rules with a preset",
        )
    ]


# ---- writing ------------------------------------------------------------------------------------


def _current(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def apply(plan: Plan) -> None:
    """Write the plan. Refuses, writing nothing, when a file changed since the plan was made.

    The tools whose rules it appends are listed in :data:`PENDING` before the first file is written,
    and the marker goes once ``tools.cedar`` is written: a run stopped in between leaves it, and the
    next plan writes the rules it owed (M3-CR-T49-5).
    """
    path = plan.root.path
    if plan.creates_root and path.exists():
        raise AgentgovernError(
            "init_conflict",
            what=f"The policy root {path} was created after the plan was made",
            now="Nothing was written",
            next_step="Run the command again to see the current plan",
        )
    if not plan.creates_root:
        for w in plan.writes:
            if _current(path / w.name) != w.old:
                raise AgentgovernError(
                    "init_conflict",
                    what=f"{path / w.name} changed after the plan was made",
                    now="Nothing was written",
                    next_step="Run the command again to see the current plan",
                )
    if plan.creates_root and plan.writes:
        if not path.parent.is_dir():
            raise AgentgovernError(
                "store_unwritable",
                what=f"The policy root {path} cannot be created, because {path.parent} does not exist",
                now="Nothing was written",
                next_step="Run agentgovern init in the project first, or name an existing directory "
                "with --policy",
            )
        make_private_dir(path)
    marker = path / PENDING
    if plan.rules:
        write_file_atomic(marker, _pending_bytes((*plan.rules, *plan.owed)))
    for w in plan.writes:
        write_file_atomic(path / w.name, w.new)
    if plan.owed:
        write_file_atomic(marker, _pending_bytes(plan.owed))
    else:
        marker.unlink(missing_ok=True)


# ---- output -------------------------------------------------------------------------------------


def _shown(path: Path, cwd: Path) -> str:
    try:
        return path.absolute().relative_to(cwd.absolute()).as_posix()
    except ValueError:
        return path.as_posix()


def render(plan: Plan, *, cwd: Path) -> str:
    """The plan for the operator: the files, one line per tool, then the diffs. Redacted."""
    root = _shown(plan.root.path, cwd)
    out = [f"policy init: tools from {plan.source}, policy root {root}"]
    if plan.creates_root and plan.writes:
        out.append(f"  create directory {root}")
    out += [f"  {w.action} {w.name}" for w in plan.writes]
    for line in plan.lines:
        code = f" ({line.code})" if line.code and line.code not in line.message else ""
        who = f" {line.tool}" if line.tool else ""
        out.append(f"{line.kind}{who}: {line.message}{code}")
    for w in plan.writes:
        old = "/dev/null" if w.old is None else f"a/{root}/{w.name}"
        diff = _diff(
            "" if w.old is None else w.old.decode("utf-8"), w.new.decode("utf-8"), old, f"b/{root}/{w.name}"
        )
        out += ["", diff.rstrip("\n")]
    for line in plan.lines:
        if line.detail:
            out += ["", f"{line.tool}:", line.detail.rstrip("\n")]
    text = redact_text("\n".join(out) + "\n")
    return _CONTROL.sub(lambda m: f"\\x{ord(m.group()):02x}", text)


def _summary(plan: Plan, *, check: bool, dry_run: bool) -> str:
    held = sum(1 for line in plan.lines if line.pending)
    files = len(plan.writes)
    noun = "file" if files == 1 else "files"
    held_text = f"; {held} held (see above)" if held else ""
    if not plan.pending:
        return "nothing to change"
    if check or dry_run:
        flag = "--check" if check else "--dry-run"
        return f"{flag}: {files} {noun} would change{held_text}; nothing was written"
    return f"wrote {files} {noun}{held_text}"


# ---- the command --------------------------------------------------------------------------------


def cmd_init(args: argparse.Namespace) -> int:
    """``agentgovern policy init --from-tools <module:object> [--posture <p>] [--policy PATH] [--check]``."""
    from agentgovern.decide.engine import load_settings  # noqa: PLC0415 - the engine only when it runs

    spec = getattr(args, "from_tools", None)
    if not spec:
        raise _unresolved(
            "agentgovern policy init needs --from-tools module:object",
            "Name the module and its tool list, for example --from-tools app.tools:TOOLS",
        )
    env = dict(os.environ)
    cwd = Path.cwd()
    flag = Path(args.home) if getattr(args, "home", None) else None
    store = resolve_store(flag=flag, env=env, cwd=cwd, home=Path.home()).path
    settings = load_settings(store, env)
    posture: str | None = args.posture
    if posture is not None and posture not in POSTURES:
        raise AgentgovernError(
            "config_invalid",
            what=f"The posture {posture!r} is not known",
            now="Nothing was imported and nothing was written",
            next_step="Use one of: " + ", ".join(POSTURES),
        )
    root = PolicyRoot(Path(args.policy), "env") if args.policy else resolve_root(store=store, env=env)
    print(f"policy init: importing {spec} (this runs its code)", flush=True)
    entries = inventory(resolve_tools(spec, cwd), source=spec)
    made = plan(root, entries, settings=settings, posture=posture, source=spec)
    print(render(made, cwd=cwd), end="")
    check, dry_run = bool(args.check), bool(getattr(args, "dry_run", False))
    if not (check or dry_run):
        apply(made)
    print(_summary(made, check=check, dry_run=dry_run))
    if check:
        return int(ExitCode.LINT_FINDINGS if made.pending else ExitCode.OK)
    return int(made.exit_code)
