"""Authorization source taxonomy and derivation fixtures (1.18, RE-33, journey J11)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from agentgovern.record.events import authz
from agentgovern.record.events.authz import Authorization, Evidence, derive_authorization

pytestmark = pytest.mark.req("RE-33", "J11")

VECTORS = Path(__file__).resolve().parent.parent / "schemas" / "vectors" / "authz" / "derivation.json"


def test_value_set_is_exactly_re33() -> None:
    assert authz.SOURCES == (
        "human-once",
        "human-remembered",
        "rule",
        "classifier",
        "hook",
        "bypass",
        "not-required",
        "denied",
        "unknown",
    )
    assert authz.TAXONOMY == 1
    assert authz.DENIED_BY == ("policy", "human", "classifier", "stop", "system")
    assert "manifest" not in authz.SOURCES  # DE-83 adds it in 0.1.1 (Q25)


def _vectors() -> list[dict[str, Any]]:
    doc = json.loads(VECTORS.read_text(encoding="utf-8"))
    assert doc["taxonomy"] == 1
    return list(doc["cases"])


def test_every_source_has_a_fixture() -> None:
    assert {c["expected"]["source"] for c in _vectors()} >= set(authz.SOURCES)


@pytest.mark.parametrize("case", _vectors(), ids=lambda c: str(c["name"]))
def test_derivation_fixture(case: dict[str, Any]) -> None:
    got = derive_authorization(Evidence(**case["evidence"]))
    assert got.model_dump(exclude_none=True) == case["expected"]


def test_classifier_approval_is_never_human() -> None:
    for extra in ({}, {"approval_request_id": "ask_1"}, {"grant_id": "g_1"}):
        got = derive_authorization(Evidence(approver="classifier", **extra))
        assert got.source == "classifier"
        assert not got.source.startswith("human")


def test_nothing_is_inferred_from_outcome_ok() -> None:
    assert derive_authorization(Evidence()).source == "unknown"
    for field in ("outcome", "outcome_ok", "status"):
        with pytest.raises(ValidationError):
            Evidence(**{field: "ok"})


def test_human_claim_without_an_id_is_unknown() -> None:
    assert derive_authorization(Evidence(approver="human")).source == "unknown"


def test_conflicting_evidence_is_unknown_but_denial_wins() -> None:
    both = Evidence(approver="classifier", rule_effect="allow")
    assert derive_authorization(both).source == "unknown"
    denied = Evidence(approver="human", approval_request_id="a", denied_by="policy")
    assert derive_authorization(denied) == Authorization(source="denied", by="policy")


def test_rule_that_asks_is_not_authorization() -> None:
    assert derive_authorization(Evidence(rule_effect="ask")).source == "unknown"
    got = derive_authorization(Evidence(rule_effect="ask", approver="human", approval_request_id="a"))
    assert got.source == "human-once"


def test_denial_without_a_known_denier_is_unknown() -> None:
    assert derive_authorization(Evidence(denied_by="nobody")).source == "unknown"


def test_authorization_model_validation() -> None:
    assert Authorization(source="unknown").taxonomy == 1
    bad_cases: list[dict[str, Any]] = [
        {"source": "bogus"},
        {"source": "denied"},
        {"source": "denied", "by": "robot"},
        {"source": "rule", "by": "policy"},
        {"source": "human-once"},
        {"source": "human-remembered"},
        {"source": "rule", "request_id": "a"},
        {"source": "human-once", "request_id": "a", "grant_id": "g"},
    ]
    for bad in bad_cases:
        with pytest.raises(ValidationError):
            Authorization(**bad)


def test_later_taxonomy_is_readable() -> None:
    got = Authorization.model_validate({"source": "manifest", "taxonomy": 2, "manifest_id": "m"})
    assert got.source == "manifest"
    assert got.taxonomy == 2


def test_schema_fragment_lists_the_sources() -> None:
    schema = authz.authorization_schema()
    assert schema["properties"]["source"]["enum"] == list(authz.SOURCES)
    assert schema["required"] == ["source"]
