"""Approval events M6 adds (design/approve.md §20.2, Q19): answer-rejected, late-answer, job-lost and the
typed v2 payloads.

Q19 typing: the `approval.*.v1` schemas are shipped (committed on origin/feat-v0.1.0, the base of
`scripts/check_schema_changes.py`), so they stay open and empty (option (b)); the typed payloads are `v2`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agentgovern.record.events.registry import EventValidationError, default_registry, resolve

pytestmark = pytest.mark.req("AP-8", "AP-21", "AP-23", "AP-95")

ROOT = Path(__file__).resolve().parents[2]
NEW_V1 = ("approval.answer-rejected", "approval.late-answer", "approval.job-lost")
TYPED_V2 = ("approval.warned", "approval.escalated", "approval.flood")


def t(event: str, version: int = 1) -> str:
    return f"agentgovern.{event}.v{version}"


def check(event: str, payload: dict[str, Any], version: int = 1) -> None:
    default_registry().validate_payload(t(event, version), payload)


@pytest.mark.parametrize("event", NEW_V1)
def test_the_new_events_are_registered_for_0_1_0(event: str) -> None:
    entry = resolve(t(event))
    assert entry.since == "0.1.0"
    assert entry.schema["$id"] == t(event)
    assert (ROOT / "schemas" / f"{t(event)}.json").is_file()
    assert (ROOT / "schemas" / f"CHANGELOG.{t(event)}.md").is_file()


def test_ctx_rules_follow_what_the_writer_can_know() -> None:
    """A failed answer or a lost job may have no run to point at; a late answer is about a known request."""
    assert resolve(t("approval.answer-rejected")).ctx_nullable
    assert resolve(t("approval.job-lost")).ctx_nullable
    assert not resolve(t("approval.late-answer")).ctx_nullable


# ---------------------------------------------------------------- answer-rejected (§12.3)


def test_an_answer_rejection_records_the_step_the_cause_and_no_secret() -> None:
    check(
        "approval.answer-rejected",
        {
            "step": 2,
            "cause": "used_claim",
            "request_id": "req_0123456789abcdef",
            "claim_id": "cl_0123456789ab",
            "channel": "terminal",
            "principal": "alice",
        },
    )
    check("approval.answer-rejected", {"step": 1, "cause": "bad_signature"})  # nothing else is known yet
    assert not {"secret", "claim_secret"} & set(resolve(t("approval.answer-rejected")).schema["properties"])


@pytest.mark.parametrize(
    "payload",
    [
        {"cause": "used_claim"},
        {"step": 2},
        {"step": 0, "cause": "used_claim"},
        {"step": 7, "cause": "used_claim"},
        {"step": "two", "cause": "used_claim"},
    ],
)
def test_a_bad_answer_rejection_is_refused(payload: dict[str, Any]) -> None:
    with pytest.raises(EventValidationError):
        check("approval.answer-rejected", payload)


# ---------------------------------------------------------------- late-answer (§12.4)


def test_a_late_answer_says_who_won_and_when() -> None:
    check(
        "approval.late-answer",
        {
            "request_id": "req_0123456789abcdef",
            "state": "approved",
            "winner": "alice",
            "decided_at": "2030-01-01T00:02:00+00:00",
            "principal": "bob",
            "channel": "terminal",
            "claim_id": "cl_0123456789ab",
        },
    )
    check(
        "approval.late-answer",
        {"request_id": "req_0123456789abcdef", "state": "expired", "decided_at": "2030-01-01T00:05:00+00:00"},
    )


@pytest.mark.parametrize(
    "payload",
    [
        {"state": "approved", "decided_at": "2030-01-01T00:02:00+00:00"},
        {"request_id": "req_0123456789abcdef", "decided_at": "2030-01-01T00:02:00+00:00"},
        {"request_id": "req_0123456789abcdef", "state": "approved"},
    ],
)
def test_a_late_answer_needs_the_request_the_state_and_the_time(payload: dict[str, Any]) -> None:
    with pytest.raises(EventValidationError):
        check("approval.late-answer", payload)


# ---------------------------------------------------------------- job-lost (§17.3, AP-95)


def test_a_lost_job_names_its_kind_and_request() -> None:
    check("approval.job-lost", {"kind": "deliver", "request_id": "req_0123456789abcdef", "cause": "overflow"})
    check("approval.job-lost", {"kind": None, "request_id": None, "cause": "unreadable"})


@pytest.mark.parametrize(
    "payload",
    [{"cause": "vanished"}, {"kind": "deliver"}, {"kind": "mystery", "cause": "overflow"}],
)
def test_a_bad_job_loss_is_refused(payload: dict[str, Any]) -> None:
    with pytest.raises(EventValidationError):
        check("approval.job-lost", payload)


# ---------------------------------------------------------------- Q19 (b): v1 stays open, v2 is typed


def test_the_shipped_v1_approval_schemas_are_still_open_and_empty() -> None:
    for event in TYPED_V2:
        schema = json.loads((ROOT / "schemas" / f"{t(event)}.json").read_text(encoding="utf-8"))
        assert schema["properties"] == {}
        assert schema["additionalProperties"] is True
        check(event, {})  # any object still passes v1


@pytest.mark.parametrize("event", TYPED_V2)
def test_the_typed_payloads_are_v2(event: str) -> None:
    entry = resolve(t(event, 2))
    assert entry.since == "0.1.0"
    assert not entry.ctx_nullable
    changelog = (ROOT / "schemas" / f"CHANGELOG.{t(event, 2)}.md").read_text(encoding="utf-8")
    assert f"Supersedes {t(event)}" in changelog
    with pytest.raises(EventValidationError):
        check(event, {}, 2)


def test_warned_carries_the_recovery_marker() -> None:
    check("approval.warned", {"request_id": "req_0123456789abcdef"}, 2)
    check("approval.warned", {"request_id": "req_0123456789abcdef", "marker": "scheduler-recovered"}, 2)
    with pytest.raises(EventValidationError):
        check("approval.warned", {"request_id": "req_0123456789abcdef", "marker": "something-else"}, 2)


def test_escalated_carries_tiers_revoked_claims_roster_version_and_marker() -> None:
    body: dict[str, Any] = {
        "request_id": "req_0123456789abcdef",
        "from_tier": 1,
        "to_tier": 2,
        "revoked_claim_ids": ["cl_0123456789ab"],
        "roster_version": "sha256:" + "ab" * 32,
    }
    check("approval.escalated", body, 2)
    check("approval.escalated", {**body, "marker": "scheduler-recovered"}, 2)
    for patch in ({"from_tier": 0}, {"to_tier": "two"}, {"revoked_claim_ids": "cl_x"}):
        with pytest.raises(EventValidationError):
            check("approval.escalated", {**body, **patch}, 2)


def test_flood_carries_the_key_the_numbers_and_the_instant() -> None:
    body: dict[str, Any] = {
        "key": "agent:agent-a",
        "burst": 20,
        "per_minute": 10,
        "window_s": 30,
        "at": "2030-01-01T00:00:30+00:00",
    }
    check("approval.flood", body, 2)
    with pytest.raises(EventValidationError):
        check("approval.flood", {**body, "burst": 1.5}, 2)
    with pytest.raises(EventValidationError):
        check("approval.flood", {k: v for k, v in body.items() if k != "key"}, 2)


def test_no_event_payload_can_hold_a_float() -> None:
    for entry in default_registry().entries():
        if "approval" in entry.type:
            assert '"type": "number"' not in json.dumps(entry.schema)
