"""6.4 Idempotent intake and the routing check (IN-63, IN-65; design/approve.md §5.7, Q22).

The retry fixture: identical asks give one request, one ``approval.requested`` event and one delivery job.
A class that routes to no enabled channel is a config error at intake, and nothing is stored.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from agentgovern.approve.bus import Bus
from agentgovern.approve.bus.inproc import InProcBus
from agentgovern.approve.intake import ApprovalIntake
from agentgovern.approve.store.sqlite import DB_NAME
from agentgovern.errors import AgentgovernError
from tests.approve.intake_support import ask_rig, count, make_intake, make_routing
from tests.approve.store.support import Env, open_env
from tests.approve.support import make_action, make_ctx, make_decision

pytestmark = pytest.mark.req("IN-63", "IN-65")

THREADS = 8


@pytest.fixture
def env(tmp_path: Path) -> Iterator[Env]:
    e = open_env(tmp_path)
    yield e
    e.close()


@pytest.fixture
def bus(env: Env) -> InProcBus:
    def lost(kind: str, request_id: str, cause: str) -> None:
        raise AssertionError(f"a job was lost: {kind} {request_id} {cause}")

    return InProcBus(env.clock, lost)


def rows(env: Env) -> int:
    con = sqlite3.connect(env.root / "approvals" / DB_NAME)
    try:
        return int(con.execute("SELECT COUNT(*) FROM requests").fetchone()[0])
    finally:
        con.close()


def jobs(bus: Bus) -> list[Any]:
    return list(bus.consume())


# ---------------------------------------------------------------- IN-63: one request, one event, one job


def test_the_retry_fixture_two_identical_asks_one_request_one_event_one_job(env: Env, bus: InProcBus) -> None:
    stage = make_intake(env, bus=bus)
    first = stage.raise_request(make_action(), make_ctx(), make_decision())
    again = stage.raise_request(make_action(), make_ctx(), make_decision())
    assert again.request_id == first.request_id
    assert (first.kind, again.kind) == ("raised", "pending")
    assert rows(env) == 1
    assert count(env, "approval.requested.v1") == 1
    queued = jobs(bus)
    assert [(j.kind, j.request_id, j.tier, j.channel) for j in queued] == [
        ("deliver", first.request_id, 1, "terminal")
    ]


def test_concurrent_identical_asks_make_one_request_one_event_one_job(env: Env, bus: InProcBus) -> None:
    stage = make_intake(env, bus=bus)
    gate = threading.Barrier(THREADS)
    out: list[Any] = [None] * THREADS

    def ask(i: int) -> None:
        gate.wait()
        try:
            out[i] = stage.raise_request(make_action(), make_ctx(), make_decision())
        except BaseException as exc:
            out[i] = exc

    threads = [threading.Thread(target=ask, args=(i,)) for i in range(THREADS)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    errors = [r for r in out if isinstance(r, BaseException)]
    assert errors == []
    assert len({r.request_id for r in out}) == 1
    assert sorted(r.kind for r in out) == ["pending"] * (THREADS - 1) + ["raised"]
    assert rows(env) == 1
    assert count(env, "approval.requested.v1") == 1
    assert len(jobs(bus)) == 1


def test_a_retry_notifies_nobody(env: Env, bus: InProcBus) -> None:
    stage = make_intake(env, bus=bus)
    stage.raise_request(make_action(), make_ctx(), make_decision())
    for queued in jobs(bus):
        bus.ack(queued)
    for _ in range(5):
        stage.raise_request(make_action(), make_ctx(), make_decision())
    assert jobs(bus) == []
    assert count(env, "approval.requested.v1") == 1


def test_another_session_or_another_action_is_another_request_with_its_own_job(
    env: Env, bus: InProcBus
) -> None:
    stage = make_intake(env, bus=bus)
    ids = {stage.raise_request(make_action(), make_ctx(), make_decision()).request_id}
    ctx = make_ctx(session_id="s2")
    other_session = make_action().model_copy(update={"ctx": ctx})
    ids.add(stage.raise_request(other_session, ctx, make_decision()).request_id)
    ids.add(stage.raise_request(make_action({"sql": "drop table u"}), make_ctx(), make_decision()).request_id)
    assert len(ids) == 3
    assert rows(env) == 3
    assert count(env, "approval.requested.v1") == 3
    assert len(jobs(bus)) == 3


def test_without_a_bus_the_request_is_raised_and_no_job_is_made(env: Env) -> None:
    stage = make_intake(env)
    assert stage.raise_request(make_action(), make_ctx(), make_decision()).kind == "raised"
    assert count(env, "approval.requested.v1") == 1


def test_a_bus_without_a_clock_is_refused(env: Env, bus: InProcBus) -> None:
    with pytest.raises(ValueError, match="clock"):
        ApprovalIntake(env.store, make_routing(), bus=bus)


def test_a_bus_that_cannot_take_the_job_does_not_fail_the_ask(env: Env) -> None:
    class Broken:
        def publish(self, job: object) -> None:
            raise OSError("spool is full")

        def consume(self) -> Iterator[Any]:
            return iter(())

        def ack(self, job: object) -> None:
            return None

        def close(self) -> None:
            return None

    stage = make_intake(env, bus=Broken())
    raised = stage.raise_request(make_action(), make_ctx(), make_decision())
    assert raised.kind == "raised"
    assert rows(env) == 1


# ---------------------------------------------------------------- IN-65: the routing check


def test_a_class_with_no_enabled_channel_is_channel_not_configured_and_stores_nothing(
    env: Env, bus: InProcBus
) -> None:
    stage = make_intake(env, routing=make_routing(terminal=False), bus=bus)
    with pytest.raises(AgentgovernError) as err:
        stage.raise_request(make_action(), make_ctx(), make_decision())
    assert err.value.reason == "channel_not_configured"
    assert rows(env) == 0
    assert count(env, "approval.requested.v1") == 0
    assert jobs(bus) == []


def test_a_class_with_no_approver_is_a_config_error_and_stores_nothing(env: Env) -> None:
    stage = make_intake(env, routing=make_routing(members=()))
    with pytest.raises(AgentgovernError) as err:
        stage.raise_request(make_action(), make_ctx(), make_decision())
    assert err.value.reason == "config_invalid"
    assert rows(env) == 0


def test_a_configured_channel_that_is_down_still_accepts_the_request(env: Env, bus: InProcBus) -> None:
    """The channel is enabled, so the check passes; a failed delivery later leaves the deadline in force."""
    stage = make_intake(env, bus=bus)
    raised = stage.raise_request(make_action(), make_ctx(), make_decision())
    assert raised.record.expires_at == "2030-01-01T00:05:00+00:00"
    env.advance(301)
    got = env.store.get(raised.request_id)
    assert got is not None
    assert got.state.value == "expired"


# ---------------------------------------------------------------- through the pipeline


def test_the_pipeline_denies_an_ask_whose_class_has_no_channel_and_stores_nothing(tmp_path: Path) -> None:
    with ask_rig(tmp_path, make_decision(), routing=make_routing(terminal=False)) as a:
        answer = a.send(1)["answer"]
        assert a.denied_with(answer) == "channel_not_configured"
        assert a.store.list_pending() == []
        assert a.rig.of_type("approval.requested.v1") == []


def test_the_pipeline_keeps_the_config_error_code_for_a_class_with_no_approver(tmp_path: Path) -> None:
    with ask_rig(tmp_path, make_decision(), routing=make_routing(members=())) as a:
        assert a.denied_with(a.send(1)["answer"]) == "config_invalid"
        assert a.store.list_pending() == []
