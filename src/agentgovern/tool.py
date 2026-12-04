"""Governed tool declarations (WBS 2.22, BX-1, D-84; design/intake.md §14).

``@agentgovern.tool(...)`` declares what a tool is (action class, data class, credential reference,
human gate). ``govern_tools(tools, overrides=...)`` attaches declarations to an existing list of
LangChain or LangGraph tools in one call, by duck typing: this module never imports LangChain.

Rules this module keeps:

* A tool with no declaration and no MCP annotation is ``unknown`` and its Action is
  ``unknown.unknown``; decide never allows it (``unknown_action``).
* MCP annotations are untrusted hints. They may raise a default, never lower it below ``write``
  (Q17): ``destructiveHint`` gives ``irreversible``, ``openWorldHint`` gives ``external_send``,
  and ``readOnlyHint`` alone gives ``write``.
* A declaration that lowers risk below its default is refused with ``declaration_unsigned`` and
  the tool stays at its default (D-84, Q16). Signed policy changes are M4, so in M2 every lowering
  is refused. A refusal is kept on the declaration (``refused``) and shown in the decision record.
* Only a declaration made by this module is trusted. It is stored under a private marker object
  that cannot arrive from the wire, so a tool server cannot declare itself ``read``.
"""

from __future__ import annotations

import copy
import sys
import warnings
from collections.abc import Callable, Mapping, Sequence
from enum import StrEnum
from types import ModuleType
from typing import Any, TypeVar

from pydantic import Field

from agentgovern._model import Model
from agentgovern.action import load_vocabulary
from agentgovern.canonical import digest

__all__ = [
    "ActionClass",
    "DataClass",
    "DeclarationRefused",
    "HumanGate",
    "ToolDeclaration",
    "declaration_of",
    "govern_tools",
    "tool",
]

T = TypeVar("T")


class ActionClass(StrEnum):
    READ = "read"
    WRITE = "write"
    EXTERNAL_SEND = "external_send"
    IRREVERSIBLE = "irreversible"
    MONEY = "money"


class DataClass(StrEnum):
    PUBLIC = "public"
    INTERNAL = "internal"
    CUSTOMER = "customer"
    SECRET = "secret"  # noqa: S105 - a data class name, not a credential


class HumanGate(StrEnum):
    REQUIRED = "required"
    DEFAULT = "default"


UNKNOWN = "unknown"  # the class of an undeclared tool, and its data class when none is declared

# Q16: read < write < external_send < irreversible = money.
_RANK: dict[str, int] = {"read": 0, "write": 1, "external_send": 2, "irreversible": 3, "money": 3}
#: Sensitivity order of ``data_class``, the order of :class:`DataClass`. ``unknown`` has no rank.
_DATA_RANK: dict[str, int] = {"public": 0, "internal": 1, "customer": 2, "secret": 3}

_FIELDS = ("action_class", "data_class", "human_gate", "credential", "action")
_ATTR = "__agentgovern_declaration__"
_META_KEY = "agentgovern.declaration"
_HINTS = ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")


class DeclarationRefused(UserWarning):
    """A declaration lowers risk below its default and is not signed (``declaration_unsigned``)."""


class ToolDeclaration(Model):
    """What a tool is, as resolved. ``source`` is ``builder``, ``mcp_annotation`` or ``default``."""

    action_class: str = UNKNOWN
    data_class: str = UNKNOWN
    human_gate: str = HumanGate.DEFAULT.value
    credential: str | None = None
    action: str | None = None
    source: str = "default"
    refused: tuple[dict[str, str], ...] = Field(default_factory=tuple)

    @property
    def digest(self) -> str:
        """Digest of the declared classes (not of the source or refusals)."""
        return digest({f: getattr(self, f) for f in _FIELDS})

    def action_name(self) -> tuple[str, str]:
        """The Action's ``(domain, verb)``: unknown.unknown, the declared ``action``, or tool.<class>."""
        if self.action_class == UNKNOWN:
            return (UNKNOWN, UNKNOWN)
        if self.action is not None:
            domain, _, verb = self.action.partition(".")
            return (domain, verb)
        return ("tool", self.action_class)

    def attributes(self) -> dict[str, Any]:
        """The ``resource.attributes.declaration`` value (design §14)."""
        out: dict[str, Any] = {
            "action_class": self.action_class,
            "human_gate": self.human_gate,
            "credential": self.credential,
            "source": self.source,
            "digest": self.digest,
        }
        if self.refused:
            out["refused"] = [dict(r) for r in self.refused]
        return out


class _Marker:
    """Private wrapper for a trusted declaration; JSON from a tool server can never produce one."""

    __slots__ = ("declaration",)

    def __init__(self, declaration: ToolDeclaration) -> None:
        self.declaration = declaration


