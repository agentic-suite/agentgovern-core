"""6.9 Resolution contract: ``resolution/1.0`` and the one terminal-state table (AP-6, AP-7; design §6).

Acceptance: expiry returns `human_approval_timeout`, `retryable=false` and a hint; cancel returns `cancelled`;
an unknown `answered_by` is null, not blank.
"""

from __future__ import annotations

from typing import Any

import pytest

from agentgovern.approve import contract
from agentgovern.approve.contract import (
    RESOLUTION_SCHEMA,
    TERMINAL_STATUSES,
    ApprovalRecord,
    Resolution,
    exit_code_of,
    resolution_for,
    validate_request,
)
from agentgovern.decide.refusal import RETRYABLE
from agentgovern.errors import REASON_CODES, ExitCode
from agentgovern.sdk import ApprovalResolution
from tests.approve.support import IDENTITY, good_request

pytestmark = pytest.mark.req("AP-6", "AP-7")

NOW = "2030-01-01T00:03:00+00:00"
REQ = "req_0123456789abcdef"


def make(status: str, **kw: Any) -> Resolution:
    base: dict[str, Any] = {"request_id": REQ, "action_identity": IDENTITY}
    if status in TERMINAL_STATUSES:
        base["decided_at"] = NOW
    base.update(kw)
    return resolution_for(status, **base)  # type: ignore[arg-type]


def any_status(status: str) -> Resolution:
    """One resolution for each of the seven statuses, as a read of the store would give it."""
    if status in TERMINAL_STATUSES:
        return make(status)
    if status == "unknown":
        return resolution_for("unknown", request_id=None, action_identity=None)
    return resolution_for("pending", request_id=REQ, action_identity=IDENTITY)


ALL_STATUSES = (*TERMINAL_STATUSES, "pending", "unknown")

# §6.2, row for row: status, outcome, reason code, exit (PRD 19 §2)
TABLE = [
    ("approved", "allow", "allow_approved", ExitCode.OK),
    ("denied", "deny", "deny_denied", ExitCode.DENIED),
    ("expired", "deny", "human_approval_timeout", ExitCode.DENIED),
    ("cancelled", "deny", "request_cancelled", ExitCode.DENIED),
    ("flood_denied", "deny", "flood_throttled", ExitCode.DENIED),
]


@pytest.mark.parametrize(("status", "outcome", "code", "exit_code"), TABLE)
def test_the_terminal_state_table(status: str, outcome: str, code: str, exit_code: ExitCode) -> None:
    got = make(status)
    assert (got.status, got.outcome, got.reason_code) == (status, outcome, code)
    assert exit_code_of(got) is exit_code
    assert got.schema_ == RESOLUTION_SCHEMA == "resolution/1.0"
    assert got.request_id == REQ
    assert got.action_identity == IDENTITY
    assert got.decided_at == NOW


def test_only_approved_is_an_allow() -> None:
    assert [make(s).outcome for s in TERMINAL_STATUSES if make(s).outcome == "allow"] == ["allow"]
    assert make("approved").outcome == "allow"


def test_expiry_is_a_deny_with_a_hint_and_not_retryable() -> None:
    got = make("expired")
    assert (got.outcome, got.reason_code, got.retryable) == ("deny", "human_approval_timeout", False)
    assert got.rescope_hint
    assert got.rescope_hint.endswith(".")
    assert got.answered_by is None


def test_cancellation_is_cancelled_never_an_orphan() -> None:
    got = make("cancelled")
    assert (got.status, got.outcome, got.reason_code, got.retryable) == (
        "cancelled",
        "deny",
        "request_cancelled",
        False,
    )
    assert got.answered_by is None


def test_a_crash_between_decided_and_recorded_is_a_deny_with_its_own_code() -> None:
    got = make("denied", crash_recovered=True)
    assert (got.status, got.outcome, got.reason_code, got.retryable) == (
        "denied",
        "deny",
        "crash_recovered",
        False,
    )
    assert got.answered_by is None
    assert exit_code_of(got) is ExitCode.DENIED
    with pytest.raises(ValueError, match="answered_by"):
        make("denied", crash_recovered=True, answered_by="alice")


