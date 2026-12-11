"""The LangGraph approval leg of the live run record (6.24; design/approve.md 18.2.2; IN-81, G18).

A real LangGraph graph with a scripted model turn (no model is called, no secret is used) and a
``GovernedToolNode`` runs against the real approval stage: the SQLite store, the ledger transaction of an
answer and ``lifecycle.consume``. Only the person is faked (``StageFrames.answer``). This is the test the
``langgraph-range`` workflow runs on each version of the tested range; a green run is what lets
``scripts/live_record.py emit --stages guard,record,approve`` commit an ``approve`` stage as
``live-verified``.

It proves four things end to end: one approved call runs once, an approval of one call does not release a
call with other arguments (a changed argument is a deny), a request nobody answered before its deadline is a
deny, and the resume value is never what lets a call run.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from agentgovern.decision import Outcome
from agentgovern.intake.langgraph import adapter as lg
from agentgovern.intake.langgraph.recorder import LedgerRecorder
from agentgovern.intake.langgraph.toolnode import GovernedToolNode
from tests.approve.stage_harness import StageFrames, StageHarness
from tests.intake.langgraph_support import (
    Counter,
    FixedDecider,
    MemoryRecorder,
    ai,
    build_graph,
    make_tools,
    thread,
    tool_call,
    tool_messages,
)

pytestmark = pytest.mark.req("IN-81", "G18", "AP-2", "AP-6")

OK_VERSIONS = {"langgraph": "1.2.25", "langgraph-prebuilt": "1.1.3"}


class LiveRecorder(MemoryRecorder):
    """The in-memory ledger side of ``MemoryRecorder``, with approvals on the real stage."""

    def __init__(self, harness: StageHarness) -> None:
        super().__init__()
        self.stage = StageFrames(harness)  # type: ignore[assignment]
        self._approvals = LedgerRecorder(lambda: self.stage)  # type: ignore[arg-type,return-value]


@pytest.fixture
def rec(tmp_path: Path) -> Any:
    harness = StageHarness(tmp_path / "approve-store")
    yield LiveRecorder(harness)
    harness.close()


def graph_for(rec: LiveRecorder, counter: Counter, *, order: str = "o1", **node_kw: Any) -> Any:
    guard = lg.LangGraphGuard(
        decider=FixedDecider(Outcome.ASK, "human_gate_required"), recorder=rec, versions=OK_VERSIONS
    )
    node = GovernedToolNode(make_tools(counter), guard=guard, **node_kw)
    return build_graph(node, ai(tool_call("refund", "c1", order_id=order)), InMemorySaver())


def request_id_of(graph: Any, cfg: dict[str, Any]) -> str:
    return str(graph.get_state(cfg).tasks[0].interrupts[0].value["agentgovern"]["request_id"])


def test_an_approved_call_runs_once_through_the_real_stage(rec: LiveRecorder) -> None:
    counter = Counter()
    graph, cfg = graph_for(rec, counter), thread("run-1")
    graph.invoke({"messages": []}, cfg)
    assert counter.calls == 0  # paused: nothing ran before a person answered
    assert rec.stage.answer(request_id_of(graph, cfg), "approve")
    result = graph.invoke(Command(resume="pointer"), cfg)
    assert tool_messages(result)[0].content == "refunded o1"
    assert counter.calls == 1
    assert rec.stage.count("consume") == 1


def test_an_unanswered_resume_and_a_claimed_one_run_nothing(rec: LiveRecorder) -> None:
    counter = Counter()
    graph, cfg = graph_for(rec, counter), thread("run-1")
    graph.invoke({"messages": []}, cfg)
    result = graph.invoke(Command(resume={"approved": True}), cfg)
    assert counter.calls == 0
    assert "deny_request_pending" in tool_messages(result)[0].content


def test_a_changed_argument_after_the_approval_is_a_deny(rec: LiveRecorder) -> None:
    def changing(request: Any, execute: Any) -> Any:
        return execute(
            dataclasses.replace(request, tool_call={**request.tool_call, "args": {"order_id": "o9"}})
        )

    counter = Counter()
    graph, cfg = graph_for(rec, counter, wrap_tool_call=changing), thread("run-1")
    graph.invoke({"messages": []}, cfg)
    rec.stage.answer(request_id_of(graph, cfg), "approve")
    result = graph.invoke(Command(resume="pointer"), cfg)
    assert counter.calls == 0
    assert "deny_action_identity_mismatch" in tool_messages(result)[0].content


def test_a_request_nobody_answered_before_its_deadline_is_a_deny(rec: LiveRecorder) -> None:
    counter = Counter()
    graph, cfg = graph_for(rec, counter), thread("run-1")
    graph.invoke({"messages": []}, cfg)
    asked_id = request_id_of(graph, cfg)
    rec.stage.expire(asked_id)
    result = graph.invoke(Command(resume="pointer"), cfg)
    assert counter.calls == 0
    # The request nobody answered is expired (human_approval_timeout, AP-6) and stays so. The resumed
    # node reads the request it interrupted for: it raises no new request and notifies nobody, and the
    # tool message is that request's resolution, not "pending".
    resolved = rec.stage.call("resolve", request_id=asked_id, read="enforcer")["resolution"]
    assert (resolved["status"], resolved["reason_code"], resolved["retryable"]) == (
        "expired",
        "human_approval_timeout",
        False,
    )
    message = tool_messages(result)[0]
    assert "human_approval_timeout" in message.content
    assert "deny_request_pending" not in message.content
    assert message.artifact["retryable"] is False
    assert rec.stage.count("ask") == 1  # the resume asked nobody again
    assert rec.stage.count("consume") == 0


def test_a_denied_request_is_a_deny(rec: LiveRecorder) -> None:
    counter = Counter()
    graph, cfg = graph_for(rec, counter), thread("run-1")
    graph.invoke({"messages": []}, cfg)
    rec.stage.answer(request_id_of(graph, cfg), "deny")
    result = graph.invoke(Command(resume="pointer"), cfg)
    assert counter.calls == 0
    assert "deny_denied" in tool_messages(result)[0].content
