"""Published event schemas and the generated reference (1.16, RE-30, PRD 24 §1)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from agentgovern import schemas
from agentgovern.record.events.registry import TYPE_RE, default_registry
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


def _doc(name: str) -> dict[str, Any]:
    out: dict[str, Any] = json.loads(schemas.generated_files()[f"schemas/{name}.json"])
    return out


def test_envelope_schema_matches_the_envelope_module() -> None:
    doc = _doc("agentgovern.event.v2")
    assert doc["$id"] == "agentgovern.event.v2"
    assert set(doc["required"]) == set(envelope.REQUIRED_FIELDS)
    assert envelope.DIGEST_RE.pattern == r"\A" + doc["properties"]["hash"]["pattern"][1:-1] + r"\Z"


def test_envelope_v2_differs_from_v1_only_in_id_and_patterns() -> None:
    """M1-CR-EVT-03: stored records are the same; only the published regex dialect changed."""

    def strip(node: Any) -> Any:
        if isinstance(node, dict):
            return {k: strip(v) for k, v in node.items() if k not in ("pattern", "$id")}
        return [strip(v) for v in node] if isinstance(node, list) else node

    assert strip(_doc("agentgovern.event.v1")) == strip(_doc("agentgovern.event.v2"))


@pytest.mark.parametrize(
    ("field", "regex", "good", "bad"),
    [
        ("type", TYPE_RE, "agentgovern.a.b-c.v12", "agentgovern.a.v0"),
        ("ts", envelope.TS_RE, "2026-11-30T12:00:00.000001Z", "2026-11-30T12:00:00Z"),
        ("payload_digest", envelope.DIGEST_RE, "sha256:" + "a" * 64, "sha256:" + "a" * 63),
        ("prev_hash", envelope.DIGEST_RE, envelope.GENESIS_PREV, "x" + envelope.GENESIS_PREV),
        ("hash", envelope.DIGEST_RE, "sha256:" + "0" * 64, "sha256:" + "0" * 64 + "x"),
    ],
)
def test_envelope_v2_patterns_agree_with_the_writer(
    field: str, regex: re.Pattern[str], good: str, bad: str
) -> None:
    pattern = _doc("agentgovern.event.v2")["properties"][field]["pattern"]
    assert pattern[0] + pattern[-1] == "^$"
    for value, expected in ((good, True), (bad, False)):
        assert bool(regex.match(value)) is expected
        assert bool(re.search(pattern, value)) is expected


#: Shipped with Python-only anchors, immutable, and replaced by a later version.
SUPERSEDED = {"agentgovern.event.v1": "agentgovern.event.v2"}

#: Syntax Python accepts that ECMA-262 (JSON Schema ``pattern``) rejects or reads differently.
PYTHON_ONLY = re.compile(
    r"(?<!\\)(?:\\\\)*\\[AZ]"  # \A, \Z
    r"|\(\?P"  # named groups and back-references
    r"|\(\?[aiLmsux-]+[):]"  # inline flags
    r"|\(\?[#>(]"  # comments, atomic groups, conditionals
    r"|(?<!\\)[*+?}]\+"  # possessive quantifiers
)


def _patterns(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "pattern" and isinstance(value, str):
                yield value
            elif key == "patternProperties":
                yield from value
            yield from _patterns(value)
    elif isinstance(node, list):
        for value in node:
            yield from _patterns(value)


def _published_patterns() -> list[tuple[str, str]]:
    return [
        (path.stem, pattern)
        for path in sorted((ROOT / "schemas").glob("*.json"))
        if path.stem not in SUPERSEDED
        for pattern in _patterns(json.loads(path.read_text(encoding="utf-8")))
    ]


@pytest.mark.parametrize("bad", [r"\Aa", r"a\Z", "(?P<n>a)", "(?i)a", "a++", "(?>a)"])
def test_the_python_only_check_catches(bad: str) -> None:
    assert PYTHON_ONLY.search(bad)


def test_no_published_pattern_uses_python_only_syntax() -> None:
    assert _published_patterns()
    assert [(n, p) for n, p in _published_patterns() if PYTHON_ONLY.search(p)] == []
    for old, new in SUPERSEDED.items():
        assert (ROOT / "schemas" / f"{new}.json").is_file()
        changelog = (ROOT / "schemas" / f"CHANGELOG.{old}.md").read_text(encoding="utf-8")
        assert f"Superseded by {new}" in changelog


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node for an ECMA-262 regex engine")
def test_every_published_pattern_compiles_as_ecma_262() -> None:
    script = (
        "for (const [n, p] of JSON.parse(require('fs').readFileSync(0, 'utf8'))) "
        "{ try { new RegExp(p, 'u') } catch (e) { console.log(n + ' ' + p) } }"
    )
    done = subprocess.run(
        ["node", "-e", script],  # noqa: S607
        input=json.dumps(_published_patterns()),
        capture_output=True,
        text=True,
        check=True,
    )
    assert done.stdout == ""


def test_events_reference_lists_every_type() -> None:
    text = schemas.generated_files()["docs/reference/events.md"]
    for entry in default_registry().entries():
        assert f"`{entry.type}`" in text


def test_write_schemas(tmp_path: Path) -> None:
    schemas.write_schemas(tmp_path)
    for rel, text in schemas.generated_files().items():
        assert (tmp_path / rel).read_text(encoding="utf-8") == text


@pytest.mark.parametrize("source", [r"^a$", r"\A(?:a)\Z", r"\Aa\Ab\Z"])
def test_a_regex_without_an_ecma_translation_is_refused(source: str) -> None:
    with pytest.raises(ValueError, match=r"ECMA|expected"):
        schemas._ecma(re.compile(source))
