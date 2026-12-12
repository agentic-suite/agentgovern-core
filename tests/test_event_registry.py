"""Event registry (1.16, RE-30..RE-32; design/ledger.md §12.1)."""

from __future__ import annotations

import copy
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from pydantic import field_validator

from agentgovern.clock import FakeClock, TimeGuard
from agentgovern.errors import AgentgovernError, ExitCode
from agentgovern.record.events import registry as reg
from agentgovern.record.events.registry import (
    EventValidationError,
    Registry,
    SchemaPolicyError,
    default_registry,
    is_registered,
    resolve,
)
from agentgovern.record.ledger import envelope
from agentgovern.record.ledger.chain import verify_chain
from agentgovern.record.ledger.sink import MemorySink
from agentgovern.record.ledger.writer import Ledger

pytestmark = pytest.mark.req("RE-30", "RE-31", "RE-32")

RUN_CTX: dict[str, Any] = {
    "run_id": "01JAAAAAAAAAAAAAAAAAAAAAAA",
    "session_id": "s-1",
    "agent_id": "a-1",
    "harness": {"name": "raw"},
    "project": "/p",
}

RE31 = [
    "denied",
    "policy-fired",
    "secret-detected",
    "revoked",
    "halted",
    "drift-detected",
    "tool-surface-changed",
    "capability-changed",
    "agent-delegation",
    "config-changed",  # RE-31 `recorder-config-changed` and RE-32 `config-changed` are one type (Q3)
    "mode-transition",
    "sandbox-boundary",
]
RE32_DECISION = [
    "decision.evaluated",
    "approval.requested",
    "approval.delivered",
    "approval.delivery-failed",
    "approval.warned",
    "approval.escalated",
    "approval.decided",
    "approval.expired",
    "approval.cancelled",
    "approval.flood",
    "decision-rejected",
    "hold.placed",
    "hold.released",
    "ledger.tombstoned",
    "session.purged",
    "approval.claimed",
    "approval.assigned",
    "approval.handoff",
    "approval.needs-changes",
    "illegal-transition-rejected",
    "incident-mode-changed",
    "grant.issued",
    "grant.used",
    "grant.revoked",
    "grant.expired",
    "standing-rule-applied",
    "outcome-divergence",
    "systemic-coverage-failure",
    "attestation-exported",
    "selftest-completed",
    "writeback-failed",
]
RE32_LATER = [
    "credential.reference-resolved",
    "credential.issuance",
    "credential.issued",
    "credential.use",
    "credential.exchange-rejected",
    "credential.step-up-requested",
    "credential.step-up-granted",
    "credential.step-up-denied",
    "credential.evasion-detected",
    "credential.revoked",
    "credential.expired",
    "stop.raised",
    "stop.completed",
    "trigger.rejected",
]
RE13 = [
    "recorder-installed",
    "recorder-uninstalled",
    "config-changed",
    "privacy-mode-changed",
    "retention-changed",
    "export-configured",
    "coverage-window-open",
    "coverage-window-close",
]
LEDGER = [
    "ledger.genesis",
    "recording-gap",
    "hook-error",
    "store-access",
    "key.rotated",
    "ledger.tombstoned",
    "session.purged",
]


def _t(event: str) -> str:
    return f"agentgovern.{event}.v1"


# --- acceptance: an unregistered type is rejected -----------------------------------------------


def test_unregistered_type_is_rejected() -> None:
    with pytest.raises(AgentgovernError) as err:
        resolve("agentgovern.nonesuch.v1")
    assert err.value.reason == "event_type_unregistered"
    assert err.value.code == ExitCode.USAGE
    assert not is_registered("agentgovern.nonesuch.v1")


@pytest.mark.parametrize(
    "bad", ["", "nonesuch", "agentgovern.denied", "agentgovern.denied.v0", "other.denied.v1"]
)
def test_malformed_types_are_not_registered(bad: str) -> None:
    assert not is_registered(bad)
    with pytest.raises(AgentgovernError):
        resolve(bad)


def test_is_registered_non_string_is_false() -> None:
    assert not is_registered(None)  # type: ignore[arg-type]


def test_next_version_of_a_known_event_is_not_registered() -> None:
    assert is_registered("agentgovern.denied.v1")
    assert not is_registered("agentgovern.denied.v2")


# --- contents ------------------------------------------------------------------------------------


