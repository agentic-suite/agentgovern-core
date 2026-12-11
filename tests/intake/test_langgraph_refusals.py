"""LangGraph refusals a model can replan around (3.23, 3.20; design/decide.md §15.3, §15.4, §16).

A refusal is a value, never an exception: an error ``ToolMessage`` whose content is the one rendered
refusal and whose ``artifact`` is the Refusal itself, kept off the model input.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.messages.utils import convert_to_openai_messages
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition
from langgraph.types import Command

from agentgovern.action import Action
from agentgovern.context import RunContext
from agentgovern.decide.refusal import refusal_for, render_text
from agentgovern.decision import Criticality, Decision, Outcome
from agentgovern.intake.langgraph import adapter as lg
from agentgovern.intake.langgraph.toolnode import GovernedToolNode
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

pytestmark = pytest.mark.req("BX-4", "EN-1", "IN-31")

OK_VERSIONS = {"langgraph": "1.2.25", "langgraph-prebuilt": "1.1.3"}
ORDER = "SECRET-ORDER-9"
REFUSED = "agentgovern refused this action"


def refund_denied() -> Decision:
    return Decision(
        outcome=Outcome.DENY,
        reason_code="policy_match",
        criticality=Criticality.HIGH,
        explanation="Denied by rule deny.refund for payment.refund.",
        matched_rule="deny.refund",
    )


@dataclass
class RefundPolicy:
    """A policy in miniature: ``payment.refund`` is denied by a rule, every other action is allowed."""

    seen: list[str] = field(default_factory=list)

    def decide(self, action: Action, ctx: RunContext) -> Decision:
        pair = f"{action.action.domain}.{action.action.verb}"
        self.seen.append(pair)
        if pair == "payment.refund":
            return refund_denied()
        return Decision(
            outcome=Outcome.ALLOW,
            reason_code="policy_match",
            criticality=Criticality.LOW,
            explanation="Allowed by rule allow.reads.",
            matched_rule="allow.reads",
        )


class ScriptedModel:
    """A scripted chat model. It reads only what a provider is sent (``convert_to_openai_messages``).

    It asks for a refund. Told the call was refused and is not retryable, it looks the order up instead,
    the permitted alternative. Given a tool result, it answers and ends the run.
    """

    def __init__(self) -> None:
        self.inputs: list[list[dict[str, Any]]] = []

    def __call__(self, state: MessagesState) -> dict[str, Any]:
        seen = convert_to_openai_messages(state["messages"])
        self.inputs.append(seen)
        last = seen[-1]
        if last["role"] == "user":
            return {"messages": [ai(tool_call("refund", "c1", order_id=ORDER))]}
        content = str(last.get("content", ""))
        if last["role"] == "tool" and content.startswith(REFUSED):
            if content.endswith("retryable=false"):
                return {"messages": [ai(tool_call("lookup", "c2", order_id=ORDER))]}
            return {"messages": [ai(tool_call("refund", "c3", order_id=ORDER))]}
        return {"messages": [AIMessage(content=f"Done: {content}")]}


def agent_graph(guard: lg.LangGraphGuard, model: ScriptedModel, tools: list[Any]) -> Any:
    """START -> agent <-> governed tools, until the model stops calling tools."""
    graph = StateGraph(MessagesState)
    graph.add_node("agent", model)
    graph.add_node("tools", GovernedToolNode(tools, guard=guard))
    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", tools_condition)
    graph.add_edge("tools", "agent")
    return graph.compile(checkpointer=InMemorySaver())


def guard_with(decider: Any, rec: MemoryRecorder | None = None) -> lg.LangGraphGuard:
    return lg.LangGraphGuard(
        decider=decider, recorder=rec if rec is not None else MemoryRecorder(), versions=OK_VERSIONS
    )


# ---- 3.23: a scripted denied call leads the model to a permitted alternative ------------------------


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_a_denied_call_leads_the_model_to_a_permitted_alternative(mode: str) -> None:
    counter, policy, model = Counter(), RefundPolicy(), ScriptedModel()
    graph = agent_graph(guard_with(policy), model, make_tools(counter))
    start = {"messages": [HumanMessage("Refund the order, or at least look it up.")]}
    if mode == "sync":
        result = graph.invoke(start, thread("t1"))
    else:
        result = asyncio.run(graph.ainvoke(start, thread("t1")))

    refused, looked_up = tool_messages(result)
    assert (refused.status, looked_up.status) == ("error", "success")
    assert refused.content == render_text(refusal_for(refund_denied()))
    assert looked_up.content == f"order {ORDER}"
    assert counter.calls == 1  # the refund never ran; the lookup ran once
    assert policy.seen == ["payment.refund", "tool.read"]
    final = result["messages"][-1]
    assert isinstance(final, AIMessage)
    assert not final.tool_calls  # the run ended normally, after the replan
    assert final.content == f"Done: order {ORDER}"


def test_the_model_reads_the_refusal_and_never_the_rule_the_artifact_or_the_arguments() -> None:
    counter, model = Counter(), ScriptedModel()
    graph = agent_graph(guard_with(RefundPolicy()), model, make_tools(counter))
    result = graph.invoke({"messages": [HumanMessage("Refund it.")]}, thread("t1"))
    refused = tool_messages(result)[0]
    refusal = refusal_for(refund_denied())
    assert refused.artifact == refusal.model_dump(mode="json")  # the Refusal travels with the message
    sent = model.inputs[1]  # what the second model turn was sent
    assert sent[-1] == {
        "role": "tool",
        "tool_call_id": "c1",
        "name": "refund",
        "content": render_text(refusal),
    }
    shown = json.dumps(model.inputs)
    assert "deny.refund" not in shown  # Q21: never the rule id
    assert '"alternatives"' not in shown  # the artifact stays off the model input
    assert ORDER not in refused.content  # BX-4: no argument text in a refusal
    checkpointed = tool_messages(graph.get_state(thread("t1")).values)[0]
    assert checkpointed.artifact == refusal.model_dump(mode="json")  # survives the checkpointer


# ---- 3.23 (§15.4): no deny ends the run as an unhandled exception -----------------------------------


@pytest.mark.parametrize(
    ("outcome", "code", "extra"),
    [
        (Outcome.DENY, "default_deny", {}),
        (Outcome.DENY, "policy_unavailable", {}),
        (Outcome.RATE_LIMIT, "rate_limited", {"retry_after": 7}),
        (Outcome.STOP, "policy_match", {}),
    ],
)
def test_every_refusal_is_an_error_tool_message_and_the_run_ends_normally(
    outcome: Outcome, code: str, extra: dict[str, Any]
) -> None:
    decision = Decision(
        outcome=outcome,
        reason_code=code,
        criticality=Criticality.HIGH,
        explanation="Denied by rule deny.any.",
        matched_rule="deny.any",
        **extra,
    )

    class Fixed:
        def decide(self, action: Action, ctx: RunContext) -> Decision:
            return decision

    counter = Counter()
    node = ToolNode(make_tools(counter), wrap_tool_call=guard_with(Fixed()).wrap_tool_call)
    result = build_graph(node, ai(tool_call("refund", "c1", order_id=ORDER))).invoke({"messages": []})
    (msg,) = tool_messages(result)
    assert (msg.status, msg.content) == ("error", render_text(refusal_for(decision)))
    assert msg.artifact["retryable"] is (code in {"rate_limited"})
    assert msg.artifact["retry_after"] == extra.get("retry_after")
    assert counter.calls == 0


# ---- 3.20 (Q32): aligned with the pipeline ------------------------------------------------------------


def test_redact_is_admitted_like_allow() -> None:
    counter, rec = Counter(), MemoryRecorder()
    guard = guard_with(FixedDecider(Outcome.REDACT), rec)
    request = request_for(make_tools(counter), tool_call("lookup", "c1", order_id="o"))
    out = guard.wrap_tool_call(request, lambda req: req.tool.invoke(req.tool_call))
    assert out.content == "order o"
    assert counter.calls == 1
    assert [d[1].outcome for d in rec.decisions] == [Outcome.REDACT]
    assert rec.started_calls == ["c1"]
    assert rec.results == [{"id": "c1", "ok": True, "is_interrupt": False, "error": None}]


def test_a_decider_exception_is_engine_unavailable_and_is_recorded() -> None:
    class Broken:
        def decide(self, action: Action, ctx: RunContext) -> Decision:
            raise RuntimeError("engine down")

    counter, rec = Counter(), MemoryRecorder()
    request = request_for(make_tools(counter), tool_call("lookup", "c1", order_id="o"))
    out = guard_with(Broken(), rec).wrap_tool_call(request, lambda req: req.tool.invoke(req.tool_call))
    assert counter.calls == 0
    assert out.status == "error"
    assert out.content.startswith(f"{REFUSED} (engine_unavailable).")
    assert out.content.endswith("retryable=true")
    assert [(d[0], d[1].reason_code) for d in rec.decisions] == [("pre", "engine_unavailable")]


# ---- an ask still pending after the pause is refused as deny_request_pending ------------------------


def test_an_on_error_ask_keeps_its_failure_code_in_the_request_and_is_refused_as_pending_on_resume() -> None:
    counter, rec = Counter(), MemoryRecorder()
    guard = guard_with(FixedDecider(Outcome.ASK, "evaluation_timeout"), rec)
    node = ToolNode(make_tools(counter), wrap_tool_call=guard.wrap_tool_call)
    graph = build_graph(node, ai(tool_call("refund", "c1", order_id="o1")), InMemorySaver())
    cfg = thread("run-1")
    graph.invoke({"messages": []}, cfg)
    result = graph.invoke(Command(resume="pointer"), cfg)
    (msg,) = tool_messages(result)
    assert msg.content.startswith(f"{REFUSED} (deny_request_pending).")
    assert counter.calls == 0
    assert rec.decisions[0][1].reason_code == "evaluation_timeout"  # Q18: the request keeps the failure code
    assert rec.decisions[-1][1].reason_code == "deny_request_pending"


def test_a_policy_ask_is_refused_as_pending_on_resume_until_a_person_answers() -> None:
    counter = Counter()
    guard = guard_with(FixedDecider(Outcome.ASK, "human_gate_required"))
    node = ToolNode(make_tools(counter), wrap_tool_call=guard.wrap_tool_call)
    graph = build_graph(node, ai(tool_call("refund", "c1", order_id="o1")), InMemorySaver())
    cfg = thread("run-1")
    graph.invoke({"messages": []}, cfg)
    (msg,) = tool_messages(graph.invoke(Command(resume="pointer"), cfg))
    assert msg.content.startswith(f"{REFUSED} (deny_request_pending).")
    assert msg.artifact["outcome"] == "deny"
