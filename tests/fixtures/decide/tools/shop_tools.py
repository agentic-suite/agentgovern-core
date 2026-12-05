"""The tool list of a small shop agent, for ``policy init --from-tools`` (design/decide.md §14, BX-3).

``agentgovern policy init --from-tools shop_tools:TOOLS`` reads it from this directory. It has one tool
of each kind the generator handles: a money tool, a read tool, an irreversible tool, an MCP tool whose
annotations make it ``external_send``, and one tool with no declaration (``unknown``). The other lists
are the same agent after a change in its code.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

import agentgovern


class McpTool:
    """An MCP tool as an adapter hands it over: a name, and the server's annotations in its metadata."""

    def __init__(self, name: str, annotations: Mapping[str, Any]) -> None:
        self.name = name
        self.metadata = {"annotations": dict(annotations)}


def _named(name: str, **declaration: str) -> Callable[..., str]:
    """A tool function called ``name``; declared when ``declaration`` is given."""

    def run(*args: str) -> str:
        return f"{name}({', '.join(args)})"

    run.__name__ = name
    return agentgovern.tool(**declaration)(run) if declaration else run


@agentgovern.tool(action_class="money", data_class="customer", credential="ref:payments")
def refund(order_id: str, amount: str) -> str:
    return f"refunded {amount} on {order_id}"


@agentgovern.tool(action_class="read", data_class="customer")
def lookup_order(order_id: str) -> str:
    return f"order {order_id}"


@agentgovern.tool(action_class="irreversible", data_class="customer", action="db.drop")
def drop_customer_table(table: str) -> str:
    return f"dropped {table}"


def summarize(text: str) -> str:  # no declaration: unknown, so it is denied
    return text[:10]


send_receipt = McpTool("send_receipt", {"openWorldHint": True})

TOOLS: list[object] = [refund, lookup_order, drop_customer_table, summarize, send_receipt]

#: The agent after one new tool was added.
TOOLS_PLUS_ONE: list[object] = [*TOOLS, _named("tag_order", action_class="write", data_class="internal")]

#: lookup_order moved from read to write: a reclassification that raises risk.
RAISED: list[object] = [
    refund,
    _named("lookup_order", action_class="write", data_class="customer"),
    drop_customer_table,
    summarize,
    send_receipt,
]

#: summarize got its first declaration.
DECLARED: list[object] = [
    refund,
    lookup_order,
    drop_customer_table,
    _named("summarize", action_class="read", data_class="internal"),
    send_receipt,
]

#: refund moved from money to read: lowering risk needs a signed policy change (D-84).
LOWERED: list[object] = [
    _named("refund", action_class="read", data_class="customer", credential="ref:payments"),
    lookup_order,
    drop_customer_table,
    summarize,
    send_receipt,
]

#: drop_customer_table lost its declaration.
UNDECLARED: list[object] = [refund, lookup_order, _named("drop_customer_table"), summarize, send_receipt]

#: refund is gone from the list.
REMOVED: list[object] = [lookup_order, drop_customer_table, summarize, send_receipt]


def make_tools() -> list[object]:
    """A factory, the other form ``--from-tools`` accepts."""
    return list(TOOLS)


NOT_A_LIST = 42
