"""Validation at write: ctx and payload are checked against the registry (design §12, Q4; RE-30, RE-13a)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any

import pytest

from agentgovern import config as cfgmod
from agentgovern.clock import FakeClock, TimeGuard
from agentgovern.errors import AgentgovernError, ExitCode
from agentgovern.layout import ensure_store
from agentgovern.record.events.phase import DECISION_EVENT_TYPES
from agentgovern.record.events.registry import Registry, default_registry
from agentgovern.record.ledger.envelope import Envelope
from agentgovern.record.ledger.sink import MemorySink, Sink, get_sink
from agentgovern.record.ledger.writer import Ledger, NewRecord, open_ledger

pytestmark = pytest.mark.req("RE-30", "RE-13a")

START = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)
DECISION = "agentgovern.decision.evaluated.v1"
STORE_ACCESS = "agentgovern.store-access.v1"
TOMBSTONED = "agentgovern.ledger.tombstoned.v1"
CTX = {
    "run_id": "01JAAAAAAAAAAAAAAAAAAAAAAA",
    "session_id": "s-1",
    "agent_id": "a",
    "parent_run_id": None,
    "harness": {"name": "raw"},
    "project": "/p",
}


def _open(path: Path, sink: Sink | None = None) -> Ledger:
    return Ledger.open(
        path,
        sink=sink if sink is not None else MemorySink(),
        guard=TimeGuard(FakeClock(START)),
        registry=default_registry(),
    )


def _p(env: Envelope) -> Mapping[str, Any]:
    assert env.payload is not None
    return env.payload


def _stored(ledger: Ledger) -> list[dict[str, object]]:
    return [json.loads(line) for line in ledger.sink.read()]


def test_a_null_ctx_is_refused_for_a_type_that_did_not_opt_in(tmp_path: Path) -> None:
    with _open(tmp_path) as ledger:
        with pytest.raises(AgentgovernError) as err:
            ledger.append(DECISION, {"record_phase": "pre", "enforced_by": "hook"})
        assert err.value.reason == "event_invalid"
        assert err.value.code == ExitCode.USAGE
        assert "ctx" in err.value.message
        assert len(_stored(ledger)) == 1  # the genesis only


def test_a_null_ctx_is_accepted_for_a_system_event(tmp_path: Path) -> None:
    with _open(tmp_path) as ledger:
        env = ledger.append(STORE_ACCESS, {"reject_id": "r1", "action": "evicted"})
        assert env.ctx is None
        assert env.seq == 1


@pytest.mark.parametrize(
    ("kind", "payload"),
    [
        (TOMBSTONED, {"seq": "3", "reason": "r", "hold_checked": True}),  # seq is not an integer
        (TOMBSTONED, {"seq": 3, "reason": "r"}),  # a required field is missing
        (TOMBSTONED, {"seq": 3, "reason": "r", "hold_checked": "yes"}),  # not a boolean
        (DECISION, {"record_phase": "sometime"}),  # not in the enum
    ],
)
def test_an_invalid_payload_is_refused_before_anything_is_written(
    tmp_path: Path, kind: str, payload: dict[str, object]
) -> None:
    with _open(tmp_path) as ledger:
        tip = ledger.tip
        # a tombstone event is the ledger's own: only its internal entry point takes one
        own = kind == TOMBSTONED
        write = partial(ledger.append_reserved) if own else partial(ledger.append, ctx=CTX)
        with pytest.raises(AgentgovernError) as err:
            write(kind, payload)
        assert err.value.reason == "event_invalid"
        assert kind in err.value.message
        assert ledger.tip == tip
        assert len(_stored(ledger)) == 1
        assert ledger.health.state == "recording"


def test_one_invalid_record_refuses_the_whole_batch(tmp_path: Path) -> None:
    with _open(tmp_path) as ledger:
        with pytest.raises(AgentgovernError) as err:
            ledger.append_batch(
                [
                    NewRecord(STORE_ACCESS, {"reject_id": "r1"}),
                    NewRecord(DECISION, {"record_phase": "sometime"}, CTX),
                ]
            )
        assert err.value.reason == "event_invalid"
        assert len(_stored(ledger)) == 1


def test_an_unregistered_type_is_still_event_type_unregistered(tmp_path: Path) -> None:
    with _open(tmp_path) as ledger, pytest.raises(AgentgovernError) as err:
        ledger.append("agentgovern.never-registered.v1", {})
    assert err.value.reason == "event_type_unregistered"


def test_unknown_payload_fields_are_kept(tmp_path: Path) -> None:
    with _open(tmp_path) as ledger:
        env = ledger.append(STORE_ACCESS, {"reject_id": "r1", "action": "x", "from_a_later_build": 7})
    assert _p(env)["from_a_later_build"] == 7


# ----------------------------------------------------------------------- RE-13a: normalize, do not refuse


def test_a_decision_without_phase_or_enforcer_is_stored_with_unknown(tmp_path: Path) -> None:
    with _open(tmp_path) as ledger:
        env = ledger.append(DECISION, {"action": "a1"}, ctx=CTX)
        stored = _stored(ledger)[1]
    assert env.payload == {"action": "a1", "record_phase": "unknown", "enforced_by": "unknown"}
    assert stored["payload"] == env.payload  # on disk, not only in the returned record


@pytest.mark.parametrize("kind", DECISION_EVENT_TYPES)
def test_every_decision_event_type_gets_the_unknown_defaults(tmp_path: Path, kind: str) -> None:
    with _open(tmp_path) as ledger:
        env = ledger.append(kind, {}, ctx=CTX)
    assert _p(env)["record_phase"] == "unknown"
    assert _p(env)["enforced_by"] == "unknown"


def test_what_the_producer_observed_is_never_overwritten(tmp_path: Path) -> None:
    with _open(tmp_path) as ledger:
        env = ledger.append(DECISION, {"record_phase": "pre", "enforced_by": "hook"}, ctx=CTX)
        half = ledger.append(DECISION, {"record_phase": "post"}, ctx=CTX)
    assert (_p(env)["record_phase"], _p(env)["enforced_by"]) == ("pre", "hook")
    assert (_p(half)["record_phase"], _p(half)["enforced_by"]) == ("post", "unknown")


def test_other_events_are_stored_exactly_as_given(tmp_path: Path) -> None:
    with _open(tmp_path) as ledger:
        env = ledger.append(STORE_ACCESS, {"reject_id": "r1"})
    assert env.payload == {"reject_id": "r1"}  # no defaults are added to a type without the two fields


def test_the_defaults_are_applied_in_a_batch_and_hashed(tmp_path: Path) -> None:
    with _open(tmp_path) as ledger:
        out = ledger.append_batch(
            [NewRecord(DECISION, {}, CTX), NewRecord(DECISION, {"record_phase": "pre"}, CTX)]
        )
    assert [_p(e)["record_phase"] for e in out] == ["unknown", "pre"]
    assert out[0].payload_digest != out[1].payload_digest


def test_normalize_payload_leaves_a_schema_only_entry_alone() -> None:
    registry = Registry()
    registry.register_schema("agentgovern.adhoc.v1", {"type": "object"}, since="0.1.0", ctx_nullable=True)
    assert registry.normalize_payload("agentgovern.adhoc.v1", {"a": 1}) == {"a": 1}
    with pytest.raises(Exception, match="payload must be an object"):
        registry.normalize_payload("agentgovern.adhoc.v1", [])  # type: ignore[arg-type]


# ----------------------------------------------------------------------- the injected hook path


def test_an_injected_is_registered_hook_does_not_validate(tmp_path: Path) -> None:
    with Ledger.open(
        tmp_path, sink=MemorySink(), guard=TimeGuard(FakeClock(START)), is_registered=lambda _t: True
    ) as ledger:
        env = ledger.append("agentgovern.adhoc.v1", {"anything": [1, 2]})  # ad-hoc type, null ctx
        bad = ledger.append(DECISION, {"record_phase": "sometime"})  # not checked: the caller opted out
    assert env.ctx is None
    assert bad.payload == {"record_phase": "sometime"}


def test_open_requires_a_registry_or_a_hook(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="registry or is_registered"):
        Ledger.open(tmp_path, sink=MemorySink(), guard=TimeGuard(FakeClock(START)))


def test_open_ledger_validates_by_default_and_not_with_a_hook(tmp_path: Path) -> None:
    store = tmp_path / "store"
    ensure_store(store)
    cfg = cfgmod.Config()
    with open_ledger(store, cfg, guard=TimeGuard(FakeClock(START)), sink=MemorySink()) as ledger:
        with pytest.raises(AgentgovernError) as err:
            ledger.append(DECISION, {}, ctx=None)
        assert err.value.reason == "event_invalid"
    other = tmp_path / "other"
    ensure_store(other)
    with open_ledger(
        other, cfg, guard=TimeGuard(FakeClock(START)), is_registered=lambda _t: True, sink=MemorySink()
    ) as ledger:
        assert ledger.append(DECISION, {}, ctx=None).seq == 1


@pytest.mark.parametrize("name", ["jsonl", "sqlite"])
def test_what_is_stored_verifies_and_survives_a_reopen(tmp_path: Path, name: str) -> None:
    from agentgovern.record.ledger.chain import verify_chain  # noqa: PLC0415

    with _open(tmp_path, get_sink(name)) as ledger:
        ledger.append(DECISION, {}, ctx=CTX)
        ledger.append(STORE_ACCESS, {"reject_id": "r"})
    with _open(tmp_path, get_sink(name)) as again:
        assert verify_chain(list(again.sink.read())).intact
        assert _stored(again)[1]["payload"] == {"record_phase": "unknown", "enforced_by": "unknown"}
