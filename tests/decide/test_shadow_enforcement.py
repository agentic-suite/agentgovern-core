"""Shadow mode lets a deny or ask through, at every enforcement site (4.3, DE-52; decision-controls.md §4.3).

Each site is one test: a missed site shows as a call that still blocks. The engine marks a decision shadow
(foundation patch F); these tests start from a marked decision and prove what the layers do with it.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from agentgovern import builders, sdk
from agentgovern.action import Action, Principal, Producer, ProducerKind, RawCall, normalize
from agentgovern.decide import refusal as rf
from agentgovern.decision import Outcome
from agentgovern.intake.pipeline import Reply
from tests.decide.shadow_support import (
    SHADOW_TABLE,
    ScriptedDecider,
    decision,
    read_call,
    send,
    shell_call,
    write_call,
)
from tests.intake.hook_support import Rig, rig, tool_raw

pytestmark = pytest.mark.req("DE-52")


@pytest.fixture
def r(tmp_path: Path) -> Iterator[Rig]:
    with rig(tmp_path / "store", decider=ScriptedDecider(SHADOW_TABLE)) as made:
        yield made


def only(r: Rig, suffix: str) -> dict[str, Any]:
    found = r.of_type(suffix)
    assert len(found) == 1, [x["type"] for x in r.records()]
    return found[0]


# ---- the Claude Code style hook path: _decide, _pre, _decision_body -----------------------------


def test_a_shadow_deny_runs_the_call_and_is_recorded_as_evaluated(r: Rig) -> None:
    reply = send(r, write_call(1))
    rec = only(r, "decision.evaluated.v1")
    assert r.of_type("denied.v1") == []
    assert reply.payload == {"answer": "", "exit": 0, "decision_ref": {"seq": rec["seq"]}}
    body = rec["payload"]
    assert body["decision"]["outcome"] == "deny"  # what the policy decided, unchanged
    assert (body["decision"]["reason_code"], body["decision"]["matched_rule"]) == (
        "policy_match",
        "deny.writes",
    )
    assert body["decision"]["shadow"] is True
    assert body["enforced_by"] == "none"
    assert body["decision"]["enforced_by"] == "none"


def test_a_shadow_ask_is_not_turned_into_human_approval_required(r: Rig) -> None:
    reply = send(r, shell_call(1))
    rec = only(r, "decision.evaluated.v1")
    assert reply.payload["answer"] == ""
    decided = rec["payload"]["decision"]
    assert (decided["outcome"], decided["reason_code"], decided["shadow"]) == (
        "ask",
        "human_gate_required",
        True,
    )


def test_a_call_run_only_by_shadow_has_authorization_unknown(r: Rig) -> None:
    send(r, write_call(1))
    send(r, shell_call(2))
    for rec in r.of_type("decision.evaluated.v1"):
        assert rec["payload"]["authorization"] == {"source": "unknown", "taxonomy": 1}


def test_a_shadow_allow_is_an_ordinary_allow_marked_shadow(r: Rig) -> None:
    send(r, read_call(1))
    body = only(r, "decision.evaluated.v1")["payload"]
    assert body["decision"]["shadow"] is True
    assert body["authorization"] == {"source": "rule", "taxonomy": 1}
    assert body["enforced_by"] == "hook"  # nothing was overridden, so the hook did enforce an allow


def test_a_deny_that_is_not_shadow_still_blocks(tmp_path: Path) -> None:
    table = {"Write": decision(Outcome.DENY, shadow=False)}
    with rig(tmp_path / "s", decider=ScriptedDecider(table)) as r:
        reply = send(r, write_call(1))
        assert json.loads(reply.payload["answer"])["deny"] == "policy_match"
        rec = only(r, "denied.v1")["payload"]
        assert rec["decision"]["shadow"] is False
        assert rec["authorization"]["source"] == "denied"


def test_an_ask_that_is_not_shadow_is_still_denied_until_approvals_exist(tmp_path: Path) -> None:
    table = {"Bash": decision(Outcome.ASK, shadow=False, reason="human_gate_required", rule="ask.shell")}
    with rig(tmp_path / "s", decider=ScriptedDecider(table)) as r:
        reply = send(r, shell_call(1))
        assert json.loads(reply.payload["answer"])["deny"] == "human_approval_required"
        assert only(r, "denied.v1")["payload"]["decision"]["reason_code"] == "human_approval_required"


@pytest.mark.parametrize("outcome", [Outcome.RATE_LIMIT, Outcome.STOP])
def test_shadow_does_not_let_a_rate_limit_or_stop_through(tmp_path: Path, outcome: Outcome) -> None:
    table = {"Write": decision(outcome, shadow=True)}
    with rig(tmp_path / "s", decider=ScriptedDecider(table)) as r:
        reply = send(r, write_call(1))
        assert json.loads(reply.payload["answer"])["deny"] == "policy_match"
        assert len(r.of_type("denied.v1")) == 1


def test_record_mode_with_a_shadow_deny_is_recorded_as_evaluated(r: Rig) -> None:
    reply = send(r, write_call(1), mode="record")
    rec = only(r, "decision.evaluated.v1")
    assert reply.payload == {"ack": True, "seq": rec["seq"]}
    assert rec["payload"]["decision"]["shadow"] is True


def test_record_mode_without_shadow_keeps_its_denied_record(tmp_path: Path) -> None:
    table = {"Write": decision(Outcome.DENY, shadow=False)}
    with rig(tmp_path / "s", decider=ScriptedDecider(table)) as r:
        send(r, write_call(1), mode="record")
        assert only(r, "denied.v1")["payload"]["decision"]["shadow"] is False
        assert r.of_type("decision.evaluated.v1") == []


# ---- the library path: _lib_evaluate and _lib_decision through _lib_decision_record -------------


def _library(r: Rig, op: str, **body: Any) -> Reply:
    ctx = builders.context(agent="a", session_id="lib-1")
    action = _action(ctx)
    base: dict[str, Any] = {
        "op": op,
        "observed_at": 1_764_000_000_000,
        "ctx": ctx.model_dump(mode="json"),
        "action": action.model_dump(mode="json"),
    }
    return r.pipeline.handle("pre", {"library": {**base, **body}})


def _action(ctx: Any, tool: str = "Write") -> Action:
    return normalize(
        RawCall(
            source="sdk",
            tool=tool,
            arguments={"file_path": "/work/f.txt"},
            id="lib-call-1",
            principal=Principal(agent_id=ctx.agent_id),
            ctx=ctx,
            producer=Producer(kind=ProducerKind.SDK, name="agentgovern", version="0.0.1"),
            harness_table={"Write": "fs.write", "Bash": "@shell", "Read": "fs.read"},
        )
    )


def test_library_evaluate_of_a_shadow_deny_is_recorded_as_evaluated(r: Rig) -> None:
    reply = _library(r, "evaluate")
    assert reply.ok
    rec = only(r, "decision.evaluated.v1")
    assert r.of_type("denied.v1") == []
    assert reply.payload["decision"]["outcome"] == "deny"
    assert reply.payload["decision"]["shadow"] is True
    assert rec["payload"]["authorization"]["source"] == "unknown"


def test_library_evaluate_of_a_shadow_ask_keeps_the_ask(r: Rig) -> None:
    ctx = builders.context(agent="a", session_id="lib-1")
    action = _action(ctx, "Bash")
    reply = r.pipeline.handle(
        "pre",
        {
            "library": {
                "op": "evaluate",
                "observed_at": 1_764_000_000_000,
                "ctx": ctx.model_dump(mode="json"),
                "action": action.model_dump(mode="json"),
            }
        },
    )
    assert reply.payload["decision"]["outcome"] == "ask"
    assert reply.payload["decision"]["reason_code"] == "human_gate_required"
    assert only(r, "decision.evaluated.v1")["payload"]["decision"]["shadow"] is True


def test_library_decision_made_elsewhere_records_a_shadow_deny_as_evaluated(r: Rig) -> None:
    made = decision(Outcome.DENY)
    reply = _library(r, "decision", decision=made.model_dump(mode="json"), stage="pre")
    assert reply.ok
    assert only(r, "decision.evaluated.v1")["payload"]["decision"]["shadow"] is True
    assert r.of_type("denied.v1") == []


def test_library_decision_made_elsewhere_records_a_plain_deny_as_denied(r: Rig) -> None:
    made = decision(Outcome.DENY, shadow=False)
    _library(r, "decision", decision=made.model_dump(mode="json"), stage="pre")
    assert only(r, "denied.v1")["payload"]["decision"]["shadow"] is False


# ---- sdk.enforce ----------------------------------------------------------------------------------


@pytest.fixture
def configured(tmp_path: Path) -> Iterator[Any]:
    def use(decider: Any) -> Path:
        store = tmp_path / "store"
        sdk.configure(store=store, decider=decider)
        return store

    yield use
    sdk.configure()  # closes the engine and frees the writer lock


def _sdk_action(tool: str) -> Action:
    return _action(builders.context(agent="a", session_id="s1"), tool)


@pytest.mark.parametrize("tool", ["Write", "Bash"])
def test_enforce_returns_a_shadow_deny_or_ask_instead_of_raising(configured: Any, tool: str) -> None:
    configured(ScriptedDecider(SHADOW_TABLE))
    returned = sdk.enforce(_sdk_action(tool))
    assert returned.shadow is True
    assert returned.outcome in (Outcome.DENY, Outcome.ASK)  # the real outcome, so the caller can log it


def test_enforce_still_raises_for_a_deny_that_is_not_shadow(configured: Any) -> None:
    configured(ScriptedDecider({"Write": decision(Outcome.DENY, shadow=False)}))
    with pytest.raises(rf.Refused):
        sdk.enforce(_sdk_action("Write"))


def test_enforce_still_raises_for_a_shadow_rate_limit(configured: Any) -> None:
    configured(ScriptedDecider({"Write": decision(Outcome.RATE_LIMIT, shadow=True)}))
    with pytest.raises(rf.Refused):
        sdk.enforce(_sdk_action("Write"))


# ---- the one switch: a real engine and policy files, flipped by the manifest alone ---------------

DENY_WRITES = """
@id("deny.writes") @reason_code("policy_match")
forbid (principal, action == Agentgovern::Action::"fs.write", resource);

