"""The intake path: normalize, limits, redact, decide, record (2.3, IN-8, X-6, design/intake.md §7)."""

from __future__ import annotations

import json
import uuid as uuid_mod
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from agentgovern.action import (
    Action,
    ActionName,
    Principal,
    Producer,
    ProducerKind,
    Resource,
    keyed_args_digest,
)
from agentgovern.canonical import canonical_bytes, decimalize
from agentgovern.config import Capture, Config
from agentgovern.decision import Criticality, Decision, Outcome
from agentgovern.errors import AgentgovernError
from agentgovern.intake.pipeline import Reply
from agentgovern.record.ledger.chain import verify_chain
from agentgovern.record.ledger.dedup import keyed_digest, local_key
from agentgovern.redact import DEFAULT, placeholder_count
from agentgovern.registry import new_run_context
from tests.intake.hook_support import (
    FixedDecider,
    Rig,
    no_policy,
    payload,
    raw_event,
    rig,
    tool_raw,
)

pytestmark = pytest.mark.req("IN-8", "X-6")

OPEN = Config(capture=Capture(privacy="full", capture_arguments=True, capture_prompts=True))


@pytest.fixture
def r(tmp_path: Path) -> Iterator[Rig]:
    with rig(tmp_path / "store") as made:
        yield made


def pre(r: Rig, raw: dict[str, Any], mode: str = "guard", **kw: Any) -> Reply:
    return r.pipeline.handle("pre", payload(raw, mode), **kw)


def only(r: Rig, suffix: str) -> dict[str, Any]:
    found = r.of_type(suffix)
    assert len(found) == 1, [x["type"] for x in r.records()]
    return found[0]


# ---------------------------------------------------------------------------- the pre path


def test_guard_allow_is_recorded_before_the_reply(r: Rig) -> None:
    reply = pre(r, tool_raw())
    rec = only(r, "decision.evaluated.v1")
    assert reply.ok
    assert reply.payload == {"answer": "", "exit": 0, "decision_ref": {"seq": rec["seq"]}}
    body = rec["payload"]
    assert (body["record_phase"], body["enforced_by"]) == ("pre", "hook")
    assert body["authorization"] == {"source": "rule", "taxonomy": 1}
    assert body["action"]["action"] == {"domain": "fs", "verb": "read"}
    assert body["observed_at"] == 1_764_000_000_000
    assert body["intake"]["step_type"] == "pre"
    assert body["intake"]["span_id"] == "tu-1"
    assert rec["ctx"]["session_id"] == "s1"


def test_guard_deny_answers_a_deny_and_records_denied(tmp_path: Path) -> None:
    with rig(tmp_path / "s", decider=no_policy()) as r:
        reply = pre(r, tool_raw())
        rec = only(r, "denied.v1")
        assert json.loads(reply.payload["answer"])["deny"] == "policy_unavailable"
        # policy_unavailable fails closed, so agentgovern denied it, not a rule (decide Q31)
        assert rec["payload"]["authorization"] == {"source": "denied", "by": "system", "taxonomy": 1}
        assert rec["payload"]["decision"]["outcome"] == "deny"


def test_record_mode_decides_and_records_with_enforced_by_none(r: Rig) -> None:
    reply = pre(r, tool_raw(), mode="record")
    rec = only(r, "decision.evaluated.v1")
    assert reply.payload == {"ack": True, "seq": rec["seq"]}
    assert rec["payload"]["enforced_by"] == "none"


def test_a_surface_the_adapter_cannot_guard_is_enforced_by_none(r: Rig) -> None:
    r.hook.manifest = r.hook.manifest.model_copy(update={"capabilities": frozenset({"record:PreToolUse"})})
    pre(r, tool_raw())
    assert only(r, "decision.evaluated.v1")["payload"]["enforced_by"] == "none"


@pytest.mark.parametrize("outcome", [Outcome.ASK, Outcome.STOP, Outcome.RATE_LIMIT])
def test_non_allow_outcomes_are_never_an_allow(tmp_path: Path, outcome: Outcome) -> None:
    with rig(tmp_path / "s", decider=FixedDecider(outcome)) as r:
        reply = pre(r, tool_raw())
        assert json.loads(reply.payload["answer"])["deny"]
        assert len(r.of_type("denied.v1")) == 1
        decision = r.of_type("denied.v1")[0]["payload"]["decision"]
        if outcome is Outcome.ASK:
            assert decision["reason_code"] == "human_approval_required"


def test_a_decider_that_raises_is_a_deny(tmp_path: Path) -> None:
    with rig(tmp_path / "s", decider=FixedDecider(None)) as r:
        reply = pre(r, tool_raw())
        assert json.loads(reply.payload["answer"])["deny"] == "engine_unavailable"
        assert r.of_type("denied.v1")[0]["payload"]["decision"]["reason_code"] == "engine_unavailable"
        assert r.of_type("denied.v1")[0]["payload"]["authorization"]["by"] == "system"


class CodeDecider:
    """Returns one outcome with one reason code and rule, as the engine would."""

    def __init__(self, outcome: Outcome, code: str, rule: str = "gate.money") -> None:
        self.outcome, self.code, self.rule = outcome, code, rule

    def decide(self, action: object, ctx: object) -> Decision:
        return Decision(
            outcome=self.outcome,
            reason_code=self.code,
            criticality=Criticality.MED,
            explanation=f"Asked by {self.rule}.",
            matched_rule=self.rule,
        )


@pytest.mark.parametrize(
    ("code", "by"),
    [
        ("policy_unavailable", "system"),
        ("policy_evaluation_error", "system"),
        ("evaluation_timeout", "system"),
        ("session_store_unavailable", "system"),
        ("engine_unavailable", "system"),
        ("policy_match", "policy"),
        ("default_deny", "policy"),
        ("unknown_action", "policy"),
        ("irreversible_action", "policy"),
    ],
)
def test_denied_by_is_system_for_fail_closed_codes_else_policy(tmp_path: Path, code: str, by: str) -> None:
    """decide Q31: who denied is ``system`` when the code's exit is FAIL_CLOSED, else ``policy``."""
    with rig(tmp_path / "s", decider=CodeDecider(Outcome.DENY, code, "deny.rule")) as r:
        pre(r, tool_raw())
        assert only(r, "denied.v1")["payload"]["authorization"] == {
            "source": "denied",
            "by": by,
            "taxonomy": 1,
        }


