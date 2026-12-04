"""The governed ``ToolNode`` (WBS 2.24, BX-6; design/intake.md §16.1).

``GovernedToolNode(tools)`` replaces ``ToolNode(tools)`` and changes nothing else in the graph. Every
tool call through it, parallel and in subgraphs alike, passes the guard in
:mod:`agentgovern.intake.langgraph.adapter`. A wrapper the builder passes runs **inside** the guard, so
governance is always outermost. Agent durability stays with the builder's checkpointer; approval and
execution truth are reconciled by request id in the record.

A LangGraph version outside the tested range makes the guard degraded: every guarded call is refused
with ``adapter_degraded``.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from langgraph.prebuilt import ToolNode

from agentgovern.intake.langgraph.adapter import LangGraphGuard, default_guard, run_sync_in_loop

__all__ = ["GovernedToolNode"]

SyncWrapper = Callable[[Any, Callable[[Any], Any]], Any]
AsyncWrapper = Callable[[Any, Callable[[Any], Awaitable[Any]]], Awaitable[Any]]


class GovernedToolNode(ToolNode):
    """A ``ToolNode`` whose every tool call is guarded. Takes the arguments ``ToolNode`` takes."""

    def __init__(
        self,
        tools: Sequence[Any],
        *,
        guard: LangGraphGuard | None = None,
        wrap_tool_call: SyncWrapper | None = None,
        awrap_tool_call: AsyncWrapper | None = None,
        **kwargs: Any,  # noqa: ANN401
    ) -> None:
        inner, inner_async = wrap_tool_call, awrap_tool_call

        def sync(request: Any, execute: Callable[[Any], Any]) -> Any:  # noqa: ANN401
            run = execute if inner is None else (lambda req: inner(req, execute))
            return (guard or default_guard()).wrap_tool_call(request, run)

        async def asynchronous(request: Any, execute: Callable[[Any], Awaitable[Any]]) -> Any:  # noqa: ANN401
            run = execute
            if inner_async is not None:
                run = lambda req: inner_async(req, execute)  # noqa: E731
            elif inner is not None:
                run = lambda req: run_sync_in_loop(inner, req, execute)  # noqa: E731
            return await (guard or default_guard()).awrap_tool_call(request, run)

        super().__init__(tools, wrap_tool_call=sync, awrap_tool_call=asynchronous, **kwargs)
