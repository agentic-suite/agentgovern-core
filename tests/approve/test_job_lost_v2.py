"""7.14 part 1: every lost bus job is one ``job-lost.v2`` event (design/approve-ops.md §6.1, Q9; AP-95).

Four causes write one v2 event each. A job for an unknown request writes one event per ``(request_id, kind)``
for the life of the stage process, so a redelivery does not write another. A ledger that cannot take the event
keeps it in memory, and it is written after the next successful append. Nothing writes v1.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from agentgovern.approve import stage as stage_module
from agentgovern.approve.bus import Job, new_job
from agentgovern.approve.stage import JOB_LOST_TYPE
from agentgovern.record.events.registry import EventValidationError, default_registry, resolve
from tests.approve.test_stage import Staged, open_staged

pytestmark = pytest.mark.req("AP-95")

ROOT = Path(__file__).resolve().parents[2]
V1_TYPE = "agentgovern.approval.job-lost.v1"
UNKNOWN = "req_" + "a" * 16


@pytest.fixture
def staged(tmp_path: Path) -> Iterator[Staged]:
    made = open_staged(tmp_path / "store")
    yield made
    made.close()


def lost_events(staged: Staged) -> list[dict[str, Any]]:
    return [r["payload"] for r in staged.records(JOB_LOST_TYPE)]


def job_for(staged: Staged | Any, request_id: str, kind: str = "deliver") -> Job:
    return new_job(
        staged.clock,
        kind=kind,  # type: ignore[arg-type]
        request_id=request_id,
        tier=1,
        channel="terminal",
    )


# ---------------------------------------------------------------- the type


def test_ap95_the_stage_writes_the_v2_type() -> None:
    assert JOB_LOST_TYPE == "agentgovern.approval.job-lost.v2"


def test_ap95_v1_stays_registered_and_unchanged() -> None:
    entry = resolve(V1_TYPE)
    assert entry.schema["required"] == ["cause"]
    assert entry.schema["properties"]["cause"]["enum"] == ["unreadable", "overflow"]


# ---------------------------------------------------------------- each cause writes one v2 event


@pytest.mark.parametrize(
    ("raw", "cause", "detail"),
    [
        ("queue_overflow", "overflow", "the bus queue was full"),
        ("unreadable_job_file", "unreadable", "the job file could not be read"),
        ("publish_failed", "publish_failed", "the bus could not publish the job"),
        ("request_unknown", "request_unknown", "the store holds no request for the job"),
    ],
)
def test_ap95_each_cause_writes_exactly_one_v2_event(
    staged: Staged, raw: str, cause: str, detail: str
) -> None:
    lost = stage_module._losses([staged.stage.store])
    lost("deliver", UNKNOWN, raw)
    wanted = {"kind": "deliver", "request_id": UNKNOWN, "cause": cause, "detail": detail}
    assert lost_events(staged) == [wanted]
    assert staged.records(V1_TYPE) == []


def test_ap95_an_unreadable_job_has_no_kind_and_no_request(staged: Staged) -> None:
    lost = stage_module._losses([staged.stage.store])
    lost("unknown", "unknown", "unreadable_job_file")
    (event,) = lost_events(staged)
    assert event["kind"] is None
    assert event["request_id"] is None
    assert event["cause"] == "unreadable"


def test_ap95_a_cause_the_schema_does_not_name_writes_nothing(staged: Staged) -> None:
    lost = stage_module._losses([staged.stage.store])
    lost("deliver", UNKNOWN, "something_else")
    assert lost_events(staged) == []


def test_ap95_a_failed_spool_publish_writes_one_event(
    staged: Staged, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real spool bus: a publish that fails reports ``publish_failed``, and the stage records it once."""
    from agentgovern.approve.bus.spool import SpoolBus  # noqa: PLC0415 - next to its only use
    from agentgovern.layout import ensure_store  # noqa: PLC0415

    def boom(_path: Path, _data: bytes) -> None:
        raise OSError(28, "No space left on device")

    spool_root = tmp_path / "spool-store"
    ensure_store(spool_root)
    monkeypatch.setattr("agentgovern.approve.bus.spool.create_file_atomic", boom)
    with SpoolBus(spool_root, staged.clock, stage_module._losses([staged.stage.store])) as bus:
        bus.publish(job_for(staged, UNKNOWN))
    (event,) = lost_events(staged)
    assert event["cause"] == "publish_failed"
    assert event["request_id"] == UNKNOWN


def test_ap95_a_real_overflow_writes_one_event(tmp_path: Path) -> None:
    from agentgovern.approve.bus.inproc import InProcBus  # noqa: PLC0415 - next to its only use

    made = open_staged(tmp_path / "store")
    try:
        lost = stage_module._losses([made.stage.store])
        bus = InProcBus(made.clock, lost, capacity=1)
        bus.publish(job_for(made, UNKNOWN))
        bus.publish(job_for(made, "req_" + "b" * 16))
        (event,) = lost_events(made)
        assert event["cause"] == "overflow"
        assert event["request_id"] == "req_" + "b" * 16
    finally:
        made.close()


# ---------------------------------------------------------------- a job for a request the store does not hold


def test_ap95_a_job_for_an_unknown_request_is_one_event_through_the_consumer(staged: Staged) -> None:
    staged.stage.bus.publish(job_for(staged, UNKNOWN))
    staged.stage.consumer.drain()
    assert [e["cause"] for e in lost_events(staged)] == ["request_unknown"]


