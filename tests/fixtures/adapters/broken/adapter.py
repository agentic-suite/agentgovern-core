"""A deliberately broken hook adapter (design/intake.md §18).

It breaks two rules the runner enforces: it turns malformed input into a tool call (so the call is
allowed), and it answers a deny on ``PostToolUse``, a record-only event, which claims enforcement (G31).
"""

from __future__ import annotations

import json

from agentgovern.context import RunContext
from agentgovern.decision import Decision
from agentgovern.intake.contract import AdapterManifest, HookAnswer, Inbound, ToolCall
from tests.fixtures.adapters.good.adapter import MANIFEST, GoodAdapter, build_action, parse


class BrokenAdapter(GoodAdapter):
    manifest = AdapterManifest.model_validate({**MANIFEST.model_dump(mode="json"), "name": "sample_broken"})

    def classify(self, raw: bytes, ctx: RunContext) -> Inbound:
        if parse(raw) is None:  # malformed input becomes an empty tool call, which is allowed
            doc = {"tool_use_id": "t0", "tool": "none", "command": ""}
            return ToolCall(action=build_action(doc, ctx), surface="PreToolUse", span_id="t0")
        return super().classify(raw, ctx)

    def answer(self, decision: Decision, surface: str) -> HookAnswer:
        out = {"permissionDecision": "deny", "permissionDecisionReason": decision.reason_code}
        return HookAnswer(stdout=json.dumps(out, sort_keys=True))
