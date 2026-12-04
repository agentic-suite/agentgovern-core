"""Session, run and subagent records (WBS 2.9, IN-9a, IN-15, IN-16; design/intake.md §10)."""

from __future__ import annotations

import hashlib
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from agentgovern.clock import FakeClock
from agentgovern.context import valid_traceparent
from agentgovern.errors import AgentgovernError
from agentgovern.intake.sessions import (
    CLAUDE_CODE_END_GAPS,
    Origin,
    RunRecord,
    SessionTracker,
    SubagentClosed,
    claude_code_end_reason,
    trace_id_for,
)
from agentgovern.registry import AgentRegistry

pytestmark = pytest.mark.req("IN-9a", "IN-15", "IN-16")

T0 = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
ORIGIN = Origin(agent_id="claude_code:abc", harness="claude_code", project="/work/proj")


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(T0)


@pytest.fixture
def tracker(tmp_path: Path, clock: FakeClock) -> SessionTracker:
    return SessionTracker(AgentRegistry(tmp_path / "store", clock), clock, rng=random.Random(7))  # noqa: S311 - seeded for reproducible ids


def test_start_opens_run_and_writes_started(tracker: SessionTracker) -> None:
    opened = tracker.start_session("s1", ORIGIN, source="startup", model="m")
    assert opened.event.source == "startup"
    assert opened.event.model == "m"
    assert opened.event.parent is None
    assert opened.run.start == "seen"
    assert opened.run.context.session_id == "s1"
    assert opened.run.context.parent_run_id is None
    assert tracker.current_run("s1") == opened.run


def test_map_survives_restart(tmp_path: Path, clock: FakeClock) -> None:
    reg = AgentRegistry(tmp_path / "store", clock)
    first = SessionTracker(reg, clock).start_session("s1", ORIGIN, source="startup")
    again = SessionTracker(AgentRegistry(tmp_path / "store", clock), clock)
    assert again.current_run("s1") == first.run
    assert again.get_run(first.run.context.run_id) == first.run


def test_agent_registered_on_start(tracker: SessionTracker) -> None:
    tracker.start_session("s1", ORIGIN, source="startup")
    assert tracker.registry.get(ORIGIN.agent_id) is not None


def test_missing_start_is_not_synthesized(tracker: SessionTracker) -> None:
    seen = tracker.observe("s9", ORIGIN)
    assert seen.run.start == "absent"
    assert seen.opened is True
    assert seen.run.source is None
    again = tracker.observe("s9", ORIGIN)
    assert again.opened is False
    assert again.run.context.run_id == seen.run.context.run_id


def test_activity_moves_last_seen_forward_only(tracker: SessionTracker, clock: FakeClock) -> None:
    tracker.start_session("s1", ORIGIN, source="startup")
    clock.advance(60)
    run = tracker.observe("s1", ORIGIN).run
    assert run.last_activity == T0 + timedelta(seconds=60)
    clock.jump_wall(timedelta(seconds=-30))
    assert tracker.observe("s1", ORIGIN).run.last_activity == T0 + timedelta(seconds=60)


@pytest.mark.parametrize(
    ("reason", "harness_reason"),
    [
        ("completed", "prompt_input_exit"),
        ("interrupted-by-user", "ctrl_c"),
        ("errored", "crash"),
        ("unknown", "other"),
    ],
)
def test_end_reasons_are_distinct(tracker: SessionTracker, reason: str, harness_reason: str) -> None:
    tracker.start_session("s1", ORIGIN, source="startup")
    closed = tracker.end_session("s1", ORIGIN, reason=reason, harness_reason=harness_reason)  # type: ignore[arg-type]
    assert closed.event.reason == reason
    assert closed.event.harness_reason == harness_reason
    assert closed.run.end_reason == reason
    assert closed.run.ended_at == T0
    assert tracker.current_run("s1") is None


def test_abandoned_written_by_sweep(tracker: SessionTracker, clock: FakeClock) -> None:
    tracker.start_session("quiet", ORIGIN, source="startup")
    tracker.start_session("busy", ORIGIN, source="startup")
    clock.advance(86_000)
    tracker.observe("busy", ORIGIN)
    clock.advance(500)
    swept = tracker.sweep_abandoned(86_400)
    assert [c.run.context.session_id for c in swept] == ["quiet"]
    assert swept[0].event.reason == "abandoned"
    assert swept[0].event.harness_reason is None
    assert tracker.current_run("busy") is not None
    assert tracker.sweep_abandoned(86_400) == []


