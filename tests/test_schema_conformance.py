"""Conformance suite for event emitters and consumers (1.17, RE-35, design/ledger.md §12.3).

Emitters: every registered type has a schema that accepts a minimal valid payload built from the
schema alone, and rejects an invalid one (not an object, a missing required field, a float where an
integer is required). Consumers: unknown fields are tolerated and preserved (PRD 16 §2). A tiny
validator for the keywords the schemas use keeps the suite free of a ``jsonschema`` dependency.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from agentgovern import schemas
from agentgovern.canonical import FloatNotAllowedError, canonical_bytes
from agentgovern.record.events.registry import Entry, default_registry

pytestmark = pytest.mark.req("RE-35")

ROOT = Path(__file__).resolve().parent.parent
ENTRIES = default_registry().entries()
IDS = [e.type for e in ENTRIES]

#: Closed payload schemas, with the reason. PRD 16 §2 says consumers tolerate unknown fields; a
#: closed schema is an exception that must be listed here on purpose, never by accident.
CLOSED: dict[str, str] = {
    "agentgovern.ledger.genesis.v1": "the genesis record is written once and fixes the store format (1.5)",
}


def _check_type(kind: str, value: Any) -> bool:  # noqa: PLR0911
    if kind == "object":
        return isinstance(value, dict)
    if kind == "array":
        return isinstance(value, list)
    if kind == "string":
        return isinstance(value, str)
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "number":
        return isinstance(value, int | float) and not isinstance(value, bool)
    if kind == "boolean":
        return isinstance(value, bool)
    return kind == "null" and value is None


def valid(schema: dict[str, Any], value: Any, root: dict[str, Any]) -> bool:  # noqa: PLR0911, PLR0912
    """True when ``value`` satisfies ``schema``; supports only the keywords the registry emits."""
    if "$ref" in schema:
        target: Any = root
        for part in schema["$ref"].removeprefix("#/").split("/"):
            target = target[part]
        return valid(target, value, root)
    if "anyOf" in schema and not any(valid(s, value, root) for s in schema["anyOf"]):
        return False
    if "oneOf" in schema and sum(valid(s, value, root) for s in schema["oneOf"]) != 1:
        return False
    if "enum" in schema and value not in schema["enum"]:
        return False
    if "const" in schema and value != schema["const"]:
        return False
    kind = schema.get("type")
    if kind is not None:
        kinds = kind if isinstance(kind, list) else [kind]
        if not any(_check_type(k, value) for k in kinds):
            return False
    if isinstance(value, str) and "pattern" in schema and re.search(schema["pattern"], value) is None:
        return False
    if (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and value < schema.get("minimum", value)
    ):
        return False
    if isinstance(value, list) and "items" in schema:
        return all(valid(schema["items"], v, root) for v in value)
    if isinstance(value, dict):
        props = schema.get("properties", {})
        if any(name not in value for name in schema.get("required", [])):
            return False
        if schema.get("additionalProperties") is False and set(value) - set(props):
            return False
        return all(valid(props[k], v, root) for k, v in value.items() if k in props)
    return True


def sample(schema: dict[str, Any], root: dict[str, Any]) -> Any:  # noqa: PLR0911
    """The smallest value that satisfies ``schema`` (required fields only)."""
    if "$ref" in schema:
        target: Any = root
        for part in schema["$ref"].removeprefix("#/").split("/"):
            target = target[part]
        return sample(target, root)
    for key in ("anyOf", "oneOf"):
        if key in schema:
            return sample(schema[key][0], root)
    if "enum" in schema:
        return schema["enum"][0]
    if "const" in schema:
        return schema["const"]
    kind = schema.get("type")
    kind = kind[0] if isinstance(kind, list) else kind
    if kind == "object":
        props = schema.get("properties", {})
        return {name: sample(props[name], root) for name in schema.get("required", [])}
    if kind == "array":
        return []
    if kind == "integer":
        return int(schema.get("minimum", 0))
    if kind == "boolean":
        return False
    if kind == "null":
        return None
    assert "pattern" not in schema, f"add a sample for the pattern {schema['pattern']!r}"
    return "x"


def _doc(entry: Entry) -> dict[str, Any]:
    out: dict[str, Any] = json.loads(schemas.generated_files()[f"schemas/{entry.type}.json"])
    return out


@pytest.mark.parametrize("entry", ENTRIES, ids=IDS)
def test_minimal_payload_is_accepted_by_schema_and_registry(entry: Entry) -> None:
    doc = _doc(entry)
    payload = sample(doc, doc)
    assert valid(doc, payload, doc), f"{entry.type}: its own minimal payload fails the schema"
    default_registry().validate_payload(entry.type, payload)
    canonical_bytes(payload)  # canonical encoding accepts it: no floats


@pytest.mark.parametrize("entry", ENTRIES, ids=IDS)
def test_invalid_payloads_are_rejected(entry: Entry) -> None:
    doc = _doc(entry)
    assert not valid(doc, "not an object", doc)
    assert not valid(doc, [], doc)
    assert not valid(doc, None, doc)
    good = sample(doc, doc)
    for name in doc.get("required", []):
        missing = {k: v for k, v in good.items() if k != name}
        assert not valid(doc, missing, doc), f"{entry.type}: missing {name!r} was accepted"


def test_a_float_is_rejected_everywhere_an_integer_is_required() -> None:
    checked = 0
    for entry in ENTRIES:
        doc = _doc(entry)
        good = sample(doc, doc)
        for name, prop in doc.get("properties", {}).items():
            if prop.get("type") != "integer" or name not in good:
                continue
            checked += 1
            assert not valid(doc, {**good, name: 1.5}, doc), f"{entry.type}.{name} accepted a float"
            with pytest.raises(FloatNotAllowedError):
                canonical_bytes({**good, name: 1.5})
    assert checked > 0


@pytest.mark.parametrize("entry", ENTRIES, ids=IDS)
def test_consumers_tolerate_and_preserve_unknown_fields(entry: Entry) -> None:
    """A newer writer's extra field neither fails validation nor is dropped on read (PRD 16 §2)."""
    doc = _doc(entry)
    payload = {**sample(doc, doc), "from_a_newer_writer": {"k": 1}}
    if entry.type in CLOSED:
        assert not valid(doc, payload, doc)
        return
    assert valid(doc, payload, doc)
    default_registry().validate_payload(entry.type, payload)
    if entry.model is not None:
        kept = entry.model.model_validate(payload).model_dump(by_alias=True)
        assert kept["from_a_newer_writer"] == {"k": 1}


