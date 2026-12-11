"""LangGraph adapter (2.12, IN-31): guard a tool node; interrupt() as approval; crash resume by request id."""

from __future__ import annotations

import asyncio
import importlib
import sys
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.errors import GraphInterrupt
from langgraph.prebuilt import ToolNode
from langgraph.types import Command

from agentgovern.builders import context_from_config
from agentgovern.clock import SystemClock, TimeGuard
from agentgovern.context import RunContext
from agentgovern.decide.engine import Engine, default_decider
from agentgovern.decision import Outcome
from agentgovern.intake.contract import AdapterManifest
from agentgovern.intake.langgraph import adapter as lg
from agentgovern.intake.langgraph.recorder import ExecState, LedgerRecorder
from agentgovern.intake.library import LibraryError
from agentgovern.intake.registry import GROUP, load_adapters
from agentgovern.layout import ensure_store
from agentgovern.record.ledger.dedup import Intake
from agentgovern.record.ledger.writer import Ledger
from tests.decide.preset_support import assert_preset
from tests.intake.langgraph_support import (
    Counter,
    FixedDecider,
    MemoryRecorder,
    ai,
    build_graph,
    make_tools,
    request_for,
    thread,
    tool_call,
    tool_messages,
)

pytestmark = pytest.mark.req("IN-31")

OK_VERSIONS = {"langgraph": "1.2.25", "langgraph-prebuilt": "1.1.3"}


def make_guard(
    outcome: Outcome = Outcome.ALLOW, recorder: MemoryRecorder | None = None, **kw: Any
) -> tuple[lg.LangGraphGuard, MemoryRecorder, FixedDecider]:
    rec = recorder if recorder is not None else MemoryRecorder()
    decider = FixedDecider(outcome)
    kw.setdefault("versions", OK_VERSIONS)
    return lg.LangGraphGuard(decider=decider, recorder=rec, **kw), rec, decider


def run_call(
    guard: lg.LangGraphGuard, tools: list[Any], call: dict[str, Any], counter: Counter | None = None
) -> Any:
    """Pass one call through the guard with an ``execute`` that invokes the real tool."""
    request = request_for(tools, call)

    def execute(req: Any) -> Any:
        return req.tool.invoke(req.tool_call)

    return guard.wrap_tool_call(request, execute)


# ---- registration and the adapter itself -----------------------------------------------------


def test_registered_under_the_adapter_entry_point_group() -> None:
    eps = [e for e in entry_points(group=GROUP) if e.name == "langgraph"]
    assert [e.value for e in eps] == ["agentgovern.intake.langgraph.adapter:LangGraphAdapter"]
    adapter = load_adapters(eps).get("langgraph")
    manifest = adapter.manifest
    assert isinstance(manifest, AdapterManifest)
    assert (manifest.kind, manifest.tested_versions) == ("framework", lg.TESTED_RANGE)
    assert manifest.can_guard("tool_call")
    assert "approve:interrupt" in manifest.capabilities
    assert "approve:not-built" not in manifest.known_gaps
    assert "surface:tools_called_outside_toolnode" in manifest.known_gaps
    assert {"credential:not-built", "stop:not-built"} <= manifest.known_gaps


def test_to_action_uses_the_declaration() -> None:
    tools = make_tools(Counter())
    ctx = context_from_config({"configurable": {"thread_id": "t1"}}, agent="a")
    adapter = lg.LangGraphAdapter()
    action = adapter.to_action(request_for(tools, tool_call("refund", "c1", order_id="o1")), ctx)
    assert (action.action.domain, action.action.verb) == ("payment", "refund")
    assert action.id == "c1"
    assert action.resource.data_class == "unknown"
    undeclared = adapter.to_action(request_for(tools, tool_call("mystery", "c2", x="y")), ctx)
    assert (undeclared.action.domain, undeclared.action.verb) == ("unknown", "unknown")


def test_to_action_accepts_a_bare_dict_and_floats() -> None:
    ctx = context_from_config({"configurable": {"thread_id": "t1"}}, agent="a")
    adapter = lg.LangGraphAdapter()
    a = adapter.to_action(tool_call("calc", "c1", x=1.5, y=[0.25, {"z": 2.0}]), ctx)
    b = adapter.to_action(tool_call("calc", "c1", x=1.5, y=[0.25, {"z": 2.0}]), ctx)
    assert a.args_digest == b.args_digest


@pytest.mark.parametrize(
    "bad",
    [
        "not a mapping",
        {"name": "", "args": {}, "id": "c"},
        {"name": 3, "args": {}, "id": "c"},
        {"name": "t", "args": [], "id": "c"},
        {"name": "t", "args": {}, "id": ""},
        {"name": "t", "args": {}},
    ],
)
def test_to_action_rejects_malformed_calls(bad: Any) -> None:
    ctx = context_from_config({"configurable": {"thread_id": "t1"}}, agent="a")
    with pytest.raises(TypeError):
        lg.LangGraphAdapter().to_action(bad, ctx)


# ---- guard: allow, refuse ---------------------------------------------------------------------


def test_allow_records_decision_started_and_result_and_runs_once() -> None:
    counter = Counter()
    tools = make_tools(counter)
    guard, rec, _ = make_guard()
    out = run_call(guard, tools, tool_call("lookup", "c1", order_id="o1"))
    assert out.content == "order o1"
    assert counter.calls == 1
    (stage, decision, ctx, request_id) = rec.decisions[0]
    assert (stage, request_id) == ("pre", None)
    assert decision.enforced_by.value == "hook"
    assert decision.record_phase.value == "pre"
    assert ctx.session_id == "t1"
    assert rec.started_calls == ["c1"]
    assert rec.results == [{"id": "c1", "ok": True, "is_interrupt": False, "error": None}]