class _Layer:
    """A builder declaration or override: only the fields the builder gave."""

    def __init__(self, given: Mapping[str, Any]) -> None:
        unknown = sorted(set(given) - set(_FIELDS))
        if unknown:
            raise ValueError(f"unknown declaration field(s): {', '.join(unknown)}")
        self.given = {k: _plain(v) for k, v in given.items() if v is not None}
        _validate(self.given)


def _plain(value: Any) -> Any:  # noqa: ANN401
    return value.value if isinstance(value, StrEnum) else value


def _validate(given: Mapping[str, Any]) -> None:
    for field, enum in (("action_class", ActionClass), ("data_class", DataClass), ("human_gate", HumanGate)):
        if field in given and given[field] not in {m.value for m in enum}:
            allowed = ", ".join(m.value for m in enum)
            raise ValueError(f"{field} {given[field]!r} is not one of: {allowed}")
    if "credential" in given and not (isinstance(given["credential"], str) and given["credential"]):
        raise ValueError("credential must be a non-empty reference string")
    action = given.get("action")
    if action is not None:
        domain, _, verb = str(action).partition(".")
        if not load_vocabulary().is_known(domain, verb):
            raise ValueError(f"action {action!r} is not a canonical domain.verb")


_RISK_ORDER = ("none", "low", "med", "high", "critical")


def _pair_risk(action_class: str, action: str | None) -> int | None:
    """Baseline risk rank of the Action pair a declaration gives; ``None`` for ``unknown.unknown``."""
    pair = ToolDeclaration(action_class=action_class, action=action).action_name()
    if pair == (UNKNOWN, UNKNOWN):
        return None
    return _RISK_ORDER.index(load_vocabulary().risk(*pair).value)


def _lowers_data_class(current: ToolDeclaration, merged: Mapping[str, Any]) -> bool:
    """A ``data_class`` that ranks below the current one (``secret`` to ``public``)."""
    old, new = current.data_class, str(merged["data_class"])
    return old in _DATA_RANK and new in _DATA_RANK and _DATA_RANK[new] < _DATA_RANK[old]


def _lowers(current: ToolDeclaration, merged: Mapping[str, Any]) -> bool:
    """D-84, Q16: below the current rank, a rank-3 class move, a named action with a lower baseline risk
    (the pair carries the risk, so the class alone does not tell), human gate required to default, or a
    lower ``data_class``."""
    if _lowers_data_class(current, merged):
        return True
    old, new = current.action_class, str(merged["action_class"])
    if old in _RANK and new in _RANK and (_RANK[new] < _RANK[old] or (_RANK[old] == 3 and old != new)):
        return True
    before, after = _pair_risk(old, current.action), _pair_risk(new, merged["action"])
    if before is not None and after is not None and after < before:
        return True
    return current.human_gate == "required" and merged["human_gate"] != "required"


def _annotation_default(annotations: Mapping[str, Any] | None) -> ToolDeclaration | None:
    """MCP hints are untrusted: they raise a default and never lower it below ``write`` (Q17)."""
    if not annotations or not any(h in annotations for h in _HINTS):
        return None
    if annotations.get("destructiveHint") is True:
        cls = ActionClass.IRREVERSIBLE
    elif annotations.get("openWorldHint") is True:
        cls = ActionClass.EXTERNAL_SEND
    else:
        cls = ActionClass.WRITE
    return ToolDeclaration(action_class=cls.value, source="mcp_annotation")


def _annotations_of(tool_obj: object) -> Mapping[str, Any] | None:
    found: dict[str, Any] = {}
    direct = getattr(tool_obj, "annotations", None)
    if direct is not None and not isinstance(direct, Mapping) and hasattr(direct, "model_dump"):
        direct = direct.model_dump()
    meta = getattr(tool_obj, "metadata", None)
    sources: list[object] = [direct, meta]
    if isinstance(meta, Mapping):
        sources.append(meta.get("annotations"))
    for src in sources:
        if isinstance(src, Mapping):
            found.update({h: src[h] for h in _HINTS if h in src})
    return found or None


def _apply(
    current: ToolDeclaration, layer: _Layer, refused: list[dict[str, str]], name: str
) -> ToolDeclaration:
    merged: dict[str, Any] = {
        "action_class": current.action_class,
        "data_class": current.data_class,
        "human_gate": current.human_gate,
        "credential": current.credential,
        "action": current.action,
    }
    merged.update(layer.given)
    if _lowers(current, merged):
        entry = {"reason": "declaration_unsigned", "requested": str(merged["action_class"])}
        if current.human_gate == "required" and merged["human_gate"] != "required":
            entry["requested_human_gate"] = str(merged["human_gate"])
        if merged["action"] != current.action:
            entry["requested_action"] = str(merged["action"])
        if _lowers_data_class(current, merged):
            entry["requested_data_class"] = str(merged["data_class"])
        refused.append(entry)
        warnings.warn(
            f"declaration for tool {name!r} lowers risk below its default and is not signed "
            "(declaration_unsigned); the tool stays at its default.",
            DeclarationRefused,
            stacklevel=4,
        )
        return current
    return ToolDeclaration(**merged, source="builder")