@id("allow.reads") @reason_code("policy_match")
permit (principal, action == Agentgovern::Action::"fs.read", resource);
"""


def _manifest(shadow: str) -> str:
    return f'version = "1"\nschema = "agentgovern.cedar-schema.v1"\ndefault = "deny"\nshadow = {shadow}\n'


class ReloadedFromFiles:
    """A policy source that reads the policy root again on every call: a reload with no signature gate,
    so these tests stay about shadow and not about signing (4.11)."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def current(self) -> Any:
        from agentgovern.decide.engine import Settings  # noqa: PLC0415
        from agentgovern.decide.policy.load import load  # noqa: PLC0415
        from agentgovern.decide.policy.root import PolicyRoot  # noqa: PLC0415

        loaded = load(PolicyRoot(self.root, "env"), Settings())
        assert not hasattr(loaded, "errors"), loaded
        return loaded


def _policy(tmp_path: Path, shadow: str) -> tuple[Path, Any]:
    from agentgovern.decide.engine import Engine, Settings  # noqa: PLC0415

    root = tmp_path / "policy"
    root.mkdir()
    (root / "policy.toml").write_text(_manifest(shadow), encoding="utf-8")
    (root / "rules.cedar").write_text(DENY_WRITES, encoding="utf-8")
    return root, Engine(tmp_path / "engine-store", settings=Settings(), source=ReloadedFromFiles(root))