@pytest.mark.parametrize("outcome", [Outcome.DENY, Outcome.RATE_LIMIT, Outcome.STOP])
def test_refusals_return_an_error_message_and_never_run_the_tool(outcome: Outcome) -> None:
    counter = Counter()
    tools = make_tools(counter)
    guard, rec, decider = make_guard(outcome)
    decider.reason_code = "policy_unavailable"
    out = run_call(guard, tools, tool_call("refund", "c1", order_id="SECRET-ORDER-9"))
    assert counter.calls == 0
    assert out.status == "error"
    assert out.tool_call_id == "c1"
    assert "policy_unavailable" in out.content
    assert "SECRET-ORDER-9" not in out.content  # BX-4: no argument text in a refusal
    assert rec.started_calls == []
    assert rec.results == []
    assert [d[1].outcome for d in rec.decisions] == [outcome]


def test_the_default_decider_of_an_empty_store_decides_with_the_preset(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("AGENTGOVERN_HOME", str(tmp_path / "store"))  # an empty store, not the user's
    monkeypatch.delenv("AGENTGOVERN_POLICY_PATH", raising=False)
    counter = Counter()
    rec = MemoryRecorder()
    guard = lg.LangGraphGuard(recorder=rec, versions=OK_VERSIONS)
    assert isinstance(guard._decider, Engine)
    assert type(guard._decider) is type(default_decider())
    out = run_call(guard, make_tools(counter), tool_call("refund", "c1", order_id="o"))
    assert counter.calls == 0  # a refund is gated: under the preset it asks, so it does not run
    assert "policy_unavailable" not in out.content
    assert_preset(rec.decisions[0][1], Outcome.ASK)


def test_a_tool_that_raises_is_recorded_failed_and_the_error_propagates() -> None:
    guard, rec, _ = make_guard()

    def boom(_req: Any) -> Any:
        raise ValueError("tool broke")

    with pytest.raises(ValueError, match="tool broke"):
        guard.wrap_tool_call(
            request_for(make_tools(Counter()), tool_call("lookup", "c1", order_id="o")), boom
        )
    assert rec.results == [{"id": "c1", "ok": False, "is_interrupt": False, "error": "ValueError"}]


def test_an_error_tool_message_is_recorded_not_ok() -> None:
    tools = make_tools(Counter())
    guard, rec, _ = make_guard()
    request = request_for(tools, tool_call("lookup", "c1", order_id="o"))
    err = lg.__dict__  # keep the module imported for the assertion below
    assert err is not None
    from langchain_core.messages import ToolMessage  # noqa: PLC0415

    out = guard.wrap_tool_call(request, lambda r: ToolMessage(content="x", tool_call_id="c1", status="error"))
    assert out.status == "error"
    assert rec.results[0]["ok"] is False


# ---- fail closed ------------------------------------------------------------------------------


@pytest.mark.parametrize("method", ["execution_state", "decision", "started", "ask"])
def test_a_recorder_failure_denies_with_audit_sink_error(method: str) -> None:
    counter = Counter()
    guard, rec, _ = make_guard(Outcome.ASK if method == "ask" else Outcome.ALLOW)
    rec.failing.add(method)
    out = run_call(guard, make_tools(counter), tool_call("lookup", "c1", order_id="o"))
    assert counter.calls == 0
    assert out.status == "error"
    assert "audit_sink_error" in out.content


def test_a_decider_failure_denies_with_engine_unavailable() -> None:
    class Broken:
        def decide(self, action: Any, ctx: RunContext) -> Any:
            raise RuntimeError("engine down")

    counter = Counter()
    guard = lg.LangGraphGuard(decider=Broken(), recorder=MemoryRecorder(), versions=OK_VERSIONS)
    out = run_call(guard, make_tools(counter), tool_call("lookup", "c1", order_id="o"))
    assert counter.calls == 0
    assert "engine_unavailable" in out.content  # as in the pipeline (decide Q32)


def test_a_malformed_call_denies_and_never_executes() -> None:
    executed: list[Any] = []
    guard, _, _ = make_guard()
    request = request_for(make_tools(Counter()), {"name": "lookup", "args": "not-a-dict", "id": "c1"})
    out = guard.wrap_tool_call(request, executed.append)
    assert executed == []
    assert "intake_adapter_failed" in out.content


def test_a_result_record_failure_does_not_hide_the_result() -> None:
    tools = make_tools(Counter())
    guard, rec, _ = make_guard()
    rec.failing.add("result")
    out = run_call(guard, tools, tool_call("lookup", "c1", order_id="o"))
    assert out.content == "order o"
    assert rec.states["c1"] is ExecState.STARTED  # a restart reads this as outcome_unknown


def test_a_denial_that_cannot_be_recorded_is_still_a_denial() -> None:
    counter = Counter()
    guard, rec, _ = make_guard()
    guard.status = lg.AdapterStatus(True, "forced")
    rec.failing.add("decision")
    out = run_call(guard, make_tools(counter), tool_call("lookup", "c1", order_id="o"))
    assert counter.calls == 0
    assert "adapter_degraded" in out.content


# ---- version range (Q20) ----------------------------------------------------------------------


def test_status_is_ok_inside_the_tested_range() -> None:
    assert not lg.adapter_status(OK_VERSIONS).degraded
    assert not lg.adapter_status().degraded  # the installed versions are the tested ones


@pytest.mark.parametrize(
    ("versions", "needle"),
    [
        ({"langgraph": "1.3.0", "langgraph-prebuilt": "1.1.3"}, "langgraph 1.3.0"),
        ({"langgraph": "1.2.23", "langgraph-prebuilt": "1.1.3"}, "langgraph 1.2.23"),
        ({"langgraph": "1.2.25", "langgraph-prebuilt": "1.2.0"}, "langgraph-prebuilt 1.2.0"),
        ({"langgraph": None, "langgraph-prebuilt": "1.1.3"}, "langgraph is not installed"),
        ({"langgraph": "banana", "langgraph-prebuilt": "1.1.3"}, "langgraph banana"),
    ],
)
def test_a_version_outside_the_range_is_degraded(versions: dict[str, str | None], needle: str) -> None:
    status = lg.adapter_status(versions)
    assert status.degraded
    assert needle in status.reason


def test_a_degraded_guard_refuses_every_call_with_adapter_degraded() -> None:
    counter = Counter()
    guard, rec, _ = make_guard(versions={"langgraph": "1.3.0", "langgraph-prebuilt": "1.1.3"})
    out = run_call(guard, make_tools(counter), tool_call("lookup", "c1", order_id="o"))
    assert counter.calls == 0
    assert "adapter_degraded" in out.content
    assert [d[1].reason_code for d in rec.decisions] == ["adapter_degraded"]


# ---- crash resume: never run twice (Q19) ------------------------------------------------------


def test_a_call_with_a_recorded_result_is_not_run_again() -> None:
    counter = Counter()
    tools = make_tools(counter)
    rec = MemoryRecorder()
    first, _, _ = make_guard(recorder=rec)
    assert run_call(first, tools, tool_call("lookup", "c1", order_id="o")).content == "order o"
    again, _, _ = make_guard(recorder=rec)  # a restarted process: a new guard, the same record
    out = run_call(again, tools, tool_call("lookup", "c1", order_id="o"))
    assert counter.calls == 1
    assert out.status == "error"
    assert "already_executed" in out.content
    assert "order o" not in out.content  # content is not replayed


def test_a_started_call_with_no_result_is_outcome_unknown() -> None:
    counter = Counter()
    tools = make_tools(counter)
    rec = MemoryRecorder()
    first, _, _ = make_guard(recorder=rec)

    class Crash(BaseException):  # the process dies inside the tool: no result is recorded
        pass

    def die(_req: Any) -> Any:
        counter.hit()
        raise Crash

    with pytest.raises(Crash):
        first.wrap_tool_call(request_for(tools, tool_call("lookup", "c1", order_id="o")), die)
    assert rec.states["c1"] is ExecState.STARTED
    again, _, _ = make_guard(recorder=rec)
    out = run_call(again, tools, tool_call("lookup", "c1", order_id="o"))
    assert counter.calls == 1
    assert "outcome_unknown" in out.content


def test_a_tool_that_interrupts_itself_may_run_again_on_resume() -> None:
    counter = Counter()
    tools = make_tools(counter)
    rec = MemoryRecorder()
    first, _, _ = make_guard(recorder=rec)

    def pause(_req: Any) -> Any:
        raise GraphInterrupt()

    with pytest.raises(GraphInterrupt):
        first.wrap_tool_call(request_for(tools, tool_call("lookup", "c1", order_id="o")), pause)
    assert rec.results == [{"id": "c1", "ok": False, "is_interrupt": True, "error": None}]
    again, _, _ = make_guard(recorder=rec)
    assert run_call(again, tools, tool_call("lookup", "c1", order_id="o")).content == "order o"
    assert counter.calls == 1


def test_crash_resume_in_a_real_graph_never_runs_the_tool_twice(tmp_path: Path) -> None:
    """A graph is interrupted mid-run, the process "restarts" (new guard, same record), and resumes."""
    counter = Counter()
    tools = make_tools(counter)
    rec = MemoryRecorder()
    saver = InMemorySaver()
    message = ai(tool_call("refund", "c1", order_id="o1"))

    class Crash(BaseException):
        pass

    def crashing_tools() -> Any:
        guard, _, _ = make_guard(recorder=rec)

        def crash(req: Any) -> Any:
            counter.hit()
            raise Crash

        return ToolNode(tools, wrap_tool_call=lambda req, _exec: guard.wrap_tool_call(req, crash))

    graph = build_graph(crashing_tools(), message, saver)
    with pytest.raises(Crash):
        graph.invoke({"messages": []}, thread("run-1"))
    assert counter.calls == 1

    guard2, _, _ = make_guard(recorder=rec)
    resumed = build_graph(ToolNode(tools, wrap_tool_call=guard2.wrap_tool_call), message, saver)
    result = resumed.invoke(None, thread("run-1"))  # the builder's checkpointer resumes the graph
    assert counter.calls == 1
    assert "outcome_unknown" in tool_messages(result)[0].content


def test_crash_resume_with_the_real_ledger(tmp_path: Path) -> None:
    """The same, with the ledger as the record: a second process opens the store and finds the marker."""
    counter = Counter()
    tools = make_tools(counter)
    store = tmp_path / "store"
    first_rec = LedgerRecorder.for_store(store)
    first = lg.LangGraphGuard(decider=FixedDecider(Outcome.ALLOW), recorder=first_rec, versions=OK_VERSIONS)
    assert run_call(first, tools, tool_call("refund", "c1", order_id="o1")).content == "refunded o1"
    first_rec.close()  # the process ends

    second_rec = LedgerRecorder.for_store(store)
    second = lg.LangGraphGuard(decider=FixedDecider(Outcome.ALLOW), recorder=second_rec, versions=OK_VERSIONS)
    out = run_call(second, tools, tool_call("refund", "c1", order_id="o1"))
    second_rec.close()
    assert counter.calls == 1
    assert "already_executed" in out.content


# ---- approvals: interrupt() and the resume pointer (Q19, I6, I7) --------------------------------


def ask_graph(rec: MemoryRecorder, counter: Counter, saver: InMemorySaver) -> Any:
    guard, _, _ = make_guard(Outcome.ASK, recorder=rec)
    node = ToolNode(make_tools(counter), wrap_tool_call=guard.wrap_tool_call)
    return build_graph(node, ai(tool_call("refund", "c1", order_id="o1")), saver)


def pending(graph: Any, cfg: dict[str, Any]) -> dict[str, Any]:
    return dict(graph.get_state(cfg).tasks[0].interrupts[0].value["agentgovern"])


def test_ask_pauses_the_graph_with_a_card_and_no_argument_text() -> None:
    counter, rec, saver = Counter(), MemoryRecorder(), InMemorySaver()
    graph = ask_graph(rec, counter, saver)
    cfg = thread("run-1")
    graph.invoke({"messages": []}, cfg)
    info = pending(graph, cfg)
    assert set(info) == {"request_id", "action_identity", "card"}
    assert info["request_id"].startswith("req_")  # the store minted it
    assert info["action_identity"].startswith("sha256:")
    assert info["card"]["action"] == "payment.refund"
    assert "o1" not in str(info)
    assert counter.calls == 0
    assert rec.decisions[0][1].outcome is Outcome.ASK
    assert rec.decisions[0][3] == info["request_id"]


def test_a_resume_value_that_claims_approval_is_never_trusted() -> None:
    counter, rec, saver = Counter(), MemoryRecorder(), InMemorySaver()
    graph = ask_graph(rec, counter, saver)
    cfg = thread("run-1")
    graph.invoke({"messages": []}, cfg)
    result = graph.invoke(Command(resume={"approved": True, "decision": "allow"}), cfg)
    assert counter.calls == 0
    assert "deny_request_pending" in tool_messages(result)[0].content  # nobody answered: still pending
    assert [d[0] for d in rec.decisions] == ["pre", "pre", "resolved"]  # the ledger keeps one "pre"
    assert rec.stage.count("consume") == 0  # nothing was used


def test_an_approval_recorded_by_request_id_lets_the_call_run_once() -> None:
    counter, rec, saver = Counter(), MemoryRecorder(), InMemorySaver()
    graph = ask_graph(rec, counter, saver)
    cfg = thread("run-1")
    graph.invoke({"messages": []}, cfg)
    info = pending(graph, cfg)
    assert rec.stage.answer(info["request_id"], "approve")
    result = graph.invoke(Command(resume="pointer"), cfg)
    assert counter.calls == 1
    assert tool_messages(result)[0].content == "refunded o1"
    assert [d[1].reason_code for d in rec.decisions] == ["test_decider", "test_decider", "allow_approved"]
    assert rec.stage.rows[info["request_id"]].consumed  # the approval was used, once


@pytest.mark.parametrize(("how", "code"), [("deny", "deny_denied"), ("cancel", "request_cancelled")])
def test_a_denied_or_cancelled_request_does_not_run_the_tool(how: str, code: str) -> None:
    counter, rec, saver = Counter(), MemoryRecorder(), InMemorySaver()
    graph = ask_graph(rec, counter, saver)
    cfg = thread("run-1")
    graph.invoke({"messages": []}, cfg)
    request_id = pending(graph, cfg)["request_id"]
    if how == "deny":
        rec.stage.answer(request_id, "deny")
    else:
        rec.stage.call("cancel", request_id=request_id, run_id=None)
    result = graph.invoke(Command(resume="pointer"), cfg)
    assert counter.calls == 0
    assert code in tool_messages(result)[0].content
    assert rec.stage.count("consume") == 0


def test_a_request_that_expired_before_the_resume_does_not_run_the_tool() -> None:
    counter, rec, saver = Counter(), MemoryRecorder(), InMemorySaver()
    graph = ask_graph(rec, counter, saver)
    cfg = thread("run-1")
    graph.invoke({"messages": []}, cfg)
    request_id = pending(graph, cfg)["request_id"]
    rec.stage.expire(request_id)
    result = graph.invoke(Command(resume="pointer"), cfg)
    assert counter.calls == 0
    # The request nobody answered is expired (human_approval_timeout, AP-6). The resumed node reads the
    # request it interrupted for: no new request is raised, and the message is that request's resolution.
    expired = rec.stage.call("resolve", request_id=request_id, read="enforcer")["resolution"]
    assert (expired["status"], expired["reason_code"], expired["retryable"]) == (
        "expired",
        "human_approval_timeout",
        False,
    )
    message = tool_messages(result)[0]
    assert "human_approval_timeout" in message.content
    assert "deny_request_pending" not in message.content
    assert message.artifact["retryable"] is False
    assert len(rec.stage.rows) == 1  # no new request
    assert rec.stage.count("ask") == 1  # nobody was asked again
    assert rec.stage.count("consume") == 0


def test_the_stage_refusing_the_use_of_an_approval_stops_the_tool(monkeypatch: pytest.MonkeyPatch) -> None:
    """A second use, or an identity that is not the approved one, is the stage's deny (AP-2)."""
    counter, rec, saver = Counter(), MemoryRecorder(), InMemorySaver()
    graph = ask_graph(rec, counter, saver)
    cfg = thread("run-1")
    graph.invoke({"messages": []}, cfg)
    rec.stage.answer(pending(graph, cfg)["request_id"], "approve")
    monkeypatch.setattr(
        rec.stage,
        "_op_consume",
        lambda **_b: {"outcome": "deny", "reason_code": "deny_action_identity_mismatch", "resolution": None},
    )
    result = graph.invoke(Command(resume="pointer"), cfg)
    assert counter.calls == 0
    assert "deny_action_identity_mismatch" in tool_messages(result)[0].content


def test_ask_outside_a_graph_fails_closed() -> None:
    counter = Counter()
    guard, _, _ = make_guard(Outcome.ASK)
    out = run_call(guard, make_tools(counter), tool_call("refund", "c1", order_id="o1"))
    assert counter.calls == 0
    assert "intake_adapter_failed" in out.content  # interrupt() needs a running graph


def test_the_request_id_is_stable_when_the_node_runs_again_on_resume() -> None:
    counter, rec, saver = Counter(), MemoryRecorder(), InMemorySaver()
    graph = ask_graph(rec, counter, saver)
    cfg = thread("run-1")
    graph.invoke({"messages": []}, cfg)
    graph.invoke(Command(resume="pointer"), cfg)
    assert rec.decisions[0][3] == rec.decisions[1][3] is not None


# ---- the ToolNode composition form, async, parallel, subgraphs -----------------------------------


def test_composes_with_toolnode_wrap_tool_call() -> None:
    counter, rec = Counter(), MemoryRecorder()
    guard, _, _ = make_guard(recorder=rec)
    node = ToolNode(make_tools(counter), wrap_tool_call=guard.wrap_tool_call)
    result = build_graph(node, ai(tool_call("lookup", "c1", order_id="o1"))).invoke({"messages": []})
    assert tool_messages(result)[0].content == "order o1"
    assert counter.calls == 1
    assert rec.started_calls == ["c1"]


def test_async_path_guards_the_same_way() -> None:
    counter, rec = Counter(), MemoryRecorder()
    guard, _, decider = make_guard(recorder=rec)
    node = ToolNode(make_tools(counter), awrap_tool_call=guard.awrap_tool_call)
    graph = build_graph(node, ai(tool_call("lookup", "c1", order_id="o1")))
    result = asyncio.run(graph.ainvoke({"messages": []}))
    assert tool_messages(result)[0].content == "order o1"
    decider.outcome = Outcome.DENY
    result = asyncio.run(
        build_graph(node, ai(tool_call("lookup", "c2", order_id="o2"))).ainvoke({"messages": []})
    )
    assert tool_messages(result)[0].status == "error"
    assert counter.calls == 1


def test_async_tool_failure_is_recorded_and_raised() -> None:
    guard, rec, _ = make_guard()

    async def boom(_req: Any) -> Any:
        raise ValueError("async tool broke")

    request = request_for(make_tools(Counter()), tool_call("lookup", "c1", order_id="o"))
    with pytest.raises(ValueError, match="async tool broke"):
        asyncio.run(guard.awrap_tool_call(request, boom))
    assert rec.results[0]["error"] == "ValueError"

    async def pause(_req: Any) -> Any:
        raise GraphInterrupt()

    guard2, rec2, _ = make_guard()
    with pytest.raises(GraphInterrupt):
        asyncio.run(guard2.awrap_tool_call(request, pause))
    assert rec2.results[0]["is_interrupt"] is True


def test_async_refusal_does_not_await_execute() -> None:
    guard, _, _ = make_guard(Outcome.DENY)

    async def never(_req: Any) -> Any:
        raise AssertionError("execute must not run")

    request = request_for(make_tools(Counter()), tool_call("lookup", "c1", order_id="o"))
    assert asyncio.run(guard.awrap_tool_call(request, never)).status == "error"


def test_parallel_calls_each_pass_through_the_guard_with_the_real_ledger(tmp_path: Path) -> None:
    counter = Counter()
    recorder = LedgerRecorder.for_store(tmp_path / "store")
    guard = lg.LangGraphGuard(decider=FixedDecider(Outcome.ALLOW), recorder=recorder, versions=OK_VERSIONS)
    node = ToolNode(make_tools(counter), wrap_tool_call=guard.wrap_tool_call)
    calls = [tool_call("lookup", f"c{i}", order_id=f"o{i}") for i in range(8)]
    result = build_graph(node, ai(*calls)).invoke({"messages": []}, thread("run-p"))
    assert sorted(m.content for m in tool_messages(result)) == sorted(f"order o{i}" for i in range(8))
    assert counter.calls == 8
    assert all(
        recorder.execution_state(context_from_config(thread("run-p"), agent="a"), f"c{i}") is ExecState.DONE
        for i in range(8)
    )
    recorder.close()


def test_a_subgraph_call_names_its_parent_run() -> None:
    """D-65: the subgraph's records name their real parent run, including a root that took run_id."""
    from langgraph.graph import END, START, MessagesState, StateGraph  # noqa: PLC0415

    counter, rec = Counter(), MemoryRecorder()
    guard, _, _ = make_guard(recorder=rec)
    inner = build_graph(
        ToolNode(make_tools(counter), wrap_tool_call=guard.wrap_tool_call),
        ai(tool_call("lookup", "c1", order_id="o1")),
    )
    outer = StateGraph(MessagesState)
    outer.add_node("sub", inner)
    outer.add_edge(START, "sub")
    outer.add_edge("sub", END)
    compiled: Any = outer.compile()
    compiled.invoke({"messages": []}, thread("run-s"))
    ctx = rec.decisions[0][2]
    assert ctx.session_id == "run-s"
    assert ctx.parent_run_id is not None
    assert ctx.parent_run_id != ctx.run_id


def test_builders_child_names_the_parent_run_that_took_the_frameworks_run_id() -> None:
    runs: dict[tuple[str, str], str] = {}
    root = context_from_config(
        {"configurable": {"thread_id": "t"}, "run_id": "0c1a6f8e-3b1e-4a52-9d6b-1f3a2b4c5d6e"},
        agent="a",
        runs=runs,
    )
    child = context_from_config(
        {"configurable": {"thread_id": "t", "checkpoint_ns": "sub:1"}}, agent="a", runs=runs
    )
    grandchild = context_from_config(
        {"configurable": {"thread_id": "t", "checkpoint_ns": "sub:1|inner:2"}}, agent="a", runs=runs
    )
    assert child.parent_run_id == root.run_id
    assert grandchild.parent_run_id == child.run_id
    # with no record of the parent level, the stable derived id is used, as before
    lone = context_from_config({"configurable": {"thread_id": "t", "checkpoint_ns": "sub:1"}}, agent="a")
    assert lone.parent_run_id is not None


def test_run_id_memory_is_bounded() -> None:
    runs = lg._RunIds()
    for i in range(lg._MAX_RUNS + 10):
        runs[("s", str(i))] = "x"
    assert len(runs) == lg._MAX_RUNS
    assert ("s", "0") not in runs


# ---- module level wrappers and the shim -----------------------------------------------------------


def test_module_level_wrappers_use_the_default_guard() -> None:
    counter, rec = Counter(), MemoryRecorder()
    guard, _, _ = make_guard(recorder=rec)
    lg.set_default_guard(guard)
    try:
        assert lg.default_guard() is guard
        node = ToolNode(
            make_tools(counter), wrap_tool_call=lg.wrap_tool_call, awrap_tool_call=lg.awrap_tool_call
        )
        graph = build_graph(node, ai(tool_call("lookup", "c1", order_id="o1")))
        assert tool_messages(graph.invoke({"messages": []}))[0].content == "order o1"
        graph2 = build_graph(node, ai(tool_call("lookup", "c2", order_id="o2")))
        assert tool_messages(asyncio.run(graph2.ainvoke({"messages": []})))[0].content == "order o2"
    finally:
        lg.set_default_guard(None)
    assert lg.default_guard() is not guard
    lg.set_default_guard(None)


def test_the_shim_exports_the_public_names() -> None:
    shim = importlib.import_module("agentgovern.langgraph")
    for name in shim.__all__:
        assert hasattr(shim, name)


def test_the_shim_without_the_extra_fails_with_the_install_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in [
        m for m in sys.modules if m.split(".")[0] in {"langgraph", "agentgovern"} and "langgraph" in m
    ]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setitem(sys.modules, "langgraph", None)  # makes `import langgraph...` raise ImportError
    with pytest.raises(ImportError, match=r"pip install 'agentgovern-core\[langgraph\]'"):
        importlib.import_module("agentgovern.langgraph")


def test_the_adapter_module_imports_without_langgraph(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in [m for m in sys.modules if m.startswith("agentgovern.intake.langgraph")]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setitem(sys.modules, "langgraph", None)
    monkeypatch.setitem(sys.modules, "langchain_core", None)
    module = importlib.import_module("agentgovern.intake.langgraph.adapter")
    assert module.LangGraphAdapter().manifest.name == "langgraph"
    assert module.adapter_status({"langgraph": None}).degraded


def test_an_unrelated_import_error_in_the_shim_is_not_hidden(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in [m for m in sys.modules if m == "agentgovern.langgraph"]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setitem(sys.modules, "agentgovern.intake.langgraph.recorder", None)
    with pytest.raises(ImportError) as info:
        importlib.import_module("agentgovern.langgraph")
    assert "pip install" not in str(info.value)


# ---- the ledger recorder ----------------------------------------------------------------------------


def open_recorder(tmp_path: Path) -> LedgerRecorder:
    return LedgerRecorder.for_store(tmp_path / "store")


def test_ledger_recorder_writes_records_and_reads_them_back(tmp_path: Path) -> None:
    from agentgovern.decision import Criticality, Decision  # noqa: PLC0415

    recorder = open_recorder(tmp_path)
    ctx = context_from_config(thread("t9"), agent="a")
    action = lg.LangGraphAdapter().to_action(tool_call("lookup", "c1", order_id="o"), ctx)
    assert recorder.execution_state(ctx, "c1") is ExecState.NONE
    refusal = Decision(
        outcome=Outcome.DENY,
        reason_code="policy_unavailable",
        criticality=Criticality.HIGH,
        explanation="x",
    )
    recorder.decision(ctx, action, refusal, request_id=None, stage="pre")
    recorder.decision(
        ctx, action, refusal.model_copy(update={"outcome": Outcome.ASK}), request_id="r1", stage="resolved"
    )
    recorder.started(ctx, action, None)
    assert recorder.execution_state(ctx, "c1") is ExecState.STARTED
    recorder.result(ctx, action, ok=False, is_interrupt=True, error="E")
    assert recorder.execution_state(ctx, "c1") is ExecState.INTERRUPTED
    recorder.result(ctx, action, ok=True, content_digest="sha256:" + "0" * 64)
    assert recorder.execution_state(ctx, "c1") is ExecState.DONE
    recorder.close()
    types = [json_line["type"] for json_line in _ledger_lines(tmp_path / "store")]
    assert types == [
        "agentgovern.denied.v1",
        "agentgovern.decision.evaluated.v1",
        "agentgovern.tool.started.v1",
        "agentgovern.tool.result.v1",
        "agentgovern.tool.result.v1",
    ]


def _ledger_lines(store: Path) -> list[dict[str, Any]]:
    import json  # noqa: PLC0415

    lines: list[dict[str, Any]] = []
    for path in sorted((store / "ledger").rglob("*.jsonl")):
        lines += [json.loads(x) for x in path.read_text().splitlines() if x.strip()]
    return [
        line
        for line in lines
        if str(line.get("type", "")).startswith("agentgovern.")
        and not line["type"].startswith("agentgovern.ledger.")
    ]


def test_ledger_recorder_for_the_default_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENTGOVERN_HOME", str(tmp_path / "home-store"))
    recorder = LedgerRecorder.for_store()
    ctx = context_from_config(thread("t9"), agent="a")
    assert recorder.execution_state(ctx, "c1") is ExecState.NONE
    recorder.close()
    assert (tmp_path / "home-store" / "ledger").is_dir()


def test_an_unusable_store_denies_with_audit_sink_error(tmp_path: Path) -> None:
    blocked = tmp_path / "blocked"
    blocked.write_text("a file, not a directory")
    counter = Counter()
    guard = lg.LangGraphGuard(
        decider=FixedDecider(Outcome.ALLOW), recorder=LedgerRecorder.for_store(blocked), versions=OK_VERSIONS
    )
    out = run_call(guard, make_tools(counter), tool_call("lookup", "c1", order_id="o"))
    assert counter.calls == 0
    assert "audit_sink_error" in out.content


def test_the_guard_opens_the_default_store_when_no_recorder_is_given(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENTGOVERN_HOME", str(tmp_path / "auto-store"))
    counter = Counter()
    guard = lg.LangGraphGuard(decider=FixedDecider(Outcome.ALLOW), versions=OK_VERSIONS)
    assert run_call(guard, make_tools(counter), tool_call("lookup", "c1", order_id="o")).content == "order o"
    assert counter.calls == 1
    guard._rec().close()  # type: ignore[attr-defined]


def test_intake_lookup_finds_a_key_and_appends_nothing(tmp_path: Path) -> None:
    from agentgovern.layout import ensure_dir  # noqa: PLC0415

    store = tmp_path / "s"
    ensure_store(store)
    guard = TimeGuard(SystemClock())
    ledger = Ledger.open(
        ensure_dir(store, "ledger"),
        sink=__import__("agentgovern.record.ledger.sink", fromlist=["get_sink"]).get_sink("jsonl"),
        guard=guard,
        is_registered=lambda _t: True,
    )
    intake = Intake.open(ledger, ensure_dir(store, "index"), guard=guard, window_seconds=3600)
    try:
        assert intake.lookup(session_id="s", span_id="p", step_type="x") is None
        made = intake.append("agentgovern.t.v1", {"a": 1}, session_id="s", step_type="x", span_id="p")
        found = intake.lookup(session_id="s", span_id="p", step_type="x")
        assert found is not None
        assert (found.seq, found.hash) == (made.seq, made.hash)
        assert intake.lookup(session_id="s", span_id="p", step_type="y") is None
    finally:
        intake.close()
        ledger.close()


def test_a_missing_distribution_is_read_as_not_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    from importlib import metadata  # noqa: PLC0415

    def missing(_name: str) -> str:
        raise metadata.PackageNotFoundError

    monkeypatch.setattr(metadata, "version", missing)
    status = lg.adapter_status()
    assert status.degraded
    assert "langgraph is not installed" in status.reason


def test_closing_a_recorder_that_never_opened_the_store_is_fine(tmp_path: Path) -> None:
    open_recorder(tmp_path).close()
    assert not (tmp_path / "store" / "ledger").exists()


def test_a_failed_intake_open_releases_the_ledger(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from agentgovern.record.ledger import dedup  # noqa: PLC0415

    def fail(*_a: Any, **_k: Any) -> Any:
        raise OSError("index unusable")

    monkeypatch.setattr(dedup, "open_intake", fail)
    recorder = open_recorder(tmp_path)
    ctx = context_from_config(thread("t9"), agent="a")
    with pytest.raises(LibraryError) as failed:  # the shared engine fails closed with one reason code
        recorder.execution_state(ctx, "c1")
    assert failed.value.reason == "audit_sink_error"
    monkeypatch.undo()
    recorder.close()
    again = open_recorder(tmp_path)  # the writer lock was released
    assert again.execution_state(ctx, "c1") is ExecState.NONE
    again.close()


def test_async_path_does_not_block_the_event_loop_on_the_recorder() -> None:
    """The recorder does file and sqlite work; the async wrapper must not run it on the loop thread."""
    import time  # noqa: PLC0415

    class SlowRecorder(MemoryRecorder):
        def execution_state(self, ctx: RunContext, call_id: str) -> ExecState:
            time.sleep(0.3)
            return super().execution_state(ctx, call_id)

        def result(self, ctx: RunContext, action: Any, **kw: Any) -> None:
            time.sleep(0.3)
            super().result(ctx, action, **kw)

    guard, _, _ = make_guard(recorder=SlowRecorder())
    request = request_for(make_tools(Counter()), tool_call("lookup", "c1", order_id="o"))

    async def execute(req: Any) -> Any:
        return await asyncio.sleep(0, result=None)

    async def main() -> float:
        worst, stop = 0.0, False

        async def ticker() -> None:
            nonlocal worst
            last = time.perf_counter()
            while not stop:
                await asyncio.sleep(0.01)
                now = time.perf_counter()
                worst, last = max(worst, now - last), now

        task = asyncio.create_task(ticker())
        await guard.awrap_tool_call(request, execute)
        stop = True
        await task
        return worst

    assert asyncio.run(main()) < 0.2


def test_async_ask_pauses_and_an_approval_lets_the_call_run_once() -> None:
    """``interrupt()`` works from the worker thread the async path uses for the recorder."""
    counter, rec, saver = Counter(), MemoryRecorder(), InMemorySaver()
    guard, _, _ = make_guard(Outcome.ASK, recorder=rec)

    async def run() -> Any:
        node = ToolNode(make_tools(counter), awrap_tool_call=guard.awrap_tool_call)
        graph = build_graph(node, ai(tool_call("refund", "c1", order_id="o1")), saver)
        cfg = thread("run-a")
        await graph.ainvoke({"messages": []}, cfg)
        info = pending(graph, cfg)
        assert counter.calls == 0
        rec.stage.answer(info["request_id"], "approve")
        return await graph.ainvoke(Command(resume="pointer"), cfg)

    assert tool_messages(asyncio.run(run()))[0].content == "refunded o1"
    assert counter.calls == 1


def _run_with_ledger(tmp_path: Path) -> tuple[lg.LangGraphGuard, LedgerRecorder, Counter, Any]:
    counter = Counter()
    rec = LedgerRecorder.for_store(tmp_path / "store")
    guard = lg.LangGraphGuard(decider=FixedDecider(Outcome.ALLOW), recorder=rec, versions=OK_VERSIONS)
    return guard, rec, counter, request_for(make_tools(counter), tool_call("lookup", "c1", order_id="o"))


def test_a_crash_after_a_resumed_tool_ran_does_not_run_it_a_third_time(tmp_path: Path) -> None:
    """The tool paused on its own interrupt(), was resumed and ran its side effect, then the process died."""
    guard, rec, counter, request = _run_with_ledger(tmp_path)

    class Crash(BaseException):
        pass

    def pause(_req: Any) -> Any:
        raise GraphInterrupt()

    def effect_then_crash(_req: Any) -> Any:
        counter.hit()
        raise Crash

    with pytest.raises(GraphInterrupt):
        guard.wrap_tool_call(request, pause)
    with pytest.raises(Crash):
        guard.wrap_tool_call(request, effect_then_crash)
    out = guard.wrap_tool_call(request, lambda _r: counter.hit())
    rec.close()
    assert counter.calls == 1
    assert "outcome_unknown" in out.content


def test_a_tool_may_pause_on_interrupt_more_than_once_and_then_finishes(tmp_path: Path) -> None:
    guard, rec, counter, request = _run_with_ledger(tmp_path)

    def pause(_req: Any) -> Any:
        raise GraphInterrupt()

    for _ in range(3):
        with pytest.raises(GraphInterrupt):
            guard.wrap_tool_call(request, pause)
    assert guard.wrap_tool_call(request, lambda _r: "done") == "done"
    out = guard.wrap_tool_call(request, lambda _r: counter.hit())
    rec.close()
    assert counter.calls == 0
    assert "already_executed" in out.content


# ---- a reused tool_call_id (2.CR M2-CR-LG-5) ---------------------------------------------------


def test_a_reused_call_id_with_other_arguments_is_tool_call_id_reused() -> None:
    counter = Counter()
    tools = make_tools(counter)
    guard, rec, _ = make_guard()
    assert run_call(guard, tools, tool_call("lookup", "c1", order_id="o")).content == "order o"
    out = run_call(guard, tools, tool_call("lookup", "c1", order_id="other"))
    assert counter.calls == 1
    assert out.status == "error"
    assert "tool_call_id_reused" in out.content
    assert "already_executed" not in out.content
    assert rec.decisions[-1][0] == "reentry"
    assert rec.decisions[-1][1].reason_code == "tool_call_id_reused"


def test_a_reused_call_id_with_other_arguments_after_a_crash_is_tool_call_id_reused() -> None:
    counter = Counter()
    tools = make_tools(counter)
    rec = MemoryRecorder()
    rec.states["c1"] = ExecState.STARTED
    rec.digests["c1"] = "sha256:" + "0" * 64
    guard, _, _ = make_guard(recorder=rec)
    out = run_call(guard, tools, tool_call("lookup", "c1", order_id="o"))
    assert counter.calls == 0
    assert "tool_call_id_reused" in out.content


def test_the_same_call_id_and_arguments_stay_already_executed() -> None:
    counter = Counter()
    tools = make_tools(counter)
    guard, _, _ = make_guard()
    run_call(guard, tools, tool_call("lookup", "c1", order_id="o"))
    out = run_call(guard, tools, tool_call("lookup", "c1", order_id="o"))
    assert "already_executed" in out.content
    assert "tool_call_id_reused" not in out.content


def test_a_reused_call_id_is_found_in_the_ledger(tmp_path: Path) -> None:
    guard, rec, counter, request = _run_with_ledger(tmp_path)
    assert guard.wrap_tool_call(request, lambda _r: counter.hit()) == 1
    other = request_for(make_tools(counter), tool_call("lookup", "c1", order_id="different"))
    reused = guard.wrap_tool_call(other, lambda _r: counter.hit())
    same = guard.wrap_tool_call(request, lambda _r: counter.hit())
    rec.close()
    assert counter.calls == 1
    assert "tool_call_id_reused" in reused.content
    assert "already_executed" in same.content
