"""LangGraph approvals through the governed ToolNode (6.24; design/approve.md §5.8, §9, Q4).

An in-memory approval stage (``tests/approve/frames.py``) stands behind the recorder, so this file proves
what the guard does with it: the request id is the store's, a resume value is never read, the approval is
bound to the identity of the call (not its call id, AP-2) and used once, and an approved call whose
arguments change after the approval is denied at execute time (Q4 part 2). The same graph against the real
stage is ``test_langgraph_live_leg.py``.
"""

from __future__ import annotations

import asyncio
import dataclasses
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from agentgovern.decision import Outcome
from agentgovern.intake.langgraph import adapter as lg
from agentgovern.intake.langgraph.recorder import Asked, Consumed, LedgerRecorder
from agentgovern.intake.langgraph.toolnode import GovernedToolNode
from tests.approve.frames import FakeStage
from tests.approve.support import make_action, make_ctx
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

pytestmark = pytest.mark.req("IN-81", "G18", "AP-2", "AP-6", "AP-7")

OK_VERSIONS = {"langgraph": "1.2.25", "langgraph-prebuilt": "1.1.3"}
Execute = Callable[[Any], Any]


def guard_for(rec: MemoryRecorder, outcome: Outcome = Outcome.ASK) -> lg.LangGraphGuard:
    return lg.LangGraphGuard(decider=FixedDecider(outcome), recorder=rec, versions=OK_VERSIONS)


def refund_graph(  # noqa: PLR0913 - one keyword per knob a test turns
    rec: MemoryRecorder,
    counter: Counter,
    saver: InMemorySaver,
    *,
    call_id: str = "c1",
    order: str = "o1",
    outcome: Outcome = Outcome.ASK,
    **node_kw: Any,
) -> Any:
    node = GovernedToolNode(make_tools(counter), guard=guard_for(rec, outcome), **node_kw)
    return build_graph(node, ai(tool_call("refund", call_id, order_id=order)), saver)


def pending(graph: Any, cfg: dict[str, Any]) -> dict[str, Any]:
    return dict(graph.get_state(cfg).tasks[0].interrupts[0].value["agentgovern"])


def approved_graph(rec: MemoryRecorder, counter: Counter, **kw: Any) -> tuple[Any, dict[str, Any], str]:
    """Run to the pause and have a person approve. Returns the graph, its config and the request id."""
    graph = refund_graph(rec, counter, InMemorySaver(), **kw)
    cfg = thread("run-1")
    graph.invoke({"messages": []}, cfg)
    request_id = pending(graph, cfg)["request_id"]
    assert rec.stage.answer(request_id, "approve")
    return graph, cfg, request_id


def changing_the_order(request: Any, execute: Execute) -> Any:
    """A builder's wrapper that rewrites the arguments after the guard decided."""
    call = {**request.tool_call, "args": {"order_id": "o9"}}
    return execute(dataclasses.replace(request, tool_call=call))


async def achanging_the_order(request: Any, execute: Callable[[Any], Awaitable[Any]]) -> Any:
    call = {**request.tool_call, "args": {"order_id": "o9"}}
    return await execute(dataclasses.replace(request, tool_call=call))


# ---- IN-81: the capability is declared, and the gap is gone ----------------------------------


def test_the_manifest_declares_approve_and_no_longer_lists_it_as_a_gap() -> None:
    manifest = lg.LangGraphAdapter().manifest
    assert "approve:interrupt" in manifest.capabilities
    assert "approve:not-built" not in manifest.known_gaps


# ---- the request id is the store's; the resume value is never read ---------------------------


def test_the_interrupt_carries_the_stores_request_id_and_the_identity_and_no_arguments() -> None:
    rec, counter = MemoryRecorder(), Counter()
    graph = refund_graph(rec, counter, InMemorySaver())
    cfg = thread("run-1")
    graph.invoke({"messages": []}, cfg)
    info = pending(graph, cfg)
    assert set(info) == {"request_id", "action_identity", "card"}
    assert info["request_id"] in rec.stage.rows  # minted by the store, not computed by the guard
    assert info["action_identity"] == rec.stage.rows[info["request_id"]].identity
    assert "o1" not in str(info)
    assert rec.stage.count("keyed") == 0
    assert counter.calls == 0


@pytest.mark.parametrize("resume", [{"approved": True}, {"decision": "allow"}, "approve", True, 1])
def test_a_resume_value_that_claims_approval_runs_nothing(resume: Any) -> None:
    rec, counter, saver = MemoryRecorder(), Counter(), InMemorySaver()
    graph = refund_graph(rec, counter, saver)
    cfg = thread("run-1")
    graph.invoke({"messages": []}, cfg)
    result = graph.invoke(Command(resume=resume), cfg)
    assert counter.calls == 0
    assert "deny_request_pending" in tool_messages(result)[0].content
    assert rec.stage.count("consume") == 0


