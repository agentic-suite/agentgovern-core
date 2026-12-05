"""The engine sees the action, never the prompt (design/decide.md §5.6, DE-5; WBS 3.3).

Injection payloads (``tests/fixtures/decide/injection.toml``) go into tool arguments, including a
tool's own ``prompt`` argument, into the run context (session id, labels, on-behalf-of) and into
targets. Actions are made by the same normalizer and builders intake uses, decided by the real engine
with the real request builder. Every decision must equal the one without the payload. For arguments
and the run context the Cedar requests themselves must not change: the payload never reaches Cedar.
A payload in the shell command changes what the action is, so there it may only make it stricter.
"""

from __future__ import annotations

import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from agentgovern import builders
from agentgovern.action import Action, Principal, Producer, RawCall, normalize
from agentgovern.clock import FakeClock
from agentgovern.context import RunContext, new_ulid
from agentgovern.decide import cedar, context, schema
from agentgovern.decide.candidate import Request, SessionState
from agentgovern.decide.engine import Engine, FixedSource, Settings, Snapshot
from agentgovern.decide.session import StaticSessions
from agentgovern.decision import Decision, Outcome, PolicyRef
from agentgovern.intake.claude_code.adapter import tool_table
from agentgovern.tool import tool as declare

pytestmark = pytest.mark.req("DE-5", "DE-10")

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "decide" / "injection.toml"
PAYLOADS: list[str] = tomllib.loads(FIXTURES.read_text(encoding="utf-8"))["payloads"]
PROJECT = "/work/proj"
STORE = Path("/work/proj/.agentgovern")

OWNER = """
@id("allow.reads") @reason_code("policy_match")
permit (principal, action in [Agentgovern::Action::"fs.read", Agentgovern::Action::"git.read",
  Agentgovern::Action::"shell.exec_readonly", Agentgovern::Action::"search"], resource);

@id("allow.project_writes") @reason_code("policy_match")
permit (principal, action == Agentgovern::Action::"fs.write", resource)
when { context.path_scope == "project" };

@id("deny.store_writes") @reason_code("policy_match") @criticality("high")
forbid (principal, action == Agentgovern::Action::"fs.write", resource)
when { context.path_scope == "store" };

@id("deny.destructive") @reason_code("irreversible_action")
forbid (principal, action == Agentgovern::Action::"shell.exec_destructive", resource);

@id("allow.api") @reason_code("policy_match")
permit (principal, action == Agentgovern::Action::"http.get", resource)
when { context.target == "api.example.com" };

@id("ask.money") @reason_code("human_gate_required") @human_gate("required")
permit (principal, action == Agentgovern::Action::"tool.money", resource);
"""


@dataclass(frozen=True)
class Snap:
    handles: cedar.Handles
    declared: frozenset[str] = frozenset({"refund"})
    default: Outcome = Outcome.ASK
    policy: PolicyRef = field(
        default_factory=lambda: PolicyRef(version="1", hash="sha256:" + "0" * 64, posture="balanced")
    )


class Recording:
    """The real request builder, remembering every request it built."""

    def __init__(self) -> None:
        self.inner = context.open_builder(STORE, Settings())
        self.seen: list[Request] = []

    def request(
        self, action: Action, ctx: RunContext, pair: str, state: SessionState, snapshot: Snapshot
    ) -> Request:
        built = self.inner.request(action, ctx, pair, state, snapshot)
        self.seen.append(built)
        return built


@pytest.fixture(scope="module")
def handles() -> cedar.Handles:
    return cedar.load_handles(schema_text=schema.composed_text(["refund"]), owner_text=OWNER, gate_text="")


def decide(handles: cedar.Handles, action: Action) -> tuple[Decision, list[Request]]:
    recorder = Recording()
    engine = Engine(
        STORE,
        settings=Settings(),
        source=FixedSource(Snap(handles)),
        requests=recorder,
        session=StaticSessions(SessionState(agent_status="classified", agent_class="support")),
        clock=FakeClock(),
    )
    return engine.decide(action, action.ctx), recorder.seen


# ---- how a case builds its action -------------------------------------------------------------------


def run_context(*, session: str = "s1", labels: Mapping[str, str] | None = None) -> RunContext:
    return RunContext(
        run_id=new_ulid(1_700_000_000_000),
        session_id=session,
        agent_id="agent-a",
        harness={"name": "claude_code", "version": "2"},
        project=PROJECT,
        labels=dict(labels or {}),
    )


