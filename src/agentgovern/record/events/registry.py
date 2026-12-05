"""The one event registry (design/ledger.md §12.1, RE-30).

An entry is ``{type, event, version, schema, since, ctx_nullable}``. The grammar is
``agentgovern.<event>.v<N>``. Entries are immutable: registering an existing type again with a
different schema, ctx rule, ``since`` or model fails (RE-30). A schema that permits a non-integer
number fails the registry check, because the canonical encoder rejects floats (design §3.2); open
schemas keep unknown fields, so a float *value* in a ``ctx`` or payload is refused at validation too.

The default registry is built lazily from the ``definitions_*`` modules, so importing this module
stays cheap and ``definitions_*`` can import :class:`EventPayload` from here without a cycle.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, ClassVar

from pydantic import ValidationError

from agentgovern._model import Model
from agentgovern.canonical import sorted_json
from agentgovern.context import RunContext
from agentgovern.errors import AgentgovernError

#: ``agentgovern.<event>.v<N>``; ``<event>`` is dot-separated lowercase segments (design §12.1).
TYPE_RE = re.compile(r"\Aagentgovern\.[a-z][a-z0-9-]*(\.[a-z][a-z0-9-]*)*\.v[1-9][0-9]*\Z")
_VERSION_RE = re.compile(r"\.v([1-9][0-9]*)\Z")

JSON_SCHEMA_DIALECT = "https://json-schema.org/draft/2020-12/schema"

#: Payload fields the writer stores with the model's default when the producer left them out (RE-13a).
STORED_DEFAULT_FIELDS: tuple[str, ...] = ("record_phase", "enforced_by")


class SchemaPolicyError(ValueError):
    """A registration breaks the registry rules (grammar, ``$id``, no floats, immutability)."""


class EventValidationError(ValueError):
    """An event's ``ctx`` or payload does not satisfy its registered schema."""


def valid_type(event_type: object) -> bool:
    """True when ``event_type`` is a string in the ``agentgovern.<event>.v<N>`` grammar."""
    return isinstance(event_type, str) and TYPE_RE.match(event_type) is not None


class EventPayload(Model):
    """Base of every event payload model. Subclasses set ``SCHEMA_ID`` (the event type).

    ``CTX_NULLABLE`` is the per-type opt-in for ``ctx: null`` (Q4); ``SINCE`` names the release
    that first publishes the type. Neither is a payload field.
    """

    CTX_NULLABLE: ClassVar[bool] = False
    SINCE: ClassVar[str] = "0.1.0"


def non_integer_numbers(schema: Any, path: str = "#") -> list[str]:  # noqa: ANN401 - any JSON value
    """JSON-pointer-ish paths in ``schema`` whose ``type`` permits a non-integer ``number``."""
    found: list[str] = []
    if isinstance(schema, dict):
        kind = schema.get("type")
        if kind == "number" or (isinstance(kind, list) and "number" in kind):
            found.append(path)
        for key, value in schema.items():
            found.extend(non_integer_numbers(value, f"{path}/{key}"))
    elif isinstance(schema, list):
        for index, value in enumerate(schema):
            found.extend(non_integer_numbers(value, f"{path}/{index}"))
    return found


def _float_paths(value: Any, path: str = "#") -> list[str]:  # noqa: ANN401 - any value
    """Where ``value`` holds a float (NaN and infinity included): not canonical (design §3.2)."""
    if isinstance(value, float):
        return [path]
    if isinstance(value, Mapping):
        return [p for key, item in value.items() for p in _float_paths(item, f"{path}/{key}")]
    if isinstance(value, list | tuple):
        return [p for index, item in enumerate(value) for p in _float_paths(item, f"{path}/{index}")]
    return []


def _refuse_floats(event_type: str, part: str, value: Mapping[str, Any]) -> None:
    found = _float_paths(value)
    if found:
        raise EventValidationError(
            f"{event_type}: {part} holds a float at {', '.join(found[:5])}; "
            "use an integer or a decimal string"
        )