def test_closed_schemas_are_exactly_the_listed_ones() -> None:
    closed = {e.type for e in ENTRIES if _doc(e).get("additionalProperties") is False}
    assert closed == set(CLOSED)


def test_the_validator_rejects_what_it_should() -> None:
    """The suite's own validator, so a lax validator cannot make the suite pass vacuously."""
    root: dict[str, Any] = {"$defs": {"D": {"type": "integer", "minimum": 2}}}
    ref = {"$ref": "#/$defs/D"}
    assert valid(ref, 2, root)
    assert not valid(ref, 1, root)
    assert not valid(ref, True, root)
    assert not valid({"enum": ["a"]}, "b", root)
    assert not valid({"const": 1}, 2, root)
    assert not valid({"type": "string", "pattern": "^a"}, "b", root)
    assert not valid({"type": "array", "items": {"type": "integer"}}, ["x"], root)
    assert not valid({"oneOf": [{"type": "integer"}, {"type": "number"}]}, 1, root)
    assert not valid({"type": "object", "additionalProperties": False, "properties": {}}, {"a": 1}, root)
    assert valid({"type": "number"}, 1.5, root)
    assert valid({"type": ["null", "string"]}, None, root)


def test_the_sampler_covers_every_shape() -> None:
    root: dict[str, Any] = {"$defs": {"D": {"type": "boolean"}}}
    assert sample({"$ref": "#/$defs/D"}, root) is False
    assert sample({"anyOf": [{"type": "null"}]}, root) is None
    assert sample({"enum": ["a", "b"]}, root) == "a"
    assert sample({"const": 7}, root) == 7
    assert sample({"type": "array"}, root) == []
    assert sample({"type": ["integer", "null"], "minimum": 3}, root) == 3
    assert sample({"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"]}, root) == {
        "a": "x"
    }