@pytest.mark.parametrize("event", sorted({*RE31, *RE32_DECISION, *RE32_LATER, *RE13, *LEDGER}))
def test_every_required_event_is_registered(event: str) -> None:
    entry = resolve(_t(event))
    assert entry.type == _t(event)
    assert entry.schema["$id"] == _t(event)


#: Intake events of 0.1.0-M2 (design/intake.md §21). ``hook-error.v2`` supersedes v1 for hook
#: failures with no reject (Q9); v1 stays the rejects record.
INTAKE_M2 = [
    "agentgovern.hook-error.v2",
    *(
        _t(e)
        for e in (
            "session.started", "session.ended", "subagent.started", "subagent.stopped",
            "run.started", "run.ended", "prompt.submitted", "tool.started", "tool.result",
            "usage", "step", "harness-event", "sampling-summary",
        )
    ),
]  # fmt: skip


@pytest.mark.parametrize("event", INTAKE_M2)
def test_every_intake_event_is_registered(event: str) -> None:
    assert resolve(event).schema["$id"] == event


#: Decide events of 0.1.0-M3 (design/decide.md §20, Q15); checked in detail in tests/decide.
DECIDE_M3 = [_t(e) for e in ("policy-loaded", "policy-load-failed", "policy-changed")]

#: Decide events of 0.1.0-M4 (design/decision-controls.md §8.1).
DECIDE_M4 = [_t(e) for e in ("policy-verified", "policy-refused")]

#: Approve events of 0.1.0-M6 (design/approve.md §20.2, Q19): three new types, and typed `v2` payloads next to
#: the shipped, empty `v1` ones. Checked in detail in tests/approve/test_events.py.
APPROVE_M6 = [
    *(_t(e) for e in ("approval.answer-rejected", "approval.late-answer", "approval.job-lost")),
    *(f"agentgovern.{e}.v2" for e in ("approval.warned", "approval.escalated", "approval.flood")),
    "agentgovern.approval.job-lost.v2",  # 0.1.0-M7 (7.14): every lost job is an event, AP-95
]


def test_registry_has_exactly_the_expected_types() -> None:
    want = {_t(e) for e in {*RE31, *RE32_DECISION, *RE32_LATER, *RE13, *LEDGER}} | set(INTAKE_M2)
    want |= set(DECIDE_M3) | set(DECIDE_M4) | set(APPROVE_M6)
    assert {e.type for e in default_registry().entries()} == want


def test_q3_names_match_the_chain_constants() -> None:
    for const in (
        envelope.GENESIS_TYPE,
        envelope.TOMBSTONED_TYPE,
        envelope.PURGED_TYPE,
        envelope.GAP_TYPE,
    ):
        assert is_registered(const)
    assert is_registered("agentgovern.hook-error.v1")
    assert is_registered("agentgovern.store-access.v1")
    assert is_registered("agentgovern.key.rotated.v1")
    assert not is_registered("agentgovern.recorder-config-changed.v1")


def test_since_marks_credential_stop_trigger_as_0_1_1() -> None:
    for event in RE32_LATER:
        assert resolve(_t(event)).since == "0.1.1"
    for event in [*RE31, *RE13, *LEDGER, "approval.decided", "decision.evaluated"]:
        assert resolve(_t(event)).since == "0.1.0"


def test_no_event_type_collides_with_a_shared_schema_id() -> None:
    shared = {
        "agentgovern.action.v1",
        "agentgovern.action.v2",
        "agentgovern.agent.v1",
        "agentgovern.context.v1",
    }
    shared |= {"agentgovern.decision.v1", "agentgovern.event.v1"}
    assert not shared & {e.type for e in default_registry().entries()}


def test_entries_are_sorted_and_parsed() -> None:
    entries = default_registry().entries()
    assert [e.type for e in entries] == sorted(e.type for e in entries)
    one = resolve("agentgovern.approval.decided.v1")
    assert (one.event, one.version) == ("approval.decided", 1)


# --- ctx opt-in (Q4) -----------------------------------------------------------------------------


def test_ctx_null_opt_in() -> None:
    for t in (
        envelope.GENESIS_TYPE,
        envelope.GAP_TYPE,
        "agentgovern.key.rotated.v1",
        "agentgovern.config-changed.v1",
    ):
        assert resolve(t).ctx_nullable
    assert not resolve("agentgovern.approval.decided.v1").ctx_nullable
    assert not resolve("agentgovern.denied.v1").ctx_nullable