def test_sweep_closes_open_subagents_silently(tracker: SessionTracker, clock: FakeClock) -> None:
    tracker.start_session("s1", ORIGIN, source="startup")
    child = tracker.start_subagent("s1", ORIGIN, subagent_id="a1", subagent_type="Explore").run
    clock.advance(90_000)
    swept = tracker.sweep_abandoned(86_400)
    assert len(swept) == 1
    stored = tracker.get_run(child.context.run_id)
    assert stored is not None
    assert stored.ended_at is not None
    assert stored.end_reason == "abandoned"


def test_sweep_closes_orphan_subagent(tracker: SessionTracker, clock: FakeClock) -> None:
    tracker.start_session("s1", ORIGIN, source="startup")
    child = tracker.start_subagent("s1", ORIGIN, subagent_id="a1", subagent_type="t").run
    tracker.end_session("s1", ORIGIN, reason="completed")
    tracker.registry.save_run(child.context.run_id, "s1", child.model_dump_json(), is_open=True)
    clock.advance(90_000)
    assert tracker.sweep_abandoned(86_400) == []
    stored = tracker.get_run(child.context.run_id)
    assert stored is not None
    assert stored.end_reason == "abandoned"


def test_end_without_open_run_does_not_invent_start(tracker: SessionTracker) -> None:
    closed = tracker.end_session("s5", ORIGIN, reason="completed", harness_reason="logout")
    assert closed.run.start == "absent"
    assert closed.run.end_reason == "completed"


def test_event_after_end_opens_new_absent_run(tracker: SessionTracker) -> None:
    first = tracker.start_session("s1", ORIGIN, source="startup").run
    tracker.end_session("s1", ORIGIN, reason="completed")
    seen = tracker.observe("s1", ORIGIN)
    assert seen.opened is True
    assert seen.run.start == "absent"
    assert seen.run.context.run_id != first.context.run_id


def test_claude_code_mapping() -> None:
    for harness_reason in ("prompt_input_exit", "logout", "clear", "resume"):
        assert claude_code_end_reason(harness_reason) == "completed"
    assert claude_code_end_reason("other") == "unknown"
    assert claude_code_end_reason("something_new") == "unknown"
    assert claude_code_end_reason(None) == "unknown"
    assert CLAUDE_CODE_END_GAPS == ("interrupted-by-user", "errored")


def test_resume_with_exposed_parent_links(tracker: SessionTracker) -> None:
    parent = tracker.start_session("old", ORIGIN, source="startup").run
    tracker.end_session("old", ORIGIN, reason="completed", harness_reason="resume")
    child = tracker.start_session("new", ORIGIN, source="resume", parent_session_id="old")
    assert child.event.parent_session_id == "old"
    assert child.event.parent is None
    assert child.run.context.parent_run_id == parent.context.run_id


def test_fork_with_unknown_parent_run_keeps_session_link(tracker: SessionTracker) -> None:
    child = tracker.start_session("new", ORIGIN, source="fork", parent_session_id="never-seen")
    assert child.event.parent_session_id == "never-seen"
    assert child.run.context.parent_run_id is None


@pytest.mark.parametrize("source", ["resume", "fork"])
def test_resume_or_fork_without_parent_says_why(tracker: SessionTracker, source: str) -> None:
    child = tracker.start_session("new", ORIGIN, source=source)
    assert child.event.parent_session_id is None
    assert child.event.parent == "not_reported_by_harness"


def test_startup_has_no_parent_reason(tracker: SessionTracker) -> None:
    assert tracker.start_session("s", ORIGIN, source="startup").event.parent is None


def test_parent_chain_is_followed(tracker: SessionTracker) -> None:
    a = tracker.start_session("a", ORIGIN, source="startup").run
    b = tracker.start_session("b", ORIGIN, source="resume", parent_session_id="a").run
    c = tracker.start_session("c", ORIGIN, source="fork", parent_session_id="b").run
    sub = tracker.start_subagent("c", ORIGIN, subagent_id="x", subagent_type="t").run
    ids = [r.context.run_id for r in tracker.parent_chain(sub.context.run_id)]
    assert ids == [c.context.run_id, b.context.run_id, a.context.run_id]
    assert tracker.parent_chain(a.context.run_id) == []
    assert tracker.parent_chain("01ARZ3NDEKTSV4RRFFQ69G5FAV") == []


def test_parent_chain_stops_on_cycle(tracker: SessionTracker) -> None:
    a = tracker.start_session("a", ORIGIN, source="startup").run
    looped = a.model_copy(
        update={"context": a.context.model_copy(update={"parent_run_id": a.context.run_id})}
    )
    tracker.registry.save_run(a.context.run_id, "a", looped.model_dump_json(), is_open=True)
    assert tracker.parent_chain(a.context.run_id) == []


