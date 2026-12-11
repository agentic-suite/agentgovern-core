"""Cedar requests from an Action, its RunContext and session state (design/decide.md §5.3, §6.2; WBS 3.8).

:func:`open_builder` is the seam the engine opens once per store. The engine picks the known pairs (the
action's pair and every shell segment); the builder gives each one its request:

* principal: ``RunContext.agent_id``; action: the pair; resource: the call's ``Tool``. It is a member of
  the inventory's ``DeclaredTool`` only when the name is in the declared-tool inventory and the call
  carries a declaration from the source the inventory records for it (§6.3, Q12);
* context: exactly the attributes of ``type Context`` in the base schema (:data:`CONTEXT_ATTRIBUTES`),
  each from one source, with a fixed value when the source is missing or holds something else.

The engine sees the action, never the prompt (DE-5): the request is built from the pair, the resource's
tool, target, environment, data class and declaration, the run context's agent, project, harness and
parent, the registry's session state and the config. Arguments, prompts, labels, transcripts and tool
output are never read.
"""

from __future__ import annotations

import functools
import os
import posixpath
import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from agentgovern.action import load_vocabulary, normalize_tool_name
from agentgovern.decide.candidate import Request, SessionState
from agentgovern.decide.policy.tools import DEFAULT_SOURCE
from agentgovern.decision import Criticality
from agentgovern.redact import placeholder_count, placeholder_spans, redact_text

if TYPE_CHECKING:
    from agentgovern.action import Action
    from agentgovern.context import RunContext
    from agentgovern.decide.engine import Settings, Snapshot

__all__ = [
    "ACTION_CLASSES",
    "CONTEXT_ATTRIBUTES",
    "DATA_CLASSES",
    "ENVIRONMENTS",
    "ContextBuilder",
    "declared_action_class",
    "open_builder",
    "path_scope",
]

UNKNOWN = "unknown"
#: The attributes of ``type Context`` in ``agentgovern.cedar-schema.v1``, in schema order.
CONTEXT_ATTRIBUTES = (
    "tool_category",
    "action_class",
    "environment",
    "data_class",
    "agent_class",
    "risk",
    "human_gate",
    "declared",
    "target",
    "path_scope",
    "harness",
    "session",
)
ACTION_CLASSES = frozenset({"read", "write", "external_send", "irreversible", "money", UNKNOWN})
ENVIRONMENTS = frozenset({"dev", "test", "staging", "prod", UNKNOWN})
DATA_CLASSES = frozenset({"public", "internal", "customer", "secret", UNKNOWN})
#: Where a declaration may come from (design/intake.md §14); ``default`` means none was made.
_DECLARATION_SOURCES = frozenset({"builder", "mcp_annotation"})
_RISK = {c: i for i, c in enumerate(Criticality)}  # none 0, low 1, med 2, high 3, critical 4
#: The policy root may live outside the store (§9.1); it is protected like the store (Q27).
POLICY_PATH_ENV = "AGENTGOVERN_POLICY_PATH"


# ---- path scope ---------------------------------------------------------------------------------

#: Redaction classes whose match is part of one path component: never a ``/``, never ``.`` or ``..``
#: (the default rules of :mod:`agentgovern.redact`). A placeholder of any other class (a credential
#: value, a bearer token, a base64 key, a connection string, a class not listed here) may hide any path.
_ONE_COMPONENT = frozenset(
    {
        "aws-access-key",
        "github-token",
        "anthropic-key",
        "openai-key",
        "slack-token",
        "stripe-key",
        "google-api-key",
        "jwt",
        "email",
        "phone",
        "credit-card",
        "iban",
    }
)
#: ``[redacted x2]``: the count is of the whole text, not of one component.
_COUNT = re.compile(r" x\d+\]")


def _lexical(path: str) -> str:
    """An absolute path with ``.`` and ``..`` resolved and leading slashes collapsed to one.

    POSIX lets ``//x`` differ from ``/x``, but Linux and macOS treat them alike, so they compare alike.
    """
    return posixpath.normpath("/" + path.lstrip("/"))


def _within(path: str, root: str) -> bool:
    return root in (path, "/") or path.startswith(root + "/")


def _fold(path: str) -> str:
    """Case and Unicode form folded, as a case-insensitive, normalization-insensitive disk sees it.

    Unicode's canonical caseless match, NFD(casefold(NFD(x))): casefold alone can leave a sequence that
    another spelling of the same name has composed (U+0390, and U+0399 U+0308 U+0301).
    """
    return unicodedata.normalize("NFD", unicodedata.normalize("NFD", path).casefold())


def _redacted_form(component: str) -> str:
    return _fold(_COUNT.sub("]", component))


@dataclass(frozen=True)
class _Hidden:
    """A path component that a redaction placeholder hides part of: any name that redacts to it."""

    form: str

    def matches(self, name: str) -> bool:
        return self.form == _redacted_form(redact_text(name))