def test_every_row_is_not_retryable_because_no_approve_code_is_in_the_decide_table() -> None:
    codes = {code for _, _, code, _ in TABLE} | {
        "crash_recovered",
        "deny_request_pending",
        "deny_request_unknown",
    }
    assert codes.isdisjoint(RETRYABLE)
    for status, *_ in TABLE:
        assert make(status).retryable is False


def test_retryable_comes_from_the_decide_table_not_from_a_copy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(contract, "RETRYABLE", frozenset({"human_approval_timeout"}))
    assert make("expired").retryable is True
    assert make("denied").retryable is False


# ---------------------------------------------------------------- who answered (I3)


def test_answered_by_is_the_principal_or_null_never_made_up() -> None:
    assert make("approved", answered_by="alice").answered_by == "alice"
    assert make("denied", answered_by="bob").answered_by == "bob"
    assert make("approved").answered_by is None
    for status in ("expired", "cancelled", "flood_denied"):
        assert make(status).answered_by is None
        with pytest.raises(ValueError, match="answered_by"):
            make(status, answered_by="alice")


@pytest.mark.parametrize("blank", ["", "   ", "\n"])
def test_a_blank_principal_is_refused(blank: str) -> None:
    with pytest.raises(ValueError, match="answered_by"):
        make("approved", answered_by=blank)


# ---------------------------------------------------------------- reads of a request that is not resolved


def test_a_status_read_of_a_pending_request_is_human_approval_required_exit_5() -> None:
    got = resolution_for("pending", request_id=REQ, action_identity=IDENTITY, read="status")
    assert (got.status, got.outcome, got.reason_code) == ("pending", "deny", "human_approval_required")
    assert exit_code_of(got) is ExitCode.PENDING
    assert got.decided_at is None
    assert got.answered_by is None
    assert got.retryable is False


def test_an_enforcer_read_of_a_pending_request_is_a_deny() -> None:
    got = resolution_for("pending", request_id=REQ, action_identity=IDENTITY)
    assert (got.status, got.outcome, got.reason_code) == ("pending", "deny", "deny_request_pending")
    assert exit_code_of(got) is ExitCode.DENIED
    assert got.rescope_hint
    assert "agentgovern pending" in got.rescope_hint  # Q5: tell the model to stop and ask the user


def test_an_unknown_request_is_a_deny_and_the_id_is_not_echoed() -> None:
    for read in ("enforcer", "status"):
        got = resolution_for("unknown", request_id=None, action_identity=None, read=read)
        assert (got.status, got.outcome, got.reason_code) == ("unknown", "deny", "deny_request_unknown")
        assert (got.request_id, got.action_identity, got.answered_by, got.decided_at) == (None,) * 4
    with pytest.raises(ValueError, match="request_id"):
        resolution_for("unknown", request_id="not an id with <text>", action_identity=None)


def test_every_status_that_is_not_approved_is_a_deny_to_the_enforcer() -> None:
    for status in ALL_STATUSES:
        assert (any_status(status).outcome == "allow") == (status == "approved")


# ---------------------------------------------------------------- the words


def test_explanation_and_hint_are_fixed_sentences_with_no_argument_text() -> None:
    cases = [any_status(s) for s in ALL_STATUSES]
    cases += [
        make("denied", crash_recovered=True),
        resolution_for("pending", request_id=REQ, action_identity=IDENTITY, read="status"),
    ]
    for got in cases:
        for text in (got.explanation, got.rescope_hint):
            if text is None:
                continue
            assert text.endswith(".")
            assert "{" not in text
            assert "\n" not in text
            assert REQ not in text
            assert IDENTITY not in text
    assert make("approved").rescope_hint is None


def test_the_explanation_is_the_same_whoever_the_request_belongs_to() -> None:
    one = make("expired", request_id="req_aaaaaaaaaaaaaaaa")
    two = make("expired", request_id="req_bbbbbbbbbbbbbbbb", action_identity="sha256:" + "01" * 32)
    assert (one.explanation, one.rescope_hint) == (two.explanation, two.rescope_hint)


# ---------------------------------------------------------------- the model rejects an inconsistent document


