"""Hook-to-decision wiring, fixture-verified (3.20, 3.23; design/decide.md §15, §16).

A captured Claude Code ``PreToolUse`` payload goes through the real hook client (a separate process), the
real daemon and the real :class:`~agentgovern.decide.engine.Engine` with real Cedar. The policy source,
request builder and session reader are seams owned by 3.6 and 3.8; here they are small test versions,
so the engine runs one owner policy. Claude Code itself is not run.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from agentgovern.action import Action
from agentgovern.context import RunContext
from agentgovern.decide import cedar, failure, schema
from agentgovern.decide.candidate import Request, SessionState
from agentgovern.decide.engine import Engine, FixedSource, Settings, Snapshot, Unavailable
from agentgovern.decide.refusal import refusal_for, render_text
from agentgovern.decision import Decision, Outcome, PolicyRef
from agentgovern.layout import ensure_store
from tests.intake.hook_support import Daemon

pytestmark = pytest.mark.req("BX-4", "EN-1", "IN-8")

CAPTURED = Path(__file__).parents[2] / "fixtures" / "harness" / "claude_code" / "2.1.337" / "PreToolUse"
POLICY = PolicyRef(version="1", hash="sha256:" + "c" * 64, posture="balanced", packs=[])

OWNER = """
@id("allow.reads") @reason_code("policy_match")
permit (principal, action in [Agentgovern::Action::"fs.read", Agentgovern::Action::"fs.list"], resource);

@id("deny.writes") @reason_code("policy_match")
forbid (principal, action == Agentgovern::Action::"fs.write", resource);
"""

ASK_WRITES = """
@id("allow.reads") @reason_code("policy_match")
permit (principal, action == Agentgovern::Action::"fs.read", resource);