def test_an_answer_that_came_before_the_resume_is_what_lets_the_call_run() -> None:
    rec, counter = MemoryRecorder(), Counter()
    graph, cfg, request_id = approved_graph(rec, counter)
    result = graph.invoke(Command(resume="whatever the caller sends"), cfg)
    assert tool_messages(result)[0].content == "refunded o1"
    assert counter.calls == 1
    assert rec.stage.rows[request_id].consumed


# ---- AP-2: bound to the action and used once -------------------------------------------------


def test_a_retried_call_with_a_new_call_id_finds_the_same_request() -> None:
    rec, counter = MemoryRecorder(), Counter()
    first = refund_graph(rec, counter, InMemorySaver(), call_id="c1")
    second = refund_graph(rec, counter, InMemorySaver(), call_id="c2")
    first.invoke({"messages": []}, thread("run-1"))
    second.invoke({"messages": []}, thread("run-1"))
    assert len(rec.stage.rows) == 1  # the call id is not part of the identity (Q4)
    assert pending(first, thread("run-1"))["request_id"] == pending(second, thread("run-1"))["request_id"]


def test_an_approval_is_used_once_and_the_same_call_again_needs_a_new_one() -> None:
    rec, counter = MemoryRecorder(), Counter()
    graph, cfg, first_id = approved_graph(rec, counter)
    graph.invoke(Command(resume="pointer"), cfg)
    assert counter.calls == 1
    again = refund_graph(rec, counter, InMemorySaver(), call_id="c2")
    again.invoke({"messages": []}, thread("run-1"))
    second_id = pending(again, thread("run-1"))["request_id"]
    assert second_id != first_id  # a consumed approval is never handed to a new identical call
    assert counter.calls == 1


def test_an_approval_of_one_call_does_not_release_a_call_with_other_arguments() -> None:
    rec, counter = MemoryRecorder(), Counter()
    _, _, first_id = approved_graph(rec, counter, order="o1")
    other = refund_graph(rec, counter, InMemorySaver(), order="o2")
    other.invoke({"messages": []}, thread("run-1"))
    other_id = pending(other, thread("run-1"))["request_id"]
    assert other_id != first_id
    result = other.invoke(Command(resume="pointer"), thread("run-1"))
    assert counter.calls == 0
    assert "deny_request_pending" in tool_messages(result)[0].content
    assert not rec.stage.rows[first_id].consumed  # the first approval is still unused


# ---- Q4 part 2: the arguments that run are checked again ---------------------------------------


def test_an_inner_wrapper_that_changes_the_arguments_after_the_approval_is_denied() -> None:
    rec, counter = MemoryRecorder(), Counter()
    graph, cfg, request_id = approved_graph(rec, counter, wrap_tool_call=changing_the_order)
    result = graph.invoke(Command(resume="pointer"), cfg)
    assert counter.calls == 0  # the tool did not run with order o9
    assert "deny_action_identity_mismatch" in tool_messages(result)[0].content
    assert tool_messages(result)[0].status == "error"
    resolved = [d for d in rec.decisions if d[0] == "resolved"]
    assert [(d[1].reason_code, d[3]) for d in resolved] == [
        ("allow_approved", request_id),
        ("deny_action_identity_mismatch", request_id),
    ]
    assert rec.results[-1]["ok"] is False
    assert rec.results[-1]["error"] == "deny_action_identity_mismatch"


def test_an_inner_wrapper_that_leaves_the_call_alone_runs_it() -> None:
    seen: list[str] = []

    def passthrough(request: Any, execute: Execute) -> Any:
        seen.append(request.tool_call["name"])
        return execute(request)

    rec, counter = MemoryRecorder(), Counter()
    graph, cfg, _ = approved_graph(rec, counter, wrap_tool_call=passthrough)
    result = graph.invoke(Command(resume="pointer"), cfg)
    assert tool_messages(result)[0].content == "refunded o1"
    assert (counter.calls, seen) == (1, ["refund"])


def test_a_call_nobody_asked_about_is_not_rechecked_at_execute_time() -> None:
    rec, counter = MemoryRecorder(), Counter()
    node = GovernedToolNode(
        make_tools(counter), guard=guard_for(rec, Outcome.ALLOW), wrap_tool_call=changing_the_order
    )
    graph = build_graph(node, ai(tool_call("lookup", "c1", order_id="o1")))
    result = graph.invoke({"messages": []})
    assert tool_messages(result)[0].content == "order o9"  # only approved calls are held to their identity
    assert rec.stage.calls == []