def test_flipping_shadow_false_in_the_manifest_makes_the_same_call_blocked(tmp_path: Path) -> None:
    root, engine = _policy(tmp_path, "true")
    with rig(tmp_path / "store", decider=engine) as r:
        first = send(r, write_call(1))
        assert first.payload["answer"] == ""  # in shadow the call runs
        shadowed = only(r, "decision.evaluated.v1")["payload"]["decision"]
        assert (shadowed["outcome"], shadowed["matched_rule"], shadowed["shadow"]) == (
            "deny",
            "deny.writes",
            True,
        )

        (root / "policy.toml").write_text(_manifest("false"), encoding="utf-8")  # the one switch
        second = send(r, write_call(2))
        assert json.loads(second.payload["answer"])["deny"] == "policy_match"
        denied = only(r, "denied.v1")["payload"]
        assert denied["decision"]["shadow"] is False
        assert denied["decision"]["matched_rule"] == "deny.writes"


def test_a_call_no_rule_covers_still_enforces_in_a_shadow_policy(tmp_path: Path) -> None:
    _, engine = _policy(tmp_path, "true")
    with rig(tmp_path / "store", decider=engine) as r:
        reply = send(r, tool_raw(1, tool_name="Delete", tool_input={"file_path": "/work/p/x"}))
        assert json.loads(reply.payload["answer"])["deny"]  # unknown_action enforces (decision C3)
        denied = only(r, "denied.v1")["payload"]["decision"]
        assert (denied["reason_code"], denied["shadow"]) == ("unknown_action", False)
