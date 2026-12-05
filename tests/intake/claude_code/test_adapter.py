"""2.5 Claude Code adapter (IN-10, IN-12; design/intake.md §3, §4, §6, §9, §10, §11, §17).

Inputs are SYNTHETIC (see ``synthetic.py``): shaped from the hooks reference, not captured.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from agentgovern.action import load_vocabulary
from agentgovern.decide.refusal import refusal_for, render_text
from agentgovern.decision import Criticality, Decision, Outcome
from agentgovern.intake.claude_code import events
from agentgovern.intake.claude_code.adapter import ADAPTER, ClaudeCodeAdapter, tool_table
from agentgovern.intake.contract import HookAdapter, Lifecycle, ToolCall, Unknown
from agentgovern.intake.registry import load_adapters
from tests.intake.claude_code import synthetic as syn

pytestmark = pytest.mark.req("IN-10", "IN-12")


def decision(outcome: Outcome, code: str = "policy_match", **extra: Any) -> Decision:
    return Decision(outcome=outcome, reason_code=code, criticality=Criticality.HIGH, explanation="x", **extra)


def classify(obj: dict[str, Any], adapter: ClaudeCodeAdapter = ADAPTER) -> Any:
    return adapter.classify(syn.raw(obj), syn.ctx())


# ---------------------------------------------------------------- manifest and registry


def test_adapter_is_a_hook_adapter_and_registers_under_the_entry_point() -> None:
    typed: HookAdapter = ADAPTER  # the protocol is checked by mypy
    assert typed.manifest.name == "claude_code"
    assert "claude_code" in load_adapters().names()
    assert load_adapters().get("claude_code") is ADAPTER


def test_manifest_guards_only_pretooluse_and_declares_gaps() -> None:
    m = ADAPTER.manifest
    assert m.can_guard("PreToolUse")
    guards = {c for c in m.capabilities if c.startswith("guard:")}
    assert guards == {"guard:PreToolUse"}
    for name in events.EVENTS:
        assert f"record:{name}" in m.capabilities
    assert "event:PostToolBatch" in m.known_gaps
    assert {"session_end:errored", "session_end:interrupted-by-user"} <= m.known_gaps
    assert m.tested_versions == ">=2.1.295,<3"


# ---------------------------------------------------------------- tool table (§4)


@pytest.mark.parametrize("tool", syn.BUILTIN_TOOLS)
def test_every_builtin_tool_maps(tool: str) -> None:
    assert tool in tool_table()
    inbound = classify(syn.pre_tool(tool, {"command": "ls"}))
    assert isinstance(inbound, ToolCall)
    assert (inbound.action.action.domain, inbound.action.action.verb) != ("unknown", "unknown")


def test_table_has_no_stale_entries_and_only_vocabulary_pairs() -> None:
    assert set(tool_table()) == set(syn.BUILTIN_TOOLS)
    vocab = load_vocabulary()
    for name, pair in tool_table().items():
        if pair == "@shell":
            continue
        assert vocab.is_known(*pair.split(".")), name


def test_homoglyph_and_case_do_not_escape_the_table() -> None:
    cyrillic = classify(syn.pre_tool("B\u0430sh", {"command": "git push --force origin main"}))
    assert (cyrillic.action.action.domain, cyrillic.action.action.verb) == ("git", "force_push")
    assert cyrillic.action.resource.attributes["raw_tool"] == "B\u0430sh"
    assert classify(syn.pre_tool("BASH ", {"command": "ls"})).action.action.domain == "fs"


def test_shell_command_is_dispatched_and_unmapped_tool_is_unknown() -> None:
    rm = classify(syn.pre_tool("Bash", {"command": "rm -rf build"}))
    assert (rm.action.action.domain, rm.action.action.verb) == ("shell", "exec_destructive")
    other = classify(syn.pre_tool("BrandNewTool", {}))
    assert (other.action.action.domain, other.action.action.verb) == ("unknown", "unknown")


def test_mcp_tool_uses_the_reported_server_and_is_unknown_without_a_declaration() -> None:
    inbound = classify(
        syn.pre_tool(
            "mcp__github__create_issue", {"title": "t"}, mcp_server={"name": "github", "source": "x"}
        )
    )
    assert inbound.action.resource.server == "github"
    assert (inbound.action.action.domain, inbound.action.action.verb) == ("unknown", "unknown")


def test_bad_tool_input_is_unknown_action_not_a_crash() -> None:
    inbound = classify(syn.pre_tool("Read", None) | {"tool_input": "oops"})
    assert isinstance(inbound, ToolCall)
    assert inbound.action.action.domain == "unknown"


def test_floats_in_input_do_not_break_the_digest() -> None:
    obj = syn.pre_tool("Read", {"file_path": "/a", "timeout": 1.5})
    first = classify(obj).action.args_digest
    assert first == classify(obj).action.args_digest


# ---------------------------------------------------------------- tool events


def test_pretooluse_is_a_tool_call_with_span_and_producer() -> None:
    inbound = classify(syn.EVENTS["PreToolUse"])
    assert isinstance(inbound, ToolCall)
    assert (inbound.surface, inbound.span_id) == ("PreToolUse", "toolu_01SYNTH")
    assert inbound.action.producer.kind.value == "hook"
    assert inbound.action.producer.name == "claude_code"
    assert inbound.action.result is None
    assert ADAPTER.to_action(syn.raw(syn.EVENTS["PreToolUse"]), syn.ctx()) == inbound.action


def test_posttooluse_carries_ok_result_and_digest_not_content() -> None:
    inbound = classify(syn.EVENTS["PostToolUse"])
    assert inbound.surface == "PostToolUse"
    assert inbound.action.result is not None
    assert inbound.action.result.ok
    assert inbound.action.result.content_digest is not None
    assert inbound.action.result.content is None
    assert inbound.action.resource.attributes["duration_ms"] == 12


def test_failure_redacts_the_error_and_keeps_interrupt() -> None:
    inbound = classify(syn.EVENTS["PostToolUseFailure"])
    assert inbound.action.result is not None
    assert not inbound.action.result.ok
    assert "sk-ant-api03-AAAA" not in (inbound.action.result.error or "")
    assert inbound.action.resource.attributes["is_interrupt"] is True


def test_permission_denied_is_a_classifier_denial() -> None:
    inbound = classify(syn.EVENTS["PermissionDenied"])
    assert isinstance(inbound, ToolCall)
    assert inbound.action.resource.attributes["denied_by"] == "classifier"
    assert inbound.action.resource.attributes["denial_reason"] == "[Irreversible Local Destruction]"


def test_to_action_refuses_a_non_tool_event() -> None:
    with pytest.raises(ValueError, match="not a tool event"):
        ADAPTER.to_action(syn.raw(syn.EVENTS["SessionStart"]), syn.ctx())


# ---------------------------------------------------------------- lifecycle events


def test_every_event_classifies() -> None:
    assert set(syn.EVENTS) == set(events.EVENTS)
    for name, obj in syn.EVENTS.items():
        inbound = classify(obj)
        assert isinstance(inbound, ToolCall | Lifecycle), name
        assert inbound.surface == name


def test_session_events_and_end_reason_mapping() -> None:
    started = classify(syn.EVENTS["SessionStart"])
    assert (started.event_type, started.payload) == (
        "session.started",
        {"source": "startup", "model": "claude-synthetic"},
    )
    for harness_reason, mapped in [("logout", "completed"), ("other", "unknown"), ("weird", "unknown")]:
        ended = classify(syn.common("SessionEnd", reason=harness_reason))
        assert ended.payload == {"reason": mapped, "harness_reason": harness_reason}
    assert classify(syn.common("SessionEnd")).payload["reason"] == "unknown"
    assert classify(syn.common("SessionStart")).payload == {"source": "startup"}


def test_subagent_events_carry_identity_and_need_an_id() -> None:
    start = classify(syn.EVENTS["SubagentStart"])
    assert start.event_type == "subagent.started"
    assert start.payload == {"subagent_id": "sub-1", "subagent_type": "Explore"}
    assert classify(syn.EVENTS["SubagentStop"]).event_type == "subagent.stopped"
    assert isinstance(classify(syn.common("SubagentStart")), Unknown)


def test_harness_events_record_metadata_only() -> None:
    perm = classify(syn.EVENTS["PermissionRequest"])
    assert perm.event_type == "harness-event"
    assert perm.payload["event"] == "permission_prompt"
    assert "tool_input" not in json.dumps(perm.payload)
    note = classify(syn.EVENTS["Notification"])
    assert note.payload["attrs"] == {"notification_type": "idle_prompt"}
    pre = classify(syn.EVENTS["PreCompact"])
    assert pre.payload["event"] == "compaction"
    assert pre.payload["attrs"] == {"phase": "pre", "trigger": "auto"}
    stop = classify(syn.EVENTS["Stop"])
    assert stop.payload["event"] == "turn_end"
    assert "all done" not in json.dumps(stop.payload)


def test_content_needs_both_gates() -> None:
    prompt = syn.EVENTS["UserPromptSubmit"]
    text = prompt["prompt"]
    default = classify(prompt)
    assert default.payload == {"length": len(text)}
    cases = [
        ("full", False, False),  # flag off
        ("metadata-only", True, False),  # privacy off
        ("hashed", True, False),  # hashed never stores text
        ("full", True, True),
        ("truncated", True, True),
    ]
    for privacy, flag, stored in cases:
        got = classify(prompt, ClaudeCodeAdapter(privacy=privacy, capture_prompts=flag)).payload
        assert ("content" in got) is stored, (privacy, flag)
    summary = classify(syn.EVENTS["PostCompact"], ClaudeCodeAdapter(privacy="full", capture_prompts=True))
    assert summary.payload["attrs"]["summary"] == "the summary text"
    assert "summary" not in classify(syn.EVENTS["PostCompact"]).payload["attrs"]


def test_a_keyed_digest_is_used_when_given_and_never_invented() -> None:
    adapter = ClaudeCodeAdapter(keyed_digest=lambda s: f"keyed:{len(s)}")
    assert classify(syn.EVENTS["UserPromptSubmit"], adapter).payload["digest"] == "keyed:26"
    assert "digest" not in classify(syn.EVENTS["UserPromptSubmit"]).payload


# ---------------------------------------------------------------- unknown input


@pytest.mark.parametrize(
    ("data", "why"),
    [
        (b"not json", "stdin_invalid"),
        (b"[1]", "stdin_invalid"),
        (b"\xff\xfe", "stdin_invalid"),
        (b"{}", "unknown_event"),
        (json.dumps({"hook_event_name": "Bogus", "session_id": "s"}).encode(), "unknown_event"),
        (
            json.dumps({"hook_event_name": "PostToolBatch", "session_id": "s"}).encode(),
            "gap:event:PostToolBatch",
        ),
        (json.dumps({"hook_event_name": "PreToolUse"}).encode(), "missing_field:session_id"),
        (json.dumps(syn.pre_tool() | {"tool_name": None}).encode(), "missing_field:tool_name"),
        (json.dumps({k: v for k, v in syn.pre_tool().items() if k != "tool_use_id"}).encode(),
         "missing_field:tool_use_id"),
        (json.dumps(syn.common("UserPromptSubmit")).encode(), "missing_field:prompt"),
    ],
)  # fmt: skip
def test_unclassifiable_input_is_unknown(data: bytes, why: str) -> None:
    inbound = ADAPTER.classify(data, syn.ctx())
    assert isinstance(inbound, Unknown)
    assert inbound.reason == why


# ---------------------------------------------------------------- answers (§6.2)


@pytest.mark.parametrize("outcome", [Outcome.ALLOW, Outcome.REDACT])
def test_allow_and_redact_answer_nothing(outcome: Outcome) -> None:
    got = ADAPTER.answer(decision(outcome), "PreToolUse")
    assert (got.stdout, got.exit_code) == ("", 0)


@pytest.mark.parametrize("outcome", [Outcome.DENY, Outcome.RATE_LIMIT, Outcome.STOP, Outcome.ASK])
def test_refusals_answer_deny_and_never_allow_or_ask(outcome: Outcome) -> None:
    got = ADAPTER.answer(decision(outcome, "default_deny"), "PreToolUse")
    out = json.loads(got.stdout)["hookSpecificOutput"]
    assert (out["hookEventName"], out["permissionDecision"]) == ("PreToolUse", "deny")
    assert got.exit_code == 0


def test_ask_is_denied_as_human_approval_required() -> None:
    reason = json.loads(ADAPTER.answer(decision(Outcome.ASK, "policy_match"), "PreToolUse").stdout)
    assert "human_approval_required" in reason["hookSpecificOutput"]["permissionDecisionReason"]


@pytest.mark.parametrize("surface", [n for n in events.EVENTS if n != "PreToolUse"])
def test_record_only_events_are_never_answered(surface: str) -> None:
    for outcome in Outcome:
        assert ADAPTER.answer(decision(outcome), surface).stdout == ""


@pytest.mark.parametrize(
    ("outcome", "code", "extra"),
    [
        (Outcome.DENY, "default_deny", {}),
        (Outcome.DENY, "engine_unavailable", {}),
        (Outcome.RATE_LIMIT, "rate_limited", {"retry_after": 30}),
        (Outcome.STOP, "policy_match", {}),
        (Outcome.ASK, "human_gate_required", {}),
        (Outcome.ASK, "evaluation_timeout", {}),  # an on_error ask keeps its failure code (Q18)
    ],
)
def test_the_answer_carries_the_one_rendered_refusal(
    outcome: Outcome, code: str, extra: dict[str, Any]
) -> None:
    """3.23: the hook answer's reason is the renderer's text, so it reads the same in every adapter."""
    made = decision(outcome, code, matched_rule="deny.rule_id_77", **extra)
    reason = json.loads(ADAPTER.answer(made, "PreToolUse").stdout)["hookSpecificOutput"]
    assert reason["permissionDecisionReason"] == render_text(refusal_for(made))
    assert "deny.rule_id_77" not in reason["permissionDecisionReason"]  # Q21: never the rule id


def test_the_answer_holds_no_argument_text() -> None:
    canary = "CANARYccarg55"
    inbound = classify(syn.pre_tool("Bash", {"command": f"echo {canary}"}))
    assert isinstance(inbound, ToolCall)
    for outcome in (Outcome.DENY, Outcome.ASK, Outcome.STOP):
        assert canary not in ADAPTER.answer(decision(outcome), "PreToolUse").stdout


# ---------------------------------------------------------------- agent class (decide Q10)


def test_the_subagent_type_is_not_the_agent_class() -> None:
    """``agent_class`` is set by a human in the registry (PRD 14 §1a); the hook's ``agent_type`` is the
    subagent type, recorded with the subagent, never as the class (design/decide.md §6.2, Q10)."""
    inbound = classify(syn.pre_tool(agent_id="sub-1", agent_type="Explore"))
    assert isinstance(inbound, ToolCall)
    assert inbound.action.principal.agent_class == "unknown"
    assert "Explore" not in json.dumps(inbound.action.model_dump(mode="json"))


@pytest.mark.parametrize("value", ["NaN", '"\\ud800"'])
def test_payloads_normalize_cannot_take_are_unknown_not_a_crash(value: str) -> None:  # M2-CR-CC-4
    raw = json.dumps(syn.pre_tool() | {"tool_input": {"a": 1}}).replace('{"a": 1}', '{"a": ' + value + "}")
    inbound = ADAPTER.classify(raw.encode(), syn.ctx())
    assert isinstance(inbound, Unknown)
    assert inbound.reason == "tool_payload_invalid"
    assert inbound.surface == "PreToolUse"