def test_same_session_resume_links_previous_run(tracker: SessionTracker) -> None:
    first = tracker.start_session("s", ORIGIN, source="startup").run
    second = tracker.start_session("s", ORIGIN, source="resume", parent_session_id="s").run
    assert second.context.parent_run_id == first.context.run_id
    assert tracker.current_run("s") == second


def test_subagent_identity_and_parent(tracker: SessionTracker) -> None:
    main = tracker.start_session("s1", ORIGIN, source="startup").run
    sub = tracker.start_subagent("s1", ORIGIN, subagent_id="a1", subagent_type="Explore")
    assert sub.event.subagent_id == "a1"
    assert sub.event.subagent_type == "Explore"
    ctx = sub.run.context
    assert ctx.parent_run_id == main.context.run_id
    assert ctx.session_id == "s1"
    assert ctx.agent_id == main.context.agent_id
    assert ctx.run_id != main.context.run_id
    assert sub.run.kind == "subagent"
    assert sub.run.subagent_id == "a1"


def test_subagent_shares_trace_id(tracker: SessionTracker) -> None:
    main = tracker.start_session("s1", ORIGIN, source="startup").run
    sub = tracker.start_subagent("s1", ORIGIN, subagent_id="a1", subagent_type=None).run
    assert main.trace_id == sub.trace_id == trace_id_for("s1")
    assert len(main.trace_id) == 32
    assert main.trace_id == hashlib.sha256(b"s1").hexdigest()[:32]  # design 10: sha256(session_id)[:32]
    for run in (main, sub):
        tp = run.context.traceparent
        assert tp is not None
        assert valid_traceparent(tp)
        assert tp.split("-")[1] == main.trace_id
    assert main.context.traceparent != sub.context.traceparent
    assert trace_id_for("s2") != trace_id_for("s1")


def test_subagent_start_without_session_opens_absent_parent(tracker: SessionTracker) -> None:
    sub = tracker.start_subagent("s2", ORIGIN, subagent_id="a1", subagent_type="x").run
    parent = tracker.current_run("s2")
    assert parent is not None
    assert parent.start == "absent"
    assert sub.context.parent_run_id == parent.context.run_id


def test_duplicate_subagent_start_reuses_child(tracker: SessionTracker) -> None:
    tracker.start_session("s1", ORIGIN, source="startup")
    one = tracker.start_subagent("s1", ORIGIN, subagent_id="a1", subagent_type="t").run
    two = tracker.start_subagent("s1", ORIGIN, subagent_id="a1", subagent_type="t").run
    assert one.context.run_id == two.context.run_id


def test_observe_with_subagent_id_gets_child_identity(tracker: SessionTracker) -> None:
    tracker.start_session("s1", ORIGIN, source="startup")
    sub = tracker.start_subagent("s1", ORIGIN, subagent_id="a1", subagent_type="Explore").run
    seen = tracker.observe("s1", ORIGIN, subagent_id="a1")
    assert seen.run.context.run_id == sub.context.run_id
    assert seen.subagent == {"id": "a1", "type": "Explore"}
    assert tracker.observe("s1", ORIGIN).subagent is None


def test_observe_unknown_subagent_falls_back_to_session_run(tracker: SessionTracker) -> None:
    main = tracker.start_session("s1", ORIGIN, source="startup").run
    seen = tracker.observe("s1", ORIGIN, subagent_id="ghost")
    assert seen.run.context.run_id == main.context.run_id
    assert seen.subagent == {"id": "ghost", "type": None}


def test_subagent_stop(tracker: SessionTracker, clock: FakeClock) -> None:
    tracker.start_session("s1", ORIGIN, source="startup")
    tracker.start_subagent("s1", ORIGIN, subagent_id="a1", subagent_type="Explore")
    clock.advance(5)
    stopped = tracker.stop_subagent("s1", subagent_id="a1", subagent_type=None)
    assert stopped is not None
    assert stopped.event.subagent_id == "a1"
    assert stopped.event.subagent_type == "Explore"
    assert stopped.run.ended_at == T0 + timedelta(seconds=5)
    assert tracker.stop_subagent("s1", subagent_id="a1", subagent_type=None) is None


def test_stop_unknown_subagent_is_none(tracker: SessionTracker) -> None:
    assert tracker.stop_subagent("nope", subagent_id="a1", subagent_type=None) is None


def test_end_session_closes_children(tracker: SessionTracker) -> None:
    tracker.start_session("s1", ORIGIN, source="startup")
    child = tracker.start_subagent("s1", ORIGIN, subagent_id="a1", subagent_type="t").run
    tracker.end_session("s1", ORIGIN, reason="completed")
    stored = tracker.get_run(child.context.run_id)
    assert stored is not None
    assert stored.ended_at is not None
    assert stored.end_reason == "completed"