_Part = str | _Hidden  # a folded component, or a hidden one
_Root = tuple[tuple[str, str], ...]  # a protected root's components: (as spelled, folded)


def _parts(text: str) -> list[_Part] | None:
    """``text`` split at ``/``, folded; None when a placeholder in it may hide a ``/`` (any path)."""
    kinds = {text[a:b].partition(":")[2].partition("[")[0] for a, b in placeholder_spans(text)}
    if not kinds <= _ONE_COMPONENT:
        return None
    return [_Hidden(_redacted_form(c)) if placeholder_count(c) else _fold(c) for c in text.split("/")]


def _resolve(parts: Iterable[_Part], base: Iterable[_Part] = ()) -> list[_Part]:
    """``parts`` after ``base``, with ``.`` and ``..`` resolved lexically; ``..`` at the top stays there."""
    out = list(base)
    for part in parts:
        if part in ("", "."):
            continue
        if part == "..":
            if out:
                out.pop()
        else:
            out.append(part)
    return out


@functools.lru_cache(maxsize=32)
def _roots(protected: tuple[str, ...]) -> tuple[_Root, ...]:
    """The absolute protected roots, without one that lies inside another: the outer one covers it."""
    found = sorted(
        {tuple((c, _fold(c)) for c in _lexical(r).split("/") if c) for r in protected if r.startswith("/")},
        key=len,
    )
    kept: list[_Root] = []
    for root in found:
        if not any([f for _, f in root[: len(k)]] == [f for _, f in k] for k in kept):
            kept.append(root)
    return tuple(kept)


def _overlaps(path: list[_Part], root: _Root) -> bool:
    """One holds the other: they agree on every component both have."""
    return all(
        part.matches(name) if isinstance(part, _Hidden) else part == folded
        for part, (name, folded) in zip(path, root, strict=False)
    )


def _reaches(path: list[_Part], roots: tuple[_Root, ...], *, under_home: bool = False) -> bool:
    """``path`` is inside a root or holds one. ``under_home``: it is under a home directory that is not
    read, so under any directory that is not inside a root."""
    if under_home:
        return any(_overlaps(path, root[at:]) for root in roots for at in range(max(len(root), 1)))
    return any(_overlaps(path, root) for root in roots)


def path_scope(target: str, *, project: str, protected: Iterable[str]) -> str:
    """Where a target path points, by text alone: no filesystem access, symlinks not followed (§6.2).

    ``store`` when it is inside the store or the policy root (``protected``), or holds one of them (a
    move, delete or chmod of a parent changes the store too), compared case- and
    Unicode-form-insensitively so a differently spelled path to the same directory on macOS is still
    caught; ``project`` when it is inside ``RunContext.project``, compared exactly so the scope is never
    widened; ``outside`` otherwise. A project that is the filesystem root (a hook frame with no cwd, a
    process started in ``/``) would hold every path, so it holds none. A target with no ``/`` (a command
    word, a host, a tool name) is ``none``.

    What text alone cannot place is ``store`` when it could be the store, else ``unknown``: a target
    that starts with ``~`` (the home is not read, so it is any directory outside the store), and one
    that holds a redaction placeholder (it hides part of one component, any name that redacts alike; a
    credential value may hide a whole path, so such a target is always ``store``). A name with no ``/``
    that is the store, or holds it, as a file in the project is ``store`` too.
    """
    parts = _parts(target) if target else []
    if parts is None or (parts and _could_be_store(target, parts, project, _roots(tuple(protected)))):
        return "store"
    if target.startswith("~") or any(isinstance(part, _Hidden) for part in parts):
        return UNKNOWN
    if "/" not in target:
        return "none"
    path = _lexical(target if target.startswith("/") else f"{project}/{target}")
    project_root = _lexical(project)
    return "project" if project_root != "/" and _within(path, project_root) else "outside"


def _could_be_store(target: str, parts: list[_Part], project: str, roots: tuple[_Root, ...]) -> bool:
    if target.startswith("~"):  # the first component names a home
        return _reaches(_resolve(parts[1:]), roots, under_home=True)
    base = () if target.startswith("/") else (_fold(c) for c in _lexical(project).split("/") if c)
    return _reaches(_resolve(parts, base), roots)


# ---- the builder --------------------------------------------------------------------------------


def _declaration(action: Action) -> Mapping[str, Any] | None:
    """The declaration intake attached, when one was made (builder or MCP annotation)."""
    found = action.resource.attributes.get("declaration")
    if isinstance(found, Mapping) and found.get("source") in _DECLARATION_SOURCES:
        return found
    return None