def test_check_ctx_rules() -> None:
    r = default_registry()
    r.check_ctx(envelope.GAP_TYPE, None)
    r.check_ctx("agentgovern.denied.v1", RUN_CTX)
    with pytest.raises(EventValidationError):
        r.check_ctx("agentgovern.denied.v1", None)
    with pytest.raises(AgentgovernError):
        r.check_ctx("agentgovern.nonesuch.v1", None)


@pytest.mark.parametrize(
    "ctx",
    [
        [],
        "",
        0,
        False,
        "ctx",
        [("run_id", "x")],
        {},
        {"x": 1},
        {**RUN_CTX, "run_id": "not-a-ulid"},
        {k: v for k, v in RUN_CTX.items() if k != "agent_id"},
        {**RUN_CTX, "session_id": 7},
        {**RUN_CTX, "extra": 1.5},
    ],
)
@pytest.mark.parametrize("event_type", ["agentgovern.denied.v1", envelope.GAP_TYPE])
def test_ctx_that_is_not_a_run_context_is_refused(event_type: str, ctx: Any) -> None:
    """M1-CR-EVT-01/02: also for a type that may have ``ctx: null`` (null, or a RunContext)."""
    with pytest.raises(EventValidationError):
        default_registry().check_ctx(event_type, ctx)


def test_ctx_with_later_fields_is_accepted() -> None:
    default_registry().check_ctx("agentgovern.denied.v1", {**RUN_CTX, "added_later": "x"})


@pytest.mark.parametrize("ctx", [[], "", {}, {"x": 1}])
def test_writer_refuses_a_bad_ctx_and_its_chain_stays_intact(tmp_path: Path, ctx: Any) -> None:
    sink = MemorySink()
    with Ledger.open(
        tmp_path, sink=sink, guard=TimeGuard(FakeClock()), registry=default_registry()
    ) as ledger:
        before = sink.tip()
        with pytest.raises(AgentgovernError) as err:
            ledger.append("agentgovern.denied.v1", {}, ctx=ctx)
        assert err.value.reason == "event_invalid"
        assert sink.tip() == before


@pytest.mark.parametrize(
    "payload",
    [
        {"x": 1.5},
        {"x": float("nan")},
        {"nested": {"list": [1, [2.0]]}},
        {"nested": (1, {"y": 0.0})},
    ],
)
@pytest.mark.parametrize("event_type", ["agentgovern.denied.v1", "agentgovern.x.v1"])
def test_a_float_anywhere_in_a_payload_is_an_invalid_event(event_type: str, payload: dict[str, Any]) -> None:
    """M1-CR-EVT-20: open schemas keep unknown fields, which must still be canonical."""
    r = default_registry()
    if event_type == "agentgovern.x.v1":
        r = Registry()
        r.register_schema(event_type, {"type": "object"}, since="0.1.0")
    with pytest.raises(EventValidationError, match="float"):
        r.validate_payload(event_type, payload)
    with pytest.raises(EventValidationError, match="float"):
        r.normalize_payload(event_type, payload)


def test_integers_booleans_and_decimals_are_not_floats() -> None:
    default_registry().validate_payload(
        "agentgovern.denied.v1", {"a": 1, "b": True, "c": Decimal("1.5"), "d": ["x", None]}
    )


# --- payload validation --------------------------------------------------------------------------


def test_genesis_payload_matches_the_chain_rule() -> None:
    r = default_registry()
    r.validate_payload(envelope.GENESIS_TYPE, {"format": 1})
    with pytest.raises(EventValidationError):
        r.validate_payload(envelope.GENESIS_TYPE, {})
    with pytest.raises(EventValidationError):
        r.validate_payload(envelope.GENESIS_TYPE, {"format": 1, "extra": 1})


def test_tombstone_and_purge_payloads_name_seqs() -> None:
    r = default_registry()
    r.validate_payload(envelope.TOMBSTONED_TYPE, {"seq": 3, "reason": "retention", "hold_checked": True})
    r.validate_payload(envelope.PURGED_TYPE, {"seqs": [1, 2], "reason": "session purge"})
    with pytest.raises(EventValidationError):
        r.validate_payload(envelope.TOMBSTONED_TYPE, {"seqs": [3], "reason": "x", "hold_checked": True})
    with pytest.raises(EventValidationError):
        r.validate_payload(envelope.PURGED_TYPE, {"seq": 1, "reason": "x"})
    with pytest.raises(EventValidationError):
        r.validate_payload(envelope.TOMBSTONED_TYPE, {"seq": "3", "reason": "x", "hold_checked": True})


