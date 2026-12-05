"""Governed LangGraph ToolNode (2.24, BX-6, GB2 0.1.0 part): replace one node, change nothing else."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.types import Command

from agentgovern.decision import Outcome
from agentgovern.intake.langgraph import adapter as lg
from agentgovern.intake.langgraph.recorder import LedgerRecorder, Resolution
from agentgovern.intake.langgraph.toolnode import GovernedToolNode
from tests.decide.preset_support import assert_preset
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

pytestmark = pytest.mark.req("BX-6")

OK_VERSIONS = {"langgraph": "1.2.25", "langgraph-prebuilt": "1.1.3"}


def guard_with(
    outcome: Outcome = Outcome.ALLOW, recorder: MemoryRecorder | None = None, **kw: Any
) -> tuple[lg.LangGraphGuard, MemoryRecorder, FixedDecider]:
    rec = recorder if recorder is not None else MemoryRecorder()
    decider = FixedDecider(outcome)
    kw.setdefault("versions", OK_VERSIONS)
    return lg.LangGraphGuard(decider=decider, recorder=rec, **kw), rec, decider


# ---- GB2: an existing graph is governed by replacing one node -------------------------------------


def existing_graph(make_node: Callable[[list[Any]], Any], tools: list[Any], message: Any) -> Any:
    """The builder's graph. Only the one line that makes the tools node differs between the two runs."""
    return build_graph(make_node(tools), message)


def test_replacing_toolnode_with_governedtoolnode_is_the_only_change() -> None:
    counter = Counter()
    tools = make_tools(counter)
    message = ai(tool_call("lookup", "c1", order_id="o1"), tool_call("mystery", "c2", x="y"))

    before = existing_graph(ToolNode, tools, message).invoke({"messages": []})
    assert [m.status for m in tool_messages(before)] == ["success", "success"]
    assert counter.calls == 2  # ungoverned: the undeclared tool ran too

    counter.calls = 0
    guard, rec, _ = guard_with()
    lg.set_default_guard(guard)
    try:
        after = existing_graph(GovernedToolNode, tools, message).invoke({"messages": []})
    finally:
        lg.set_default_guard(None)
    assert counter.calls == 2  # the decider (injected) allowed both
    assert sorted(rec.started_calls) == ["c1", "c2"]  # parallel calls: start order is not fixed
    assert [m.content for m in tool_messages(after)] == [m.content for m in tool_messages(before)]


