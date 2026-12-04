"""Queue, backpressure and spool drain around the pipeline (2.3, IN-8, X-6, design/intake.md §7.5, §8)."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, TypeVar

import pytest

from agentgovern.canonical import sorted_json
from agentgovern.clock import SystemClock
from agentgovern.intake.server import IntakeService
from agentgovern.intake.spool import spool_dir, spool_frame
from tests.intake.hook_support import Rig, payload, raw_event, rig, tool_raw

pytestmark = pytest.mark.req("IN-8", "X-6")

T = TypeVar("T")

AT = 1_764_000_000_000


def frame(
    raw: dict[str, Any], phase: str = "pre", mode: str = "guard", at: int = AT, rid: str = "r1"
) -> dict[str, Any]:
    return {"v": 1, "id": rid, "phase": phase, "ctx": None, "payload": payload(raw, mode, at)}


def spool(store: Path, body: dict[str, Any] | bytes, at: int, max_bytes: int = 1 << 20) -> None:
    data = body if isinstance(body, bytes) else sorted_json(body).encode()
    spool_frame(store, observed_at_ms=at, body=data, max_bytes=max_bytes)


@pytest.fixture
def r(tmp_path: Path) -> Iterator[Rig]:
    with rig(tmp_path / "store") as made:
        yield made


def service(r: Rig, **kw: Any) -> IntakeService:
    kw.setdefault("clock", r.clock)
    return IntakeService(r.pipeline, r.store, **kw)


def serve_while(svc: IntakeService, work: Callable[[], T]) -> T:
    """Run ``work`` on a client thread while this thread is the writer (SQLite is bound to its thread)."""
    stop = threading.Event()
    out: list[T] = []

    def client() -> None:
        try:
            out.append(work())
        finally:
            stop.set()

    t = threading.Thread(target=client)
    t.start()
    svc.run(stop)
    t.join()
    return out[0]


# ---------------------------------------------------------------------------- the worker


def test_a_frame_is_recorded_before_its_reply(r: Rig) -> None:
    svc = service(r)
    reply = serve_while(svc, lambda: svc.submit(frame(tool_raw())))
    rec = r.of_type("decision.evaluated.v1")[0]
    assert reply["ok"] is True
    assert reply["id"] == "r1"
    assert reply["payload"]["decision_ref"] == {"seq": rec["seq"]}


def test_a_refused_frame_is_an_error_reply(r: Rig) -> None:
    svc = service(r)
    bad = {**frame(tool_raw()), "payload": {"adapter": "nope", "mode": "guard"}}
    reply = serve_while(svc, lambda: svc.submit(bad))
    assert reply["ok"] is False
    assert reply["error"]["reason"] == "socket_protocol_error"


def test_the_worker_finishes_the_queue_before_it_stops(r: Rig) -> None:
    svc = service(r)
    replies: list[dict[str, Any]] = []

    def clients() -> int:
        threads = [
            threading.Thread(target=lambda i=i: replies.append(svc.submit(frame(tool_raw(i), rid=str(i)))))
            for i in range(20)
        ]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        return len(replies)

    assert serve_while(svc, clients) == 20
    assert all(x["ok"] for x in replies)
    assert len(r.of_type("decision.evaluated.v1")) == 20
    assert svc.handled == 20


def test_the_phases_are_pre_post_and_event(r: Rig) -> None:
    assert set(service(r).phases()) == {"pre", "post", "event"}


# ---------------------------------------------------------------------------- backpressure


def test_a_full_queue_denies_pre_and_refuses_the_rest_without_losing_the_queued_frame(r: Rig) -> None:
    svc = service(r, queue_size=1, wait=0.3)
    first: list[dict[str, Any]] = []
    holder = threading.Thread(target=lambda: first.append(svc.submit(frame(tool_raw(1), rid="held"))))
    holder.start()
    deadline = time.monotonic() + 5
    while not svc._queue.full() and time.monotonic() < deadline:
        time.sleep(0.005)
    guard = svc.submit(frame(tool_raw(2), rid="g"))
    post = svc.submit(frame(tool_raw(3, event="PostToolUse"), phase="post", mode="record", rid="p"))
    holder.join()
    assert guard["ok"] is True
    assert json.loads(guard["payload"]["answer"])["deny"] == "engine_unavailable"
    assert post["ok"] is False
    assert post["error"] == {"reason": "engine_unavailable", "message": "busy"}
    assert svc.busy == 2
    assert first[0]["ok"] is False  # nobody was serving: the held frame timed out
    serve_while(svc, lambda: None)
    assert len(r.of_type("decision.evaluated.v1")) == 1  # the queued frame is still recorded, once


# ---------------------------------------------------------------------------- the spool drain


def test_drain_replays_in_order_with_original_times_and_deletes_files(r: Rig) -> None:
    spool(r.store, frame(tool_raw(2), at=AT + 2000), AT + 2000)
    spool(r.store, frame(tool_raw(1), at=AT + 1000), AT + 1000)
    spool(r.store, frame(raw_event("SessionEnd"), phase="event", mode="record", at=AT + 3000), AT + 3000)
    result = service(r).drain_spool()
    kinds = [x["type"].split(".")[-2] for x in r.records()[1:]]
    assert result.drained == 3
    assert list(spool_dir(r.store).glob("*.frame")) == []
    decisions = r.of_type("decision.evaluated.v1")
    assert [d["payload"]["observed_at"] for d in decisions] == [AT + 1000, AT + 2000]
    assert all(d["payload"]["recovered"] is True for d in decisions)
    assert kinds.index("evaluated") < kinds.index("ended")
    assert decisions[0]["ts"] >= r.records()[0]["ts"]  # the envelope ts is the append time


def test_a_frame_delivered_live_and_then_from_the_spool_is_one_record(r: Rig) -> None:
    svc = service(r)

    def live() -> None:
        svc.submit(frame(tool_raw(1)))
        svc.submit(frame(raw_event("Stop"), phase="event", mode="record"))

    serve_while(svc, live)
    spool(r.store, frame(tool_raw(1)), AT)
    spool(r.store, frame(raw_event("Stop"), phase="event", mode="record"), AT)
    svc.drain_spool()
    assert len(r.of_type("decision.evaluated.v1")) == 1
    assert len(r.of_type("harness-event.v1")) == 1


def test_worker_drains_at_start(r: Rig) -> None:
    spool(r.store, frame(tool_raw(1)), AT)
    serve_while(service(r), lambda: None)
    assert len(r.of_type("decision.evaluated.v1")) == 1


def test_worker_drains_every_interval(r: Rig) -> None:
    svc = service(r, drain_interval=0.05, clock=SystemClock())

    def later() -> int:
        spool(r.store, frame(tool_raw(1)), AT)
        deadline = time.monotonic() + 5
        while not r.of_type("decision.evaluated.v1") and time.monotonic() < deadline:
            time.sleep(0.01)
        return len(r.of_type("decision.evaluated.v1"))

    assert serve_while(svc, later) == 1


def test_a_poison_frame_becomes_a_hook_error_and_does_not_block_the_drain(r: Rig) -> None:
    spool(r.store, b"{not json", AT)
    spool(r.store, {"phase": "pre", "payload": 3}, AT + 1)
    spool(r.store, frame(tool_raw(1)), AT + 2)
    result = service(r).drain_spool()
    assert result.drained == 3
    assert result.stopped_at is None
    assert len(r.of_type("hook-error.v2")) == 2
    assert len(r.of_type("decision.evaluated.v1")) == 1


def test_a_frame_the_ledger_cannot_take_stays_and_keeps_the_order(
    r: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    spool(r.store, frame(tool_raw(1)), AT)
    spool(r.store, frame(tool_raw(2)), AT + 1)

    def broken(*a: object, **k: object) -> None:
        raise OSError("disk full")

    with monkeypatch.context() as m:
        m.setattr(r.intake, "append", broken)
        result = service(r).drain_spool()
    assert result.drained == 0
    assert result.stopped_at is not None
    assert len(list(spool_dir(r.store).glob("*.frame"))) == 2
    assert service(r).drain_spool().drained == 2


def test_spool_overflow_becomes_one_recording_gap(r: Rig) -> None:
    body = frame(tool_raw(1))
    size = len(sorted_json(body))
    spool(r.store, body, AT, max_bytes=size + 10)
    spool(r.store, frame(tool_raw(2)), AT + 5, max_bytes=size + 10)  # the first is deleted to make room
    service(r).drain_spool()
    gap = r.of_type("recording-gap.v1")
    assert len(gap) == 1
    assert gap[0]["payload"]["cause"] == "spool_overflow"
    assert gap[0]["payload"]["dropped"] == 1
    assert not (spool_dir(r.store) / "dropped.json").exists()
    service(r).drain_spool()
    assert len(r.of_type("recording-gap.v1")) == 1


# ---------------------------------------------------------------------------- the periodic tick


def test_tick_ends_abandoned_runs(r: Rig) -> None:
    r.pipeline.handle("pre", payload(tool_raw()))
    r.clock.advance(100_000)
    service(r, abandoned_after_seconds=86_400).tick()
    assert r.of_type("session.ended.v1")[0]["payload"]["reason"] == "abandoned"


def test_tick_survives_a_failing_sweep(r: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(_s: int) -> int:
        raise RuntimeError("x")

    monkeypatch.setattr(r.pipeline, "sweep", broken)
    service(r, abandoned_after_seconds=1).tick()


def test_tick_without_a_sweep_limit_only_drains(r: Rig) -> None:
    spool(r.store, frame(tool_raw(1)), AT)
    service(r).tick()
    assert len(r.of_type("decision.evaluated.v1")) == 1


# ---------------------------------------------------------------------------- 2.CR: every deny is on record


def test_a_busy_guard_deny_is_spooled_and_recorded_as_a_hook_deny(r: Rig) -> None:
    svc = service(r, queue_size=1, wait=0.2)
    holder = threading.Thread(target=lambda: svc.submit(frame(tool_raw(1), rid="held")))
    holder.start()
    deadline = time.monotonic() + 5
    while not svc._queue.full() and time.monotonic() < deadline:
        time.sleep(0.005)
    reply = svc.submit(frame(tool_raw(2), rid="g"))
    holder.join()
    assert json.loads(reply["payload"]["answer"])["deny"] == "engine_unavailable"
    assert len(list(spool_dir(r.store).glob("*.frame"))) == 1  # the deny left evidence
    serve_while(svc, lambda: None)  # the worker drains the spool at start
    denied = r.of_type("denied.v1")
    assert len(denied) == 1
    body = denied[0]["payload"]
    assert (body["enforced_by"], body["decision"]["reason_code"]) == ("hook", "engine_unavailable")
    assert body["recovered"] is True
    assert body["intake"]["span_id"] == "tu-2"


def test_a_guard_frame_that_waited_past_the_hook_deadline_is_recorded_as_the_hook_deny(r: Rig) -> None:
    svc = service(r, hook_deadline_ms=100)
    job_reply: list[dict[str, Any]] = []
    t = threading.Thread(target=lambda: job_reply.append(svc.submit(frame(tool_raw(1)))))
    t.start()
    deadline = time.monotonic() + 5
    while svc._queue.empty() and time.monotonic() < deadline:
        time.sleep(0.005)
    r.clock.advance(1)  # the hook gave up 100 ms ago and printed its static deny
    serve_while(svc, t.join)
    assert r.of_type("decision.evaluated.v1") == []  # no "allow" for a call the hook denied
    (denied,) = r.of_type("denied.v1")
    assert denied["payload"]["enforced_by"] == "hook"


def test_an_unreadable_spool_frame_does_not_kill_the_worker(r: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    spool(r.store, frame(tool_raw(1)), AT)
    (frame_file,) = spool_dir(r.store).glob("*.frame")
    read_bytes = Path.read_bytes

    def unreadable(self: Path) -> bytes:  # chmod 0 does not stop root (the no-network CI job)
        if self == frame_file:
            raise PermissionError(13, "Permission denied", str(self))
        return read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", unreadable)
    svc = service(r)
    result = svc.drain_spool()
    assert result.stopped_at == frame_file.name
    svc.tick()  # never raises