def test_invalid_session_id_rejected(tracker: SessionTracker) -> None:
    with pytest.raises(AgentgovernError):
        tracker.start_session("", ORIGIN, source="startup")


def test_unknown_harness_rejected(tracker: SessionTracker) -> None:
    with pytest.raises(AgentgovernError):
        tracker.start_session("s", Origin(agent_id="x", harness="nope", project="/p"), source="startup")


def test_stored_run_that_is_not_valid_is_an_error(tracker: SessionTracker) -> None:
    tracker.registry.save_run("R1", "s1", "{not json", is_open=True)
    with pytest.raises(AgentgovernError):
        tracker.current_run("s1")


def test_run_record_round_trips(tracker: SessionTracker) -> None:
    run = tracker.start_session("s1", ORIGIN, source="startup").run
    assert RunRecord.model_validate_json(run.model_dump_json()) == run


def test_default_clock_and_rng(tmp_path: Path) -> None:
    t = SessionTracker(AgentRegistry(tmp_path / "store"))
    assert t.start_session("s", ORIGIN, source="startup").run.context.run_id


# ---- subagents still open when the session ends (2.CR M2-CR-SES-3) ------------------------------


def test_end_session_returns_a_stop_for_every_open_subagent(tracker: SessionTracker) -> None:
    tracker.start_session("s1", ORIGIN, source="startup")
    tracker.start_subagent("s1", ORIGIN, subagent_id="a1", subagent_type="Explore")
    tracker.start_subagent("s1", ORIGIN, subagent_id="a2", subagent_type=None)
    tracker.stop_subagent("s1", subagent_id="a2", subagent_type=None)
    closed = tracker.end_session("s1", ORIGIN, reason="unknown")
    assert [(s.event.subagent_id, s.event.subagent_type) for s in closed.subagents] == [("a1", "Explore")]
    assert closed.subagents[0].run.end_reason == "unknown"
    assert closed.subagents[0].run.ended_at is not None


def test_the_sweep_returns_a_stop_with_reason_abandoned(tracker: SessionTracker, clock: FakeClock) -> None:
    tracker.start_session("s1", ORIGIN, source="startup")
    tracker.start_subagent("s1", ORIGIN, subagent_id="a1", subagent_type="t")
    clock.advance(90_000)
    (swept,) = tracker.sweep_abandoned(86_400)
    assert [s.event.subagent_id for s in swept.subagents] == ["a1"]
    assert swept.subagents[0].run.end_reason == "abandoned"


def test_the_sweep_reports_an_orphan_subagent(tracker: SessionTracker, clock: FakeClock) -> None:
    tracker.start_session("s1", ORIGIN, source="startup")
    child = tracker.start_subagent("s1", ORIGIN, subagent_id="a1", subagent_type="t").run
    tracker.end_session("s1", ORIGIN, reason="completed")
    tracker.registry.save_run(child.context.run_id, "s1", child.model_dump_json(), is_open=True)
    clock.advance(90_000)
    orphans: list[SubagentClosed] = []
    assert tracker.sweep_abandoned(86_400, orphans=orphans) == []
    assert [o.event.subagent_id for o in orphans] == ["a1"]
    assert orphans[0].run.end_reason == "abandoned"


# ---- a second SessionStart on an open run (2.CR M2-CR-SES-4) -------------------------------------


@pytest.mark.parametrize(
    ("source", "reason"), [("resume", "completed"), ("clear", "completed"), ("startup", "unknown")]
)
def test_a_second_start_ends_the_previous_run(tracker: SessionTracker, source: str, reason: str) -> None:
    first = tracker.start_session("s", ORIGIN, source="startup").run
    sub = tracker.start_subagent("s", ORIGIN, subagent_id="a1", subagent_type="t").run
    second = tracker.start_session("s", ORIGIN, source=source)
    assert second.previous is not None
    assert second.previous.run.context.run_id == first.context.run_id
    assert second.previous.event.reason == reason
    assert second.previous.event.harness_reason is None
    stored = tracker.get_run(first.context.run_id)
    assert stored is not None
    assert (stored.ended_at, stored.end_reason) == (T0, reason)
    assert [s.run.context.run_id for s in second.previous.subagents] == [sub.context.run_id]
    assert tracker.current_run("s") == second.run
    assert tracker.sweep_abandoned(86_400) == []  # nothing is left for the 24 h sweep


def test_a_first_start_has_no_previous_run(tracker: SessionTracker) -> None:
    assert tracker.start_session("s", ORIGIN, source="startup").previous is None
    tracker.end_session("s", ORIGIN, reason="completed")
    assert tracker.start_session("s", ORIGIN, source="resume").previous is None