@pytest.mark.parametrize("code", ["engine_unavailable", "evaluation_timeout", "unknown_action"])
def test_an_on_error_ask_is_denied_with_its_failure_code(tmp_path: Path, code: str) -> None:
    """decide Q18: with ``on_error = ask`` the ask keeps the failure code, also when it is answered as a
    deny before approvals exist, so the operator still sees what failed."""
    with rig(tmp_path / "s", decider=CodeDecider(Outcome.ASK, code, f"engine.{code}")) as r:
        reply = pre(r, tool_raw())
        assert json.loads(reply.payload["answer"])["deny"] == code
        decision = only(r, "denied.v1")["payload"]["decision"]
        assert (decision["outcome"], decision["reason_code"]) == ("deny", code)


def test_a_policy_ask_is_denied_as_human_approval_required_and_keeps_its_rule(tmp_path: Path) -> None:
    """intake Q2: no approvals before M6. The record still names the rule that asked (DE-50)."""
    with rig(tmp_path / "s", decider=CodeDecider(Outcome.ASK, "human_gate_required")) as r:
        reply = pre(r, tool_raw())
        assert json.loads(reply.payload["answer"])["deny"] == "human_approval_required"
        body = only(r, "denied.v1")["payload"]
        decision = body["decision"]
        assert (decision["outcome"], decision["reason_code"]) == ("deny", "human_approval_required")
        assert (decision["matched_rule"], decision["criticality"]) == ("gate.money", "med")
        assert decision["explanation"].startswith("Asked by gate.money.")
        assert body["authorization"]["by"] == "policy"


def test_a_redelivered_frame_appends_nothing_and_answers_again(r: Rig) -> None:
    first = pre(r, tool_raw())
    again = pre(r, tool_raw())
    assert first.payload == again.payload
    assert len(r.of_type("decision.evaluated.v1")) == 1


def test_distinct_tool_use_ids_are_distinct_records(r: Rig) -> None:
    pre(r, tool_raw(1))
    pre(r, tool_raw(2))
    assert len(r.of_type("decision.evaluated.v1")) == 2


# ---------------------------------------------------------------------------- Q23 and Q29


def test_args_digest_is_keyed_and_stored(r: Rig) -> None:
    pre(r, tool_raw())
    stored = only(r, "decision.evaluated.v1")["payload"]["action"]["args_digest"]
    key = local_key(r.ledger)[0]
    assert stored == keyed_digest(key, {"file_path": "/work/p/f1.txt"})
    assert stored.startswith("hmac-sha256:")


def test_keyed_digest_does_not_leak_outside_the_block() -> None:
    ctx = new_run_context(agent_id="a:1", harness="raw", project="/p")
    args = {"x": 1}

    def build() -> Action:
        return Action.build(
            id="1",
            principal=Principal(agent_id="a:1"),
            action=ActionName(domain="fs", verb="read"),
            resource=Resource(tool="t", target="t"),
            arguments=args,
            ctx=ctx,
            producer=Producer(kind=ProducerKind.SDK, name="n", version="1"),
        )

    plain = build().args_digest
    with keyed_args_digest(b"k" * 32):
        keyed = build().args_digest
    assert plain.startswith("sha256:")
    assert keyed.startswith("hmac-sha256:")
    assert build().args_digest == plain


def test_floats_become_decimals_before_the_digest(tmp_path: Path) -> None:
    with rig(tmp_path / "s", config=OPEN) as r:
        raw = tool_raw(tool_input={"timeout": 1.5, "nested": [2.25, {"f": 0.1}]})
        reply = pre(r, {**raw, "tool_input": {"timeout": 1.5, "nested": [2.25, {"f": 0.1}]}})
        assert reply.ok
        action = only(r, "decision.evaluated.v1")["payload"]["action"]
        assert action["arguments"] == {"timeout": "1.5", "nested": ["2.25", {"f": "0.1"}]}
        want = keyed_digest(
            local_key(r.ledger)[0],
            {"timeout": Decimal("1.5"), "nested": [Decimal("2.25"), {"f": Decimal("0.1")}]},
        )
        assert action["args_digest"] == want


def test_the_same_float_in_any_spelling_gives_one_digest(r: Rig) -> None:
    r.pipeline.handle("pre", payload({**tool_raw(1), "tool_input": {"t": 1.50}}))
    r.pipeline.handle("pre", payload({**tool_raw(2), "tool_input": {"t": 1.5}}))
    assert len(set(r.hook.seen_args_digest)) == 1


def test_a_non_finite_number_fails_closed(r: Rig) -> None:
    reply = r.pipeline.handle("pre", payload({**tool_raw(), "tool_input": {"t": float("nan")}}))
    assert json.loads(reply.payload["answer"])["deny"] == "intake_adapter_failed"
    assert len(r.of_type("hook-error.v2")) == 1


# ---------------------------------------------------------------------------- limits and redaction


def test_arguments_are_metadata_only_by_default(r: Rig) -> None:
    pre(r, tool_raw())
    action = only(r, "decision.evaluated.v1")["payload"]["action"]
    assert action["arguments"] == {}
    assert action["args_digest"]


def test_an_oversize_field_is_cut_and_marked_but_still_recorded(tmp_path: Path) -> None:
    cfg = Config(capture=Capture(privacy="full", capture_arguments=True, max_field_bytes=64))
    with rig(tmp_path / "s", config=cfg) as r:
        raw = {**tool_raw(), "tool_input": {"file_path": "/work/p/" + "a" * 500}}
        reply = pre(r, raw)
        body = only(r, "decision.evaluated.v1")["payload"]
        assert reply.ok
        assert any(t["rule"] == "field_bytes" for t in body["truncated"])
        assert body["action"]["arguments"]["file_path"].endswith("[truncated]")


