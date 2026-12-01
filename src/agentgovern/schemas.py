"""Generated JSON Schemas (design/base.md §4, design/ledger.md §12.2). Committed under ``schemas/``.

Covers the shared records, the ledger envelope and every registered event type, plus the generated
event reference ``docs/reference/events.md``. ``make generate`` writes them all; a test fails when a
committed file is stale.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agentgovern._model import Model
from agentgovern.action import Action
from agentgovern.canonical import sorted_json
from agentgovern.context import RunContext
from agentgovern.decision import Decision
from agentgovern.record.events.registry import TYPE_RE, Entry, default_registry
from agentgovern.record.ledger import envelope
from agentgovern.registry import AgentEntry

_DIALECT = "https://json-schema.org/draft/2020-12/schema"
_MODELS: tuple[type[Model], ...] = (RunContext, Action, Decision, AgentEntry)


def _envelope_schema() -> dict[str, Any]:
    """``agentgovern.event.v1`` built from the envelope module's own constants (never hand-copied)."""
    digest = {"type": "string", "pattern": envelope.DIGEST_RE.pattern}
    return {
        "$schema": _DIALECT,
        "$id": envelope.SCHEMA,
        "title": "Ledger record",
        "description": (
            "One ledger record. The hash covers "
            + ", ".join(envelope.HASHED_FIELDS)
            + "; never payload or tombstone. `payload` is the object of the registered event `type`, "
            "or null once tombstoned."
        ),
        "type": "object",
        "required": list(envelope.REQUIRED_FIELDS),
        "properties": {
            "seq": {"type": "integer", "minimum": 0},
            "ts": {"type": "string", "pattern": envelope.TS_RE.pattern},
            "type": {"type": "string", "pattern": TYPE_RE.pattern},
            "ctx": {"oneOf": [{"$ref": RunContext.SCHEMA_ID}, {"type": "null"}]},
            "payload": {"type": ["object", "null"]},
            "payload_digest": digest,
            "prev_hash": digest,
            "hash": digest,
            "tombstone": {
                "oneOf": [
                    {"type": "null"},
                    {
                        "type": "object",
                        "required": ["reason", "at", "hold_checked"],
                        "properties": {
                            "reason": {"type": "string"},
                            "at": {"type": "string"},
                            "hold_checked": {"type": "boolean"},
                        },
                    },
                ]
            },
        },
    }


def _events_markdown(entries: list[Entry]) -> str:
    """The generated event reference (design/ledger.md §18)."""
    lines = [
        "# Event types",
        "",
        "Generated from the event registry (`agentgovern.record.events`). Do not edit by hand: run",
        "`make generate`. Each type has a JSON Schema at `schemas/<type>.json`. A new version of an event",
        "is a new type; old types stay readable.",
        "",
        "| Type | Since | `ctx` may be null | Required payload fields | Summary |",
        "|---|---|---|---|---|",
    ]
    for entry in entries:
        required = ", ".join(f"`{f}`" for f in entry.schema.get("required", [])) or "none"
        description = str(entry.schema.get("description", ""))
        summary = description.splitlines()[0] if description else ""
        null = "yes" if entry.ctx_nullable else "no"
        lines.append(f"| `{entry.type}` | {entry.since} | {null} | {required} | {summary} |")
    return "\n".join(lines) + "\n"


def generated_schemas() -> dict[str, str]:
    """Map ``schemas/<id>.json`` to its exact file text, for the four shared records."""
    out: dict[str, str] = {}
    for model in _MODELS:
        schema_id = model.SCHEMA_ID
        assert schema_id is not None  # noqa: S101 - every model listed has an id
        schema = {
            "$schema": _DIALECT,
            "$id": schema_id,
            **model.model_json_schema(),
        }
        out[f"schemas/{schema_id}.json"] = sorted_json(schema, indent=2) + "\n"
    return out


def generated_event_files() -> dict[str, str]:
    """The envelope schema, one schema per registered event type, and ``docs/reference/events.md``."""
    out = {f"schemas/{envelope.SCHEMA}.json": sorted_json(_envelope_schema(), indent=2) + "\n"}
    entries = default_registry().entries()
    for entry in entries:
        out[f"schemas/{entry.type}.json"] = sorted_json(entry.schema, indent=2) + "\n"
    out["docs/reference/events.md"] = _events_markdown(entries)
    return out


def generated_files() -> dict[str, str]:
    """Every generated file ``make generate`` writes through this module."""
    return {**generated_schemas(), **generated_event_files()}


def write_schemas(root: str | Path) -> None:
    for rel, text in generated_files().items():
        path = Path(root) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
