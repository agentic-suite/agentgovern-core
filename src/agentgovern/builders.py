"""Action and context builders (WBS 2.23, BX-2, D-65; design/intake.md §15).

Three calls, so a guarded call needs no hand-built agentgovern object:

* :func:`action_from_tool_call` turns a tool call into an Action using the tool's declaration.
* :func:`context_from_config` turns a LangGraph or LangChain run config into a RunContext
  (``thread_id`` is the session, ``checkpoint_ns`` gives the subagent path, ``run_id`` the run).
* :func:`context` gives a custom loop the same from an agent name, version and session id.

LangChain, LangGraph and OpenTelemetry are optional: configs and tool calls are read by duck typing
and OpenTelemetry is used only when it is importable. Importing this module imports none of them.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Mapping, MutableMapping
from importlib import import_module
from typing import Any

from agentgovern._version import __version__
from agentgovern.action import Action, Principal, Producer, ProducerKind, RawCall, normalize
from agentgovern.canonical import digest
from agentgovern.clock import SystemClock
from agentgovern.context import HarnessName, RunContext, new_ulid, valid_traceparent
from agentgovern.registry import agent_id_for, new_run_context
from agentgovern.tool import UNKNOWN, declaration_of

__all__ = ["action_from_tool_call", "context", "context_from_config"]

#: ``labels`` keys the builders set. ``end_user`` becomes ``principal.on_behalf_of`` on an Action.
END_USER_LABEL = "end_user"
AGENT_VERSION_LABEL = "agent_version"
SESSION_SOURCE_LABEL = "session_source"

_NS_SEPARATOR = "|"
_ULID_RANDOM_BITS = 80


class _Bits:
    """A fixed "random source", so :func:`new_ulid` re-encodes given bits as ULID text."""

    def __init__(self, value: int) -> None:
        self._value = value

    def getrandbits(self, k: int, /) -> int:
        return self._value & ((1 << k) - 1)


def _now_ms() -> int:
    return int(SystemClock().now().timestamp() * 1000)


def ulid_from_128_bits(value: int) -> str:
    """The same 128 bits as ULID text (Q18): the top 48 bits fill the timestamp slot."""
    return new_ulid(value >> _ULID_RANDOM_BITS, _Bits(value))


def ulid_from_uuid(text: str) -> str | None:
    """A UUID string re-encoded as ULID text (lossless), or ``None`` when it is not a UUID."""
    try:
        return ulid_from_128_bits(uuid.UUID(text).int)
    except ValueError:
        return None


def _derived_run_id(session_id: str, namespace: str) -> str:
    """A stable run id for a level of the graph, so a parent and its children agree on it."""
    return ulid_from_128_bits(int(digest([session_id, namespace]).removeprefix("sha256:")[:32], 16))


def _otel_traceparent() -> str | None:
    """W3C trace context of the current OpenTelemetry span, if OpenTelemetry is importable."""
    try:
        trace: Any = import_module("opentelemetry.trace")
        span = trace.get_current_span().get_span_context()
        if not span.is_valid:
            return None
        found = f"00-{span.trace_id:032x}-{span.span_id:016x}-{int(span.trace_flags):02x}"
    except Exception:
        return None
    return found if valid_traceparent(found) else None


def _build(  # noqa: PLR0913 - one keyword per RunContext input
    *,
    harness: HarnessName,
    agent: str,
    version: str | None,
    end_user: str | None,
    session_id: str | None,
    run_id: str | None = None,
    parent_run_id: str | None = None,
    traceparent: str | None,
) -> RunContext:
    project = os.getcwd()
    generated = session_id is None
    session = new_ulid(_now_ms()) if session_id is None else session_id
    labels: dict[str, str] = {}
    if version is not None:
        labels[AGENT_VERSION_LABEL] = version
    if end_user is not None:
        labels[END_USER_LABEL] = end_user
    if generated:
        labels[SESSION_SOURCE_LABEL] = "generated"
    base = new_run_context(
        agent_id=agent_id_for(agent, harness.value, project, ""),
        harness=harness.value,
        project=project,
        session_id=session,
        parent_run_id=parent_run_id,
        labels=labels,
        traceparent=_otel_traceparent() or traceparent,
    )
    return base if run_id is None else base.model_copy(update={"run_id": run_id})


def context(
    *,
    agent: str,
    version: str | None = None,
    session_id: str | None = None,
    end_user: str | None = None,
    traceparent: str | None = None,
) -> RunContext:
    """A RunContext for a custom loop: agent name, version and session id.

    Without ``session_id`` a session id is generated and ``labels.session_source`` is ``"generated"``.
    """
    return _build(
        harness=HarnessName.RAW,
        agent=agent,
        version=version,
        end_user=end_user,
        session_id=session_id,
        traceparent=traceparent,
    )


def _config_value(config: Mapping[str, Any], key: str) -> Any:  # noqa: ANN401
    """``config["configurable"][key]``, falling back to ``config[key]``."""
    configurable = config.get("configurable")
    if isinstance(configurable, Mapping) and configurable.get(key) is not None:
        return configurable[key]
    return config.get(key)


def context_from_config(  # noqa: PLR0913 - one keyword per RunContext input
    config: Mapping[str, Any] | None,
    *,
    agent: str,
    version: str | None = None,
    end_user: str | None = None,
    traceparent: str | None = None,
    runs: MutableMapping[tuple[str, str], str] | None = None,
) -> RunContext:
    """A RunContext from a LangGraph or LangChain ``RunnableConfig`` (design §15 table).

    * ``thread_id`` is the ``session_id``, verbatim; without one the id is generated and
      ``labels.session_source`` is ``"generated"``.
    * ``checkpoint_ns`` (``node:id|inner:id``): each ``|`` level is a child of the level above. The
      returned context is the deepest level and its ``parent_run_id`` names the level above, by a
      stable id derived from the session and the namespace.
    * ``run_id`` is the run's id, the same 128 bits as ULID text (Q18). A run id that is not a UUID
      is not trusted as an id: the level gets the stable derived id instead.
    * ``runs`` (optional) remembers the run id each ``(session, namespace)`` level used. A child names
      its parent by the id the parent level really used when it was seen, so a root run that took the
      framework's ``run_id`` is still the child's ``parent_run_id``. A parent level that was never
      seen (no governed call ran there) gets the stable derived id.
    """
    cfg: Mapping[str, Any] = config or {}
    thread = _config_value(cfg, "thread_id")
    session_id = None if thread is None else str(thread)
    if session_id is None:
        session_id = new_ulid(_now_ms())
        generated = True
    else:
        generated = False
    ns = _config_value(cfg, "checkpoint_ns")
    levels = [p for p in str(ns).split(_NS_SEPARATOR) if p] if ns else []
    raw_run = _config_value(cfg, "run_id")
    run_id = ulid_from_uuid(str(raw_run)) if raw_run is not None else None
    level = _NS_SEPARATOR.join(levels)
    run_id = run_id or _derived_run_id(session_id, level)
    parent_run_id = None
    if levels:
        parent_ns = _NS_SEPARATOR.join(levels[:-1])
        seen = runs.get((session_id, parent_ns)) if runs is not None else None
        parent_run_id = seen or _derived_run_id(session_id, parent_ns)
    if runs is not None:
        runs[(session_id, level)] = run_id
    ctx = _build(
        harness=HarnessName.LANGGRAPH,
        agent=agent,
        version=version,
        end_user=end_user,
        session_id=session_id,
        run_id=run_id,
        parent_run_id=parent_run_id,
        traceparent=traceparent,
    )
    if not generated:
        return ctx
    return ctx.model_copy(update={"labels": {**ctx.labels, SESSION_SOURCE_LABEL: "generated"}})


def action_from_tool_call(
    tool_call: Mapping[str, Any],
    *,
    tool: object | None = None,
    ctx: RunContext,
) -> Action:
    """An Action from a LangChain ``ToolCall`` ``{name, args, id}`` or a plain dict.

    The tool's declaration (design §14) gives the canonical pair and the classes; a tool with none is
    ``unknown.unknown``, which decide denies. ``id`` is the tool call id (a new ULID if it has none).
    """
    declaration = declaration_of(tool) if tool is not None else None
    args = tool_call.get("args")
    call_id = tool_call.get("id")
    raw = RawCall(
        source="sdk",
        tool=str(tool_call.get("name") or ""),
        arguments=dict(args) if isinstance(args, Mapping) else {},
        id=str(call_id) if call_id else new_ulid(_now_ms()),
        principal=Principal(agent_id=ctx.agent_id, on_behalf_of=ctx.labels.get(END_USER_LABEL)),
        ctx=ctx,
        producer=Producer(kind=ProducerKind.SDK, name="agentgovern", version=__version__),
        declared=declaration.action_name()
        if declaration is not None and declaration.action_class != UNKNOWN
        else None,
    )
    action = normalize(raw)
    if declaration is None:
        return action
    resource = action.resource.model_copy(
        update={
            "data_class": declaration.data_class,
            "attributes": {**action.resource.attributes, "declaration": declaration.attributes()},
        }
    )
    return action.model_copy(update={"resource": resource})