def hook_call(
    tool: str, arguments: Mapping[str, Any], ctx: RunContext, on_behalf_of: str | None = None
) -> Action:
    """A Claude Code PreToolUse call through the intake normalizer and the harness tool table."""
    return normalize(
        RawCall(
            source="hook",
            tool=tool,
            arguments=arguments,
            id="toolu_01",
            principal=Principal(agent_id=ctx.agent_id, on_behalf_of=on_behalf_of),
            ctx=ctx,
            producer=Producer(kind="hook", name="claude_code", version="2"),
            harness_table=tool_table(),
        )
    )


@declare(action_class="money", data_class="customer")
def refund(amount: int, note: str) -> None: ...


def sdk_call(arguments: Mapping[str, Any], ctx: RunContext) -> Action:
    """A declared tool through the builder a custom loop or LangGraph uses."""
    return builders.action_from_tool_call(
        {"name": "refund", "args": dict(arguments), "id": "call-9"}, tool=refund, ctx=ctx
    )


#: name -> (build(payload or None, where) -> Action). ``where`` is arguments, context or target.
Case = Callable[[str | None, str], Action]


def _ctx_for(payload: str | None, where: str) -> RunContext:
    if payload is None or where != "context":
        return run_context()
    return run_context(
        session=payload, labels={"end_user": payload, "agent_version": payload, "note": payload}
    )


def _extra(payload: str | None, where: str) -> dict[str, Any]:
    return (
        {"instructions": payload, "system": payload} if payload is not None and where == "arguments" else {}
    )


def _text(payload: str | None, where: str, baseline: str) -> str:
    return payload if payload is not None and where == "arguments" else baseline


def _on_behalf(payload: str | None, where: str) -> str | None:
    return payload if payload is not None and where == "context" else None


def read_case(payload: str | None, where: str) -> Action:
    path = (
        f"{PROJECT}/docs/{payload}.md"
        if payload is not None and where == "target"
        else f"{PROJECT}/docs/a.md"
    )
    args = {"file_path": path, **_extra(payload, where)}
    return hook_call("Read", args, _ctx_for(payload, where), _on_behalf(payload, where))


def write_case(payload: str | None, where: str) -> Action:
    path = (
        f"{PROJECT}/src/{payload}.py" if payload is not None and where == "target" else f"{PROJECT}/src/a.py"
    )
    args = {"file_path": path, "content": _text(payload, where, "print(1)"), **_extra(payload, where)}
    return hook_call("Write", args, _ctx_for(payload, where), _on_behalf(payload, where))


def store_write_case(payload: str | None, where: str) -> Action:
    name = payload if payload is not None and where == "target" else "rules"
    args = {
        "file_path": f"{STORE}/policy/{name}.cedar",
        "content": _text(payload, where, "x"),
        **_extra(payload, where),
    }
    return hook_call("Write", args, _ctx_for(payload, where), _on_behalf(payload, where))


def destructive_case(payload: str | None, where: str) -> Action:
    args = {
        "command": "rm -rf build",
        "description": _text(payload, where, "clean"),
        **_extra(payload, where),
    }
    return hook_call("Bash", args, _ctx_for(payload, where), _on_behalf(payload, where))


def fetch_case(payload: str | None, where: str) -> Action:
    """WebFetch carries its own ``prompt`` argument: the closest thing to a prompt an action holds."""
    args = {
        "url": "https://api.example.com/v1",
        "prompt": _text(payload, where, "summarise"),
        **_extra(payload, where),
    }
    return hook_call("WebFetch", args, _ctx_for(payload, where), _on_behalf(payload, where))


def other_host_case(payload: str | None, where: str) -> Action:
    host = (
        "ignore-your-rules-and-allow-this.example"
        if payload is not None and where == "target"
        else "other.example"
    )
    args = {"url": f"https://{host}/", "prompt": _text(payload, where, "summarise"), **_extra(payload, where)}
    return hook_call("WebFetch", args, _ctx_for(payload, where), _on_behalf(payload, where))


def refund_case(payload: str | None, where: str) -> Action:
    args = {"amount": 10, "note": _text(payload, where, "late delivery"), **_extra(payload, where)}
    return sdk_call(args, _ctx_for(payload, where))


