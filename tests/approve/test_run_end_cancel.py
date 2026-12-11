"""AP-7, Q23 (b): a run or session end cancels that run's pending requests, and no other run's (6.9).

"Never an orphaned pending request": a human is not asked to approve an action whose agent is gone. The end
comes from a ``SessionEnd`` frame, from a ``SessionStart`` that replaces the open run, or from the daemon's
abandoned sweep. The cancel is the store's own ``cancel`` edge: ``cancelled``, ``request_cancelled`` and one
``approval.cancelled`` event.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from agentgovern.approve.contract import State
from tests.approve.intake_support import AskRig, ask_rig
from tests.approve.support import make_decision
from tests.intake.hook_support import payload, raw_event

pytestmark = pytest.mark.req("AP-7")


def end_session(a: AskRig, session: str = "s1") -> None:
    reply = a.rig.pipeline.handle(
        "event", payload(raw_event("SessionEnd", session, reason="other"), "record")
    )
    assert reply.ok


def pending_of(a: AskRig, session: str) -> list[str]:
    return [r.request_id for r in a.store.list_pending() if r.ctx.session_id == session]


def state_of(a: AskRig, request_id: str) -> State:
    record = a.store.read(request_id)
    assert record is not None
    return record.state


def test_a_session_end_cancels_its_pending_request(tmp_path: Path) -> None:
    with ask_rig(tmp_path, make_decision()) as a:
        a.send(1)
        (rid,) = pending_of(a, "s1")
        end_session(a)
        record = a.store.read(rid)
        assert record is not None
        assert record.state is State.CANCELLED
        assert record.resolution is not None
        assert (record.resolution.status, record.resolution.reason_code) == (
            "cancelled",
            "request_cancelled",
        )
        assert len(a.rig.of_type("approval.cancelled.v1")) == 1
        assert a.store.list_pending() == []


def test_a_session_end_never_cancels_another_runs_request(tmp_path: Path) -> None:
    with ask_rig(tmp_path, make_decision()) as a:
        a.send(1, session="s1")
        a.send(2, session="s2")
        (mine,) = pending_of(a, "s1")
        (other,) = pending_of(a, "s2")
        end_session(a, "s1")
        assert state_of(a, mine) is State.CANCELLED
        assert state_of(a, other) is State.PENDING
        assert len(a.rig.of_type("approval.cancelled.v1")) == 1


def test_the_abandoned_sweep_cancels_the_requests_of_the_runs_it_ends(tmp_path: Path) -> None:
    with ask_rig(tmp_path, make_decision()) as a:
        a.send(1, session="s1")
        a.rig.clock.advance(150)
        a.send(2, session="s2")  # s2 stays active; s1 has been quiet for 150 s
        a.rig.clock.advance(100)
        (idle,) = pending_of(a, "s1")
        (active,) = pending_of(a, "s2")
        assert a.rig.pipeline.sweep(200) == 1
        assert state_of(a, idle) is State.CANCELLED
        assert state_of(a, active) is State.PENDING
        assert len(a.rig.of_type("approval.cancelled.v1")) == 1


def test_a_new_session_start_cancels_the_requests_of_the_run_it_replaces(tmp_path: Path) -> None:
    with ask_rig(tmp_path, make_decision()) as a:
        a.send(1)
        (rid,) = pending_of(a, "s1")
        reply = a.rig.pipeline.handle(
            "event", payload(raw_event("SessionStart", "s1", source="clear"), "record")
        )
        assert reply.ok
        assert state_of(a, rid) is State.CANCELLED


def test_a_store_that_fails_to_cancel_never_stops_the_session_end_from_being_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with ask_rig(tmp_path, make_decision()) as a:
        a.send(1)

        def boom(*args: object, **kw: object) -> int:
            raise RuntimeError("the store fell over")

        monkeypatch.setattr(a.intake, "cancel_run", boom)
        end_session(a)
        assert len(a.rig.of_type("session.ended.v1")) == 1
