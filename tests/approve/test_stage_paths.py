"""6.17 and 6.8 The approval stage's threads, failures and start-up (AP-5, AP-95; approve.md §5.8, §17).

``test_stage.py`` drives the stage with ``pump``. This file covers the daemon's two threads (a pass that fails
must not end them), the pump that never reaches its caller, the jobs a restart does not rebuild, and what
``open_stage`` releases when it cannot finish.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import timedelta
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest

from agentgovern import layout
from agentgovern.approve import stage as stage_module
from agentgovern.approve.bus.inproc import InProcBus
from agentgovern.approve.flood import DELIVERED_TYPE
from agentgovern.approve.lifecycle import EXPIRED_TYPE
from agentgovern.approve.scheduler import MARKER
from agentgovern.approve.stage import open_stage, unavailable
from agentgovern.approve.store import load_store
from agentgovern.clock import FakeClock, TimeGuard
from agentgovern.config import Config
from agentgovern.errors import AgentgovernError
from tests.approve.store.support import START, open_ledger
from tests.approve.test_stage import Staged, open_staged

pytestmark = pytest.mark.req("AP-5", "AP-95")


@pytest.fixture
def staged(tmp_path: Path) -> Iterator[Staged]:
    made = open_staged(tmp_path / "store")
    yield made
    made.close()


class Ticker(threading.Event):
    """A stop event whose waits do not wait: a thread loops as fast as it can until the test sets it."""

    def __init__(self) -> None:
        super().__init__()
        self.waits: list[float | None] = []

    def wait(self, timeout: float | None = None) -> bool:
        self.waits.append(timeout)
        time.sleep(0.0005)
        return self.is_set()


def until(condition: Callable[[], bool], seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.005)
    return condition()


def thread_names() -> list[str]:
    return sorted(t.name for t in threading.enumerate() if t.name.startswith("agentgovern-approve-"))


# ---------------------------------------------------------------- pump: a failure never reaches the caller


def test_a_pump_whose_drain_fails_is_logged_and_the_next_pump_goes_on(
    staged: Staged, monkeypatch: pytest.MonkeyPatch
) -> None:
    staged.ask()
    real = staged.stage.consumer.drain
    calls = {"n": 0}

    def flaky() -> Any:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("the store was busy")
        return real()

    monkeypatch.setattr(staged.stage.consumer, "drain", flaky)
    staged.stage.pump()  # raises nothing
    assert staged.records(DELIVERED_TYPE) == []
    staged.stage.pump()
    assert len(staged.records(DELIVERED_TYPE)) == 1


def test_a_pump_whose_scheduler_pass_fails_does_not_reach_the_caller(
    staged: Staged, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_a: Any) -> Any:
        raise OSError("disk")

    monkeypatch.setattr(staged.stage.scheduler, "recover", broken)
    monkeypatch.setattr(staged.stage.scheduler, "tick", broken)
    staged.stage.pump()
    staged.stage.pump()


def test_the_first_pump_is_the_recovery_pass_and_the_next_ones_are_ticks(
    staged: Staged, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[str] = []
    monkeypatch.setattr(staged.stage.scheduler, "recover", lambda: seen.append("recover"))
    monkeypatch.setattr(staged.stage.scheduler, "tick", lambda: seen.append("tick"))
    for _ in range(3):
        staged.stage.pump()
    assert seen == ["recover", "tick", "tick"]


def test_a_request_overdue_at_start_is_expired_with_the_recovered_marker_by_the_first_pump(
    tmp_path: Path,
) -> None:
    """AP-5: the library's first pump recovers what the last run left past its deadline."""
    first = open_staged(tmp_path / "store")
    rid = first.ask()
    first.close()
    first.clock.advance(timedelta(seconds=400))
    again = open_staged(tmp_path / "store", first.clock)
    again.stage.pump()
    (event,) = again.records(EXPIRED_TYPE)
    assert event["payload"]["request_id"] == rid
    assert event["payload"]["marker"] == MARKER
    again.close()


