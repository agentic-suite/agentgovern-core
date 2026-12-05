"""The tool list of a small shop agent, for ``policy init --from-tools`` (design/decide.md §14, BX-3).

``agentgovern policy init --from-tools shop_tools:TOOLS`` reads it from this directory. It has one tool
of each kind the generator handles: a money tool, a read tool, two irreversible tools (one named as the
``db.drop`` action), an MCP tool whose annotations make it ``external_send``, and one tool with no
declaration (``unknown``). The other lists are the same agent after a change in its code.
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


@agentgovern.tool(action_class="irreversible", data_class="customer")
def close_account(account_id: str) -> str:
    return f"closed {account_id}"


@agentgovern.tool(action_class="irreversible", data_class="customer", action="db.drop")
def drop_customer_table(table: str) -> str:
    return f"dropped {table}"


def summarize(text: str) -> str:  # no declaration: unknown, so it is denied
    return text[:10]


send_receipt = McpTool("send_receipt", {"openWorldHint": True})

TOOLS: list[object] = [refund, lookup_order, close_account, drop_customer_table, summarize, send_receipt]


def _name(tool: object) -> str:
    return str(getattr(tool, "name", None) or getattr(tool, "__name__", ""))


def _replaced(*changed: Callable[..., str]) -> list[object]:
    """TOOLS with each tool of the same name as one in ``changed`` replaced by it."""
    by_name = {_name(t): t for t in changed}
    return [by_name.get(_name(t), t) for t in TOOLS]


#: The agent after one new tool was added.
TOOLS_PLUS_ONE: list[object] = [*TOOLS, _named("tag_order", action_class="write", data_class="internal")]

#: lookup_order moved from read to write: a reclassification that raises risk.
RAISED = _replaced(_named("lookup_order", action_class="write", data_class="customer"))

#: summarize got its first declaration.
DECLARED = _replaced(_named("summarize", action_class="read", data_class="internal"))

#: refund moved from money to read: lowering risk needs a signed policy change (D-84).
LOWERED = _replaced(_named("refund", action_class="read", data_class="customer", credential="ref:payments"))

#: drop_customer_table lost its declaration.
UNDECLARED = _replaced(_named("drop_customer_table"))

#: refund is gone from the list.
REMOVED: list[object] = [t for t in TOOLS if _name(t) != "refund"]


def make_tools() -> list[object]:
    """A factory, the other form ``--from-tools`` accepts."""
    return list(TOOLS)


NOT_A_LIST = 42
