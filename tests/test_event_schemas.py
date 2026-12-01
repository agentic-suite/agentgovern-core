"""Published event schemas and the generated reference (1.16, RE-30, PRD 24 §1)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentgovern import schemas
from agentgovern.record.events.registry import default_registry
from agentgovern.record.ledger import envelope

pytestmark = pytest.mark.req("RE-30", "RE-31", "RE-32")

ROOT = Path(__file__).resolve().parent.parent


def test_every_registered_type_has_a_schema_file() -> None:
    files = schemas.generated_files()
    for entry in default_registry().entries():
        doc = json.loads(files[f"schemas/{entry.type}.json"])
        assert doc["$id"] == entry.type
        assert doc["$schema"].endswith("2020-12/schema")
        assert doc["x-agentgovern"] == {"ctx_nullable": entry.ctx_nullable, "since": entry.since}


def test_committed_generated_files_are_up_to_date() -> None:
    for rel, text in schemas.generated_files().items():
        assert (ROOT / rel).read_text(encoding="utf-8") == text, f"{rel} is stale: run `make generate`"


def test_no_stray_schema_files() -> None:
    on_disk = {f"schemas/{p.name}" for p in (ROOT / "schemas").glob("*.json")}
    assert on_disk == {k for k in schemas.generated_files() if k.startswith("schemas/")}


def test_envelope_schema_matches_the_envelope_module() -> None:
    doc = json.loads(schemas.generated_files()["schemas/agentgovern.event.v1.json"])
    assert doc["$id"] == envelope.SCHEMA
    assert set(doc["required"]) == set(envelope.REQUIRED_FIELDS)
    assert doc["properties"]["hash"]["pattern"] == envelope.DIGEST_RE.pattern
    assert doc["properties"]["ts"]["pattern"] == envelope.TS_RE.pattern


def test_events_reference_lists_every_type() -> None:
    text = schemas.generated_files()["docs/reference/events.md"]
    for entry in default_registry().entries():
        assert f"`{entry.type}`" in text


def test_write_schemas(tmp_path: Path) -> None:
    schemas.write_schemas(tmp_path)
    for rel, text in schemas.generated_files().items():
        assert (tmp_path / rel).read_text(encoding="utf-8") == text