def test_a_recovery_pass_that_fails_is_retried_until_it_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AP-5: the recovered flag is set only once ``recover`` has returned, so a failed pass is not skipped
    and what was overdue at start is still expired once, with the marker, never by a plain tick."""
    first = open_staged(tmp_path / "store")
    rid = first.ask()
    first.close()
    first.clock.advance(timedelta(seconds=400))
    again = open_staged(tmp_path / "store", first.clock)
    real = again.stage.scheduler.recover
    seen: list[str] = []

    def flaky() -> Any:
        seen.append("recover")
        if len(seen) == 1:
            raise OSError("the store was busy")
        return real()

    monkeypatch.setattr(again.stage.scheduler, "recover", flaky)
    again.stage.pump()  # the pass fails and says nothing to the caller
    assert again.records(EXPIRED_TYPE) == []
    again.stage.pump()  # so the next pump is the recovery pass again, not a tick
    again.stage.pump()
    assert seen == ["recover", "recover"]
    (event,) = again.records(EXPIRED_TYPE)
    assert event["payload"]["request_id"] == rid
    assert event["payload"]["marker"] == MARKER
    again.close()


# ---------------------------------------------------------------- the daemon's threads


def test_start_runs_both_threads_once_and_stop_ends_them_and_may_be_repeated(tmp_path: Path) -> None:
    made = open_staged(tmp_path / "store")
    try:
        rid = made.ask()
        made.stage.start()
        made.stage.start()  # a second start adds nothing
        assert thread_names() == ["agentgovern-approve-consumer", "agentgovern-approve-scheduler"]
        assert until(lambda: len(made.records(DELIVERED_TYPE)) == 1)
        made.stage.stop()
        made.stage.stop()
        assert thread_names() == []
        (event,) = made.records(DELIVERED_TYPE)
        assert event["payload"]["request_id"] == rid
    finally:
        made.close()


def test_stop_is_safe_when_start_never_ran(staged: Staged) -> None:
    staged.stage.stop()
    staged.stage.stop()
    assert thread_names() == []


def test_the_threads_run_until_the_event_the_daemon_hands_in_is_set(tmp_path: Path) -> None:
    made = open_staged(tmp_path / "store")
    try:
        halt = Ticker()
        made.stage.start(halt)
        assert until(lambda: len(halt.waits) >= 4)
        assert thread_names() != []
        halt.set()
        made.stage.stop()
        assert thread_names() == []
    finally:
        made.close()


def test_a_scheduler_pass_that_fails_does_not_end_the_scheduler_thread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A thread that died would stop every deadline: the pass is logged and tried again."""
    made = open_staged(tmp_path / "store")
    halt = Ticker()
    ticks = {"n": 0}

    def boom() -> Any:
        ticks["n"] += 1
        raise RuntimeError("busy")

    monkeypatch.setattr(made.stage.scheduler, "tick", boom)
    try:
        made.stage.start(halt)
        assert until(lambda: ticks["n"] >= 3)
        assert any(t.name == "agentgovern-approve-scheduler" and t.is_alive() for t in threading.enumerate())
    finally:
        halt.set()
        made.stage.stop()
        made.close()
    assert thread_names() == []