def test_a_secret_never_reaches_the_ledger(tmp_path: Path) -> None:
    secret = "AKIAIOSFODNN7EXAMPLE"  # noqa: S105 - the AWS documentation example key
    with rig(tmp_path / "s", config=OPEN) as r:
        pre(r, {**tool_raw(), "tool_input": {"file_path": "/work/p/x", "note": f"key {secret}"}})
        text = b"".join(r.ledger.sink.read()).decode()
        assert secret not in text
        assert "redacted" in text


def _pem(body_bytes: int) -> str:
    body = "MIIEowIBAAKCAQEA" * (body_bytes // 16)
    return f"-----BEGIN RSA PRIVATE KEY-----\n{body}\n-----END RSA PRIVATE KEY-----"


def _post_with(r: Rig, content: str) -> None:
    """A tool result is not redacted before the pipeline, so only the pipeline's order protects it."""
    raw = tool_raw(event="PostToolUse", tool_response=content)
    r.pipeline.handle("post", payload(raw, mode="record"))


def _recorded_text(r: Rig) -> str:
    return b"".join(r.ledger.sink.read()).decode()


def test_a_private_key_in_a_field_over_the_limit_is_redacted_not_cut(tmp_path: Path) -> None:
    """M2-CR-PIPE-11: redact first. A cut key would lose its END line and escape the redactor."""
    with rig(tmp_path / "s", config=OPEN) as r:
        note = "note\n" + _pem(70_000)
        _post_with(r, note)
        text = _recorded_text(r)
        assert "MIIEowIBAAKCAQEA" not in text
        assert "BEGIN RSA PRIVATE KEY" not in text


def test_a_private_key_on_a_line_over_the_line_limit_is_redacted(tmp_path: Path) -> None:
    with rig(tmp_path / "s", config=OPEN) as r:
        note = _pem(9_000).replace("\n", " ")
        _post_with(r, note)
        text = _recorded_text(r)
        assert "MIIEowIBAAKCAQEA" not in text
        assert "BEGIN RSA PRIVATE KEY" not in text


def test_limits_do_not_cut_a_redaction_marker_in_half(tmp_path: Path) -> None:
    cfg = Config(capture=Capture(privacy="full", capture_arguments=True, max_field_bytes=64))
    with rig(tmp_path / "s", config=cfg) as r:
        key = "AKIAIOSFODNN7EXAMPLE"
        for pad in range(20, 50):
            note = "z" * pad + " " + key + " " + "w" * 100
            _post_with(r, note)
        text = _recorded_text(r)
        assert key not in text
        assert "[redacted" not in text.replace("secret:aws-access-key[redacted]", "")


# ---------------------------------------------------------------------------- failures


def test_unknown_adapter_is_refused_and_recorded(r: Rig) -> None:
    reply = r.pipeline.handle("pre", {**payload(tool_raw()), "adapter": "nope"})
    assert (reply.ok, reply.reason) == (False, "adapter_unknown")
    rec = only(r, "hook-error.v2")["payload"]
    assert (rec["reason"], rec["harness"], rec["stage"]) == ("adapter_unknown", "nope", "frame")


@pytest.mark.parametrize(
    "bad",
    [
        None,
        "x",
        {},
        {"adapter": "fake_hook"},
        {**payload(tool_raw()), "mode": "other"},
        {**payload(tool_raw()), "raw": []},
    ],
)
def test_a_malformed_payload_is_refused_and_recorded(r: Rig, bad: object) -> None:
    reply = r.pipeline.handle("pre", bad)
    assert (reply.ok, reply.reason) == (False, "socket_protocol_error")
    assert len(r.of_type("hook-error.v2")) == 1


@pytest.mark.parametrize("observed", [-1, True, "1", 1.5, None])
def test_observed_at_must_be_an_integer(r: Rig, observed: object) -> None:
    reply = r.pipeline.handle("pre", {**payload(tool_raw()), "observed_at": observed})
    assert reply.reason == "socket_protocol_error"


def test_an_unknown_phase_is_refused(r: Rig) -> None:
    assert r.pipeline.handle("ask", payload(tool_raw())).reason == "socket_protocol_error"


def test_an_adapter_that_raises_writes_one_hook_error_and_denies(r: Rig) -> None:
    reply = pre(r, raw_event("Boom"))
    err = only(r, "hook-error.v2")["payload"]
    assert json.loads(reply.payload["answer"])["deny"] == "intake_adapter_failed"
    assert err["reason"] == "intake_adapter_failed"
    assert err["mode"] == "guard"
    assert "secret-token" not in json.dumps(err)  # the exception text is never recorded


def test_input_the_adapter_cannot_classify_is_a_hook_error(r: Rig) -> None:
    reply = pre(r, raw_event("Weird"))
    assert json.loads(reply.payload["answer"])["deny"] == "intake_adapter_failed"
    assert only(r, "hook-error.v2")["payload"]["event"] == "Weird"


def test_a_frame_with_no_session_id_is_a_hook_error(r: Rig) -> None:
    reply = pre(r, {"hook_event_name": "PreToolUse"}, mode="record")
    assert (reply.ok, reply.reason) == (False, "intake_adapter_failed")
    assert len(r.of_type("hook-error.v2")) == 1


def test_a_failed_append_is_a_deny_with_audit_sink_error(r: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*a: object, **k: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(r.intake, "append", broken)
    reply = pre(r, tool_raw())
    assert json.loads(reply.payload["answer"])["deny"] == "audit_sink_error"
    assert reply.recorded is False
    assert r.of_type("decision.evaluated.v1") == []


def test_a_failed_append_in_record_mode_is_reported_not_recorded(
    r: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(r.intake, "append", lambda *a, **k: (_ for _ in ()).throw(OSError("x")))
    reply = pre(r, tool_raw(), mode="record")
    assert (reply.ok, reply.reason, reply.recorded) == (False, "audit_sink_error", False)


def test_nothing_can_be_recorded_at_all_still_denies(r: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    r.ledger.close()
    reply = pre(r, raw_event("Boom"))
    assert json.loads(reply.payload["answer"])["deny"] == "audit_sink_error"
    assert r.pipeline.handle("pre", {"adapter": "x"}).recorded is False
    monkeypatch.setattr(r.hook, "answer", lambda *a: (_ for _ in ()).throw(RuntimeError("no")))
    assert pre(r, tool_raw()).ok is False


def test_an_adapter_that_cannot_answer_is_not_an_allow(r: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(r.hook, "answer", lambda *a: (_ for _ in ()).throw(RuntimeError("no")))
    reply = pre(r, tool_raw())
    assert (reply.ok, reply.reason) == (False, "intake_adapter_failed")


def test_an_unexpected_exception_in_the_path_is_a_hook_error(r: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(r.tracker, "observe", lambda *a, **k: (_ for _ in ()).throw(KeyError("x")))
    reply = pre(r, tool_raw())
    assert json.loads(reply.payload["answer"])["deny"] == "intake_adapter_failed"
    assert only(r, "hook-error.v2")["payload"]["stage"] == "pipeline"


def test_a_ledger_error_in_the_path_is_audit_sink_error(r: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*a: object, **k: object) -> None:
        raise AgentgovernError("audit_sink_error", what="w", now="n", next_step="s")

    monkeypatch.setattr(r.tracker, "observe", boom)
    reply = pre(r, tool_raw())
    assert json.loads(reply.payload["answer"])["deny"] == "audit_sink_error"


def test_deny_reply_for_a_full_queue(r: Rig) -> None:
    guard = r.pipeline.deny_reply("pre", payload(tool_raw()), "engine_unavailable", "busy")
    assert json.loads(guard.payload["answer"])["deny"] == "engine_unavailable"
    record = r.pipeline.deny_reply("pre", payload(tool_raw(), mode="record"), "engine_unavailable", "busy")
    assert (record.ok, record.message) == (False, "busy")
    assert r.pipeline.deny_reply("post", payload(tool_raw()), "engine_unavailable", "busy").ok is False
    assert r.pipeline.deny_reply("pre", {"adapter": "nope"}, "engine_unavailable", "busy").ok is False
    assert r.records()[-1]["type"].endswith("genesis.v1") or not r.of_type("hook-error.v2")


# ---------------------------------------------------------------------------- post and denied


def test_post_tool_use_records_tool_result(r: Rig) -> None:
    r.pipeline.handle("post", payload(tool_raw(event="PostToolUse", tool_response="out"), mode="record"))
    body = only(r, "tool.result.v1")["payload"]
    assert (body["ok"], body["record_phase"], body["action_id"]) == (True, "post", "act-tu-1")
    assert body["intake"]["step_type"] == "post"
    assert "content" not in body  # tool output is gated (§11)


def test_post_failure_is_a_failed_result_and_content_needs_both_gates(tmp_path: Path) -> None:
    with rig(tmp_path / "s", config=OPEN) as r:
        r.pipeline.handle(
            "post", payload(tool_raw(event="PostToolUseFailure", tool_response={"v": 2.5}), mode="record")
        )
        body = only(r, "tool.result.v1")["payload"]
        assert body["ok"] is False
        assert body["error"] == "failed"
        assert body["content"] == {"v": "2.5"}


def test_a_post_event_without_a_result_is_a_hook_error(r: Rig) -> None:
    reply = r.pipeline.handle("post", payload(tool_raw(event="PostToolUse", no_result=True), mode="record"))
    assert reply.ok is False
    assert only(r, "hook-error.v2")["payload"]["event"] == "PostToolUse"


def test_permission_denied_is_recorded_as_denied_by_the_classifier(r: Rig) -> None:
    reply = r.pipeline.handle("event", payload(tool_raw(event="PermissionDenied"), mode="record"))
    body = only(r, "denied.v1")["payload"]
    assert reply.ok
    assert body["authorization"] == {"source": "denied", "by": "classifier", "taxonomy": 1}
    assert (body["record_phase"], body["enforced_by"], body["intake"]["step_type"]) == (
        "pre",
        "none",
        "denied",
    )


# ---------------------------------------------------------------------------- sessions and lifecycle


def test_session_start_opens_a_run_and_records_it(r: Rig) -> None:
    reply = r.pipeline.handle("event", payload(raw_event("SessionStart", source="resume"), mode="record"))
    rec = only(r, "session.started.v1")
    assert reply.ok
    assert rec["payload"]["source"] == "resume"
    assert rec["payload"]["parent"] == "not_reported_by_harness"
    assert r.tracker.current_run("s1") is not None
    pre(r, tool_raw())
    assert only(r, "decision.evaluated.v1")["ctx"]["run_id"] == rec["ctx"]["run_id"]
    assert "start" not in only(r, "decision.evaluated.v1")["payload"]


def test_a_tool_event_with_no_start_opens_a_run_marked_absent(r: Rig) -> None:
    pre(r, tool_raw(1))
    pre(r, tool_raw(2))
    first, second = r.of_type("decision.evaluated.v1")
    assert first["payload"]["start"] == "absent"
    assert "start" not in second["payload"]
    assert r.of_type("session.started.v1") == []


def test_session_end_records_the_reason(r: Rig) -> None:
    r.pipeline.handle("event", payload(raw_event("SessionEnd", reason="logout"), mode="record"))
    assert only(r, "session.ended.v1")["payload"]["reason"] == "completed"


def test_a_subagent_gets_a_child_run(r: Rig) -> None:
    r.pipeline.handle("event", payload(raw_event("SessionStart"), mode="record"))
    r.pipeline.handle("event", payload(raw_event("SubagentStart", agent_id="ag1"), mode="record"))
    pre(r, tool_raw(agent_id="ag1"))
    started = only(r, "subagent.started.v1")
    decision = only(r, "decision.evaluated.v1")
    assert decision["ctx"]["run_id"] == started["ctx"]["run_id"]
    assert decision["ctx"]["parent_run_id"] is not None
    assert decision["payload"]["subagent"] == {"id": "ag1", "type": "x"}


def test_a_subagent_call_with_no_start_seen_takes_its_type_from_the_input(r: Rig) -> None:
    """intake §10: ``{id: agent_id, type: agent_type}`` on every record whose input has ``agent_id``. The
    type is the subagent's, recorded here and never as the agent class (decide Q10)."""
    pre(r, tool_raw(agent_id="ag2", agent_type="Explore"))
    assert only(r, "decision.evaluated.v1")["payload"]["subagent"] == {"id": "ag2", "type": "Explore"}


def test_the_type_the_subagent_started_with_is_kept(r: Rig) -> None:
    r.pipeline.handle("event", payload(raw_event("SubagentStart", agent_id="ag1"), mode="record"))
    pre(r, tool_raw(agent_id="ag1", agent_type="Other"))
    assert only(r, "decision.evaluated.v1")["payload"]["subagent"] == {"id": "ag1", "type": "x"}


def test_prompt_content_needs_both_gates(r: Rig, tmp_path: Path) -> None:
    r.pipeline.handle("event", payload(raw_event("UserPromptSubmit", prompt="hello"), mode="record"))
    assert "content" not in only(r, "prompt.submitted.v1")["payload"]
    with rig(tmp_path / "open", config=OPEN) as o:
        o.pipeline.handle("event", payload(raw_event("UserPromptSubmit", prompt="hello"), mode="record"))
        assert only(o, "prompt.submitted.v1")["payload"]["content"] == "hello"


def test_lifecycle_events_are_deduped_by_content_and_second(r: Rig) -> None:
    for _ in range(2):
        r.pipeline.handle("event", payload(raw_event("Stop"), mode="record"))
    assert len(r.of_type("harness-event.v1")) == 1


def test_abandoned_runs_are_swept_and_recorded(r: Rig) -> None:
    pre(r, tool_raw())
    r.clock.advance(90_000)
    assert r.pipeline.sweep(86_400) == 1
    assert only(r, "session.ended.v1")["payload"]["reason"] == "abandoned"
    assert r.pipeline.sweep(86_400) == 0


# ---------------------------------------------------------------------------- spool replay marks


def test_a_recovered_frame_keeps_observed_at_and_is_flagged(r: Rig) -> None:
    pre(r, tool_raw(), recovered=True)
    body = only(r, "decision.evaluated.v1")["payload"]
    assert (body["recovered"], body["observed_at"], body["enforced_by"]) == (
        True,
        1_764_000_000_000,
        "unknown",
    )


def test_spool_overflow_is_one_recording_gap(r: Rig) -> None:
    r.pipeline.spool_gap(7, 1_764_000_000_000, 1_764_000_060_000)
    gap = only(r, "recording-gap.v1")["payload"]
    assert (gap["cause"], gap["dropped"]) == ("spool_overflow", 7)
    assert gap["from"] < gap["to"]


# ---------------------------------------------------------------------------- usage and sampling


def _transcript(home: Path, lines: list[dict[str, Any]]) -> Path:
    path = home / ".claude" / "t.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(x) + "\n" for x in lines))
    return path


def _uid(tag: str) -> str:
    """A real-shaped transcript uuid (M2-CR-SES-9) for a readable test tag."""
    return str(uuid_mod.uuid5(uuid_mod.NAMESPACE_URL, tag))


def _turn(tag: str, tokens: int | None = 5) -> dict[str, Any]:
    usage = {
        "input_tokens": tokens,
        "output_tokens": 2,
        "cache_creation_input_tokens": 0,
        "cache_read_input_tokens": 0,
    }
    return {
        "type": "assistant",
        "uuid": _uid(tag),
        "timestamp": "2026-12-03T12:00:00Z",
        "message": {"model": "m", "usage": usage},
    }


def test_stop_reads_usage_once_per_turn_from_the_offset(r: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    home = r.store / "home"
    monkeypatch.setattr("pathlib.Path.home", lambda: home)
    path = _transcript(home, [_turn("u1"), _turn("u2")])
    stop = raw_event("Stop", transcript_path=str(path))
    r.pipeline.handle("event", payload(stop, mode="record"))
    assert [x["payload"]["turn_id"] for x in r.of_type("usage.v1")] == [_uid("u1"), _uid("u2")]
    r.clock.advance(2)
    r.pipeline.handle("event", payload(stop, mode="record"))
    assert len(r.of_type("usage.v1")) == 2  # nothing new to read


def test_usage_drift_is_a_recording_gap_and_never_zero(r: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    home = r.store / "home"
    monkeypatch.setattr("pathlib.Path.home", lambda: home)
    path = _transcript(home, [_turn("u1", tokens=None)])
    r.pipeline.handle("event", payload(raw_event("Stop", transcript_path=str(path)), mode="record"))
    assert only(r, "usage.v1")["payload"]["input_tokens"] is None
    assert only(r, "recording-gap.v1")["payload"]["cause"] == "gap:transcript-format-drift"


def test_a_transcript_outside_claude_is_not_read(r: Rig, tmp_path: Path) -> None:
    other = tmp_path / "t.jsonl"
    other.write_text(json.dumps(_turn("u1")) + "\n")
    r.pipeline.handle(
        "event",
        payload(raw_event("Stop", transcript_path=str(other), agent_transcript_path=3), mode="record"),
    )
    assert r.of_type("usage.v1") == []


def test_the_offset_table_is_bounded(r: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    home = r.store / "home"
    monkeypatch.setattr("pathlib.Path.home", lambda: home)
    monkeypatch.setattr("agentgovern.intake.pipeline._MAX_OFFSETS", 2)
    for i in range(4):
        path = home / ".claude" / f"t{i}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(_turn(f"u{i}")) + "\n")
        r.pipeline.handle("event", payload(raw_event("Stop", transcript_path=str(path)), mode="record"))
    assert len(r.pipeline._offsets) == 2


def _sampled_config() -> Config:
    return Config(capture=Capture(sample_per_10000=1))


def test_sampled_out_sessions_drop_only_ordinary_records_and_summarise(tmp_path: Path) -> None:
    with rig(tmp_path / "s", config=_sampled_config()) as r:
        assert not r.pipeline._sampler.session_kept("s1")  # type: ignore[union-attr]
        reply = pre(r, tool_raw(1), mode="record")
        assert reply.payload == {"ack": True, "seq": None}
        guard = pre(r, tool_raw(2))  # guard still answers
        assert guard.payload["answer"] == ""
        assert guard.payload["decision_ref"] == {"seq": None}
        r.pipeline.handle("post", payload(tool_raw(1, event="PostToolUse"), mode="record"))
        r.pipeline.handle("post", payload(tool_raw(3, event="PostToolUseFailure"), mode="record"))
        assert len(r.of_type("tool.result.v1")) == 1  # the failure is never sampled
        r.pipeline.handle("event", payload(raw_event("SessionEnd"), mode="record"))
        summary = only(r, "sampling-summary.v1")["payload"]["counts"]
        assert summary == {"decision.evaluated": 2, "tool.result": 1}


def test_a_denied_call_is_never_sampled_out(tmp_path: Path) -> None:
    with rig(tmp_path / "s", config=_sampled_config(), decider=no_policy()) as r:
        pre(r, tool_raw())
        assert len(r.of_type("denied.v1")) == 1


def test_a_redaction_hit_is_never_sampled_out(tmp_path: Path) -> None:
    cfg = Config(capture=Capture(sample_per_10000=1, privacy="full", capture_arguments=True))
    with rig(tmp_path / "s", config=cfg) as r:
        pre(r, {**tool_raw(), "tool_input": {"file_path": "/x", "n": "AKIAIOSFODNN7EXAMPLE"}}, mode="record")
        assert len(r.of_type("decision.evaluated.v1")) == 1


# ---------------------------------------------------------------------------- hygiene


def test_every_record_chains(r: Rig) -> None:
    pre(r, tool_raw(1))
    pre(r, raw_event("Weird"))
    r.pipeline.handle("post", payload(tool_raw(1, event="PostToolUse"), mode="record"))
    assert verify_chain(list(r.ledger.sink.read())).intact


# ---------------------------------------------------------------------------- shared helpers touched by 2.3


def test_decimalize_copies_and_converts_every_float() -> None:
    src = {"a": 1.5, "b": [2.25, (0.1,)], "c": {"d": 3}, "e": "x", "f": None}
    out = decimalize(src)
    assert out == {
        "a": Decimal("1.5"),
        "b": [Decimal("2.25"), [Decimal("0.1")]],
        "c": {"d": 3},
        "e": "x",
        "f": None,
    }
    assert src["a"] == 1.5  # the input is not changed
    assert canonical_bytes(decimalize({"v": 1e22})) == b'{"v":"10000000000000000000000"}'


def test_the_authorization_object_survives_redaction_but_a_credential_does_not() -> None:
    kept = DEFAULT.value({"authorization": {"source": "rule", "taxonomy": 1}}).value
    assert kept == {"authorization": {"source": "rule", "taxonomy": 1}}
    for bare in ("Bearer abc", {"source": "nope"}, {"source": "rule", "extra": "x"}):
        masked = json.dumps(DEFAULT.value({"authorization": bare}).value)
        assert "secret:credential[redacted]" in masked
        assert "Bearer" not in masked
        assert '"nope"' not in masked
        assert '"extra": "x"' not in masked


def test_placeholder_count_counts_earlier_redactions() -> None:
    redacted = DEFAULT.value(
        {"k": "AKIAIOSFODNN7EXAMPLE", "l": ["x", {"m": "AKIAIOSFODNN7EXAMPLE"}], "n": 3}
    ).value
    assert placeholder_count(redacted) == 2
    assert placeholder_count({"plain": "text"}) == 0


# ---------------------------------------------------------------------------- hook client frames


def _error_frame(**over: Any) -> dict[str, Any]:
    err = {
        "reason": "daemon_unreachable",
        "harness": "claude_code",
        "event": "PreToolUse",
        "mode": "guard",
        "stage": "connect",
    }
    return {
        "adapter": "claude_code",
        "mode": "guard",
        "observed_at": 5,
        "spooled": True,
        "hook_error": {**err, **over},
    }


def test_a_hook_error_frame_is_recorded_as_given(r: Rig) -> None:
    reply = r.pipeline.handle("event", _error_frame(detail="OSError"), recovered=True)
    body = only(r, "hook-error.v2")["payload"]
    assert reply.ok
    assert (body["reason"], body["stage"], body["mode"]) == ("daemon_unreachable", "connect", "guard")
    assert body["detail"] == "OSError"
    assert body["recovered"] is True


@pytest.mark.parametrize("bad", [{"reason": ""}, {"mode": "other"}, {"stage": 3}])
def test_a_malformed_hook_error_frame_is_refused(r: Rig, bad: dict[str, Any]) -> None:
    assert r.pipeline.handle("event", _error_frame(**bad)).reason == "socket_protocol_error"


def test_a_hook_error_frame_the_ledger_cannot_take_is_not_recorded(r: Rig) -> None:
    r.ledger.close()
    reply = r.pipeline.handle("event", _error_frame())
    assert (reply.reason, reply.recorded) == ("audit_sink_error", False)


def test_a_spooled_guard_frame_records_the_deny_the_hook_gave(r: Rig) -> None:
    answer = {"stdout": "x", "exit": 0, "deny_reason": "daemon_timeout"}
    r.pipeline.handle("pre", {**payload(tool_raw()), "spooled": True, "hook_answer": answer}, recovered=True)
    body = only(r, "denied.v1")["payload"]
    assert (body["enforced_by"], body["decision"]["reason_code"]) == ("hook", "daemon_timeout")
    assert body["authorization"]["by"] == "system"
    assert r.decider.calls == 0  # type: ignore[attr-defined]


_LATE = {"stdout": "x", "exit": 0, "deny_reason": "engine_unavailable"}


def test_a_late_allow_then_the_hooks_static_deny_are_both_on_record(r: Rig) -> None:
    """M3-CR-REF-6: the daemon recorded an allow, but the reply reached the hook after its deadline, so
    the hook denied and spooled the frame. The ledger must say the call was denied, once."""
    assert pre(r, tool_raw()).ok  # the allow is recorded; its reply arrives too late
    spooled = {**payload(tool_raw()), "spooled": True, "hook_answer": _LATE}
    r.pipeline.handle("pre", spooled, recovered=True)
    r.pipeline.handle("pre", spooled, recovered=True)  # the drain replays it again
    allowed = only(r, "decision.evaluated.v1")
    denied = only(r, "denied.v1")
    assert denied["seq"] > allowed["seq"]
    body = denied["payload"]
    assert (body["enforced_by"], body["decision"]["reason_code"]) == ("hook", "engine_unavailable")
    assert (body["intake"]["span_id"], body["intake"]["step_type"]) == ("tu-1", "pre.hook")
    assert r.decider.calls == 1  # type: ignore[attr-defined]


def test_a_static_deny_after_a_recorded_deny_adds_nothing(tmp_path: Path) -> None:
    with rig(tmp_path / "s", decider=FixedDecider(Outcome.DENY)) as r:
        pre(r, tool_raw())
        spooled = {**payload(tool_raw()), "spooled": True, "hook_answer": _LATE}
        r.pipeline.handle("pre", spooled, recovered=True)
        assert only(r, "denied.v1")["payload"]["intake"]["step_type"] == "pre"


def _lib_action() -> Action:
    ctx = new_run_context(agent_id="a:1", harness="raw", project="/p", session_id="s1")
    return Action.build(
        id="call-1",
        principal=Principal(agent_id="a:1"),
        action=ActionName(domain="fs", verb="read"),
        resource=Resource(tool="t", target="t"),
        arguments={},
        ctx=ctx,
        producer=Producer(kind=ProducerKind.SDK, name="n", version="1"),
    )


def _lib_frame(op: str, action: Action, **body: Any) -> dict[str, Any]:
    ctx, doc = action.ctx.model_dump(mode="json"), action.model_dump(mode="json")
    return {"library": {"op": op, "observed_at": 1_764_000_000_001, "ctx": ctx, "action": doc, **body}}


def _lib_outcomes(r: Rig) -> list[tuple[str, str]]:
    found = [x for x in r.records() if "decision" in x["payload"]]
    return [(x["type"].removeprefix("agentgovern."), x["payload"]["decision"]["outcome"]) for x in found]


def test_every_library_evaluation_of_one_action_is_recorded(tmp_path: Path) -> None:
    """M3-CR-REF-7: a loop that retries the same Action (a retryable refusal says to) gets a new decision
    each time, and each one is on record, the allow that lets the tool run included."""
    decider = FixedDecider(None)  # the engine fails: engine_unavailable, retryable
    with rig(tmp_path / "s", decider=decider) as r:
        action = _lib_action()
        assert r.pipeline.handle("pre", _lib_frame("evaluate", action)).ok
        decider.outcome = Outcome.ALLOW
        assert r.pipeline.handle("pre", _lib_frame("evaluate", action)).ok
        assert r.pipeline.handle("pre", _lib_frame("evaluate", action)).ok
        assert _lib_outcomes(r) == [
            ("denied.v1", "deny"),
            ("decision.evaluated.v1", "allow"),
            ("decision.evaluated.v1", "allow"),
        ]


def test_a_library_decision_sent_again_is_one_record_and_a_new_one_is_another(r: Rig) -> None:
    """M3-CR-REF-7: a LangGraph node run again sends the decision again (one record); a decision that
    differs from the recorded one for the same action and stage is appended."""
    action = _lib_action()
    for outcome in (Outcome.DENY, Outcome.DENY, Outcome.ALLOW, Outcome.ALLOW, Outcome.DENY):
        made = Decision(
            outcome=outcome, reason_code="policy_match", criticality=Criticality.LOW, explanation="x"
        )
        frame = _lib_frame("decision", action, decision=made.model_dump(mode="json"), stage="pre")
        assert r.pipeline.handle("pre", frame).ok
    assert _lib_outcomes(r) == [("denied.v1", "deny"), ("decision.evaluated.v1", "allow")]


@pytest.mark.parametrize(
    ("frame", "said"),
    [
        ("not an object", "needs an object"),
        ({"op": "evaluate", "observed_at": -1}, "observed_at"),
        ({"op": "evaluate", "observed_at": True}, "observed_at"),
        ({"op": "evaluate"}, "observed_at"),
        ({"op": "explode", "observed_at": 1}, "unknown library operation"),
        ({"op": 7, "observed_at": 1}, "unknown library operation"),
    ],
)
def test_a_malformed_library_frame_is_a_protocol_error_and_records_nothing(
    r: Rig, frame: object, said: str
) -> None:
    before = len(r.records())
    reply = r.pipeline.handle("pre", {"library": frame})
    assert (reply.ok, reply.reason) == (False, "socket_protocol_error")
    assert said in (reply.message or "")
    assert len(r.records()) == before


@pytest.mark.parametrize(
    ("extra", "said"),
    [
        ({"stage": "Not A Step"}, "stage"),
        ({}, "stage"),
        ({"stage": "pre", "request_id": 5}, "request_id"),
    ],
)
def test_a_library_decision_with_a_bad_stage_or_request_id_is_refused(
    r: Rig, extra: dict[str, Any], said: str
) -> None:
    made = Decision(
        outcome=Outcome.ALLOW, reason_code="policy_match", criticality=Criticality.LOW, explanation="x"
    )
    reply = r.pipeline.handle(
        "pre", _lib_frame("decision", _lib_action(), decision=made.model_dump(mode="json"), **extra)
    )
    assert (reply.ok, reply.reason) == (False, "socket_protocol_error")
    assert said in (reply.message or "")
    assert _lib_outcomes(r) == []


STEP = "agentgovern.step.v1"
STEP_BODY = {"step_type": "plan", "name": "plan", "span_id": "sp-1", "duration_ms": 3, "status": "ok"}


@pytest.mark.parametrize(
    ("extra", "said"),
    [
        (
            {"type": "agentgovern.decision.evaluated.v1", "step": "s", "span_id": "x", "payload": {}},
            "library event",
        ),
        ({"type": STEP, "step": "s", "span_id": "x", "payload": "text"}, "library event"),
        ({"type": STEP, "step": "s", "span_id": "", "payload": {}}, "span_id"),
        ({"type": STEP, "step": "Bad Step", "span_id": "x", "payload": {}}, "span_id"),
        ({"type": STEP, "span_id": "x", "payload": {}}, "span_id"),
    ],
)
def test_a_library_record_that_is_not_a_library_event_is_refused(
    r: Rig, extra: dict[str, Any], said: str
) -> None:
    before = len(r.records())
    reply = r.pipeline.handle("pre", _lib_frame("record", _lib_action(), **extra))
    assert (reply.ok, reply.reason) == (False, "socket_protocol_error")
    assert said in (reply.message or "")
    assert len(r.records()) == before


def test_a_library_record_the_ledger_cannot_take_is_a_retryable_refusal(
    r: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    frame = _lib_frame("record", _lib_action(), type=STEP, step="step", span_id="sp-1", payload=STEP_BODY)

    def disk_full(*_args: Any, **_kwargs: Any) -> Any:
        raise OSError("disk full")

    monkeypatch.setattr(r.intake, "append", disk_full)
    refused = r.pipeline.handle("pre", frame)
    monkeypatch.undo()
    reply = r.pipeline.handle("pre", frame)
    assert (refused.ok, refused.reason, refused.recorded) == (False, "audit_sink_error", False)
    assert reply.ok
    assert [x["type"] for x in r.records()].count(STEP) == 1


def test_a_library_frame_whose_store_read_fails_is_refused_never_answered(
    r: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The library path never raises: a failure that is not the frame's fault is ``audit_sink_error``."""

    def unreadable(**_kwargs: Any) -> Any:
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(r.intake, "lookup", unreadable)
    frame = {"library": {"op": "lookup", "observed_at": 1, "session_id": "s1", "span_id": "x", "step": "pre"}}
    reply = r.pipeline.handle("pre", frame)
    assert (reply.ok, reply.reason, reply.recorded) == (False, "audit_sink_error", False)
    assert reply.message == "raised OSError"


def test_an_abandoned_sampled_session_still_gets_its_sampling_summary(tmp_path: Path) -> None:
    with rig(tmp_path / "s", config=_sampled_config()) as r:
        pre(r, tool_raw(1), mode="record")
        r.clock.advance(100_000)
        assert r.pipeline.sweep(86_400) == 1
        assert only(r, "session.ended.v1")["payload"]["reason"] == "abandoned"
        assert only(r, "sampling-summary.v1")["payload"]["counts"] == {"decision.evaluated": 1}


def _client_error_payload(**over: Any) -> dict[str, Any]:
    err = {"reason": "daemon_unreachable", "harness": "claude_code", "stage": "send", "mode": "record"}
    return {
        "adapter": "fake_hook",
        "mode": "record",
        "observed_at": 1_764_000_000_000,
        "hook_error": err,
        **over,
    }


@pytest.mark.parametrize("bad", [1.5, "x", -5, 10**30, True])
def test_a_client_hook_error_with_a_bad_observed_at_is_recorded_once_as_a_protocol_error(
    r: Rig, bad: object
) -> None:
    reply = r.pipeline.handle("event", _client_error_payload(observed_at=bad), recovered=True)
    assert reply.recorded is True  # never a retryable failure: a replay would block the spool for ever
    assert [x["payload"]["reason"] for x in r.of_type("hook-error.v2")] == ["socket_protocol_error"]


def test_a_client_hook_error_is_bounded_and_redacted(r: Rig) -> None:
    secret = "sk-ant-" + "A" * 40
    given = _client_error_payload()
    given["hook_error"] = {**given["hook_error"], "detail": "x" * 900_000, "stage": secret}
    r.pipeline.handle("event", given)
    body = only(r, "hook-error.v2")["payload"]
    assert len(json.dumps(body)) < 300_000
    assert secret not in json.dumps(body)
    assert body["truncated"]


# ---------------------------------------------------------------------------- run ends (2.CR M2-CR-SES-3, -4)


def _start(r: Rig, source: str = "startup", **extra: Any) -> None:
    r.pipeline.handle("event", payload(raw_event("SessionStart", source=source, **extra), mode="record"))


def test_a_session_end_writes_subagent_stopped_for_each_open_subagent(r: Rig) -> None:
    _start(r)
    r.pipeline.handle("event", payload(raw_event("SubagentStart", agent_id="ag1"), mode="record"))
    r.pipeline.handle("event", payload(raw_event("SessionEnd", reason="logout"), mode="record"))
    stopped = only(r, "subagent.stopped.v1")
    assert stopped["payload"]["subagent_id"] == "ag1"
    ended = only(r, "session.ended.v1")
    assert stopped["payload"]["reason"] == ended["payload"]["reason"]  # the session's end reason
    assert stopped["seq"] < ended["seq"]


def test_the_sweep_writes_subagent_stopped_as_abandoned(r: Rig) -> None:
    _start(r)
    r.pipeline.handle("event", payload(raw_event("SubagentStart", agent_id="ag1"), mode="record"))
    r.clock.advance(90_000)
    assert r.pipeline.sweep(86_400) == 1
    assert only(r, "subagent.stopped.v1")["payload"]["reason"] == "abandoned"
    assert only(r, "session.ended.v1")["payload"]["reason"] == "abandoned"


def test_a_resume_ends_the_previous_run_before_it_starts_the_new_one(r: Rig) -> None:
    _start(r)
    first = only(r, "session.started.v1")
    _start(r, "resume")
    ended = only(r, "session.ended.v1")
    assert ended["payload"]["reason"] == "completed"
    assert ended["ctx"]["run_id"] == first["ctx"]["run_id"]
    starts = r.of_type("session.started.v1")
    assert len(starts) == 2
    assert ended["seq"] < starts[1]["seq"]
    assert r.pipeline.sweep(86_400) == 0


def test_the_same_start_frame_twice_does_not_end_the_run_it_started(r: Rig) -> None:
    frame = payload(raw_event("SessionStart", source="startup"), mode="record")
    r.pipeline.handle("event", frame)
    r.pipeline.handle("event", frame)
    assert len(r.of_type("session.started.v1")) == 1
    assert r.of_type("session.ended.v1") == []