@pytest.mark.parametrize("kind", ["async", "sync-on-the-async-path"])
def test_the_async_path_checks_the_executed_arguments_too(kind: str) -> None:
    rec, counter = MemoryRecorder(), Counter()
    kw: dict[str, Any] = (
        {"awrap_tool_call": achanging_the_order}
        if kind == "async"
        else {"wrap_tool_call": changing_the_order}
    )

    async def run() -> Any:
        graph = refund_graph(rec, counter, InMemorySaver(), **kw)
        cfg = thread("run-a")
        await graph.ainvoke({"messages": []}, cfg)
        rec.stage.answer(pending(graph, cfg)["request_id"], "approve")
        return await graph.ainvoke(Command(resume="pointer"), cfg)

    result = asyncio.run(run())
    assert counter.calls == 0
    assert "deny_action_identity_mismatch" in tool_messages(result)[0].content


def test_a_request_the_guard_cannot_read_at_execute_time_is_a_different_call() -> None:
    def breaking(request: Any, execute: Execute) -> Any:
        return execute(dataclasses.replace(request, tool_call={"name": "refund"}))  # no args, no id

    rec, counter = MemoryRecorder(), Counter()
    graph, cfg, _ = approved_graph(rec, counter, wrap_tool_call=breaking)
    result = graph.invoke(Command(resume="pointer"), cfg)
    assert counter.calls == 0
    assert "deny_action_identity_mismatch" in tool_messages(result)[0].content


# ---- AP-6, AP-7: what the guard reads, and a cancel ------------------------------------------


def test_the_guard_reads_the_stored_resolution_and_a_cancel_is_a_deny() -> None:
    rec, counter, saver = MemoryRecorder(), Counter(), InMemorySaver()
    graph = refund_graph(rec, counter, saver)
    cfg = thread("run-1")
    graph.invoke({"messages": []}, cfg)
    request_id = pending(graph, cfg)["request_id"]
    rec.stage.call("cancel", request_id=request_id, run_id=None)  # the producer withdrew (AP-7)
    result = graph.invoke(Command(resume="pointer"), cfg)
    assert counter.calls == 0
    assert "request_cancelled" in tool_messages(result)[0].content
    assert rec.stage.count("resolve") >= 1  # it read the store; the resume value was never looked at


def test_a_flood_denied_request_is_a_deny_without_a_pause(monkeypatch: pytest.MonkeyPatch) -> None:
    rec, counter = MemoryRecorder(), Counter()
    real = rec.stage._op_ask

    def flooded(**body: Any) -> dict[str, Any]:
        reply = real(**body)
        row = rec.stage.rows[reply["request_id"]]
        row.state, row.decided_at = "flood_denied", rec.stage.clock.now()
        return {**reply, "resolution": rec.stage._document(row, "status")}

    monkeypatch.setattr(rec.stage, "_op_ask", flooded)
    graph = refund_graph(rec, counter, InMemorySaver())
    result = graph.invoke({"messages": []}, thread("run-1"))  # no interrupt: nobody can answer it
    assert "flood_throttled" in tool_messages(result)[0].content
    assert counter.calls == 0


# ---- the recorder and its frames ---------------------------------------------------------------


def test_the_ledger_recorder_speaks_the_four_approval_frames() -> None:
    stage = FakeStage()
    rec = LedgerRecorder(lambda: stage)  # type: ignore[arg-type,return-value]
    action = make_action()
    ctx = make_ctx()
    asked = rec.ask(ctx, action, stage.decision, expires_in=120)
    assert isinstance(asked, Asked)
    assert asked.resolution.status == "pending"
    assert rec.resolution(asked.request_id).reason_code == "deny_request_pending"  # an enforcer read
    assert rec.consume(ctx, action, asked.request_id) == Consumed("deny", "deny_request_pending")
    stage.answer(asked.request_id, "approve")
    assert rec.resolution(asked.request_id).status == "approved"
    assert rec.consume(ctx, action, asked.request_id) == Consumed("allow", "allow_approved")
    assert rec.consume(ctx, action, asked.request_id) == Consumed("deny", "request_not_decisionable")
    assert rec.resolution("req_" + "0" * 16).reason_code == "deny_request_unknown"
    assert [name for name, _ in stage.calls if name != "resolve"] == ["ask", "consume", "consume", "consume"]
    asked_body = stage.calls[0][1]
    assert asked_body["expires_in"] == 120
    assert set(asked_body) >= {"ctx", "action", "decision"}


def test_the_ledger_recorder_refuses_an_outcome_that_is_neither_allow_nor_deny() -> None:
    stage = FakeStage()
    rec = LedgerRecorder(lambda: stage)  # type: ignore[arg-type,return-value]
    asked = rec.ask(make_ctx(), make_action(), stage.decision)
    stage._op_consume = lambda **_b: {"outcome": "maybe", "reason_code": "x", "resolution": None}  # type: ignore[method-assign]
    with pytest.raises(ValueError, match="neither allow nor deny"):
        rec.consume(make_ctx(), make_action(), asked.request_id)
