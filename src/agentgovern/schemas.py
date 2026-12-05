"""Generated JSON Schemas (design/base.md §4, design/ledger.md §12.2). Committed under ``schemas/``.

Covers the shared records, the ledger envelope, every registered event type and the results file,
plus the generated event reference ``docs/reference/events.md``. ``make generate`` writes them all; a
test fails when a committed file is stale.

A ``pattern`` in JSON Schema is an ECMA-262 regex, so published patterns are translated from the
Python ones (:func:`_ecma`). ``agentgovern.event.v1`` shipped with the Python anchors; it is immutable
and still generated as it was, and ``agentgovern.event.v2`` supersedes it. The record is the same.
"""

from __future__ import annotations

import re
from collections.abc import Callable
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
#: The envelope schema to validate against. It describes the same record as ``envelope.SCHEMA``.
ENVELOPE_V2 = "agentgovern.event.v2"


def _ecma(regex: re.Pattern[str]) -> str:
    r"""The ECMA-262 form of one of the writer's ``\A...\Z`` regexes, matching the same ASCII text.

    ``\d`` becomes ``[0-9]`` (the digits the writer emits). The Python regex is not changed.
    """
    source = regex.pattern
    if not (source.startswith(r"\A") and source.endswith(r"\Z")):
        raise ValueError(f"expected a \\A...\\Z regex, got {source!r}")
    body = source[2:-2].replace(r"\d", "[0-9]")
    if any(token in body for token in (r"\A", r"\Z", "(?")):
        raise ValueError(f"no ECMA-262 translation for {source!r}")
    return f"^{body}$"


