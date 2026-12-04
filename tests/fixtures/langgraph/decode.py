"""Decode a LangGraph corpus input into the object ``LangGraphAdapter.to_action`` takes.

An input is ``{"event": "tool_call", "tool_call": {name, args, id}, "declaration": {...} | null}``. The
decoder is strict on purpose: an unknown event, a wrong type or a missing field raises, which is what the
conformance fault matrix (check 5) expects of a framework adapter.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import agentgovern


def decode(raw: bytes) -> object:
    doc = json.loads(raw)
    if not isinstance(doc, dict) or doc.get("event") != "tool_call":
        raise ValueError("not a tool_call input")
    call = doc["tool_call"]
    declaration = doc.get("declaration")
    tool: Any = None
    if declaration is not None:

        def fn(**_kwargs: Any) -> None:
            return None

        fn.__name__ = str(call["name"])
        tool = agentgovern.tool(**declaration)(fn)
    return SimpleNamespace(tool_call=call, tool=tool)
