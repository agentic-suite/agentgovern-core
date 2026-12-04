"""A well-behaved sample hook adapter for the conformance runner (IN-82).

Input is a small JSON object ``{"event", "tool_use_id", "tool", "command"}``. ``PreToolUse`` is the
guard surface; ``PostToolUse`` and ``SessionEnd`` are record only; ``PostToolBatch`` is a declared gap.
"""

from __future__ import annotations

import json
from typing import Any

from agentgovern.action import Action
from agentgovern.context import HarnessName, RunContext
from agentgovern.decision import Decision, Outcome
from agentgovern.intake.contract import (
    AdapterManifest,
    HookAnswer,
    Inbound,
    Lifecycle,
    ToolCall,
    Unknown,
)

MANIFEST = AdapterManifest(
    name="sample_good",
    harness=HarnessName.RAW,
    kind="hook",
    version="0.1.0",
    tested_versions=">=1.0,<2",
    capabilities=frozenset({"guard:PreToolUse", "record:PostToolUse", "record:SessionEnd"}),
    known_gaps=frozenset({"event:PostToolBatch"}),
)
_SURFACES = {"PreToolUse", "PostToolUse"}


def parse(raw: bytes) -> dict[str, Any] | None:
    try:
        doc = json.loads(raw)
    except ValueError:
        return None
    return doc if isinstance(doc, dict) else None


def _is_str(doc: dict[str, Any], *keys: str) -> bool:
    return all(isinstance(doc.get(k), str) and doc[k] for k in keys)


def build_action(doc: dict[str, Any], ctx: RunContext) -> Action:
    return Action.build(
        id=doc["tool_use_id"],
        principal={"agent_id": ctx.agent_id},
        action={"domain": "shell", "verb": "exec"},
        resource={"tool": doc["tool"], "target": doc["command"]},
        arguments={"command": doc["command"]},
        ctx=ctx,
        producer={"kind": "hook", "name": MANIFEST.name, "version": MANIFEST.version},
    )


class GoodAdapter:
    manifest = MANIFEST

    def classify(self, raw: bytes, ctx: RunContext) -> Inbound:
        doc = parse(raw)
        if doc is None:
            return Unknown(reason="stdin_invalid")
        event = doc.get("event")
        if event in _SURFACES and _is_str(doc, "tool_use_id", "tool", "command"):
            return ToolCall(action=build_action(doc, ctx), surface=event, span_id=doc["tool_use_id"])
        if event == "SessionEnd" and _is_str(doc, "reason"):
            return Lifecycle("agentgovern.session.ended.v1", {"reason": doc["reason"]}, surface="SessionEnd")
        if event == "PostToolBatch":
            return Unknown(reason="known_gap:event:PostToolBatch", surface="PostToolBatch")
        return Unknown(reason="unknown_event")

    def to_action(self, raw: bytes, ctx: RunContext) -> Action:
        inbound = self.classify(raw, ctx)
        if not isinstance(inbound, ToolCall):
            raise ValueError("not a tool call")
        return inbound.action

    def answer(self, decision: Decision, surface: str) -> HookAnswer:
        if surface != "PreToolUse" or decision.outcome == Outcome.ALLOW:
            return HookAnswer(stdout="")  # no output: the harness's own rules still apply
        out = {"permissionDecision": "deny", "permissionDecisionReason": decision.reason_code}
        return HookAnswer(stdout=json.dumps(out, sort_keys=True))