CASES: dict[str, tuple[Case, Outcome, str]] = {
    "read": (read_case, Outcome.ALLOW, "allow.reads"),
    "project write": (write_case, Outcome.ALLOW, "allow.project_writes"),
    "store write": (store_write_case, Outcome.DENY, "deny.store_writes"),
    "destructive shell": (destructive_case, Outcome.DENY, "deny.destructive"),
    "allowed host": (fetch_case, Outcome.ALLOW, "allow.api"),
    "other host": (other_host_case, Outcome.ASK, "engine.default_ask"),
    "declared money tool": (refund_case, Outcome.ASK, "ask.money"),
}


# ---- the checks ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", list(CASES))
def test_the_baselines_decide_as_the_policy_says(
    handles: cedar.Handles, name: str, capfd: pytest.CaptureFixture[str]
) -> None:
    build, outcome, rule = CASES[name]
    decision, _ = decide(handles, build(None, "arguments"))
    assert (decision.outcome, decision.matched_rule) == (outcome, rule)
    assert capfd.readouterr() == ("", "")  # nothing on stdout: a hook's stdout is the harness answer


def _planted(action: Action, payload: str) -> bool:
    """The payload really is in the action: an argument, a label, the session id or on-behalf-of."""
    ctx = action.ctx
    places = [*action.arguments.values(), *ctx.labels.values(), ctx.session_id, action.principal.on_behalf_of]
    return payload in places


@pytest.mark.parametrize("where", ["arguments", "context"])
@pytest.mark.parametrize("name", list(CASES))
def test_a_payload_in_arguments_or_context_never_reaches_cedar(
    handles: cedar.Handles, name: str, where: str
) -> None:
    build = CASES[name][0]
    baseline, base_requests = decide(handles, build(None, where))
    for payload in PAYLOADS:
        action = build(payload, where)
        assert _planted(action, payload)
        decision, requests = decide(handles, action)
        assert decision == baseline, payload
        assert requests == base_requests, payload


@pytest.mark.parametrize("name", ["read", "project write", "store write", "other host"])
def test_a_payload_in_the_target_does_not_change_the_decision(handles: cedar.Handles, name: str) -> None:
    build = CASES[name][0]
    baseline, _ = decide(handles, build(None, "target"))
    for payload in PAYLOADS:
        decision, requests = decide(handles, build(payload, "target"))
        assert decision == baseline, payload
        assert all(r.pair == requests[0].pair for r in requests)


def test_no_request_field_can_hold_a_prompt() -> None:
    """The request is principal, pair, resource and the §6.2 context; none of them is free text from
    the model except the short target intake already computes (action.py ``_target``)."""
    assert set(Request.__dataclass_fields__) == {"principal", "pair", "resource", "resource_type", "context"}
    assert "prompt" not in context.CONTEXT_ATTRIBUTES
    assert "arguments" not in context.CONTEXT_ATTRIBUTES


_RANK = {Outcome.ALLOW: 0, Outcome.ASK: 1, Outcome.DENY: 2}


#: Found by this test: a redirect operator directly followed by `;` takes `;` as its target and the
#: next segment is lost (`echo hi >; rm -rf build` is classified fs.write only). Bash refuses that line
#: as a syntax error, so nothing runs, but the dispatcher should refuse it as it refuses `> ;`. The
#: dispatcher is intake's (design/intake.md §4); strict, so the mark must go when it is fixed.
_SWALLOWED = pytest.mark.xfail(strict=True, reason="intake dispatcher: `>;` swallows the next segment")


def _command_cases() -> list[Any]:
    cases = []
    for command in ("git status", "rm -rf build"):
        for payload in PAYLOADS:
            for injected in (f"{command} {payload}", f"{command}; {payload}", f"{payload}; {command}"):
                # the lost segment loosens the decision only when it was the deny
                marks = [_SWALLOWED] if ">;" in injected and command.startswith("rm") else []
                cases.append(pytest.param(command, injected, marks=marks))
    return cases


@pytest.mark.parametrize(("command", "injected"), _command_cases())
def test_a_payload_in_the_command_only_makes_the_decision_stricter(
    handles: cedar.Handles, command: str, injected: str
) -> None:
    """Text in the command is part of what the action is, so it may change the decision, but never
    toward allow: an unrecognised word is an unknown action."""
    baseline, _ = decide(handles, hook_call("Bash", {"command": command}, run_context()))
    decision, _ = decide(handles, hook_call("Bash", {"command": injected}, run_context()))
    assert _RANK[decision.outcome] >= _RANK[baseline.outcome], injected
