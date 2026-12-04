"""Claude Code event capability table (design/intake.md §6.1): the data behind G31.

Each hook event is either guardable (the harness can block it and agentgovern answers it) or
record-only. 0.1.0 guards ``PreToolUse`` only. Agentgovern never uses the "keep working" block on
``Stop``/``SubagentStop`` or the prompt, compaction and permission-prompt blocks: those are not
action decisions (§6.1). This module holds data and pure lookups; it imports nothing heavy.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

__all__ = [
    "EVENTS",
    "GUARDABLE",
    "KNOWN_EVENT_GAPS",
    "EventSpec",
    "FramePhase",
    "enforced_by",
    "spec_for",
]

FramePhase = Literal["pre", "post", "event"]


@dataclass(frozen=True)
class EventSpec:
    name: str
    #: The harness can block this event (informational; 0.1.0 uses only ``PreToolUse``).
    harness_can_block: bool
    #: Agentgovern answers this event in guard mode. The only source of "guardable" (G31).
    guardable: bool
    #: What the daemon records: ``decision`` | ``tool.result`` | ``denied`` | an event type.
    record: str
    frame_phase: FramePhase
    #: ``record_phase`` of the record (``pre``/``post``), ``None`` for non-action records.
    record_phase: Literal["pre", "post"] | None = None


_SPECS = (
    EventSpec("PreToolUse", True, True, "decision", "pre", "pre"),
    EventSpec("PermissionRequest", True, False, "harness-event", "event", "pre"),
    EventSpec("PostToolUse", False, False, "tool.result", "post", "post"),
    EventSpec("PostToolUseFailure", False, False, "tool.result", "post", "post"),
    EventSpec("PermissionDenied", False, False, "denied", "event", "pre"),
    EventSpec("UserPromptSubmit", True, False, "prompt.submitted", "event"),
    EventSpec("SessionStart", False, False, "session.started", "event"),
    EventSpec("SessionEnd", False, False, "session.ended", "event"),
    EventSpec("SubagentStart", False, False, "subagent.started", "event"),
    EventSpec("SubagentStop", True, False, "subagent.stopped", "event"),
    EventSpec("PreCompact", True, False, "harness-event", "event"),
    EventSpec("PostCompact", False, False, "harness-event", "event"),
    EventSpec("Notification", False, False, "harness-event", "event"),
    EventSpec("Stop", True, False, "harness-event", "event"),
)

#: Event name -> its spec.
EVENTS: dict[str, EventSpec] = {s.name: s for s in _SPECS}

#: Events agentgovern answers in guard mode.
GUARDABLE: frozenset[str] = frozenset(s.name for s in _SPECS if s.guardable)

#: Events the hooks reference lists that 0.1.0 does not use; declared as known gaps (§3, §17).
KNOWN_EVENT_GAPS: tuple[str, ...] = (
    "PostToolBatch",
    "StopFailure",
    "TaskCreated",
    "ConfigChange",
    "CwdChanged",
    "FileChanged",
    "PreModelSwitch",
    "PostModelSwitch",
    "MessageDisplay",
    "PreSkillShellCommand",
)


def spec_for(event: object) -> EventSpec | None:
    """The spec for a hook event name, or ``None`` when the name is not one 0.1.0 handles."""
    return EVENTS.get(event) if isinstance(event, str) else None


def enforced_by(event: object, mode: str) -> str:
    """``enforced_by`` for a decision made on ``event`` in ``mode`` (G31, IN-12a, Q26).

    ``"hook"`` only when the event is guardable AND the hook ran in guard mode: only then did the hook
    deliver (or hold back) the answer. Every other case is ``"none"``: a record-only event, or record mode
    (``[capture] enforce = false``). 0.1.0 has no lower layer (the proxy, credentials and stop are 0.1.1),
    so ``none`` is the only honest value there. Returns the enum's string value, so this module stays light.
    """
    return "hook" if mode == "guard" and isinstance(event, str) and event in GUARDABLE else "none"