def test_a_scheduler_that_cannot_recover_keeps_retrying_and_never_ticks_unmarked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AP-5: the thread survives a failed recovery pass and retries it; it does not fall back to a plain
    tick, which would fire overdue timers without the recovered marker."""
    made = open_staged(tmp_path / "store")
    halt = Ticker()
    ticks = {"n": 0}
    recovers = {"n": 0}

    def recover() -> Any:
        recovers["n"] += 1
        raise OSError("down")

    def tick() -> Any:
        ticks["n"] += 1

    monkeypatch.setattr(made.stage.scheduler, "recover", recover)
    monkeypatch.setattr(made.stage.scheduler, "tick", tick)
    try:
        made.stage.start(halt)
        assert until(lambda: recovers["n"] >= 2)
        assert ticks["n"] == 0
    finally:
        halt.set()
        made.stage.stop()
        made.close()


def test_a_consumer_pass_that_fails_does_not_end_the_consumer_thread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    made = open_staged(tmp_path / "store")
    halt = Ticker()
    drains = {"n": 0}

    def boom() -> Any:
        drains["n"] += 1
        raise RuntimeError("busy")

    monkeypatch.setattr(made.stage.consumer, "drain", boom)
    try:
        made.stage.start(halt)
        assert until(lambda: drains["n"] >= 3)
        assert any(t.name == "agentgovern-approve-consumer" and t.is_alive() for t in threading.enumerate())
    finally:
        halt.set()
        made.stage.stop()
        made.close()
    assert thread_names() == []


# ---------------------------------------------------------------- what a restart does not rebuild


def test_a_restart_with_the_terminal_off_rebuilds_no_delivery_job(tmp_path: Path) -> None:
    """§17.3: a pending request whose tier has no enabled channel gets no ``deliver`` job. It is not an
    error either: the request waits for its deadline."""
    from tests.approve.intake_support import make_routing  # noqa: PLC0415 - next to its only use

    first = open_staged(tmp_path / "store")
    rid = first.ask()
    first.close()
    again = open_staged(tmp_path / "store", first.clock, routing=make_routing(terminal=False))
    again.stage.pump()
    again.stage.pump()
    assert again.records(DELIVERED_TYPE) == []
    assert again.records("agentgovern.approval.delivery-failed.v1") == []
    record = again.stage.store.read(rid)
    assert record is not None
    assert record.state.value == "pending"
    again.close()


def test_a_restart_whose_routing_lacks_the_class_of_a_pending_request_rebuilds_nothing(
    tmp_path: Path,
) -> None:
    from tests.approve.intake_support import make_routing  # noqa: PLC0415 - next to its only use

    first = open_staged(tmp_path / "store")
    first.ask()
    first.close()
    bare = replace(make_routing(), classes=MappingProxyType({}))
    again = open_staged(tmp_path / "store", first.clock, routing=bare)
    again.stage.pump()
    assert again.records(DELIVERED_TYPE) == []
    again.close()


# ---------------------------------------------------------------- open_stage releases what it opened


@dataclass
class Opened:
    root: Path
    guard: TimeGuard
    closed: list[str]


@pytest.fixture
def opened(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Opened:
    root = tmp_path / "store"
    layout.ensure_store(root)
    guard = TimeGuard(FakeClock(START))
    real_load = load_store
    closed: list[str] = []

    def spying_load(*args: Any, **kw: Any) -> Any:
        store = real_load(*args, **kw)
        real_close = store.close

        def close() -> None:
            closed.append("store")
            real_close()

        monkeypatch.setattr(store, "close", close)
        return store

    monkeypatch.setattr("agentgovern.approve.stage.load_store", spying_load)
    real_bus_close = InProcBus.close

    def spying_bus_close(self: InProcBus) -> None:
        closed.append("bus")
        real_bus_close(self)

    monkeypatch.setattr(InProcBus, "close", spying_bus_close)
    return Opened(root, guard, closed)


def test_a_routing_that_does_not_load_closes_the_store_and_raises(opened: Opened) -> None:
    ledger = open_ledger(opened.root, opened.guard)

    def routing() -> Any:
        raise AgentgovernError("config_invalid", what="Bad.", now="Nothing started.", next_step="Fix it.")

    try:
        with pytest.raises(AgentgovernError) as raised:
            open_stage(opened.root, Config(), ledger=ledger, guard=opened.guard, routing=routing)
        assert raised.value.reason == "config_invalid"
        assert opened.closed == ["store"]  # no bus was built yet
    finally:
        ledger.close()


def test_a_stage_that_fails_after_its_bus_exists_closes_the_bus_and_the_store(
    opened: Opened, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.approve.intake_support import make_routing  # noqa: PLC0415 - next to its only use

    def broken(*_a: Any) -> int:
        raise RuntimeError("the store refused")

    monkeypatch.setattr(stage_module, "republish_digests", broken)
    ledger = open_ledger(opened.root, opened.guard)
    routing = make_routing()
    try:
        with pytest.raises(RuntimeError, match="the store refused"):
            open_stage(opened.root, Config(), ledger=ledger, guard=opened.guard, routing=lambda: routing)
        assert opened.closed == ["bus", "store"]
    finally:
        ledger.close()


def test_a_failed_open_can_be_tried_again_over_the_same_store(
    opened: Opened, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.approve.intake_support import make_routing  # noqa: PLC0415 - next to its only use

    def broken(*_a: Any) -> int:
        raise OSError("the store was locked")

    routing = make_routing()
    ledger = open_ledger(opened.root, opened.guard)
    try:
        monkeypatch.setattr(stage_module, "republish_digests", broken)
        with pytest.raises(OSError, match="locked"):
            open_stage(opened.root, Config(), ledger=ledger, guard=opened.guard, routing=lambda: routing)
        monkeypatch.undo()
        stage = open_stage(opened.root, Config(), ledger=ledger, guard=opened.guard, routing=lambda: routing)
        stage.close()
    finally:
        ledger.close()


# ---------------------------------------------------------------- what the logs carry for a failed open


def test_an_unavailable_stage_is_named_by_its_reason_or_its_class_never_its_message() -> None:
    refusal = AgentgovernError("audit_sink_error", what="Down.", now="Nothing.", next_step="Fix it.")
    assert unavailable(refusal) == "audit_sink_error"
    assert unavailable(OSError("/home/someone/.agentgovern/secret")) == "OSError"
    assert "secret" not in json.dumps(unavailable(KeyError("secret")))


class _Passes(threading.Event):
    """A halt event that never sleeps and stops the loop after ``n`` passes."""

    def __init__(self, n: int) -> None:
        super().__init__()
        self.left = n

    def wait(self, timeout: float | None = None) -> bool:
        self.left -= 1
        if self.left <= 0:
            self.set()
        return self.is_set()


def test_the_scheduler_thread_retries_a_failed_recovery_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AP-5, the daemon's scheduler thread: a recovery pass that fails is retried, not replaced by a tick, so
    what was overdue at start still expires once, with the recovered marker."""
    first = open_staged(tmp_path / "store")
    rid = first.ask()
    first.close()
    first.clock.advance(timedelta(seconds=400))
    again = open_staged(tmp_path / "store", first.clock)
    real = again.stage.scheduler.recover
    seen: list[str] = []

    def flaky() -> Any:
        seen.append("recover")
        if len(seen) == 1:
            raise OSError("the store was busy")
        return real()

    monkeypatch.setattr(again.stage.scheduler, "recover", flaky)
    again.stage._schedule(_Passes(3))
    assert seen == ["recover", "recover"]
    (event,) = again.records(EXPIRED_TYPE)
    assert event["payload"]["request_id"] == rid
    assert event["payload"]["marker"] == MARKER
    again.close()
