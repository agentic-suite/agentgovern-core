"""MCP names and ``tools/call`` messages (IN-5, design/intake.md §4.4).

``mcp__<server>__<tool>`` is split only when the split is unambiguous. If the harness reports the
server, that name wins. An ambiguous name keeps the raw name and no server.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from agentgovern.action import Action, Principal, Producer, RawCall, normalize, normalize_tool_name
from agentgovern.context import RunContext

PREFIX = "mcp__"
_SERVER = re.compile(r"^[a-z0-9][a-z0-9.-]*(_[a-z0-9.-]+)*$")


@dataclass(frozen=True)
class McpName:
    """A parsed MCP tool name."""

    server: str | None
    tool: str
    ambiguous: bool = False


def parse_mcp_name(name: str, server: str | None = None) -> McpName:
    """Split a normalized name. ``server`` is what the harness reported (also normalized here)."""
    reported = normalize_tool_name(server) if server else None
    if not name.startswith(PREFIX):  # a bare tool name from a proxied tools/call
        return McpName(reported, name)
    rest = name[len(PREFIX) :]
    if reported:
        lead = f"{reported}__"
        return McpName(reported, rest[len(lead) :] if rest.startswith(lead) and rest != lead else rest)
    parts = rest.split("__")
    if len(parts) == 2 and all(parts) and "___" not in rest and _SERVER.match(parts[0]):
        return McpName(parts[0], parts[1])
    return McpName(None, name, ambiguous=True)


def action_from_tools_call(  # noqa: PLR0913
    message: Mapping[str, Any],
    *,
    server: str | None,
    id: str,
    principal: Principal,
    ctx: RunContext,
    producer: Producer,
    declared: tuple[str, str] | None = None,
) -> Action:
    """An MCP ``tools/call`` request to an Action. A malformed message is ``unknown.unknown``."""
    params = message.get("params") if isinstance(message, Mapping) else None
    name = params.get("name") if isinstance(params, Mapping) else None
    args = params.get("arguments") if isinstance(params, Mapping) else None
    defect = None
    if not isinstance(message, Mapping) or message.get("method") != "tools/call":
        defect = "not_tools_call"
    elif not isinstance(name, str) or not name:
        defect = "missing_tool_name"
    elif args is not None and not isinstance(args, Mapping):
        defect = "bad_arguments"
    return normalize(
        RawCall(
            source="mcp",
            tool=name if isinstance(name, str) else "",
            arguments=args if isinstance(args, Mapping) else {},
            id=id,
            principal=principal,
            ctx=ctx,
            producer=producer,
            mcp_server=server,
            declared=declared,
            defect=defect,
        )
    )
