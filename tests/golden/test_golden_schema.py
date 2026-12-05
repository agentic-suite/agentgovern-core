"""The committed ``agentgovern.golden.v1`` JSON Schema (design/decide.md §17.1, Q23).

The schema is generated from the format models in :mod:`agentgovern.testing.golden` by ``make
generate``, committed under ``schemas/`` with a changelog, and guarded by the schema stewardship check
like every other published schema.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agentgovern import schemas
from agentgovern.testing.golden import FORMAT, GoldenFile

pytestmark = pytest.mark.req("BX-15")

ROOT = Path(__file__).resolve().parents[2]
REL = f"schemas/{FORMAT}.json"


def _schema() -> dict[str, Any]:
    doc: dict[str, Any] = json.loads(schemas.generated_files()[REL])
    return doc


def test_the_golden_schema_is_generated_and_committed() -> None:
    assert (ROOT / REL).read_text(encoding="utf-8") == schemas.generated_files()[REL], "run make generate"
    changelog = (ROOT / "schemas" / f"CHANGELOG.{FORMAT}.md").read_text(encoding="utf-8")
    assert "## v1 - 0.1.0" in changelog


def test_the_schema_is_the_format_models() -> None:
    doc = _schema()
    assert doc["$id"] == FORMAT
    assert doc["$schema"].endswith("2020-12/schema")
    assert {k: v for k, v in doc.items() if k not in ("$id", "$schema")} == GoldenFile.model_json_schema()


def test_the_schema_says_what_a_file_must_hold() -> None:
    doc = _schema()
    assert sorted(doc["required"]) == ["cases", "format"]
    assert doc["properties"]["format"]["const"] == FORMAT
    assert doc["properties"]["cases"]["minItems"] == 1
    defs = doc["$defs"]
    assert all(defs[name]["additionalProperties"] is False for name in defs if name.startswith("Golden"))
    assert sorted(defs["GoldenExpect"]["required"]) == ["matched_rule", "outcome", "reason_code"]
    assert sorted(defs["GoldenCase"]["required"]) == ["call", "name"]  # expect is written by record_golden
    assert defs["GoldenCall"]["required"] == ["tool"]