def test_with_the_default_decider_an_empty_store_decides_with_the_preset(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("AGENTGOVERN_HOME", str(tmp_path / "store"))  # an empty store, not the user's
    monkeypatch.delenv("AGENTGOVERN_POLICY_PATH", raising=False)
    counter = Counter()
    rec = MemoryRecorder()
    guard = lg.LangGraphGuard(recorder=rec, versions=OK_VERSIONS)
    graph = build_graph(
        GovernedToolNode(make_tools(counter), guard=guard), ai(tool_call("refund", "c1", order_id="o1"))
    )
    out = tool_messages(graph.invoke({"messages": []}))
    assert counter.calls == 0  # a refund is gated: under the balanced preset it asks, so it does not run
    decision = rec.decisions[0][1]
    assert_preset(decision)
    assert decision.outcome in (Outcome.ASK, Outcome.DENY)
    assert all(m.status == "error" for m in out)  # a refusal, or no message while the ask waits


def test_it_is_a_toolnode_and_keeps_toolnodes_own_arguments() -> None:
    node = GovernedToolNode(make_tools(Counter()), name="governed", tags=["t"], handle_tool_errors=False)
    assert isinstance(node, ToolNode)
    assert node.name == "governed"
    assert node.tags == ["t"]
    assert set(node.tools_by_name) == {"refund", "lookup", "mystery"}


def test_the_default_guard_is_looked_up_at_call_time() -> None:
    counter = Counter()
    node = GovernedToolNode(make_tools(counter))  # built before any default guard is set
    first, rec1, _ = guard_with(Outcome.DENY)
    lg.set_default_guard(first)
    try:
        graph = build_graph(node, ai(tool_call("lookup", "c1", order_id="o1")))
        assert tool_messages(graph.invoke({"messages": []}))[0].status == "error"
        second, _, _ = guard_with(Outcome.ALLOW)
        lg.set_default_guard(second)
        graph2 = build_graph(node, ai(tool_call("lookup", "c2", order_id="o2")))
        assert tool_messages(graph2.invoke({"messages": []}))[0].content == "order o2"
    finally:
        lg.set_default_guard(None)
    assert [d[1].outcome for d in rec1.decisions] == [Outcome.DENY]


# ---- parallel calls and subgraphs are governed per call --------------------------------------------


def test_each_parallel_call_is_decided_on_its_own() -> None:
    class ByTool:
        def decide(self, action: Any, ctx: Any) -> Any:
            outcome = Outcome.ALLOW if action.action.verb == "read" else Outcome.DENY
            from agentgovern.decision import Criticality, Decision  # noqa: PLC0415

            return Decision(
                outcome=outcome, reason_code="by_tool", criticality=Criticality.LOW, explanation="x"
            )

    counter, rec = Counter(), MemoryRecorder()
    guard = lg.LangGraphGuard(decider=ByTool(), recorder=rec, versions=OK_VERSIONS)
    message = ai(
        tool_call("lookup", "c1", order_id="o1"),
        tool_call("refund", "c2", order_id="o2"),
        tool_call("lookup", "c3", order_id="o3"),
        tool_call("mystery", "c4", x="y"),
    )
    result = build_graph(GovernedToolNode(make_tools(counter), guard=guard), message).invoke({"messages": []})
    by_id = {m.tool_call_id: m for m in tool_messages(result)}
    assert {k: v.status for k, v in by_id.items()} == {
        "c1": "success",
        "c2": "error",
        "c3": "success",
        "c4": "error",
    }
    assert counter.calls == 2
    assert sorted(rec.started_calls) == ["c1", "c3"]
    assert len(rec.decisions) == 4


def test_parallel_calls_with_the_real_ledger(tmp_path: Any) -> None:
    counter = Counter()
    recorder = LedgerRecorder.for_store(tmp_path / "store")
    guard = lg.LangGraphGuard(decider=FixedDecider(Outcome.ALLOW), recorder=recorder, versions=OK_VERSIONS)
    calls = [tool_call("lookup", f"c{i}", order_id=f"o{i}") for i in range(10)]
    result = build_graph(GovernedToolNode(make_tools(counter), guard=guard), ai(*calls)).invoke(
        {"messages": []}, thread("run-p")
    )
    assert len(tool_messages(result)) == 10
    assert counter.calls == 10
    recorder.close()


def test_a_governed_node_inside_a_subgraph_is_governed_and_names_the_parent_run() -> None:
    counter, rec = Counter(), MemoryRecorder()
    guard, _, _ = guard_with(recorder=rec)
    inner = build_graph(
        GovernedToolNode(make_tools(counter), guard=guard), ai(tool_call("lookup", "c1", order_id="o1"))
    )
    outer = StateGraph(MessagesState)
    outer.add_node("sub", inner)
    outer.add_edge(START, "sub")
    outer.add_edge("sub", END)
    compiled: Any = outer.compile()
    compiled.invoke({"messages": []}, thread("run-s"))
    assert counter.calls == 1
    ctx = rec.decisions[0][2]
    assert ctx.session_id == "run-s"
    assert ctx.parent_run_id is not None
    assert ctx.parent_run_id != ctx.run_id


# ---- a wrapper the builder passes runs inside the guard -------------------------------------------------


def test_a_builder_wrapper_runs_inside_the_guard() -> None:
    order: list[str] = []
    counter = Counter()

    def mine(request: Any, execute: Callable[[Any], Any]) -> Any:
        order.append("builder-in")
        out = execute(request)
        order.append("builder-out")
        return out

    guard, _, decider = guard_with()
    node = GovernedToolNode(make_tools(counter), guard=guard, wrap_tool_call=mine)
    result = build_graph(node, ai(tool_call("lookup", "c1", order_id="o1"))).invoke({"messages": []})
    assert order == ["builder-in", "builder-out"]
    assert tool_messages(result)[0].content == "order o1"
    # a refused call never reaches the builder's wrapper: governance is outermost
    order.clear()
    decider.outcome = Outcome.DENY
    result = build_graph(node, ai(tool_call("lookup", "c2", order_id="o2"))).invoke({"messages": []})
    assert order == []
    assert tool_messages(result)[0].status == "error"
    assert counter.calls == 1


def test_a_builder_wrapper_that_changes_the_result_is_still_recorded_by_the_guard() -> None:
    def shout(request: Any, execute: Callable[[Any], Any]) -> Any:
        out = execute(request)
        return ToolMessage(content=str(out.content).upper(), name=out.name, tool_call_id=out.tool_call_id)

    guard, rec, _ = guard_with()
    node = GovernedToolNode(make_tools(Counter()), guard=guard, wrap_tool_call=shout)
    result = build_graph(node, ai(tool_call("lookup", "c1", order_id="o1"))).invoke({"messages": []})
    assert tool_messages(result)[0].content == "ORDER O1"
    assert rec.results[0]["ok"] is True


def test_async_with_an_async_builder_wrapper() -> None:
    order: list[str] = []
    counter = Counter()

    async def mine(request: Any, execute: Callable[[Any], Any]) -> Any:
        order.append("in")
        out = await execute(request)
        order.append("out")
        return out

    guard, rec, _ = guard_with()
    node = GovernedToolNode(make_tools(counter), guard=guard, awrap_tool_call=mine)
    graph = build_graph(node, ai(tool_call("lookup", "c1", order_id="o1")))
    result = asyncio.run(graph.ainvoke({"messages": []}))
    assert order == ["in", "out"]
    assert tool_messages(result)[0].content == "order o1"
    assert rec.started_calls == ["c1"]


def test_async_with_only_a_sync_builder_wrapper() -> None:
    order: list[str] = []
    counter = Counter()

    def mine(request: Any, execute: Callable[[Any], Any]) -> Any:
        order.append("in")
        out = execute(request)  # a sync execute, served from the running loop
        order.append("out")
        return out

    guard, _, _ = guard_with()
    node = GovernedToolNode(make_tools(counter), guard=guard, wrap_tool_call=mine)
    graph = build_graph(node, ai(tool_call("lookup", "c1", order_id="o1")))
    result = asyncio.run(graph.ainvoke({"messages": []}))
    assert order == ["in", "out"]
    assert tool_messages(result)[0].content == "order o1"
    assert counter.calls == 1


def test_async_without_a_builder_wrapper_refuses_on_deny() -> None:
    guard, _, _ = guard_with(Outcome.DENY)
    counter = Counter()
    graph = build_graph(
        GovernedToolNode(make_tools(counter), guard=guard), ai(tool_call("lookup", "c1", order_id="o1"))
    )
    result = asyncio.run(graph.ainvoke({"messages": []}))
    assert tool_messages(result)[0].status == "error"
    assert counter.calls == 0


# ---- durability stays with the checkpointer; approval truth by request id ----------------------------------


def test_approval_resumes_through_the_builders_checkpointer_and_reconciles_by_request_id() -> None:
    counter, rec, saver = Counter(), MemoryRecorder(), InMemorySaver()
    guard, _, _ = guard_with(Outcome.ASK, recorder=rec)
    graph = build_graph(
        GovernedToolNode(make_tools(counter), guard=guard),
        ai(tool_call("refund", "c1", order_id="o1")),
        saver,
    )
    cfg = thread("run-a")
    graph.invoke({"messages": []}, cfg)
    info = dict(graph.get_state(cfg).tasks[0].interrupts[0].value["agentgovern"])
    assert counter.calls == 0

    # a resume value that only claims approval is not an approval
    claimed = build_graph(
        GovernedToolNode(make_tools(counter), guard=guard),
        ai(tool_call("refund", "c1", order_id="o1")),
        InMemorySaver(),
    )
    cfg2 = thread("run-b")
    claimed.invoke({"messages": []}, cfg2)
    refused = claimed.invoke(Command(resume={"approved": True}), cfg2)
    assert "human_approval_required" in tool_messages(refused)[0].content
    assert counter.calls == 0

    rec.resolutions[info["request_id"]] = Resolution("allow", info["action_digest"])
    result = graph.invoke(Command(resume="pointer"), cfg)
    assert counter.calls == 1
    assert tool_messages(result)[0].content == "refunded o1"


def test_a_crash_inside_a_governed_node_never_runs_the_tool_twice_on_resume() -> None:
    counter, rec, saver = Counter(), MemoryRecorder(), InMemorySaver()
    message = ai(tool_call("lookup", "c1", order_id="o1"))

    class Crash(BaseException):
        pass

    def crash(request: Any, execute: Callable[[Any], Any]) -> Any:
        counter.hit()
        raise Crash

    guard, _, _ = guard_with(recorder=rec)
    graph = build_graph(
        GovernedToolNode(make_tools(counter), guard=guard, wrap_tool_call=crash), message, saver
    )
    with pytest.raises(Crash):
        graph.invoke({"messages": []}, thread("run-c"))
    restarted, _, _ = guard_with(recorder=rec)  # a new process: new guard, same record and checkpointer
    resumed = build_graph(GovernedToolNode(make_tools(counter), guard=restarted), message, saver)
    result = resumed.invoke(None, thread("run-c"))
    assert counter.calls == 1
    assert "outcome_unknown" in tool_messages(result)[0].content


# ---- version range ---------------------------------------------------------------------------------------


def test_a_langgraph_outside_the_tested_range_is_degraded_and_fails_closed() -> None:
    counter, rec = Counter(), MemoryRecorder()
    guard, _, _ = guard_with(recorder=rec, versions={"langgraph": "1.3.1", "langgraph-prebuilt": "1.1.3"})
    assert guard.status.degraded
    assert "langgraph 1.3.1" in guard.status.reason
    graph = build_graph(
        GovernedToolNode(make_tools(counter), guard=guard),
        ai(tool_call("lookup", "c1", order_id="o1"), tool_call("refund", "c2", order_id="o2")),
    )
    result = graph.invoke({"messages": []})
    assert counter.calls == 0
    assert all("adapter_degraded" in m.content and m.status == "error" for m in tool_messages(result))
    assert [d[1].reason_code for d in rec.decisions] == ["adapter_degraded", "adapter_degraded"]


def test_the_shim_exports_the_governed_node() -> None:
    import agentgovern.langgraph as shim  # noqa: PLC0415

    assert shim.GovernedToolNode is GovernedToolNode
