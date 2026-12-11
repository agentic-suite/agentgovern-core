"""D-65 checked from the ledger (WBS 2.23, BX-2): session ids are the ``thread_id`` values and a subgraph's
records are children of the parent session's run (design/intake.md §15)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from langgraph.graph import END, START, MessagesState, StateGraph

from agentgovern.clock import SystemClock, TimeGuard
from agentgovern.config import Config
from agentgovern.decision import Outcome
from agentgovern.intake.langgraph import adapter as lg
from agentgovern.intake.langgraph.recorder import LedgerRecorder
from agentgovern.intake.langgraph.toolnode import GovernedToolNode
from agentgovern.record.ledger.writer import open_ledger
from tests.intake.langgraph_support import Counter, FixedDecider, ai, make_tools, thread, tool_call

pytestmark = pytest.mark.req("BX-2")

VERSIONS = {"langgraph": "1.2.25", "langgraph-prebuilt": "1.1.3"}


def _emit(name: str, call_id: str) -> Any:
    return lambda _s: {"messages": [ai(tool_call(name, call_id, order_id="o"))]}


def _nested_graph(guard: lg.LangGraphGuard, tools: list[Any]) -> Any:
    """outer: agent -> tools (governed) -> sub; ``sub`` is a graph with its own governed tools node."""
    inner = StateGraph(MessagesState)
    inner.add_node("agent", _emit("lookup", "inner"))
    inner.add_node("tools", GovernedToolNode(tools, guard=guard))
    inner.add_edge(START, "agent")
    inner.add_edge("agent", "tools")
    inner.add_edge("tools", END)

    outer = StateGraph(MessagesState)
    outer.add_node("agent", _emit("lookup", "outer"))
    outer.add_node("tools", GovernedToolNode(tools, guard=guard))
    outer.add_node("sub", inner.compile())
    outer.add_edge(START, "agent")
    outer.add_edge("agent", "tools")
    outer.add_edge("tools", "sub")
    outer.add_edge("sub", END)
    return outer.compile()


def _read(store: Path) -> list[dict[str, Any]]:
    with open_ledger(store, Config(), guard=TimeGuard(SystemClock())) as ledger:
        return [json.loads(line) for line in ledger.sink.read()]


def test_session_ids_are_the_thread_ids_and_a_subgraph_is_a_child_in_the_ledger(tmp_path: Path) -> None:
    store = tmp_path / "store"
    counter = Counter()
    recorder = LedgerRecorder.for_store(store)
    guard = lg.LangGraphGuard(decider=FixedDecider(Outcome.ALLOW), recorder=recorder, versions=VERSIONS)
    graph = _nested_graph(guard, make_tools(counter))
    threads = ["thread-a", "Thread B 2", "thread-c"]
    for t in threads:
        graph.invoke({"messages": []}, thread(t))
    recorder.close()
    assert counter.calls == 2 * len(threads)  # the injected decider allowed every call

    records = [r for r in _read(store) if r["ctx"] is not None]
    assert records
    assert {r["ctx"]["session_id"] for r in records} == set(threads)
    for t in threads:
        mine = [r for r in records if r["ctx"]["session_id"] == t]
        outer = [r for r in mine if r["payload"]["intake"]["span_id"] == "outer"]
        inner = [r for r in mine if r["payload"]["intake"]["span_id"] == "inner"]
        assert outer
        assert inner
        outer_runs = {r["ctx"]["run_id"] for r in outer}
        assert {r["ctx"]["parent_run_id"] for r in outer} == {None}
        assert {r["ctx"]["parent_run_id"] for r in inner} <= outer_runs
        assert not {r["ctx"]["run_id"] for r in inner} & outer_runs
        started = [r for r in inner if r["type"].endswith("tool.started.v1")]
        assert started


def test_a_recorded_ask_is_read_back_by_call_id_from_the_ledger(tmp_path: Path) -> None:
    """AP-6: a node LangGraph runs again reads the request it paused for from its first decision record."""
    from agentgovern.decision import Criticality, Decision  # noqa: PLC0415
    from tests.test_sdk import make_action  # noqa: PLC0415

    ask = Decision(
        outcome=Outcome.ASK, reason_code="human_gate_required", criticality=Criticality.HIGH, explanation="x"
    )
    recorder = LedgerRecorder.for_store(tmp_path / "store")
    action, other = make_action(call_id="c1"), make_action(call_id="c2")
    try:
        assert recorder.recorded_request_id(action.ctx, "c1") is None  # no decision yet
        recorder.decision(action.ctx, action, ask, request_id="req_0123456789abcdef", stage="pre")
        assert recorder.recorded_request_id(action.ctx, "c1") == "req_0123456789abcdef"
        assert recorder.recorded_request_id(other.ctx, "c2") is None  # keyed by the call
        recorder.decision(other.ctx, other, ask, request_id=None, stage="pre")
        assert recorder.recorded_request_id(other.ctx, "c2") is None  # a decision with no ask holds no id
    finally:
        recorder.close()
