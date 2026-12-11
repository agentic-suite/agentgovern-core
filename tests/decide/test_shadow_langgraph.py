"""The LangGraph guard lets a shadow deny or ask through (4.3, DE-52; decision-controls.md §4.3)."""

from __future__ import annotations

from typing import Any

import pytest

from agentgovern.decision import EnforcedBy, Outcome
from agentgovern.intake.langgraph import adapter as lg
from tests.decide.shadow_support import ScriptedDecider, decision
from tests.intake.langgraph_support import Counter, MemoryRecorder, make_tools, request_for, tool_call

pytestmark = pytest.mark.req("DE-52", "IN-31")

OK_VERSIONS = {"langgraph": "1.2.25", "langgraph-prebuilt": "1.1.3"}


def guard_for(table: dict[str, Any]) -> tuple[lg.LangGraphGuard, MemoryRecorder]:
    rec = MemoryRecorder()
    return lg.LangGraphGuard(decider=ScriptedDecider(table), recorder=rec, versions=OK_VERSIONS), rec


def run(guard: lg.LangGraphGuard, tools: list[Any], call: dict[str, Any]) -> Any:
    request = request_for(tools, call)
    return guard.wrap_tool_call(request, lambda req: req.tool.invoke(req.tool_call))


def test_a_shadow_deny_runs_the_tool_and_records_the_real_outcome() -> None:
    counter = Counter()
    guard, rec = guard_for({"refund": decision(Outcome.DENY, rule="deny.refund")})
    out = run(guard, make_tools(counter), tool_call("refund", "c1", order_id="o1"))
    assert out.content == "refunded o1"
    assert counter.calls == 1
    ((stage, recorded, _, request_id),) = rec.decisions
    assert (stage, request_id) == ("pre", None)
    assert (recorded.outcome, recorded.shadow, recorded.matched_rule) == (Outcome.DENY, True, "deny.refund")
    assert recorded.enforced_by is EnforcedBy.NONE  # nothing enforced it
    assert rec.started_calls == ["c1"]


def test_a_shadow_ask_runs_the_tool_with_no_interrupt_and_no_request() -> None:
    counter = Counter()
    guard, rec = guard_for({"refund": decision(Outcome.ASK, reason="human_gate_required", rule="ask.refund")})
    out = run(guard, make_tools(counter), tool_call("refund", "c1", order_id="o1"))
    assert out.content == "refunded o1"  # no GraphInterrupt: the guard never reached interrupt()
    assert counter.calls == 1
    ((_, recorded, _, request_id),) = rec.decisions
    assert (recorded.outcome, recorded.shadow, request_id) == (Outcome.ASK, True, None)
    assert len(rec.decisions) == 1  # no "resolved" stage


def test_a_deny_that_is_not_shadow_still_refuses() -> None:
    counter = Counter()
    guard, rec = guard_for({"refund": decision(Outcome.DENY, shadow=False, rule="deny.refund")})
    out = run(guard, make_tools(counter), tool_call("refund", "c1", order_id="o1"))
    assert "agentgovern refused this action" in out.content
    assert counter.calls == 0
    assert rec.decisions[0][1].enforced_by is EnforcedBy.HOOK


@pytest.mark.parametrize("outcome", [Outcome.RATE_LIMIT, Outcome.STOP])
def test_a_shadow_rate_limit_or_stop_still_refuses(outcome: Outcome) -> None:
    counter = Counter()
    guard, _ = guard_for({"refund": decision(outcome, shadow=True)})
    out = run(guard, make_tools(counter), tool_call("refund", "c1", order_id="o1"))
    assert "agentgovern refused this action" in out.content
    assert counter.calls == 0


def test_a_shadow_allow_keeps_the_hook_as_enforcer() -> None:
    counter = Counter()
    guard, rec = guard_for({"lookup": decision(Outcome.ALLOW, rule="allow.reads")})
    run(guard, make_tools(counter), tool_call("lookup", "c1", order_id="o1"))
    assert counter.calls == 1
    assert rec.decisions[0][1].enforced_by is EnforcedBy.HOOK