def declared_action_class(action: Action) -> str | None:
    """The tool class (``irreversible``, ``money``, ...) the owner's code or an MCP annotation declared for
    ``action``'s tool, or ``None`` when none was declared or it is ``unknown``.

    The approval stage reads it to pick an approval class (design/approve.md Q1). It trusts a declaration
    only from the sources the decision stage trusts, so an agent cannot declare its own class.
    """
    declaration = _declaration(action)
    if declaration is None:
        return None
    found = _one_of(declaration.get("action_class"), ACTION_CLASSES)
    return None if found == UNKNOWN else found


def _one_of(value: object, allowed: frozenset[str]) -> str:
    return value if isinstance(value, str) and value in allowed else UNKNOWN


@functools.lru_cache(maxsize=8)
def _inventory_index(declared: frozenset[str]) -> Mapping[str, str]:
    """Normalized tool name (IN-2) -> the inventory's own spelling. A form two names share has no entry;
    the loader refuses such an inventory (:func:`agentgovern.decide.schema.compose`)."""
    index: dict[str, str | None] = {}
    for name in declared:
        key = normalize_tool_name(name)
        index[key] = None if key in index else name
    return MappingProxyType({key: name for key, name in index.items() if name is not None})


def _inventory_name(tool: str, declaration: Mapping[str, Any] | None, snapshot: Snapshot) -> str | None:
    """The inventory's name for the call, when the call is the tool the inventory lists (§6.3, Q12).

    It is when the normalized names match (``resource.tool`` is normalized; the inventory keeps the
    owner's spelling, which rules name) and the call's declaration has the source the entry records
    (``builder`` when it records none). An MCP server picks its tools' names and its annotations are
    hints, so its tool never takes the name of one the owner's code declared.
    """
    if declaration is None:
        return None
    index = _inventory_index(snapshot.declared)
    name = index.get(tool)
    if name is None:
        name = index.get(normalize_tool_name(tool))  # an Action built without intake's normalizer
    if name is None:
        return None
    sources = getattr(snapshot, "declared_sources", None)  # the loader's snapshot has them
    expected = sources.get(name, DEFAULT_SOURCE) if isinstance(sources, Mapping) else DEFAULT_SOURCE
    return name if declaration.get("source") == expected else None


class ContextBuilder:
    """The request builder of one store. ``policy_root`` is the root outside the store, if any."""

    def __init__(self, store: Path, settings: Settings, *, policy_root: str | None = None) -> None:
        self._settings = settings
        self._environment = _one_of(settings.environment, ENVIRONMENTS)
        roots = [str(store.absolute())]  # <store>/policy/ is inside it
        if policy_root:
            roots.append(os.path.abspath(policy_root))
        self._protected = tuple(roots)

    def _environment_of(self, action: Action) -> str:
        """Owner code's ``resource.environment``, else ``[policy] environment`` (Q9)."""
        given = action.resource.environment
        if given == UNKNOWN:
            return self._environment
        return _one_of(given, ENVIRONMENTS)  # a value that is not an environment is never widened

    def request(
        self, action: Action, ctx: RunContext, pair: str, state: SessionState, snapshot: Snapshot
    ) -> Request:
        domain, _, verb = pair.partition(".")
        settings = self._settings
        risk = load_vocabulary().risk(domain, verb, settings.risk, disabled_domains=settings.disabled_domains)
        declaration = _declaration(action)
        gate = (
            "default"
            if declaration is None or declaration.get("human_gate", "default") == "default"
            else "required"
        )
        target = action.resource.target or UNKNOWN
        tool = action.resource.tool
        root = getattr(snapshot, "policy_root", None)  # the loader's resolved root: both agree (§9.1)
        protected = self._protected if root is None else (*self._protected, os.path.abspath(root))
        values: dict[str, Any] = {
            "tool_category": domain,
            "action_class": UNKNOWN
            if declaration is None
            else _one_of(declaration.get("action_class"), ACTION_CLASSES),
            "environment": self._environment_of(action),
            "data_class": _one_of(action.resource.data_class, DATA_CLASSES),
            "agent_class": state.agent_class or UNKNOWN,  # the registry's, never the harness's (Q10)
            "risk": _RISK[risk],
            "human_gate": gate,
            "declared": declaration is not None,
            "target": target,
            "path_scope": path_scope(target, project=ctx.project, protected=protected),
            "harness": ctx.harness.name.value,
            "session": {"is_subagent": state.is_subagent, "agent_status": state.agent_status},
        }
        return Request(
            principal=ctx.agent_id,
            pair=pair,
            resource=tool,  # always the call's Tool, so a rule on Tool::"x" matches x declared or not
            declared_tool=_inventory_name(tool, declaration, snapshot),
            context={name: values[name] for name in CONTEXT_ATTRIBUTES},
        )


def open_builder(store: Path, settings: Settings) -> ContextBuilder:
    """The request builder for ``store``: the §6.2 context of each known pair.

    The policy root named by ``AGENTGOVERN_POLICY_PATH`` is protected like the store (Q27).
    """
    return ContextBuilder(store, settings, policy_root=os.environ.get(POLICY_PATH_ENV) or None)