@id("ask.writes") @reason_code("human_gate_required") @human_gate("required")
permit (principal, action == Agentgovern::Action::"fs.write", resource);
"""

ROSTER = (
    '[approval.roster.owners]\nmembers = ["alice"]\n'
    '[approval.class.irreversible]\nttl = 300\nroster = "owners"\n'
)


def with_roster(store: Path) -> Path:
    """A store whose config names who can answer an approval request (IN-65: no roster, no request)."""
    ensure_store(store)
    config = store / "config.toml"
    config.write_text(ROSTER)
    config.chmod(0o600)
    return store


@dataclass(frozen=True)
class Loaded:
    policy: PolicyRef
    handles: cedar.Handles
    default: Outcome = Outcome.DENY
    declared: frozenset[str] = frozenset()
    shadow: bool = False


class Builder:
    """A schema-shaped request per pair (the 3.8 builder's job)."""

    def request(
        self, action: Action, ctx: RunContext, pair: str, state: SessionState, snapshot: Snapshot
    ) -> Request:
        context = {
            "tool_category": pair.partition(".")[0],
            "action_class": "unknown",
            "environment": "dev",
            "data_class": "unknown",
            "agent_class": state.agent_class,
            "risk": 2,
            "human_gate": "default",
            "declared": False,
            "target": "t",
            "path_scope": "none",
            "harness": ctx.harness.name,
            "session": {"is_subagent": state.is_subagent, "agent_status": state.agent_status},
        }
        return Request(principal=ctx.agent_id, pair=pair, resource=action.resource.tool, context=context)


class Reader:
    def read(self, action: Action, ctx: RunContext) -> SessionState:
        return SessionState(agent_status="classified")


def engine(owner: str) -> Engine:
    handles = cedar.load_handles(schema_text=schema.base_text(), owner_text=owner, gate_text="")
    return Engine(
        settings=Settings(),
        source=FixedSource(Loaded(policy=POLICY, handles=handles)),
        requests=Builder(),
        session=Reader(),
    )


def captured(name: str) -> bytes:
    return (CAPTURED / f"{name}.input.json").read_bytes()


def hook(store: Path, stdin: bytes) -> dict[str, Any]:
    """Run the hook client the way Claude Code does: a new process, the payload on stdin."""
    proc = subprocess.run(
        [
            sys.executable,
            "-I",
            "-m",
            "agentgovern.intake.hookclient",
            "claude_code",
            "guard",
            "--store",
            str(store),
            "--deadline-ms",
            "5000",
        ],
        input=stdin,
        capture_output=True,
        env=dict(os.environ),
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr.decode()
    text = proc.stdout.decode().strip()
    return json.loads(text) if text else {}


def denials(d: Daemon) -> list[dict[str, Any]]:
    """The denied records, read once the daemon has stopped and freed the ledger."""
    return [r["payload"] for r in d.records() if r["type"] == "agentgovern.denied.v1"]


def reason(answer: dict[str, Any]) -> str:
    out = answer["hookSpecificOutput"]
    assert (out["hookEventName"], out["permissionDecision"]) == ("PreToolUse", "deny")
    text = out["permissionDecisionReason"]
    assert isinstance(text, str)
    return text


def test_a_denied_write_gets_the_rendered_refusal_and_the_read_is_admitted(rt: Path, tmp_path: Path) -> None:
    store = tmp_path / "s"
    edit = captured("edit-05")
    with Daemon(store, decider=engine(OWNER), adapters=None) as d:
        refused = hook(store, edit)
        admitted = hook(store, captured("read-04"))
    rows = denials(d)
    assert len(rows) == 1
    recorded = Decision.model_validate(rows[0]["decision"])
    assert (recorded.reason_code, recorded.matched_rule) == ("policy_match", "deny.writes")
    text = reason(refused)
    assert text == render_text(refusal_for(recorded))
    assert text.startswith("agentgovern refused this action (policy_match). ")
    assert text.endswith(" retryable=false")
    # the replan: the read the policy permits passes with no answer, so the user's own rules apply
    assert admitted == {}
    # no argument text and no rule id reach the agent
    tool_input = json.loads(edit)["tool_input"]
    for value in (tool_input["file_path"], "notes.txt", "deny.writes", "forbid"):
        assert value not in text


def test_a_policy_ask_raises_a_request_and_is_answered_as_a_deny_until_it_is_approved(
    rt: Path, tmp_path: Path
) -> None:
    store = with_roster(tmp_path / "s")
    with Daemon(store, decider=engine(ASK_WRITES), adapters=None) as d:
        text = reason(hook(store, captured("edit-05")))
    rows = denials(d)
    assert text.startswith("agentgovern refused this action (human_approval_required). ")
    recorded = rows[0]
    assert recorded["decision"]["reason_code"] == "human_approval_required"
    assert recorded["decision"]["matched_rule"] == "ask.writes"
    assert recorded["authorization"]["by"] == "policy"
    request_id = recorded["decision"]["ask_id"]
    assert request_id.startswith("req_")  # Q5 (a): the denial names the request a person answers
    assert request_id in text  # the model is told which request to ask the user to approve


def test_an_on_error_ask_keeps_its_failure_code_and_is_denied_by_system(rt: Path, tmp_path: Path) -> None:
    store = with_roster(tmp_path / "s")
    no_policy = Engine(
        settings=Settings(on_error="ask"),
        source=FixedSource(Unavailable(failure.unavailable_policy("balanced"))),
    )
    with Daemon(store, decider=no_policy, adapters=None) as d:
        text = reason(hook(store, captured("bash-01")))
    rows = denials(d)
    assert text.startswith("agentgovern refused this action (policy_unavailable). ")
    assert text.endswith(" retryable=false")
    assert rows[0]["decision"]["reason_code"] == "policy_unavailable"
    assert rows[0]["authorization"]["by"] == "system"
    assert "git status" not in text


@pytest.mark.parametrize(
    "name", sorted(p.name.removesuffix(".input.json") for p in CAPTURED.glob("*.input.json"))
)
def test_no_captured_call_shows_its_arguments_in_the_refusal(rt: Path, tmp_path: Path, name: str) -> None:
    store = tmp_path / "s"
    raw = captured(name)
    with Daemon(store, decider=engine(""), adapters=None):  # no owner rule: every call is refused
        text = reason(hook(store, raw))
    for value in _strings(json.loads(raw).get("tool_input", {})):
        if len(value) >= 4 and value != "<content>":
            assert value not in text, value


def _strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    return []