def test_recording_gap_payload() -> None:
    r = default_registry()
    good: dict[str, Any] = {
        "from": "2026-11-30T10:00:00.000000Z",
        "to": "2026-11-30T10:05:00.000000Z",
        "last_seq": 41,
        "cause": "unclean-stop",
        "torn_tail": {"bytes": 12, "digest": "sha256:" + "a" * 64},
        "previous_pid": 123,
    }
    r.validate_payload(envelope.GAP_TYPE, good)
    r.validate_payload(envelope.GAP_TYPE, {**good, "torn_tail": None, "previous_pid": None})
    bad = {k: v for k, v in good.items() if k != "last_seq"}
    with pytest.raises(EventValidationError):
        r.validate_payload(envelope.GAP_TYPE, bad)


def test_decision_events_default_phase_and_enforcer_to_unknown() -> None:
    model = resolve("agentgovern.decision.evaluated.v1").model
    assert model is not None
    event = model.model_validate({})
    assert event.record_phase == "unknown"
    assert event.enforced_by == "unknown"
    with pytest.raises(EventValidationError):
        default_registry().validate_payload("agentgovern.denied.v1", {"record_phase": "during"})


def test_unknown_payload_fields_are_preserved_on_read() -> None:
    default_registry().validate_payload("agentgovern.approval.decided.v1", {"future_field": 1})


def test_payload_must_be_an_object() -> None:
    with pytest.raises(EventValidationError):
        default_registry().validate_payload("agentgovern.denied.v1", [])  # type: ignore[arg-type]


def test_validate_payload_on_a_schema_only_entry_checks_only_the_shape() -> None:
    r = Registry()
    r.register_schema("agentgovern.x.v1", {"type": "object"}, since="0.1.0")
    r.validate_payload("agentgovern.x.v1", {"anything": 1})
    with pytest.raises(EventValidationError):
        r.validate_payload("agentgovern.x.v1", "no")  # type: ignore[arg-type]


# --- grammar -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "good",
    ["agentgovern.approval.decided.v1", "agentgovern.recording-gap.v1", "agentgovern.a.b.c.v12"],
)
def test_grammar_accepts(good: str) -> None:
    assert reg.valid_type(good)


@pytest.mark.parametrize(
    "bad",
    [
        "agentgovern.v1",
        "agentgovern..x.v1",
        "agentgovern.X.v1",
        "agentgovern.1x.v1",
        "agentgovern.x.v01",
        "agentgovern.x.v0",
        "agentgovern.x.v1\n",
        "agentgovern.x_y.v1",
    ],
)
def test_grammar_rejects(bad: str) -> None:
    assert not reg.valid_type(bad)


# --- immutability and schema policy --------------------------------------------------------------

_SCHEMA: dict[str, Any] = {"type": "object", "properties": {"n": {"type": "integer"}}}


def _fresh() -> Registry:
    r = Registry()
    r.register_schema("agentgovern.test-thing.v1", _SCHEMA, since="0.1.0")
    return r


def test_register_same_schema_twice_is_a_noop() -> None:
    r = _fresh()
    again = r.register_schema("agentgovern.test-thing.v1", copy.deepcopy(_SCHEMA), since="0.1.0")
    assert again == r.resolve("agentgovern.test-thing.v1")
    assert len(r.entries()) == 1


def test_register_existing_type_with_different_schema_fails() -> None:
    r = _fresh()
    changed = {"type": "object", "properties": {"n": {"type": "string"}}}
    with pytest.raises(SchemaPolicyError, match="immutable"):
        r.register_schema("agentgovern.test-thing.v1", changed, since="0.1.0")
    assert r.resolve("agentgovern.test-thing.v1").schema["properties"] == _SCHEMA["properties"]


def test_register_existing_type_with_different_ctx_rule_fails() -> None:
    r = _fresh()
    with pytest.raises(SchemaPolicyError, match="immutable"):
        r.register_schema("agentgovern.test-thing.v1", _SCHEMA, since="0.1.0", ctx_nullable=True)


def test_register_existing_type_with_a_different_since_fails() -> None:
    r = Registry()
    r.register_schema("agentgovern.x.v1", {"type": "object"}, since="0.1.0")
    with pytest.raises(SchemaPolicyError, match="immutable"):
        r.register_schema("agentgovern.x.v1", {"type": "object"}, since="0.1.1")


