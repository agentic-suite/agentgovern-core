"""Intake events (0.1.0-M2, design/intake.md §21).

Registered up front so that parallel M2 work does not collide on this file or on ``schemas/``.
Payloads carry the fields the design fixes; the work item that writes an event owns its content
and may add fields additively (the schemas allow additional properties, PRD 16 §2).

``hook-error.v2`` (Q9): ``hook-error.v1`` is shipped (M1) and requires ``reject_id`` (undecodable
input saved to the rejects store). Hook failures that have no reject (daemon unreachable, timeout,
spool failure) are ``v2``, where ``reject_id`` is optional. ``v1`` stays the rejects record.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, StrictInt

from agentgovern.record.events.registry import EventPayload

EndReason = Literal["completed", "interrupted-by-user", "errored", "abandoned", "unknown"]
StepType = Literal["plan", "tool", "retrieval", "memory", "approval"]


class HookErrorV2(EventPayload):
    """A hook failed (IN-13). In guard mode the call was denied."""

    SCHEMA_ID = "agentgovern.hook-error.v2"
    CTX_NULLABLE = True

    reason: str
    harness: str
    event: str | None = None
    mode: Literal["guard", "record"]
    stage: str
    reject_id: str | None = None
    detail: str | None = None


class SessionStarted(EventPayload):
    """A harness session started (IN-15). Never synthesized when the start was not seen."""

    SCHEMA_ID = "agentgovern.session.started.v1"

    source: str
    model: str | None = None
    parent_session_id: str | None = None
    parent: str | None = None


class SessionEnded(EventPayload):
    """A harness session ended, with a distinct reason (IN-15)."""

    SCHEMA_ID = "agentgovern.session.ended.v1"

    reason: EndReason
    harness_reason: str | None = None


class SubagentStarted(EventPayload):
    """A subagent run started under its parent run (IN-16)."""

    SCHEMA_ID = "agentgovern.subagent.started.v1"

    subagent_id: str
    subagent_type: str | None = None


class SubagentStopped(EventPayload):
    """A subagent run stopped (IN-16)."""

    SCHEMA_ID = "agentgovern.subagent.stopped.v1"

    subagent_id: str
    subagent_type: str | None = None


class RunStarted(EventPayload):
    """A library run started (``trace_agent``, IN-30)."""

    SCHEMA_ID = "agentgovern.run.started.v1"

    name: str
    version: str | None = None


class RunEnded(EventPayload):
    """A library run ended (``trace_agent``, IN-30)."""

    SCHEMA_ID = "agentgovern.run.ended.v1"

    status: Literal["ok", "error", "interrupted"]


class PromptSubmitted(EventPayload):
    """A user prompt was submitted. Content only when privacy and capture flags both allow (§11)."""

    SCHEMA_ID = "agentgovern.prompt.submitted.v1"

    length: StrictInt = Field(ge=0)
    digest: str | None = None
    content: str | None = None


class ToolStarted(EventPayload):
    """A governed tool call is about to execute (the crash-resume marker, IN-31, §16.3)."""

    SCHEMA_ID = "agentgovern.tool.started.v1"

    action_id: str
    request_id: str | None = None


class ToolResult(EventPayload):
    """A tool call finished, ok or failed (post phase)."""

    SCHEMA_ID = "agentgovern.tool.result.v1"

    action_id: str
    ok: bool
    is_interrupt: bool | None = None
    duration_ms: StrictInt | None = Field(default=None, ge=0)
    content_digest: str | None = None
    content: Any = None
    error: str | None = None


class Usage(EventPayload):
    """Token usage and model for one turn, from allow-listed transcript fields only (IN-17)."""

    SCHEMA_ID = "agentgovern.usage.v1"

    turn_id: str | None = None
    model: str | None = None
    input_tokens: StrictInt | None = Field(default=None, ge=0)
    output_tokens: StrictInt | None = Field(default=None, ge=0)
    cache_creation_input_tokens: StrictInt | None = Field(default=None, ge=0)
    cache_read_input_tokens: StrictInt | None = Field(default=None, ge=0)


class Step(EventPayload):
    """One SDK span: plan, tool, retrieval, memory or approval step (IN-30)."""

    SCHEMA_ID = "agentgovern.step.v1"

    step_type: StepType
    name: str
    span_id: str
    parent_span_id: str | None = None
    duration_ms: StrictInt = Field(ge=0)
    status: Literal["ok", "error", "interrupted"]


class HarnessEvent(EventPayload):
    """A harness event recorded for evidence only (permission prompt, compaction, notification, turn end)."""

    SCHEMA_ID = "agentgovern.harness-event.v1"

    harness: str
    event: str
    attrs: dict[str, Any] = Field(default_factory=dict)


class SamplingSummary(EventPayload):
    """Ordinary steps sampled out of a run, counted per step type (``gap:sampled``, IN-35)."""

    SCHEMA_ID = "agentgovern.sampling-summary.v1"

    counts: dict[str, StrictInt]


EVENTS: tuple[type[EventPayload], ...] = (
    HookErrorV2,
    SessionStarted,
    SessionEnded,
    SubagentStarted,
    SubagentStopped,
    RunStarted,
    RunEnded,
    PromptSubmitted,
    ToolStarted,
    ToolResult,
    Usage,
    Step,
    HarnessEvent,
    SamplingSummary,
)