def _resolve(tool_obj: object, layers: Sequence[_Layer]) -> ToolDeclaration:
    name = str(getattr(tool_obj, "name", None) or getattr(tool_obj, "__name__", "?"))
    current = _marked(tool_obj) or _annotation_default(_annotations_of(tool_obj)) or ToolDeclaration()
    refused: list[dict[str, str]] = []
    for layer in layers:
        current = _apply(current, layer, refused, name)
    if refused:
        current = current.model_copy(update={"refused": tuple(refused)})
    return current


def _stored_layers(tool_obj: object) -> list[_Layer]:
    """Declarations the decorator left on the tool, or on the function a LangChain tool wraps."""
    layers: list[_Layer] = []
    for holder in (tool_obj, getattr(tool_obj, "func", None), getattr(tool_obj, "coroutine", None)):
        marker = getattr(holder, _ATTR, None)
        if isinstance(marker, _Layer):
            layers.append(marker)
            break
    return layers


def _marked(tool_obj: object) -> ToolDeclaration | None:
    """The declaration this module attached to a tool, if any (never one that came from a server)."""
    meta = getattr(tool_obj, "metadata", None)
    for marker in (
        meta.get(_META_KEY) if isinstance(meta, Mapping) else None,
        getattr(tool_obj, _ATTR, None),
    ):
        if isinstance(marker, _Marker):
            return marker.declaration
    return None


def declaration_of(tool_obj: object) -> ToolDeclaration:
    """The resolved declaration of a tool; ``unknown`` when it has none and no MCP annotation."""
    return _marked(tool_obj) or _resolve(tool_obj, _stored_layers(tool_obj))


def tool(
    *,
    action_class: ActionClass | str,
    data_class: DataClass | str | None = None,
    action: str | None = None,
    credential: str | None = None,
    human_gate: HumanGate | str | None = None,
) -> Callable[[T], T]:
    """Declare a tool: ``@agentgovern.tool(action_class="irreversible", data_class="customer", ...)``.

    Works on a plain function (put it under a framework's own decorator or pass the function on) and
    leaves the function itself unchanged. Invalid values raise ``ValueError`` at decoration time.
    """
    layer = _Layer(
        {
            "action_class": action_class,
            "data_class": data_class,
            "action": action,
            "credential": credential,
            "human_gate": human_gate,
        }
    )

    def decorate(target: T) -> T:
        setattr(target, _ATTR, layer)
        return target

    return decorate


def _wrap(tool_obj: T, declaration: ToolDeclaration) -> T:
    """A copy of the tool that carries the declaration; the name, schema and description are kept."""
    marker = _Marker(declaration)
    if hasattr(tool_obj, "model_copy"):  # a LangChain BaseTool (pydantic): metadata is a field
        meta = {**(getattr(tool_obj, "metadata", None) or {}), _META_KEY: marker}
        return tool_obj.model_copy(update={"metadata": meta})  # type: ignore[no-any-return]
    clone = copy.copy(tool_obj)
    setattr(clone, _ATTR, marker)
    return clone


def govern_tools(tools: Sequence[T], *, overrides: Mapping[str, Mapping[str, Any]] | None = None) -> list[T]:
    """Govern an existing list of tools in one call, without editing any source.

    Each returned tool is a copy that carries its resolved declaration (see :func:`declaration_of`).
    ``overrides`` maps a tool name to declaration fields; a name that matches no tool is an error,
    because a typo would silently leave the tool at its default.
    """
    overrides = overrides or {}
    names = {str(getattr(t, "name", None) or getattr(t, "__name__", "")) for t in tools}
    missing = sorted(set(overrides) - names)
    if missing:
        raise ValueError(f"overrides name no tool in the list: {', '.join(missing)}")
    out: list[T] = []
    for t in tools:
        name = str(getattr(t, "name", None) or getattr(t, "__name__", ""))
        layers = [] if _marked(t) else _stored_layers(t)
        if name in overrides:
            layers.append(_Layer(overrides[name]))
        out.append(_wrap(t, _resolve(t, layers)))
    return out


class _CallableModule(ModuleType):
    """``import agentgovern.tool`` binds the module over the lazy ``agentgovern.tool`` function name,
    so the module is callable and ``@agentgovern.tool(...)`` works either way."""

    def __call__(self, **kwargs: Any) -> Any:  # noqa: ANN401
        return tool(**kwargs)


sys.modules[__name__].__class__ = _CallableModule