def test_register_existing_type_with_a_different_model_fails() -> None:
    """M1-CR-EVT-21: a model can be tighter than its JSON schema, so it is part of the entry."""

    class First(reg.EventPayload):
        """Same."""

        SCHEMA_ID = "agentgovern.x.v1"

    def build() -> type[reg.EventPayload]:
        class First(reg.EventPayload):
            """Same."""

            SCHEMA_ID = "agentgovern.x.v1"

            @field_validator("*")
            @classmethod
            def _tighter(cls, value: Any) -> Any:
                raise ValueError("tighter")

        return First

    r = Registry()
    entry = r.register_model(First)
    assert r.register_model(First) == entry
    with pytest.raises(SchemaPolicyError, match="immutable"):
        r.register_model(build())
    with pytest.raises(SchemaPolicyError, match="immutable"):
        r.register_schema("agentgovern.x.v1", entry.schema, since="0.1.0")


def test_schema_id_must_match_type() -> None:
    r = Registry()
    with pytest.raises(SchemaPolicyError, match=r"\$id"):
        r.register_schema("agentgovern.x.v1", {"$id": "agentgovern.y.v1", "type": "object"}, since="0.1.0")


def test_register_rejects_bad_grammar() -> None:
    with pytest.raises(SchemaPolicyError, match="grammar"):
        Registry().register_schema("agentgovern.X.v1", _SCHEMA, since="0.1.0")


def test_returned_schema_is_a_copy() -> None:
    r = _fresh()
    r.resolve("agentgovern.test-thing.v1").schema["properties"]["n"]["type"] = "string"
    assert r.resolve("agentgovern.test-thing.v1").schema["properties"]["n"]["type"] == "integer"


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "object", "properties": {"x": {"type": "number"}}},
        {"type": "object", "properties": {"x": {"type": ["number", "null"]}}},
        {"type": "object", "properties": {"x": {"anyOf": [{"type": "number"}, {"type": "null"}]}}},
        {"type": "object", "$defs": {"d": {"type": "array", "items": {"type": "number"}}}},
    ],
)
def test_non_integer_number_fails_the_registry_check(schema: dict[str, Any]) -> None:
    with pytest.raises(SchemaPolicyError, match="number"):
        Registry().register_schema("agentgovern.x.v1", schema, since="0.1.0")


def test_integer_and_other_types_pass_the_number_check() -> None:
    schema = {"type": "object", "properties": {"a": {"type": "integer"}, "b": {"type": ["string", "null"]}}}
    Registry().register_schema("agentgovern.x.v1", schema, since="0.1.0")
    assert reg.non_integer_numbers(schema) == []


def test_every_shipped_schema_is_float_free() -> None:
    for entry in default_registry().entries():
        assert reg.non_integer_numbers(entry.schema) == [], entry.type


def test_register_model_rejects_a_float_field() -> None:
    class Floaty(reg.EventPayload):
        """Bad."""

        SCHEMA_ID = "agentgovern.floaty.v1"
        score: float

    with pytest.raises(SchemaPolicyError, match="number"):
        Registry().register_model(Floaty)


def test_register_model_needs_a_schema_id() -> None:
    class NoId(reg.EventPayload):
        """Bad."""

    with pytest.raises(SchemaPolicyError, match="SCHEMA_ID"):
        Registry().register_model(NoId)


# --- the hooks other items plug into -------------------------------------------------------------


def test_is_registered_plugs_into_verify_chain() -> None:
    genesis = envelope.Envelope.build(
        seq=0,
        ts="2026-11-30T10:00:00.000000Z",
        type=envelope.GENESIS_TYPE,
        payload={"format": 1},
        prev_hash=envelope.GENESIS_PREV,
    )
    odd = envelope.Envelope.build(
        seq=1,
        ts="2026-11-30T10:00:01.000000Z",
        type="agentgovern.from-the-future.v1",
        payload={},
        prev_hash=genesis.hash,
        ctx={"run_id": "r"},
    )
    result = verify_chain([genesis.to_dict(), odd.to_dict()], is_registered=is_registered)
    assert not result.breaks
    assert [w.kind for w in result.warnings] == ["unregistered_type"]


def test_default_registry_is_cached() -> None:
    assert default_registry() is default_registry()
