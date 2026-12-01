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

VECTORS = Path(__file__).resolve().parent.parent / "schemas" / "vectors" / "authz"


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
    cases: list[dict[str, Any]] = []
    for path in sorted(VECTORS.glob("*.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        assert doc["taxonomy"] == 1
        cases.extend(doc["cases"])
    return cases


def test_every_source_has_a_fixture() -> None:
    assert {c["expected"]["source"] for c in _vectors()} >= set(authz.SOURCES)


@pytest.mark.parametrize("case", _vectors(), ids=lambda c: str(c["name"]))
def test_derivation_fixture(case: dict[str, Any]) -> None:
    got = derive_authorization(Evidence.model_validate(case["evidence"]))
    assert got.model_dump(exclude_none=True) == case["expected"]


def test_classifier_approval_is_never_human() -> None:
    for extra in ({}, {"approval_request_id": "ask_1"}, {"grant_id": "g_1"}):
        got = derive_authorization(Evidence.model_validate({"approver": "classifier", **extra}))
        assert got.source == "classifier"
        assert not got.source.startswith("human")


def test_nothing_is_inferred_from_outcome_ok() -> None:
    assert derive_authorization(Evidence()).source == "unknown"
    for field in ("outcome", "outcome_ok", "status"):
        unknown: dict[str, Any] = {field: "ok"}
        with pytest.raises(ValidationError):
            Evidence(**unknown)  # construction, not model_validate: readers tolerate unknown fields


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


@pytest.mark.parametrize("field", ["approval_request_id", "grant_id"])
def test_an_empty_id_is_not_evidence(field: str) -> None:
    """M1-CR-EVT-11."""
    with pytest.raises(ValidationError):
        Evidence.model_validate({"approver": "human", field: ""})


@pytest.mark.parametrize(
    "bad",
    [{"source": "human-once", "request_id": ""}, {"source": "human-remembered", "grant_id": ""}],
)
def test_an_authorization_with_an_empty_id_is_refused(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Authorization(**bad)


@pytest.mark.parametrize("approver", [None, "classifier"])
def test_a_human_denial_needs_human_evidence(approver: Any) -> None:
    """M1-CR-EVT-12."""
    got = derive_authorization(Evidence(denied_by="human", approver=approver))
    assert got == Authorization(source="unknown")


@pytest.mark.parametrize(
    "bad",
    [
        {"hook_allowed": "yes"},
        {"bypass_mode": 1},
        {"not_required": "false"},
        {"approval_request_id": 7},
        {"grant_id": b"g"},
    ],
)
def test_evidence_types_are_not_coerced(bad: dict[str, Any]) -> None:
    """M1-CR-EVT-13: ``"yes"`` is not an observed hook answer."""
    with pytest.raises(ValidationError):
        Evidence(**bad)


def test_schema_fragment_refuses_empty_ids() -> None:
    properties = authz.authorization_schema()["properties"]
    assert properties["request_id"]["minLength"] == 1
    assert properties["grant_id"]["minLength"] == 1
