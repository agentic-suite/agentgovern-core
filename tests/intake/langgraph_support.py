"""Helpers for the LangGraph adapter tests: an in-memory recorder, test deciders, a counting tool."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

from langchain_core.messages import AIMessage
from langchain_core.tools import tool as lc_tool

from agentgovern.action import Action
from agentgovern.approve.contract import Resolution
from agentgovern.context import RunContext
from agentgovern.decision import Criticality, Decision, Outcome
from agentgovern.intake.langgraph.recorder import Asked, Consumed, ExecState, LedgerRecorder, Stage
from agentgovern.tool import govern_tools
from tests.approve.frames import FakeStage


class MemoryRecorder:
    """A Recorder that keeps everything in memory; ``failing`` names the methods that raise.

    Approvals go to ``stage``, an in-memory approval stage (``tests/approve/frames.py``): a test answers a
    request with ``rec.stage.answer(request_id)``, as a person would through the answer pipeline.
    """

    def __init__(self, failing: set[str] | None = None) -> None:
        self.decisions: list[tuple[str, Decision, RunContext, str | None]] = []
        self.started_calls: list[str] = []
        self.results: list[dict[str, Any]] = []
        self.states: dict[str, ExecState] = {}
        self.digests: dict[str, str] = {}
        self.request_ids: dict[str, str] = {}
        self.stage = FakeStage()
        self._approvals = LedgerRecorder(lambda: self.stage)  # type: ignore[arg-type,return-value]
        self.failing = failing or set()
        self._lock = threading.Lock()

    def _maybe(self, name: str) -> None:
        if name in self.failing:
            raise OSError(f"{name} failed")

    def ask(
        self, ctx: RunContext, action: Action, decision: Decision, *, expires_in: int | None = None
    ) -> Asked:
        self._maybe("ask")
        return self._approvals.ask(ctx, action, decision, expires_in=expires_in)

    def decision(
        self, ctx: RunContext, action: Action, decision: Decision, *, request_id: str | None, stage: Stage
    ) -> None:
        self._maybe("decision")
        with self._lock:
            self.decisions.append((stage, decision, ctx, request_id))
            if stage == "pre" and request_id is not None:
                self.request_ids.setdefault(action.id, request_id)

    def execution_state(self, ctx: RunContext, call_id: str) -> ExecState:
        self._maybe("execution_state")
        return self.states.get(call_id, ExecState.NONE)

    def recorded_args_digest(self, ctx: RunContext, call_id: str) -> str | None:
        self._maybe("recorded_args_digest")
        return self.digests.get(call_id)

    def recorded_request_id(self, ctx: RunContext, call_id: str) -> str | None:
        self._maybe("recorded_request_id")
        return self.request_ids.get(call_id)

    def started(self, ctx: RunContext, action: Action, request_id: str | None) -> None:
        self._maybe("started")
        with self._lock:
            self.digests[action.id] = action.args_digest
            self.started_calls.append(action.id)
            self.states[action.id] = ExecState.STARTED

    def result(  # noqa: PLR0913
        self,
        ctx: RunContext,
        action: Action,
        *,
        ok: bool,
        is_interrupt: bool = False,
        content_digest: str | None = None,
        error: str | None = None,
    ) -> None:
        self._maybe("result")
        with self._lock:
            self.results.append({"id": action.id, "ok": ok, "is_interrupt": is_interrupt, "error": error})
            self.states[action.id] = ExecState.INTERRUPTED if is_interrupt else ExecState.DONE

    def resolution(self, request_id: str) -> Resolution:
        self._maybe("resolution")
        return self._approvals.resolution(request_id)

    def consume(self, ctx: RunContext, action: Action, request_id: str) -> Consumed:
        self._maybe("consume")
        return self._approvals.consume(ctx, action, request_id)


@dataclass
class FixedDecider:
    """Answers one outcome for every action (tests inject it through the decider seam, Q1)."""

    outcome: Outcome = Outcome.ALLOW
    reason_code: str = "test_decider"
    seen: list[str] = field(default_factory=list)

    def decide(self, action: Action, ctx: RunContext) -> Decision:
        self.seen.append(action.id)
        return Decision(
            outcome=self.outcome,
            reason_code=self.reason_code,
            criticality=Criticality.MED,
            explanation="test",
        )


class Counter:
    """Counts tool executions, across guards, so a test can assert a tool ran exactly once."""

    def __init__(self) -> None:
        self.calls = 0
        self._lock = threading.Lock()

    def hit(self) -> int:
        with self._lock:
            self.calls += 1
            return self.calls


def make_tools(counter: Counter) -> list[Any]:
    @lc_tool
    def refund(order_id: str) -> str:
        """Refund an order."""
        counter.hit()
        return f"refunded {order_id}"

    @lc_tool
    def lookup(order_id: str) -> str:
        """Look an order up."""
        counter.hit()
        return f"order {order_id}"

    @lc_tool
    def mystery(x: str) -> str:
        """No declaration."""
        counter.hit()
        return x

    return [
        *govern_tools(
            [refund], overrides={"refund": {"action_class": "irreversible", "action": "payment.refund"}}
        ),
        *govern_tools([lookup], overrides={"lookup": {"action_class": "read"}}),
        mystery,
    ]


def tool_call(name: str, call_id: str, **args: Any) -> dict[str, Any]:
    return {"name": name, "args": args, "id": call_id, "type": "tool_call"}


def ai(*calls: dict[str, Any]) -> AIMessage:
    return AIMessage(content="", tool_calls=list(calls))


def request_for(tools: list[Any], call: dict[str, Any], config: dict[str, Any] | None = None) -> Any:
    """A real ``ToolCallRequest`` for ``call`` with the given runnable config."""
    from langgraph.prebuilt.tool_node import ToolCallRequest  # noqa: PLC0415

    by_name = {t.name: t for t in tools}
    runtime = SimpleNamespace(config=config or {"configurable": {"thread_id": "t1"}}, state={})
    return ToolCallRequest(tool_call=call, tool=by_name.get(call["name"]), state={}, runtime=runtime)  # type: ignore[arg-type]


__all__ = [
    "Counter",
    "FixedDecider",
    "MemoryRecorder",
    "ai",
    "build_graph",
    "make_tools",
    "request_for",
    "thread",
    "tool_call",
    "tool_messages",
]


def build_graph(node: Any, message: Any, checkpointer: Any = None) -> Any:
    """START -> agent (emits ``message``) -> tools (``node``) -> END."""
    from langgraph.graph import END, START, MessagesState, StateGraph  # noqa: PLC0415

    graph = StateGraph(MessagesState)
    graph.add_node("agent", lambda _state: {"messages": [message]})
    graph.add_node("tools", node)
    graph.add_edge(START, "agent")
    graph.add_edge("agent", "tools")
    graph.add_edge("tools", END)
    return graph.compile(checkpointer=checkpointer)


def thread(thread_id: str, **extra: Any) -> dict[str, Any]:
    return {"configurable": {"thread_id": thread_id}, **extra}


def tool_messages(result: dict[str, Any]) -> list[Any]:
    return [m for m in result["messages"] if getattr(m, "type", "") == "tool"]
