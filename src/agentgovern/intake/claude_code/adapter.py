"""Claude Code hook adapter (2.5, IN-10, IN-12; design/intake.md §9, §6, §10, §11, §17).

Raw hook JSON in, one of ``ToolCall`` / ``Lifecycle`` / ``Unknown`` out; a ``Decision`` in, the
harness-native answer out. The adapter classifies, normalizes and answers. It never decides and
never imports ``decide/`` (§17).

Rules this module keeps:

* Guard ``allow`` is **empty output, exit 0** (Q3): Claude Code's own permission rules and prompt still
  apply. Agentgovern never answers ``permissionDecision: "allow"``, which would skip the user's prompt.
* ``deny``, ``rate_limit`` and ``stop`` answer ``permissionDecision: "deny"``. ``ask`` answers deny with
  ``human_approval_required`` until approvals exist (Q2); it is never mapped to the harness's own ask.
* Only ``PreToolUse`` is answered. Every other event gets empty output (record mode never answers
  blocking events, IN-12).
* The refusal text is rendered once, here, from the registered reason code. It never holds argument
  text (BX-4).
* Prompt text, the compaction summary and the last assistant message are recorded only when both gates
  are set: ``privacy`` allows content and ``capture_prompts`` is on (§11). Otherwise only the length.
* Unparseable or unknown input is ``Unknown``, never a guess; a guard-mode hook denies it.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from decimal import Decimal
from functools import cache
from importlib import resources
from typing import Any

from agentgovern._version import __version__
from agentgovern.action import (
    Action,
    Principal,
    Producer,
    ProducerKind,
    RawCall,
    Result,
    fold_table,
    normalize,
)
from agentgovern.canonical import digest, sorted_json
from agentgovern.config import parse_toml
from agentgovern.context import HarnessName, RunContext
from agentgovern.decision import Decision, EnforcedBy, Outcome, RecordPhase
from agentgovern.errors import reason
from agentgovern.intake.claude_code.events import KNOWN_EVENT_GAPS, enforced_by, spec_for
from agentgovern.intake.contract import (
    AdapterManifest,
    HookAnswer,
    Inbound,
    Lifecycle,
    ToolCall,
    Unknown,
)
from agentgovern.intake.sessions import CLAUDE_CODE_END_GAPS, claude_code_end_reason
from agentgovern.redact import DEFAULT

__all__ = ["ADAPTER", "ADAPTER_NAME", "ClaudeCodeAdapter", "refusal_text", "tool_table"]

ADAPTER_NAME = "claude_code"
_TOOL_EVENTS = frozenset({"PreToolUse", "PostToolUse", "PostToolUseFailure", "PermissionDenied"})
_DENYING = frozenset({Outcome.DENY, Outcome.RATE_LIMIT, Outcome.STOP, Outcome.ASK})
_CONTENT_PRIVACY = frozenset({"truncated", "hashed", "full"})
_GENERIC_HINT = "Use a narrower action or ask the owner to change the policy."


@cache
def tool_table() -> Mapping[str, str]:
    """Built-in tool name -> ``domain.verb`` or ``@shell`` (``tools.toml``, the harness table)."""
    text = (resources.files("agentgovern.intake.claude_code") / "tools.toml").read_text(encoding="utf-8")
    table = dict(parse_toml(text)["tools"])
    fold_table(table)  # two keys that fold to one name are an error, not "last wins"
    return table


def _manifest() -> AdapterManifest:
    guard = {"guard:PreToolUse"}
    record = {
        f"record:{name}"
        for name in (
            "PreToolUse",
            "PermissionRequest",
            "PostToolUse",
            "PostToolUseFailure",
            "PermissionDenied",
            "UserPromptSubmit",
            "SessionStart",
            "SessionEnd",
            "SubagentStart",
            "SubagentStop",
            "PreCompact",
            "PostCompact",
            "Notification",
            "Stop",
        )
    }
    gaps = {f"event:{name}" for name in KNOWN_EVENT_GAPS}
    gaps |= {f"session_end:{reason_}" for reason_ in CLAUDE_CODE_END_GAPS}
    # Stages this adapter does not provide yet; the compatibility table shows them as not supported.
    gaps |= {"approve:not-built", "credential:not-built", "stop:not-built"}
    return AdapterManifest(
        name=ADAPTER_NAME,
        harness=HarnessName.CLAUDE_CODE,
        kind="hook",
        version=__version__,
        # Q5: the guard hook needs ``onFailure: "block"`` (Claude Code 2.1.295 and later).
        tested_versions=">=2.1.295,<3",
        capabilities=frozenset(guard | record),
        known_gaps=frozenset(gaps),
    )


def refusal_text(decision: Decision) -> str:
    """The BX-4 refusal, rendered once: reason code, one sentence, a rescope hint and ``retryable``."""
    code = "human_approval_required" if decision.outcome is Outcome.ASK else decision.reason_code
    try:
        sentence = reason(code).summary.rstrip(".")
    except KeyError:
        sentence = "The action was refused"
    retryable = decision.outcome is Outcome.RATE_LIMIT or decision.retry_after is not None
    hint = f"Retry after {decision.retry_after} seconds." if decision.retry_after else _GENERIC_HINT
    if decision.outcome is Outcome.ASK:
        hint = "A human must approve this action before it can run."
    return f"agentgovern refused this action ({code}). {sentence}. {hint} retryable={str(retryable).lower()}"


def _deny(text: str) -> HookAnswer:
    body = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": text,
        }
    }
    return HookAnswer(stdout=sorted_json(body))


def _str(obj: Mapping[str, Any], key: str) -> str | None:
    value = obj.get(key)
    return value if isinstance(value, str) else None


class ClaudeCodeAdapter:
    """The ``HookAdapter`` for Claude Code (``agentgovern.adapters`` entry point ``claude_code``)."""

    manifest: AdapterManifest = _manifest()

    def __init__(
        self,
        *,
        privacy: str = "metadata-only",
        capture_prompts: bool = False,
        keyed_digest: Callable[[str], str] | None = None,
    ) -> None:
        #: ``[capture] privacy`` and ``[capture] capture_prompts``; the defaults record metadata only.
        self._content = privacy in _CONTENT_PRIVACY and capture_prompts
        self._full_text = privacy != "hashed"
        #: Store-keyed digest (Q23). Without one no digest is written: an unkeyed digest of a short
        #: prompt can be guessed, so the fail-private default is the length only.
        self._digest = keyed_digest

    # ---------------------------------------------------------------- classify

    def classify(self, raw: bytes, ctx: RunContext) -> Inbound:  # noqa: PLR0911 - one return per refusal
        try:
            obj = json.loads(raw, parse_float=Decimal)
        except (ValueError, RecursionError):
            return Unknown(reason="stdin_invalid")
        if not isinstance(obj, dict):
            return Unknown(reason="stdin_invalid")
        event = obj.get("hook_event_name")
        surface = event if isinstance(event, str) else None
        spec = spec_for(event)
        if spec is None:
            if surface in KNOWN_EVENT_GAPS:
                return Unknown(reason=f"gap:event:{surface}", surface=surface)
            return Unknown(reason="unknown_event", surface=surface)
        if not isinstance(obj.get("session_id"), str) or not obj["session_id"]:
            return Unknown(reason="missing_field:session_id", surface=spec.name)
        if spec.name in _TOOL_EVENTS:
            try:
                return self._tool_call(obj, ctx, spec.name)
            except (ValueError, TypeError):  # NaN or a lone surrogate in the payload: Unknown, not a crash
                return Unknown(reason="tool_payload_invalid", surface=spec.name)
        return self._lifecycle(obj, spec.name)

    def to_action(self, raw: bytes, ctx: RunContext) -> Action:
        """The Action of a tool event (PRD 15 §3). Anything else is not an action: ``ValueError``."""
        inbound = self.classify(raw, ctx)
        if not isinstance(inbound, ToolCall):
            raise ValueError("the hook input is not a tool event")
        return inbound.action

    # ---------------------------------------------------------------- tool events

    def _tool_call(self, obj: dict[str, Any], ctx: RunContext, surface: str) -> Inbound:
        name = _str(obj, "tool_name")
        if not name:
            return Unknown(reason="missing_field:tool_name", surface=surface)
        use_id = _str(obj, "tool_use_id")
        if not use_id:
            return Unknown(reason="missing_field:tool_use_id", surface=surface)
        tool_input = obj.get("tool_input")
        defect = None if isinstance(tool_input, dict) else "bad_tool_input"
        server = obj.get("mcp_server")
        action = normalize(
            RawCall(
                source="hook",
                tool=name,
                arguments=tool_input if isinstance(tool_input, dict) else {},
                id=use_id,
                principal=Principal(agent_id=ctx.agent_id, agent_class=_str(obj, "agent_type") or "unknown"),
                ctx=ctx,
                producer=Producer(kind=ProducerKind.HOOK, name=ADAPTER_NAME, version=__version__),
                harness_table=tool_table(),
                mcp_server=_str(server, "name") if isinstance(server, dict) else None,
                defect=defect,
            )
        )
        extra: dict[str, Any] = {}
        result: Result | None = None
        if surface == "PostToolUse":
            response = obj.get("tool_response")
            result = Result(ok=True, content_digest=digest(response) if response is not None else None)
        elif surface == "PostToolUseFailure":
            error = obj.get("error")
            result = Result(
                ok=False, error=DEFAULT.text(error).value if isinstance(error, str) else "unknown"
            )
            extra["is_interrupt"] = obj.get("is_interrupt") is True
        elif surface == "PermissionDenied":
            denial = _str(obj, "reason")
            extra = {
                "denied_by": "classifier",
                "denial_reason": DEFAULT.text(denial).value if denial else None,
            }
        duration = obj.get("duration_ms")
        if isinstance(duration, int) and not isinstance(duration, bool):
            extra["duration_ms"] = duration
        if result is not None:
            action = action.model_copy(update={"result": result})
        if extra:
            attrs = {**action.resource.attributes, **extra}
            action = action.model_copy(
                update={"resource": action.resource.model_copy(update={"attributes": attrs})}
            )
        return ToolCall(action=action, surface=surface, span_id=use_id)

    # ---------------------------------------------------------------- lifecycle events

    def _gated(self, text: str, payload: dict[str, Any], key: str) -> None:
        """Metadata always; content only when both gates are set (§11)."""
        payload[f"{key}_length"] = len(text)
        if self._digest is not None:
            payload[f"{key}_digest"] = self._digest(text)
        if self._content and self._full_text:
            payload[key] = text

    def _lifecycle(self, obj: dict[str, Any], surface: str) -> Inbound:  # noqa: PLR0911
        if surface == "SessionStart":
            body: dict[str, Any] = {"source": _str(obj, "source") or "startup"}
            if (model := _str(obj, "model")) is not None:
                body["model"] = model
            return Lifecycle("session.started", body, surface)
        if surface == "SessionEnd":
            harness_reason = _str(obj, "reason")
            return Lifecycle(
                "session.ended",
                {"reason": claude_code_end_reason(harness_reason), "harness_reason": harness_reason},
                surface,
            )
        if surface in {"SubagentStart", "SubagentStop"}:
            agent_id = _str(obj, "agent_id")
            if not agent_id:
                return Unknown(reason="missing_field:agent_id", surface=surface)
            kind = "subagent.started" if surface == "SubagentStart" else "subagent.stopped"
            return Lifecycle(
                kind, {"subagent_id": agent_id, "subagent_type": _str(obj, "agent_type")}, surface
            )
        if surface == "UserPromptSubmit":
            prompt = _str(obj, "prompt")
            if prompt is None:
                return Unknown(reason="missing_field:prompt", surface=surface)
            fields: dict[str, Any] = {}
            self._gated(prompt, fields, "content")
            body = {"length": fields["content_length"]}
            if "content_digest" in fields:
                body["digest"] = fields["content_digest"]
            if "content" in fields:
                body["content"] = fields["content"]
            return Lifecycle("prompt.submitted", body, surface)
        return Lifecycle("harness-event", self._harness_event(obj, surface), surface)

    def _harness_event(self, obj: dict[str, Any], surface: str) -> dict[str, Any]:
        attrs: dict[str, Any] = {}
        if surface == "PermissionRequest":
            event = "permission_prompt"
            attrs["tool_name"] = DEFAULT.text(_str(obj, "tool_name") or "unknown").value
        elif surface in {"PreCompact", "PostCompact"}:
            event = "compaction"
            attrs["phase"] = "pre" if surface == "PreCompact" else "post"
            attrs["trigger"] = _str(obj, "trigger") or "unknown"
            if (summary := _str(obj, "compact_summary")) is not None:
                self._gated(summary, attrs, "summary")
        elif surface == "Notification":
            event = "notification"
            attrs["notification_type"] = _str(obj, "notification_type") or "unknown"
        else:  # Stop
            event = "turn_end"
            attrs["stop_hook_active"] = obj.get("stop_hook_active") is True
            if (message := _str(obj, "last_assistant_message")) is not None:
                self._gated(message, attrs, "message")
        return {"harness": ADAPTER_NAME, "event": event, "attrs": attrs}

    # ---------------------------------------------------------------- enforced_by (2.7, G31)

    def settle(self, decision: Decision, surface: str, mode: str) -> Decision:
        """Stamp ``enforced_by`` and ``record_phase`` on a decision before it is recorded.

        ``enforced_by`` is ``hook`` only for a guardable event answered in guard mode, and ``none`` for
        everything else. The decision itself is never changed: a record-only event is still decided and
        recorded, it is just not shown as enforced (IN-12a, Q26).
        """
        spec = spec_for(surface)
        enforced = EnforcedBy(enforced_by(surface, mode))
        if enforced is EnforcedBy.HOOK and not self.manifest.can_guard(surface):  # table and manifest agree
            enforced = EnforcedBy.NONE
        phase = RecordPhase(spec.record_phase) if spec is not None and spec.record_phase else None
        update: dict[str, Any] = {"enforced_by": enforced}
        if phase is not None:
            update["record_phase"] = phase
        return decision.model_copy(update=update)

    # ---------------------------------------------------------------- answer

    def answer(self, decision: Decision, surface: str) -> HookAnswer:
        """The harness-native guard answer. Empty output for ``allow`` and for every non-guard event."""
        if surface != "PreToolUse" or decision.outcome not in _DENYING:
            return HookAnswer(stdout="")
        return _deny(refusal_text(decision))


#: The entry point object (``agentgovern.adapters`` group): defaults are record-safe, metadata only.
ADAPTER = ClaudeCodeAdapter()