def test_ap95_a_redelivered_unknown_job_does_not_write_a_second_event(staged: Staged) -> None:
    lost = stage_module._losses([staged.stage.store])
    for _ in range(3):
        lost("deliver", UNKNOWN, "request_unknown")
    assert len(lost_events(staged)) == 1


def test_ap95_the_unknown_request_key_is_the_request_and_the_kind(staged: Staged) -> None:
    lost = stage_module._losses([staged.stage.store])
    lost("deliver", UNKNOWN, "request_unknown")
    lost("warn", UNKNOWN, "request_unknown")
    lost("deliver", "req_" + "b" * 16, "request_unknown")
    lost("warn", UNKNOWN, "request_unknown")
    assert [(e["request_id"], e["kind"]) for e in lost_events(staged)] == [
        (UNKNOWN, "deliver"),
        (UNKNOWN, "warn"),
        ("req_" + "b" * 16, "deliver"),
    ]


def test_ap95_other_causes_are_not_deduplicated(staged: Staged) -> None:
    lost = stage_module._losses([staged.stage.store])
    lost("deliver", UNKNOWN, "queue_overflow")
    lost("deliver", UNKNOWN, "queue_overflow")
    assert len(lost_events(staged)) == 2


# ---------------------------------------------------------------- the ledger is down too


class _DownStore:
    """A store whose ``append_event`` fails while ``down`` is set, then writes through to the real one."""

    def __init__(self, real: Any) -> None:
        self.real = real
        self.down = True
        self.attempts = 0

    def append_event(self, event: Any) -> int:
        self.attempts += 1
        if self.down:
            raise OSError(5, "the ledger is down")
        return int(self.real.append_event(event))


def test_ap95_a_loss_the_ledger_cannot_take_is_written_after_the_next_append(staged: Staged) -> None:
    store = _DownStore(staged.stage.store)
    lost = stage_module._losses([store])  # type: ignore[list-item]
    lost("deliver", UNKNOWN, "queue_overflow")
    assert lost_events(staged) == []  # not written, and the call did not raise
    store.down = False
    lost("warn", "req_" + "b" * 16, "queue_overflow")  # the next successful append
    assert sorted(e["request_id"] for e in lost_events(staged)) == sorted([UNKNOWN, "req_" + "b" * 16])
    assert len(lost_events(staged)) == 2


def test_ap95_a_kept_loss_is_written_once_when_the_stage_flushes(staged: Staged) -> None:
    store = _DownStore(staged.stage.store)
    lost = stage_module._losses([store])  # type: ignore[list-item]
    lost("deliver", UNKNOWN, "queue_overflow")
    lost.flush()  # still down: kept
    assert lost_events(staged) == []
    store.down = False
    lost.flush()
    lost.flush()  # nothing left: no second event
    assert len(lost_events(staged)) == 1


def test_ap95_a_kept_unknown_request_loss_is_not_kept_twice(staged: Staged) -> None:
    store = _DownStore(staged.stage.store)
    lost = stage_module._losses([store])  # type: ignore[list-item]
    lost("deliver", UNKNOWN, "request_unknown")
    lost("deliver", UNKNOWN, "request_unknown")  # a redelivery while the ledger is down
    store.down = False
    lost.flush()
    assert len(lost_events(staged)) == 1


def test_ap95_the_stage_pass_flushes_a_kept_loss(staged: Staged) -> None:
    store = _DownStore(staged.stage.store)
    losses = stage_module._losses([store])  # type: ignore[list-item]
    staged.stage.losses = losses
    losses("deliver", UNKNOWN, "queue_overflow")
    store.down = False
    staged.stage.pump()
    assert len(lost_events(staged)) == 1


# ---------------------------------------------------------------- nothing writes v1; the payload conforms


def test_ap95_nothing_in_the_stage_names_the_v1_type() -> None:
    source = (ROOT / "src" / "agentgovern" / "approve" / "stage.py").read_text(encoding="utf-8")
    assert "job-lost.v1" not in source


def test_ap95_the_payload_of_every_cause_conforms_to_the_v2_schema(staged: Staged) -> None:
    lost = stage_module._losses([staged.stage.store])
    for raw in ("queue_overflow", "unreadable_job_file", "publish_failed", "request_unknown"):
        lost("deliver", UNKNOWN, raw)
    lost("unknown", "unknown", "unreadable_job_file")
    registry = default_registry()
    events = lost_events(staged)
    assert len(events) == 5
    for payload in events:
        registry.validate_payload(JOB_LOST_TYPE, payload)


def test_ap95_the_v2_schema_is_shipped_with_a_changelog() -> None:
    schema = json.loads((ROOT / "schemas" / f"{JOB_LOST_TYPE}.json").read_text(encoding="utf-8"))
    assert schema["$id"] == JOB_LOST_TYPE
    assert schema["required"] == ["cause", "detail"]
    causes = ["unreadable", "overflow", "publish_failed", "request_unknown"]
    assert schema["properties"]["cause"]["enum"] == causes
    assert (ROOT / "schemas" / f"CHANGELOG.{JOB_LOST_TYPE}.md").is_file()
    assert resolve(JOB_LOST_TYPE).ctx_nullable


@pytest.mark.parametrize(
    "payload",
    [
        {"cause": "overflow"},
        {"cause": "vanished", "detail": "x"},
        {"kind": "mystery", "cause": "overflow", "detail": "x"},
    ],
)
def test_ap95_a_bad_v2_payload_is_refused(payload: dict[str, Any]) -> None:
    with pytest.raises(EventValidationError):
        default_registry().validate_payload(JOB_LOST_TYPE, payload)