PayloadModel = type[EventPayload]


@dataclass(frozen=True)
class Entry:
    """One registered event type. ``schema`` is a copy; mutating it changes nothing."""

    type: str
    event: str
    version: int
    schema: dict[str, Any]
    since: str
    ctx_nullable: bool
    model: PayloadModel | None = None


def _fingerprint(schema: Mapping[str, Any], ctx_nullable: bool, since: str) -> str:
    return sorted_json({"schema": schema, "ctx_nullable": ctx_nullable, "since": since})


class Registry:
    """A set of event types. Production code uses :func:`default_registry`."""

    def __init__(self) -> None:
        self._entries: dict[str, Entry] = {}

    # --- registration -----------------------------------------------------------------------

    def register_schema(
        self,
        event_type: str,
        schema: Mapping[str, Any],
        *,
        since: str,
        ctx_nullable: bool = False,
        model: type[EventPayload] | None = None,
    ) -> Entry:
        """Register ``event_type`` with ``schema``. Re-registering the same thing is a no-op."""
        if not valid_type(event_type):
            raise SchemaPolicyError(f"{event_type!r} does not match the type grammar {TYPE_RE.pattern}")
        doc = copy.deepcopy(dict(schema))
        declared = doc.setdefault("$id", event_type)
        if declared != event_type:
            raise SchemaPolicyError(f"$id {declared!r} must equal the event type {event_type!r}")
        bad = non_integer_numbers(doc)
        if bad:
            raise SchemaPolicyError(
                f"{event_type}: a non-integer number is allowed at {', '.join(bad)}; "
                "use integer or a decimal string (floats are not canonical)"
            )
        existing = self._entries.get(event_type)
        if existing is not None:
            # The model is part of the entry: its validators can be tighter than its JSON schema.
            same = _fingerprint(existing.schema, existing.ctx_nullable, existing.since) == _fingerprint(
                doc, ctx_nullable, since
            )
            if not same or existing.model is not model:
                raise SchemaPolicyError(
                    f"{event_type} is immutable: a different schema, ctx rule, since or model "
                    "needs a new version, not an edit"
                )
            return existing
        match = _VERSION_RE.search(event_type)
        assert match is not None  # noqa: S101 - the grammar check above guarantees a version
        entry = Entry(
            type=event_type,
            event=event_type.removeprefix("agentgovern.").removesuffix(match.group(0)),
            version=int(match.group(1)),
            schema=doc,
            since=since,
            ctx_nullable=ctx_nullable,
            model=model,
        )
        self._entries[event_type] = entry
        return entry

    def register_model(self, model: type[EventPayload]) -> Entry:
        """Register a payload model: its ``SCHEMA_ID`` is the type, its JSON Schema is generated."""
        event_type = model.SCHEMA_ID
        if event_type is None:
            raise SchemaPolicyError(f"{model.__name__} has no SCHEMA_ID")
        schema = {
            "$schema": JSON_SCHEMA_DIALECT,
            "$id": event_type,
            **model.model_json_schema(),
            "x-agentgovern": {"ctx_nullable": model.CTX_NULLABLE, "since": model.SINCE},
        }
        return self.register_schema(
            event_type, schema, since=model.SINCE, ctx_nullable=model.CTX_NULLABLE, model=model
        )

    # --- lookup -----------------------------------------------------------------------------

    def is_registered(self, event_type: str) -> bool:
        """The hook ``chain.verify_chain(..., is_registered=...)`` takes."""
        return isinstance(event_type, str) and event_type in self._entries

    def resolve(self, event_type: str) -> Entry:
        """The entry for ``event_type``; ``event_type_unregistered`` (USAGE) when there is none."""
        entry = self._entries.get(event_type) if isinstance(event_type, str) else None
        if entry is None:
            raise AgentgovernError(
                "event_type_unregistered",
                what=f"The event type {event_type!r} is not in the registry.",
                now="Nothing was recorded.",
                next_step="Use a registered agentgovern.<event>.v<N> type.",
            )
        return Entry(
            entry.type,
            entry.event,
            entry.version,
            copy.deepcopy(entry.schema),
            entry.since,
            entry.ctx_nullable,
            entry.model,
        )

    def entries(self) -> list[Entry]:
        """Every entry, sorted by type."""
        return [self.resolve(t) for t in sorted(self._entries)]

    # --- checks the writer runs before it appends ---------------------------------------------

    def check_ctx(self, event_type: str, ctx: Mapping[str, Any] | None) -> None:
        """``ctx`` is a RunContext object, or null for a type that opted in (Q4).

        Anything else is refused before it is written: the verifier reads such a record as invalid, so
        writing it would break the chain. Unregistered types raise first.
        """
        entry = self.resolve(event_type)
        if ctx is None:
            if not entry.ctx_nullable:
                raise EventValidationError(f"{event_type} requires a RunContext; ctx may not be null")
            return
        if not isinstance(ctx, Mapping):
            raise EventValidationError(f"{event_type}: ctx must be a RunContext object")
        _refuse_floats(event_type, "ctx", ctx)
        try:
            RunContext.model_validate(dict(ctx))
        except ValidationError as err:
            raise EventValidationError(
                f"{event_type}: ctx is not a RunContext, {err.error_count()} invalid field(s): {err}"
            ) from err

    def validate_payload(self, event_type: str, payload: Mapping[str, Any]) -> None:
        """Check ``payload`` against the type's model. Unknown fields are kept (PRD 16 §2).

        A schema-only entry (no model) is checked for being an object without floats only.
        """
        entry = self.resolve(event_type)
        if not isinstance(payload, Mapping):
            raise EventValidationError(f"{event_type}: payload must be an object")
        _refuse_floats(event_type, "payload", payload)
        if entry.model is None:
            return
        try:
            entry.model.model_validate(dict(payload))
        except ValidationError as err:
            raise EventValidationError(f"{event_type}: {err.error_count()} invalid field(s): {err}") from err

    def normalize_payload(self, event_type: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        """The payload to store: validated, with the observed-or-``unknown`` fields filled in.

        Design §7.3, RE-13a: ``record_phase`` and ``enforced_by`` are stored on every decision record,
        ``unknown`` when the producer did not observe them. A missing one gets the model's default; one
        that is present is never touched, and no other default is added (a payload is stored as given).
        """
        self.validate_payload(event_type, payload)
        out = dict(payload)
        model = self.resolve(event_type).model
        if model is not None:
            for name in STORED_DEFAULT_FIELDS:
                field = model.model_fields.get(name)
                if field is not None and name not in out:
                    out[name] = getattr(field.default, "value", field.default)
        return out


@lru_cache(maxsize=1)
def default_registry() -> Registry:
    """The registry of every shipped event type, built once from the ``definitions_*`` modules."""
    from agentgovern.record.events import (  # noqa: PLC0415 - lazy: definitions import this module
        definitions_decide,
        definitions_flow,
        definitions_intake,
        definitions_ledger,
        definitions_recorder,
        definitions_security,
    )

    registry = Registry()
    for module in (
        definitions_ledger,
        definitions_security,
        definitions_flow,
        definitions_recorder,
        definitions_intake,
        definitions_decide,
    ):
        for model in module.EVENTS:
            registry.register_model(model)
    return registry


def is_registered(event_type: str) -> bool:
    """``is_registered(type) -> bool`` on the default registry (the 1.1 ``verify_chain`` hook)."""
    return default_registry().is_registered(event_type)


def resolve(event_type: str) -> Entry:
    """The default registry's entry for ``event_type``, or ``event_type_unregistered``."""
    return default_registry().resolve(event_type)