def body(**over: Any) -> dict[str, Any]:
    return {**make("expired").model_dump(), **over}


@pytest.mark.parametrize(
    ("patch", "field"),
    [
        ({"outcome": "allow"}, "outcome"),
        ({"status": "approved"}, "status"),
        ({"reason_code": "allow_approved"}, "reason_code"),
        ({"reason_code": "not_registered"}, "reason_code"),
        ({"retryable": True}, "retryable"),
        ({"decided_at": None}, "decided_at"),
        ({"decided_at": "2030-01-01T00:03:00"}, "decided_at"),
        ({"answered_by": "alice"}, "answered_by"),
        ({"action_identity": None}, "action_identity"),
        ({"action_identity": "sha256:short"}, "action_identity"),
        ({"request_id": "req_short"}, "request_id"),
        ({"status": "orphaned"}, "status"),
        ({"schema": "resolution/2.0"}, "schema"),
    ],
)
def test_an_inconsistent_resolution_is_refused(patch: dict[str, Any], field: str) -> None:
    with pytest.raises(ValueError, match=field):
        Resolution(**body(**patch))


def test_a_pending_resolution_has_no_decision_time_and_a_terminal_one_has() -> None:
    with pytest.raises(ValueError, match="decided_at"):
        Resolution(
            **{
                **resolution_for("pending", request_id=REQ, action_identity=IDENTITY).model_dump(),
                "decided_at": NOW,
            }
        )


def test_it_round_trips_and_keeps_fields_from_a_later_version() -> None:
    got = make("approved", answered_by="alice")
    again = Resolution.model_validate_json(got.model_dump_json())
    assert again == got
    doc = got.model_dump()
    doc["from_the_future"] = 1
    assert Resolution.model_validate(doc).model_dump()["from_the_future"] == 1


def test_the_sdk_resolution_stays_readable_because_its_fields_are_a_subset() -> None:
    for status in TERMINAL_STATUSES:
        got = make(status)
        sdk = ApprovalResolution.model_validate(got.model_dump(mode="json"))
        assert (sdk.outcome, sdk.reason_code) == (got.outcome, got.reason_code)
    assert set(ApprovalResolution.model_fields) <= set(Resolution.model_fields)


def test_every_code_in_the_table_is_registered_and_its_exit_follows_prd_19() -> None:
    for status in ALL_STATUSES:
        got = any_status(status)
        assert got.reason_code in REASON_CODES
        assert exit_code_of(got) is REASON_CODES[got.reason_code].exit


# ---------------------------------------------------------------- the stored record carries it (§5.2)


def record(**over: Any) -> dict[str, Any]:
    got = validate_request(good_request())
    base: dict[str, Any] = {
        **got.request.model_dump(exclude={"schema_"}),
        "request_id": REQ,
        "state": "pending",
        "trust": {k: v.value for k, v in got.trust.items()},
        "created_at": "2030-01-01T00:00:00+00:00",
        "session_id": "s1",
        "run_id": got.request.ctx.run_id,
        "graph_version": 1,
    }
    base.update(over)
    return base


def test_the_record_holds_its_resolution_document() -> None:
    res = make("expired")
    rec = ApprovalRecord(**record(state="expired", decided_at=NOW, resolution=res.model_dump()))
    assert rec.resolution == res
    assert ApprovalRecord.model_validate_json(rec.model_dump_json()).resolution == res


@pytest.mark.parametrize(
    ("patch", "field"),
    [
        ({"state": "pending", "resolution": make("expired").model_dump()}, "resolution"),
        ({"state": "denied", "resolution": make("expired").model_dump()}, "resolution"),
        (
            {
                "state": "expired",
                "resolution": make("expired", request_id="req_ffffffffffffffff").model_dump(),
            },
            "request_id",
        ),
        (
            {
                "state": "expired",
                "resolution": make("expired", action_identity="sha256:" + "01" * 32).model_dump(),
            },
            "action_identity",
        ),
    ],
)
def test_a_record_and_its_resolution_must_agree(patch: dict[str, Any], field: str) -> None:
    with pytest.raises(ValueError, match=field):
        ApprovalRecord(**record(**patch))