def _envelope_schema(schema_id: str, pattern: Callable[[re.Pattern[str]], str]) -> dict[str, Any]:
    """The envelope schema, built from the envelope module's own constants (never hand-copied)."""
    digest = {"type": "string", "pattern": pattern(envelope.DIGEST_RE)}
    return {
        "$schema": _DIALECT,
        "$id": schema_id,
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
            "ts": {"type": "string", "pattern": pattern(envelope.TS_RE)},
            "type": {"type": "string", "pattern": pattern(TYPE_RE)},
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


def _verify_schema() -> dict[str, Any]:
    """``agentgovern.verify.v1``: the ``agentgovern verify --json`` report (design/ledger.md §13.3).

    Built from the verifier's own constants. Additive changes only within v1 (a new field is a v2).
    """
    from agentgovern.record import verify  # noqa: PLC0415 - verify imports the ledger; keep this module light
    from agentgovern.record.sign.checkpoints import DISPLAY  # noqa: PLC0415

    nullable_int: dict[str, Any] = {"type": ["integer", "null"]}
    nullable_str: dict[str, Any] = {"type": ["string", "null"]}
    results = sorted(DISPLAY.values())
    labels = sorted(DISPLAY)
    artifact: dict[str, Any] = {
        "result": {"enum": results},
        "label": {"enum": labels},
        "key_id": nullable_str,
        "alg": nullable_str,
        "attestation": {"enum": ["keyed", "self"]},
        "trust_file": nullable_str,
        "matches_chain": {"type": "boolean"},
        "reason": {"type": "string"},
    }
    integer: dict[str, Any] = {"type": "integer"}
    string: dict[str, Any] = {"type": "string"}

    def obj(properties: dict[str, Any]) -> dict[str, Any]:
        return {"type": "object", "required": sorted(properties), "properties": properties}

    def array(items: dict[str, Any]) -> dict[str, Any]:
        return {"type": "array", "items": items}

    seq_list = array({"type": "integer", "minimum": 0})
    window = obj({"after_seq": nullable_int, "through_seq": integer})
    properties: dict[str, Any] = {
        "schema": {"const": verify.REPORT_SCHEMA},
        "ledger_id": nullable_str,
        "format": nullable_int,
        "records": {"type": "integer", "minimum": 0},
        "range": obj({"first_seq": nullable_int, "last_seq": nullable_int}),
        "head_hash": nullable_str,
        "verdicts": obj(
            {
                "intact": {"enum": ["yes", "no"]},
                "complete": {"enum": ["yes", "no", "unknown"]},
                "leak_free": {"const": verify.NOT_CHECKED},
                "checkpoints": {"enum": ["yes", "no", "none"]},
            }
        ),
        "signature_result": {"enum": results},
        "first_bad_seq": nullable_int,
        "breaks": array(
            obj(
                {
                    "seq": nullable_int,
                    "kind": string,
                    "detail": string,
                    "window": {"oneOf": [{"type": "null"}, window]},
                }
            )
        ),
        "checkpoints": array(obj({"seq": integer, **artifact})),
        "segments": array(obj({"id": string, "first_seq": integer, "last_seq": integer, **artifact})),
        "rotations": array(
            obj(
                {
                    "seq": integer,
                    "result": {"enum": results},
                    "label": {"enum": labels},
                    "old_key_id": nullable_str,
                    "new_key_id": nullable_str,
                    "reason": string,
                }
            )
        ),
        "gaps": seq_list,
        "tombstones": seq_list,
        "purges": seq_list,
        "recorder_state": array(
            obj({"seq": integer, "kind": string, "key": nullable_str, "config_digest": nullable_str})
        ),
        "truncated_tail": {"oneOf": [{"type": "null"}, obj({"bytes": integer, "after_seq": nullable_int})]},
        "warnings": array(obj({"seq": integer, "kind": string, "detail": string})),
        "run": {"type": ["object", "null"]},
        "not_covered": array(string),
        "forensic_statement": string,
        "exit": {"enum": [0, 4, 6, 7]},
    }
    return {
        "$schema": _DIALECT,
        "$id": verify.REPORT_SCHEMA,
        "title": "Verify report",
        "description": (
            "The result of `agentgovern verify --json`. Intact, complete and leak_free are three separate "
            "verdicts; signature_result is the weakest result of every checkpoint, segment seal and key "
            "rotation, never the strongest. Holds seq, type, hashes, key ids and counts: no payload."
        ),
        "type": "object",
        "required": sorted(properties),
        "properties": properties,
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
    out["schemas/agentgovern.action.v1.json"] = sorted_json(_action_v1(), indent=2) + "\n"
    return out


def _action_v1() -> dict[str, Any]:
    """``agentgovern.action.v1`` as published: the v2 shape with a ``sha256:``-only ``args_digest``.

    v1 is immutable (RE-35); v2 widened ``args_digest`` to the keyed digest (design/intake.md Q23).
    ``make check-schemas`` fails if any other Action change leaks into this text.
    """
    schema: dict[str, Any] = {
        "$schema": _DIALECT,
        "$id": "agentgovern.action.v1",
        **Action.model_json_schema(),
    }
    schema["properties"]["args_digest"]["pattern"] = "^sha256:[0-9a-f]{64}$"
    return schema


def generated_event_files() -> dict[str, str]:
    """The envelope schemas, one schema per registered event type, and ``docs/reference/events.md``."""
    envelopes = (
        _envelope_schema(envelope.SCHEMA, lambda regex: regex.pattern),  # shipped; do not change
        _envelope_schema(ENVELOPE_V2, _ecma),
    )
    out = {f"schemas/{s['$id']}.json": sorted_json(s, indent=2) + "\n" for s in envelopes}
    entries = default_registry().entries()
    for entry in entries:
        out[f"schemas/{entry.type}.json"] = sorted_json(entry.schema, indent=2) + "\n"
    out["docs/reference/events.md"] = _events_markdown(entries)
    return out


def generated_verify_files() -> dict[str, str]:
    """The ``agentgovern.verify.v1`` report schema."""
    schema = _verify_schema()
    return {f"schemas/{schema['$id']}.json": sorted_json(schema, indent=2) + "\n"}


def generated_results_files() -> dict[str, str]:
    """The ``agentgovern.results.v1`` schema (PRD 14 §10, design/decide.md Q26)."""
    from agentgovern.results import Results  # noqa: PLC0415 - keep this module's imports to the records

    schema = {"$schema": _DIALECT, "$id": Results.SCHEMA_ID, **Results.model_json_schema()}
    return {f"schemas/{Results.SCHEMA_ID}.json": sorted_json(schema, indent=2) + "\n"}


def generated_golden_files() -> dict[str, str]:
    """The ``agentgovern.golden.v1`` golden decision file schema (design/decide.md §17.1, Q23)."""
    from agentgovern.testing.golden import FORMAT, GoldenFile  # noqa: PLC0415 - loaded only to generate

    schema = {"$schema": _DIALECT, "$id": FORMAT, **GoldenFile.model_json_schema()}
    return {f"schemas/{FORMAT}.json": sorted_json(schema, indent=2) + "\n"}


def generated_files() -> dict[str, str]:
    """Every generated file ``make generate`` writes through this module."""
    return {
        **generated_schemas(),
        **generated_event_files(),
        **generated_verify_files(),
        **generated_results_files(),
        **generated_golden_files(),
    }


def write_schemas(root: str | Path) -> None:
    for rel, text in generated_files().items():
        path = Path(root) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
