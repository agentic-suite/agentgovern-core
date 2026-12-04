"""Govern a LangGraph agent (design/intake.md §13.1, §16): the tool-call wrappers.

    ToolNode(tools, wrap_tool_call=agentgovern.langgraph.wrap_tool_call)

Needs the ``[langgraph]`` extra. Importing this module without it fails with the install command.
"""

from __future__ import annotations

try:
    import langchain_core.messages  # noqa: F401 - the extra must be present, not just importable lazily
    import langgraph.prebuilt  # noqa: F401

    from agentgovern.intake.langgraph.adapter import (
        LangGraphGuard,
        adapter_status,
        awrap_tool_call,
        set_default_guard,
        wrap_tool_call,
    )
    from agentgovern.intake.langgraph.recorder import LedgerRecorder, Recorder, Resolution
except ImportError as exc:  # langgraph or langchain-core is not installed
    if (exc.name or "").split(".")[0] not in {"langgraph", "langchain_core", "langchain"}:
        raise
    raise ImportError(
        "agentgovern.langgraph needs the LangGraph extra: pip install 'agentgovern-core[langgraph]'"
    ) from exc

__all__ = [
    "LangGraphGuard",
    "LedgerRecorder",
    "Recorder",
    "Resolution",
    "adapter_status",
    "awrap_tool_call",
    "set_default_guard",
    "wrap_tool_call",
]
