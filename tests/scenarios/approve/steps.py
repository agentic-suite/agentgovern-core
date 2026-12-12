"""The step vocabulary of the scenario catalogue (design/approve-ops.md §4.4).

Each step names one thing a person, agent, producer or clock does. :data:`SPECS` says which parameters every
``do`` takes, and :func:`validate_step` refuses a step it does not know or a key it does not expect, so a
typo in a scenario file fails the file instead of passing quietly. :data:`STEPS` maps each ``do`` to the
function that plays it against the :class:`~tests.scenarios.approve.runner.World`: the real approval stage
(real intake, store, answer pipeline, consume, scheduler and bus) behind a fake person on a ``FakeClock``.

A scenario author never writes Python. A case this vocabulary cannot express is a new step: add it to the
table in the design and here, in the same change.

What a step reports is a :class:`StepResult`. The step's ``expect`` table is checked against it as the step
runs (:data:`EXPECT_KEYS`). A step that cannot be built without a product change raises :class:`MissingSeam`,
which names the seam.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import random
import select
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast
from unittest import mock

from agentgovern import cli as cli_module
from agentgovern.action import Action, Principal, Producer, RawCall, Resource, keyed_args_digest, normalize
from agentgovern.approve import lifecycle
from agentgovern.approve.answer import REJECTED_TYPE
from agentgovern.approve.bus import JOB_KINDS, JobKind, new_job
from agentgovern.approve.card import TextOptions, format_text, render
from agentgovern.approve.channels.terminal import KEY_PROMPT
from agentgovern.approve.claims import uniform_refusal
from agentgovern.approve.contract import ApprovalRecord, State
from agentgovern.approve.escalation import shows_exact_time_left
from agentgovern.approve.frames import FrameBad, FrameRefused
from agentgovern.approve.guard import confirmation_phrase, needs_typed_confirmation
from agentgovern.context import RunContext, new_ulid
from agentgovern.decide.shadow import lets_through
from agentgovern.decision import Criticality, Decision, Outcome
from agentgovern.errors import AgentgovernError
from agentgovern.intake.claude_code.adapter import ADAPTER, tool_table
from agentgovern.intake.contract import ToolCall
from tests.scenarios.approve.verdict import ScenarioError

if TYPE_CHECKING:
    from tests.scenarios.approve.runner import Known, World

__all__ = [
    "EXPECT_KEYS",
    "SPECS",
    "STEPS",
    "MissingSeam",
    "SimulatedCrash",
    "Step",
    "StepFailure",
    "StepResult",
    "class_rule",
    "default_decision",
    "plan_classes",
    "validate_step",
]

#: The request id the ``lose-job`` step uses for a job whose request the store does not hold.
UNKNOWN_REQUEST: Final = "req_deadbeefdeadbeef"
#: How long a pseudo-terminal scenario waits for the next prompt before it fails.
PROMPT_TIMEOUT: Final = 30.0
_STATE_EDGE: Final = {
    "approved": "approve",
    "denied": "deny",
    "expired": "expire",
    "cancelled": "cancel",
    "flood_denied": "flood_deny",
    "pending": "reopen",
}


class StepFailure(AssertionError):  # noqa: N818 - a failed step is an assertion of the scenario, not an error
    """A step's ``expect`` did not hold, or the step could not run. The message names the step."""


class MissingSeam(StepFailure):
    """The step cannot be built without a product change. The message names the missing seam."""


class SimulatedCrash(BaseException):
    """The process died here (``crash`` at ``after-prepare``). It is a ``BaseException`` so that no
    ``except Exception`` of the code under test can turn a death into a handled failure."""


# ---------------------------------------------------------------------------- the table of steps


@dataclass(frozen=True)
class Spec:
    """What one ``do`` takes: its parameters with their types, the required ones and the allowed words."""

    params: Mapping[str, tuple[type, ...]]
    required: frozenset[str] = frozenset()
    choices: Mapping[str, frozenset[str]] = field(default_factory=dict)


_STR = (str,)
_NUM = (int, float)
_REFS = {"ref": _STR}


def _spec(
    params: Mapping[str, tuple[type, ...]],
    required: tuple[str, ...] = (),
    **choices: tuple[str, ...],
) -> Spec:
    return Spec(params, frozenset(required), {k: frozenset(v) for k, v in choices.items()})


SPECS: Final[Mapping[str, Spec]] = {
    "ask": _spec(
        {
            **_REFS,
            "tool": _STR,
            "args": (dict,),
            "session": _STR,
            "agent": _STR,
            "class": _STR,
            "decision": (dict,),
        },
        required=("ref",),
    ),
    "create": _spec({**_REFS, "request": (dict,), "arguments": (dict,)}, required=("ref",)),
    "hook": _spec({**_REFS, "fixture": _STR}, required=("ref", "fixture")),
    "open": _spec({**_REFS, "as": _STR, "channel": _STR, "claim": _STR, "tier": (int,)}, required=("ref",)),
    "answer": _spec(
        {
            **_REFS,
            "as": _STR,
            "value": _STR,
            "claim": _STR,
            "identity": _STR,
            "confirmation": _STR,
            "reason": _STR,
            "method": _STR,
            "arrival": (dict,),
            "extra": (dict,),
        },
        required=("ref",),
        identity=("match", "other"),
        confirmation=("right", "wrong", "none"),
        method=("POST", "GET"),
    ),
    "consume": _spec({**_REFS, "args": (dict, str), "tool": _STR, "session": _STR}, required=("ref",)),
    "cancel": _spec({**_REFS, "by": _STR}, required=("ref",), by=("producer", "run-end")),
    "advance": _spec({"seconds": _NUM}, required=("seconds",)),
    "jump": _spec({"seconds": _NUM}, required=("seconds",)),
    "drain": _spec({}),
    "restart": _spec({}),
    "crash": _spec({"at": _STR}, required=("at",), at=("after-decided", "after-prepare")),
    "flood": _spec(
        {"count": (int,), "within": _NUM, "source": _STR, "ref_prefix": _STR},
        required=("count", "within", "ref_prefix"),
        source=("agent", "session", "env"),
    ),
    "transition": _spec(
        {**_REFS, "to": _STR}, required=("ref", "to"), to=tuple(_STATE_EDGE) + tuple(_STATE_EDGE.values())
    ),
    "lose-job": _spec(
        {"kind": _STR, "cause": _STR},
        required=("cause",),
        kind=tuple(JOB_KINDS),
        cause=("unreadable", "overflow", "publish-failed", "request-unknown"),
    ),
    "config": _spec({"set": (dict,)}, required=("set",)),
    "render": _spec(
        {**_REFS, "channel": _STR, "env": (dict,)}, required=("ref",), channel=("terminal", "memory")
    ),
    "keys": _spec(
        {**_REFS, "as": _STR, "keys": (list, str), "tty": (bool,), "typeahead": _STR},
        required=("ref", "keys"),
    ),
    "pending": _spec({"as": _STR, "json": (bool,)}),
    "cli": _spec({"argv": (list,), "as": _STR, "tty": (bool,)}, required=("argv",)),
    "frame": _spec({"op": _STR, "body": (dict,), "as": _STR}, required=("op",)),
}

#: The keys of a step's ``expect`` and their types. ``admitted`` and ``throttled`` belong to ``flood``.
EXPECT_KEYS: Final[Mapping[str, tuple[type, ...]]] = {
    "accepted": (bool,),
    "allow": (bool,),
    "status": _STR,
    "reason_code": _STR,
    "cause": _STR,
    "told": _STR,
    "exit": (int,),
    "error": _STR,
    "admitted": (int,),
    "throttled": (int,),
}


@dataclass(frozen=True)
class Step:
    """One scripted step: what is done, its parameters, and what it must report."""

    do: str
    params: Mapping[str, Any]
    expect: Mapping[str, Any]
    index: int


def _type_ok(value: object, types: tuple[type, ...]) -> bool:
    if type(value) is bool:
        return bool in types
    return isinstance(value, types)


def validate_step(raw: object, index: int, where: str) -> Step:
    """Read one ``[[steps]]`` table. Refuses an unknown ``do``, an unknown key, a wrong type or a missing
    required key, each naming the step."""
    name = f"{where} step {index + 1}"
    if not isinstance(raw, dict) or not all(type(k) is str for k in raw):
        raise ScenarioError(f"{name} must be a table")
    do = raw.get("do")
    if type(do) is not str:
        raise ScenarioError(f"{name} needs `do`, one of: {', '.join(sorted(SPECS))}")
    spec = SPECS.get(do)
    if spec is None:
        raise ScenarioError(f"{name}: unknown step {do!r}; the steps are {', '.join(sorted(SPECS))}")
    params = {k: v for k, v in raw.items() if k not in ("do", "expect")}
    extra = sorted(set(params) - set(spec.params))
    if extra:
        raise ScenarioError(
            f"{name} ({do}): unknown key(s) {', '.join(repr(k) for k in extra)}; "
            f"{do} takes {', '.join(sorted(spec.params)) or 'no parameters'}"
        )
    missing = sorted(spec.required - set(params))
    if missing:
        raise ScenarioError(f"{name} ({do}): missing {', '.join(repr(k) for k in missing)}")
    for key, value in params.items():
        if not _type_ok(value, spec.params[key]):
            want = " or ".join(t.__name__ for t in spec.params[key])
            raise ScenarioError(f"{name} ({do}): `{key}` must be {want}, not {type(value).__name__}")
        allowed = spec.choices.get(key)
        if allowed is not None and value not in allowed:
            raise ScenarioError(f"{name} ({do}): `{key}` must be one of {', '.join(sorted(allowed))}")
    expect = raw.get("expect", {})
    if not isinstance(expect, dict):
        raise ScenarioError(f"{name} ({do}): `expect` must be a table")
    unknown = sorted(set(expect) - set(EXPECT_KEYS))
    if unknown:
        raise ScenarioError(
            f"{name} ({do}): unknown expect key(s) {', '.join(repr(k) for k in unknown)}; "
            f"the keys are {', '.join(EXPECT_KEYS)}"
        )
    for key, value in expect.items():
        if not _type_ok(value, EXPECT_KEYS[key]):
            raise ScenarioError(f"{name} ({do}): expect.{key} has the wrong type")
    return Step(do, params, dict(expect), index)


def class_rule(klass: str) -> str:
    """The rule id an ``ask`` ``class`` rides on: the owner's ``approval.mapping.rule`` sends it to ``klass``.

    The mapping is the most specific key, so the class is the one asked for whatever the reason code is.
    """
    return "scenario_class_" + klass.replace("-", "_")


def plan_classes(steps: Sequence[Step]) -> dict[str, str]:
    """``approval.mapping.rule``: the rule id of every distinct ``ask`` ``class`` and the class it names."""
    return {
        class_rule(str(step.params["class"])): str(step.params["class"])
        for step in steps
        if step.do == "ask" and "class" in step.params
    }


# ---------------------------------------------------------------------------- what a step reports


@dataclass
class StepResult:
    """What a step did, in the words of ``expect``. A field a step does not produce stays ``None``."""

    accepted: bool | None = None
    allow: bool | None = None
    status: str | None = None
    reason_code: str | None = None
    cause: str | None = None
    told: str | None = None
    exit: int | None = None
    error: str | None = None
    admitted: int | None = None
    throttled: int | None = None
    #: Text the step produced that a secret must never appear in (the canary reads it).
    outputs: list[str] = field(default_factory=list)


def check_expect(step: Step, result: StepResult) -> list[str]:
    """The ``expect`` keys that do not hold, as one line each."""
    problems: list[str] = []
    for key, want in step.expect.items():
        got = getattr(result, key)
        if got != want:
            problems.append(f"expect.{key}: expected {want!r}, got {got!r}")
    return problems


# ---------------------------------------------------------------------------- building actions


def _run_context(w: World, agent: str, session: str) -> RunContext:
    n = w.agent_index(agent)
    ctx: RunContext = RunContext.model_validate(
        {
            "run_id": new_ulid(1_700_000_000_000 + n, random.Random(n)),  # noqa: S311 - deterministic
            "session_id": session,
            "agent_id": agent,
            "harness": {"name": "claude_code", "version": "1.2.3"},
            "project": "/work/p",
        }
    )
    return ctx


def _ask_action(  # noqa: PLR0913 - the parts of one call
    w: World, *, tool: str, args: Mapping[str, Any], session: str, agent: str, call: str
) -> tuple[Action, RunContext]:
    ctx = _run_context(w, agent, session)
    with keyed_args_digest(w.key):
        made = normalize(
            RawCall(
                source="hook",
                tool=tool,
                arguments=dict(args),
                id=call,
                principal=Principal(agent_id=agent),
                ctx=ctx,
                producer=Producer(kind="hook", name="claude", version="1"),
                harness_table=tool_table(),
            )
        )
    return made, ctx


def _ask_builder(
    w: World, *, tool: str, args: Mapping[str, Any], session: str, agent: str
) -> Callable[[str | None, Mapping[str, Any] | None, str | None], tuple[Action, RunContext, dict[str, Any]]]:
    base_args = dict(args)

    def build(
        new_tool: str | None, changes: Mapping[str, Any] | None, new_session: str | None
    ) -> tuple[Action, RunContext, dict[str, Any]]:
        used = {**base_args, **(changes or {})}
        action, ctx = _ask_action(
            w,
            tool=new_tool or tool,
            args=used,
            session=new_session or session,
            agent=agent,
            call=f"call-{w.next_call()}",
        )
        return action, ctx, used

    return build


def _decision(table: Mapping[str, Any]) -> Decision:
    allowed = {"reason_code", "criticality", "matched_rule", "shadow"}
    extra = sorted(set(table) - allowed)
    if extra:
        raise ScenarioError(f"ask.decision has unknown key(s) {extra}; the keys are {sorted(allowed)}")
    return Decision(
        outcome=Outcome.ASK,
        reason_code=str(table.get("reason_code", "human_gate_required")),
        criticality=Criticality(str(table.get("criticality", "high"))),
        explanation="A human gate.",
        matched_rule=table.get("matched_rule"),
        shadow=bool(table.get("shadow", False)),
    )


def default_decision() -> Decision:
    """The ``ask`` the decision stage returns when a scenario says nothing about it."""
    return _decision({})


def _error_of(err: BaseException) -> str:
    if isinstance(err, AgentgovernError):
        return err.reason
    if isinstance(err, FrameRefused):
        return err.reason
    if isinstance(err, FrameBad):
        return "socket_protocol_error"
    return type(err).__name__


def _rejections_since(w: World, mark: int) -> list[dict[str, Any]]:
    return [r for r in w.records()[mark:] if r["type"] == REJECTED_TYPE]


# ---------------------------------------------------------------------------- ask, create, hook


def do_ask(w: World, p: Mapping[str, Any]) -> StepResult:
    ref = str(p["ref"])
    table = dict(p.get("decision", {}))
    if "class" in p:
        if "matched_rule" in table:
            raise ScenarioError("ask: give `class` or `decision.matched_rule`, not both")
        table["matched_rule"] = class_rule(str(p["class"]))
    tool = str(p.get("tool", "Bash"))
    session = str(p.get("session", "s1"))
    agent = str(p.get("agent", "agent-a"))
    args = dict(p.get("args", {"command": "rm -rf build"}))
    decision = _decision(table)
    builder = _ask_builder(w, tool=tool, args=args, session=session, agent=agent)
    action, ctx, _ = builder(None, None, None)
    if lets_through(decision):  # a shadow ask runs, so it raises nothing (IN-60)
        return StepResult(accepted=False, allow=True, status="shadow", reason_code=decision.reason_code)
    try:
        with w.intake_spies() as seen:
            record, answered = w.intake.ask_decided(action, ctx, decision)
    except AgentgovernError as err:
        return StepResult(accepted=False, error=err.reason)
    w.bind(ref, record, builder, receipts=seen.receipts_for(record))
    return StepResult(
        accepted=record.state is State.PENDING,
        allow=answered.outcome is Outcome.ALLOW,
        status=record.state.value,
        reason_code=answered.reason_code,
    )


def _base_request(w: World, arguments: Mapping[str, Any]) -> dict[str, Any]:
    """A valid ``approval-request/1.0`` over the clock of the scenario: ``good_request`` without an identity
    (the daemon computes it from the arguments, design §6.2), expiring in the class default."""
    from tests.approve.support import good_request  # noqa: PLC0415 - next to its only use

    expires = (w.clock.now() + timedelta(seconds=300)).isoformat()
    base = good_request(arguments=dict(arguments), expires_at=expires)
    base.pop("action_identity", None)
    return base


def _overlay(body: dict[str, Any], over: Mapping[str, Any]) -> dict[str, Any]:
    """``over`` laid over ``body``; ``ctx`` is merged key by key, as the poisoned corpus does."""
    merged = dict(body)
    for key, value in over.items():
        if key == "ctx" and isinstance(value, Mapping):
            merged["ctx"] = {**body["ctx"], **value}
        else:
            merged[key] = value
    return merged


def _create_payload(body: dict[str, Any]) -> dict[str, Any]:
    """The ``create`` op: the request, and the call's own ``arguments`` (inside the request and beside it, as
    design §6.2 does not say which). The daemon computes the keyed digest and the identity from them. One
    place, so a change of frame shape is one line."""
    return {"request": body, "arguments": body.get("arguments", {})}


def do_create(w: World, p: Mapping[str, Any]) -> StepResult:
    ref = str(p["ref"])
    base = _base_request(w, p.get("arguments", {"sql": "drop table t"}))
    body = _overlay(base, p.get("request", {}))
    if w.corpus is not None:
        body = _overlay(body, w.corpus.request)
    mark = len(w.records())
    with w.intake_spies() as seen:
        reply = w.call_service("create", _create_payload(body), w.owner.name)
    if reply.get("ok") is not True:
        error = reply.get("error", {})
        out = StepResult(accepted=False, error=error.get("reason"), cause=_cause(w, mark))
        out.outputs.append(str(error.get("message", "")))
        w.refusal = str(error.get("message", ""))
        return out
    payload = reply["payload"]
    record = w.store.read(payload["request_id"])
    if record is None:
        raise StepFailure("create said ok and the store holds no such request")
    w.bind(ref, record, _create_builder(w, record, body["arguments"]), receipts=seen.receipts_for(record))
    return StepResult(accepted=True, status=record.state.value)


def _create_builder(
    w: World, record: ApprovalRecord, arguments: Mapping[str, Any]
) -> Callable[[str | None, Mapping[str, Any] | None, str | None], tuple[Action, RunContext, dict[str, Any]]]:
    """The call a producer's request describes, as the enforcer would meet it (same fields as
    :func:`~agentgovern.approve.lifecycle.request_action`, under the store's keyed digest, design §6.2)."""
    base_args = dict(arguments)

    def build(
        tool: str | None, changes: Mapping[str, Any] | None, session: str | None
    ) -> tuple[Action, RunContext, dict[str, Any]]:
        used = {**base_args, **(changes or {})}
        ctx = record.ctx if session is None else record.ctx.model_copy(update={"session_id": session})
        with keyed_args_digest(w.key):
            action = Action.build(
                id="producer-request",
                principal=Principal(agent_id=ctx.agent_id),
                action=record.action,
                resource=Resource(
                    tool=tool or record.tool,
                    server=record.server,
                    target=record.blast_radius.resource,
                    environment=record.environment,
                    data_class=record.data_class,
                ),
                arguments=used,
                ctx=ctx,
                producer=record.requested_by,
            )
        return action, ctx, used

    return build


def _find_fixture(w: World, name: str) -> Path:
    path = w.repo / name
    if not path.is_file() or not name.endswith(".input.json"):
        raise ScenarioError(f"hook.fixture {name!r} must be a repo-relative path to a *.input.json file")
    return path


def _hook_builder(
    w: World, path: Path
) -> Callable[[str | None, Mapping[str, Any] | None, str | None], tuple[Action, RunContext, dict[str, Any]]]:
    def build(
        tool: str | None, changes: Mapping[str, Any] | None, session: str | None
    ) -> tuple[Action, RunContext, dict[str, Any]]:
        doc: dict[str, Any] = json.loads(path.read_bytes())
        if tool is not None:
            doc["tool_name"] = tool
        doc["tool_input"] = {**doc.get("tool_input", {}), **(changes or {})}
        ctx = _HOOK_CTX if session is None else _HOOK_CTX.model_copy(update={"session_id": session})
        with keyed_args_digest(w.key):
            inbound = ADAPTER.classify(json.dumps(doc).encode(), ctx)
        if not isinstance(inbound, ToolCall):
            raise ScenarioError(f"the fixture {path.name} is not a tool call")
        return inbound.action, ctx, dict(inbound.action.arguments)

    return build


_HOOK_CTX: Final = RunContext.model_validate(
    {
        "run_id": "01ARZ3NDEKTSV4RRFFQ69G5FAV",
        "session_id": "00000000-0000-4000-8000-000000000001",
        "agent_id": "agent-1",
        "project": "/home/user/project",
        "harness": {"name": "claude_code", "version": "2.1.337"},
    }
)


def do_hook(w: World, p: Mapping[str, Any]) -> StepResult:
    ref = str(p["ref"])
    builder = _hook_builder(w, _find_fixture(w, str(p["fixture"])))
    action, ctx, _ = builder(None, None, None)
    decision = _decision({})
    try:
        with w.intake_spies() as seen:
            raised = w.intake.raise_request(action, ctx, decision)
    except AgentgovernError as err:
        return StepResult(accepted=False, error=err.reason)
    w.bind(ref, raised.record, builder, receipts=seen.receipts_for(raised.record))
    allowed = raised.decision.outcome is Outcome.ALLOW
    if allowed:
        w.note_allow(raised.request_id, action)
    return StepResult(
        accepted=raised.kind == "raised",
        allow=allowed,
        status=raised.record.state.value,
        reason_code=raised.decision.reason_code,
    )


# ---------------------------------------------------------------------------- open, answer, consume, cancel


def _cause(w: World, mark: int) -> str | None:
    found = _rejections_since(w, mark)
    return None if not found else str(found[-1]["payload"].get("cause"))


def do_open(w: World, p: Mapping[str, Any]) -> StepResult:
    ref = str(p["ref"])
    known = w.known_of(ref)
    name = str(p.get("as", w.owner.name))
    channel = str(p.get("channel", "terminal"))
    claim = str(p.get("claim", ref))
    mark = len(w.records())
    if channel == "terminal" and "tier" not in p:
        reply = w.call_service("open", {"request_id": known.request_id}, name)
        if reply.get("ok") is not True:
            error = reply.get("error", {})
            return StepResult(accepted=False, error=error.get("reason"), cause=_cause(w, mark))
        w.keep_claim(claim, ref, str(reply["payload"]["claim"]))
        return StepResult(accepted=True, status="opened")
    record = w.store.read(known.request_id)
    if record is None:
        raise StepFailure(f"open: {ref} is not in the store")
    issued = w.store.issue_claim(known.request_id, channel, int(p.get("tier", record.tier)))
    w.keep_claim(claim, ref, issued.wire())
    return StepResult(accepted=True, status="opened")


def _answer_body(w: World, p: Mapping[str, Any], known: Known, record: ApprovalRecord) -> object:
    value = str(p.get("value", "approve"))
    wire = _claim_wire(w, p, known)
    identity = "sha256:" + "cd" * 32 if p.get("identity", "match") == "other" else record.action_identity
    if p.get("method", "POST") == "GET":
        return f"http://127.0.0.1/answer?request_id={record.request_id}&claim={wire or ''}&value={value}"
    body: dict[str, Any] = {
        "request_id": record.request_id,
        "action_identity": identity,
        "value": value,
    }
    if wire is not None:
        body["claim"] = wire
    confirmation = p.get("confirmation", "right" if value == "approve" else "none")
    phrase = confirmation_phrase(record)
    if confirmation == "right" and phrase is not None:
        body["confirmation"] = phrase
    elif confirmation == "wrong":
        body["confirmation"] = "yes"
    if "reason" in p:
        body["reason"] = str(p["reason"])
    elif value == "deny":
        body["reason"] = "not this one"
    body.update(p.get("extra", {}))
    return body


def _claim_wire(w: World, p: Mapping[str, Any], known: Known) -> str | None:
    named = p.get("claim")
    latest = w.latest_claim(known.ref)
    if named == "none":
        return None
    if named == "malformed":
        return "not-a-claim"
    if named == "unknown-id":
        return f"cl_ffffffffffff.{'0' * 32}"
    if named == "wrong-secret":
        if latest is None:
            raise ScenarioError(f"answer: wrong-secret needs an earlier `open` of {known.ref}")
        return f"{latest.claim_id}.{'0' * 32}"
    info = w.claims.get(str(named)) if named is not None else latest
    if info is None:
        what = f"no claim {named!r} was opened" if named else f"open {known.ref} first"
        raise ScenarioError(f"answer: {what}")
    return info.wire


def do_answer(w: World, p: Mapping[str, Any]) -> StepResult:
    known = w.known_of(str(p["ref"]))
    name = str(p.get("as", w.owner.name))
    record = w.store.read(known.request_id)
    if record is None:
        raise StepFailure(f"answer: {known.ref} is not in the store")
    arrival = w.arrival(name, p.get("arrival", {}))
    raw = _answer_body(w, p, known, record)
    mark = len(w.records())
    try:
        result = w.stage.answers.answer(raw, arrival)
    except SimulatedCrash:
        w.note_died()
        return StepResult(accepted=False, status="crashed")
    told = None
    if result.status == "rejected" and result.reason_code == "claim_invalid" and result.step is None:
        told = "uniform"
    elif result.status == "late" and result.winner is not None and result.decided_at is not None:
        told = "who-and-when"
    out = StepResult(
        accepted=result.accepted,
        status=result.status,
        reason_code=result.reason_code,
        cause=_cause(w, mark),
        told=told,
    )
    out.outputs += [repr(result), result.what, result.now, result.next_step]
    return out


def do_consume(w: World, p: Mapping[str, Any]) -> StepResult:
    known = w.known_of(str(p["ref"]))
    changes = p.get("args", "same")
    action, ctx, used = known.build(
        p.get("tool"), None if changes == "same" else dict(changes), p.get("session")
    )
    before = w.store.read(known.request_id)
    body = {
        "ctx": ctx.model_dump(mode="json"),
        "action": action.model_dump(mode="json"),
        "request_id": known.request_id,
        "arguments": used,
    }
    try:
        reply = w.frames.consume(body)
    except (AgentgovernError, FrameRefused, FrameBad, ValueError) as err:
        return StepResult(allow=False, error=_error_of(err))
    allowed = reply["outcome"] == "allow"
    if allowed:
        w.check_consume(known.request_id, action, before)
    resolution = reply.get("resolution")
    return StepResult(
        allow=allowed,
        reason_code=reply["reason_code"],
        status=None if resolution is None else resolution["status"],
    )


def do_cancel(w: World, p: Mapping[str, Any]) -> StepResult:
    known = w.known_of(str(p["ref"]))
    before = w.store.read(known.request_id)
    if before is None:
        raise StepFailure(f"cancel: {known.ref} is not in the store")
    if p.get("by", "producer") == "run-end":
        w.intake.cancel_run(before.ctx.run_id)
    else:
        try:
            w.frames.cancel({"request_id": before.request_id, "run_id": before.ctx.run_id})
        except (FrameRefused, FrameBad) as err:
            return StepResult(accepted=False, error=_error_of(err))
    after = w.store.read(known.request_id)
    cancelled = before.state is State.PENDING and after is not None and after.state is State.CANCELLED
    return StepResult(accepted=cancelled, status=None if after is None else after.state.value)


# ---------------------------------------------------------------------------- the clock and the process


def do_advance(w: World, p: Mapping[str, Any]) -> StepResult:
    w.clock.advance(float(p["seconds"]))
    w.stage.scheduler.tick()
    w.stage.consumer.drain()
    return StepResult()


def do_jump(w: World, p: Mapping[str, Any]) -> StepResult:
    w.clock.jump_wall(timedelta(seconds=float(p["seconds"])))
    return StepResult()


def do_drain(w: World, p: Mapping[str, Any]) -> StepResult:
    del p
    w.stage.consumer.drain()
    return StepResult()


def do_restart(w: World, p: Mapping[str, Any]) -> StepResult:
    del p
    w.restart()
    return StepResult()


def do_crash(w: World, p: Mapping[str, Any]) -> StepResult:
    w.arm_crash(str(p["at"]))
    return StepResult()


# ---------------------------------------------------------------------------- flood, transition, lose-job


def do_flood(w: World, p: Mapping[str, Any]) -> StepResult:
    count, within = int(p["count"]), float(p["within"])
    prefix, source = str(p["ref_prefix"]), str(p.get("source", "agent"))
    step_s = within / count
    admitted = throttled = 0
    for i in range(1, count + 1):
        agent = "agent-a" if source == "agent" else f"agent-flood-{i}"
        session = "s1" if source == "session" else f"s-flood-{i}"
        builder = _ask_builder(
            w, tool="Bash", args={"command": f"rm -rf build-{prefix}{i}"}, session=session, agent=agent
        )
        action, ctx, _ = builder(None, None, None)
        try:
            record, _answered = w.intake.ask_decided(action, ctx, _decision({}))
        except AgentgovernError as err:
            return StepResult(accepted=False, error=err.reason, admitted=admitted, throttled=throttled)
        w.bind(f"{prefix}{i}", record, builder, receipts=())
        if record.state is State.FLOOD_DENIED:
            throttled += 1
        elif record.state is State.PENDING:
            admitted += 1
        w.clock.advance(step_s)
    return StepResult(
        accepted=admitted > 0,
        reason_code="flood_throttled" if throttled else None,
        admitted=admitted,
        throttled=throttled,
    )


def do_config(w: World, p: Mapping[str, Any]) -> StepResult:
    w.edit_config(dict(p["set"]))
    return StepResult(accepted=True)


def do_transition(w: World, p: Mapping[str, Any]) -> StepResult:
    known = w.known_of(str(p["ref"]))
    target = str(p["to"])
    edge = _STATE_EDGE.get(target, target)
    won = lifecycle.transition(w.store, known.request_id, edge, caller="scenario")
    after = w.store.read(known.request_id)
    return StepResult(accepted=won, status=None if after is None else after.state.value)


def do_lose_job(w: World, p: Mapping[str, Any]) -> StepResult:
    kind, cause = str(p.get("kind", "deliver")), str(p["cause"])
    last = next(reversed(w.known.values()), None)
    rid = last.request_id if last is not None else UNKNOWN_REQUEST
    if cause == "publish-failed":
        w.arm_publish_failure()  # the spool's next write fails once: the bus reports the loss itself
        return StepResult()
    job_kind = cast("JobKind", kind)
    if cause == "overflow":
        bus = w.stage.bus
        state = vars(bus)
        if "_capacity" not in state:
            raise MissingSeam("lose-job overflow needs the in-process bus (its capacity), not the spool")
        capacity = state["_capacity"]
        state["_capacity"] = 0
        try:
            bus.publish(new_job(w.clock, kind=job_kind, request_id=rid, tier=1, channel="terminal"))
        finally:
            state["_capacity"] = capacity
        return StepResult()
    if cause == "request-unknown":
        job = new_job(w.clock, kind=job_kind, request_id=UNKNOWN_REQUEST, tier=1, channel="terminal")
        w.stage.bus.publish(job)
        w.stage.consumer.drain()
        return StepResult()
    jobs = w.store_dir / "spool" / "jobs"  # unreadable: a torn job file in the spool
    if not jobs.is_dir():
        raise MissingSeam("lose-job unreadable needs the spool bus (`bus.driver = spool`)")
    (jobs / f"01JLOST.{kind}.{rid}.job").write_bytes(b"{torn")
    w.stage.consumer.drain()
    return StepResult()


# ---------------------------------------------------------------------------- render


def do_render(w: World, p: Mapping[str, Any]) -> StepResult:
    known = w.known_of(str(p["ref"]))
    record = w.store.read(known.request_id)
    if record is None:
        raise StepFailure(f"render: {known.ref} is not in the store")
    channel = str(p.get("channel", "terminal"))
    klass = w.routing.classes.get(record.class_)
    exact = klass is not None and shows_exact_time_left(record, klass.tiers)
    terminal = channel == "terminal"
    card = render(
        record,
        now=w.store.now(),
        can_answer=terminal,
        typed_confirmation=terminal and needs_typed_confirmation(record),
        exact_time_left=exact,
    )
    options = TextOptions.resolve(env=dict(p.get("env", {})), isatty=terminal, encoding=None)
    text = format_text(card, options)
    w.keep_card(text)
    return StepResult(accepted=True, status=record.state.value)


# ---------------------------------------------------------------------------- the command line


_SOCKET_COMMANDS: Final = frozenset({"pending", "approve", "deny"})


def _run_cli(w: World, argv: Sequence[str], name: str, *, tty: bool = False) -> StepResult:
    """One ``agentgovern`` command in process, against the scenario's own store and, for the commands that
    talk to the daemon, against the socket of the person ``name`` (the peer uid the daemon sees is theirs)."""
    args = [str(a) for a in argv]
    mark = len(w.records())
    env = {"AGENTGOVERN_HOME": str(w.store_dir)}
    socket_command = bool(args) and args[0] in _SOCKET_COMMANDS
    if socket_command:
        env["XDG_RUNTIME_DIR"] = str(w.runtime(name))
    seen: list[str] = []
    real_report = cli_module._report
    real_not_built = cli_module._not_built

    def report(err: AgentgovernError, parsed: Any, cause: Exception | None = None) -> int:
        seen.append(err.reason)
        return real_report(err, parsed, cause)

    def not_built(cmd: Any) -> int:
        seen.append("command_not_available")
        return real_not_built(cmd)

    out, err_io = (_SaysTty() if tty else io.StringIO()), io.StringIO()
    patches: list[Any] = [
        mock.patch.dict(os.environ, env),
        mock.patch.object(cli_module, "_report", report),
        mock.patch.object(cli_module, "_not_built", not_built),
    ]
    caller = w.principal(name).uid
    if caller != w.owner.uid:  # the command runs as that person: it checks the store's owner as them first
        patches.append(mock.patch("os.getuid", return_value=caller))
    with contextlib.ExitStack() as stack:
        for patch in patches:
            stack.enter_context(patch)
        stack.enter_context(contextlib.redirect_stdout(out))
        if tty:
            stack.enter_context(mock.patch.object(sys, "stdin", _SaysTty()))
        stack.enter_context(contextlib.redirect_stderr(err_io))
        try:
            code = cli_module.main(args)
        except SystemExit as stop:  # argparse's own exit (2 for a usage error)
            code = stop.code if isinstance(stop.code, int) else (0 if stop.code is None else 1)
    result = StepResult(
        accepted=code == 0, exit=code, error=seen[-1] if seen else None, cause=_cause(w, mark)
    )
    result.outputs += [out.getvalue(), err_io.getvalue()]
    return result


class _SaysTty(io.StringIO):
    """A stream that reports itself as a terminal. Nothing is typed into it: a ``cli`` step with
    ``tty = true`` proves what a command does before it reads a key (a usage error, a refused store, a
    refused flag). A command that does read a key gets end of input. Use ``keys`` to drive a real terminal."""

    def isatty(self) -> bool:
        return True


def do_cli(w: World, p: Mapping[str, Any]) -> StepResult:
    return _run_cli(w, [str(a) for a in p["argv"]], str(p.get("as", w.owner.name)), tty=p.get("tty") is True)


def do_pending(w: World, p: Mapping[str, Any]) -> StepResult:
    argv = ["pending", "--json"] if p.get("json", False) else ["pending"]
    return _run_cli(w, argv, str(p.get("as", w.owner.name)))


_UNIFORM_MESSAGE: Final = uniform_refusal().message


def do_frame(w: World, p: Mapping[str, Any]) -> StepResult:
    mark = len(w.records())
    op = str(p["op"])
    reply = w.call_service(op, dict(p.get("body", {})), str(p.get("as", w.owner.name)))
    if reply.get("ok") is not True:
        error = reply.get("error", {})
        # the daemon's one body for a failure at step 1 or 2 (PRD 06 §4): same code, same text, every cause
        uniform = error.get("reason") == "claim_invalid" and error.get("message") == _UNIFORM_MESSAGE
        out = StepResult(
            accepted=False,
            error=error.get("reason"),
            cause=_cause(w, mark),
            told="uniform" if uniform else None,
        )
        out.outputs.append(str(error.get("message", "")))
        return out
    payload = reply.get("payload", {})
    if op == "open" and isinstance(payload, dict) and isinstance(payload.get("claim"), str):
        record = payload.get("record")
        rid = record.get("request_id") if isinstance(record, dict) else None
        ref = w.ref_of(str(rid)) if rid is not None else None
        # the claim goes to the client and is kept for `$claim(<ref>)`; it is never output of the step
        w.keep_claim(ref or "frame", ref or "frame", payload["claim"])
        return StepResult(accepted=True, status="opened", cause=_cause(w, mark))
    resolution = payload.get("resolution") if isinstance(payload, dict) else None
    shown = resolution if isinstance(resolution, dict) else {}
    return StepResult(
        accepted=True,
        status=shown.get("status"),
        reason_code=shown.get("reason_code"),
        cause=_cause(w, mark),
    )


# ---------------------------------------------------------------------------- keys, on a pseudo-terminal


class _Child:
    """A child process on a pseudo-terminal (or on pipes): send keys, wait for the next prompt."""

    def __init__(self, argv: list[str], env: dict[str, str]) -> None:
        import pty  # noqa: PLC0415 - POSIX only

        self.master, slave = pty.openpty()
        self.proc = subprocess.Popen(
            argv, stdin=slave, stdout=slave, stderr=slave, env=env, start_new_session=True, close_fds=True
        )
        os.close(slave)
        self.seen = ""
        self.since = ""

    def _read(self, wait: float) -> bool:
        """Read what is there; False when the child's side is closed."""
        if not select.select([self.master], [], [], wait)[0]:
            return True
        try:
            chunk = os.read(self.master, 4096)
        except OSError:
            return False
        if not chunk:
            return False
        text = chunk.decode("utf-8", "replace")
        self.seen += text
        self.since += text
        return True

    def wait_prompt(self, timeout: float) -> bool:
        """True when a prompt (text ending ``> ``) is showing; False when the child ended or time ran out."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.since.endswith("> "):
                return True
            if not self._read(0.1) and not self.since.endswith("> "):
                return False
        return False

    def send(self, text: str) -> None:
        self.since = ""
        os.write(self.master, text.encode())

    def finish(self, grace: float) -> int:
        end = time.monotonic() + grace
        while self.proc.poll() is None and time.monotonic() < end:
            self._read(0.1)
        if self.proc.poll() is None:
            self.proc.kill()
        code = self.proc.wait(timeout=10)
        while self._read(0.05):
            pass
        with contextlib.suppress(OSError):
            os.close(self.master)
        return code


def _typed(key: str, shown: str) -> str:
    """What to type at the prompt showing: one key where the terminal reads one key, else a line."""
    if shown.endswith(KEY_PROMPT) and len(key) == 1:
        return key
    return key if key.endswith("\n") else key + "\n"


def _printed_reason(stdout: str) -> str | None:
    """The reason code of the JSON document a command prints when it has no terminal, if it printed one."""
    try:
        doc = json.loads(stdout)
    except ValueError:
        return None
    reason = doc.get("reason_code") if isinstance(doc, dict) else None
    return reason if isinstance(reason, str) else None


def do_keys(w: World, p: Mapping[str, Any]) -> StepResult:
    known = w.known_of(str(p["ref"]))
    name = str(p.get("as", w.owner.name))
    sent = p["keys"]
    # A string is keystrokes, one per prompt ("?a" is `?`, then `a`); a list holds whole answers, such as a
    # typed confirmation, one per prompt.
    keys = list(sent) if isinstance(sent, str) else [str(k) for k in sent]
    tty = bool(p.get("tty", w.principal(name).tty))
    argv = [sys.executable, "-m", "agentgovern", "approve", known.request_id]
    env = {
        **os.environ,
        "AGENTGOVERN_HOME": str(w.store_dir),
        "XDG_RUNTIME_DIR": str(w.runtime(name)),
        "NO_COLOR": "1",
        "TERM": "dumb",
    }
    mark = len(w.records())
    if not tty:
        done = subprocess.run(
            argv,
            input="".join(k if k.endswith("\n") else k + "\n" for k in keys).encode(),
            capture_output=True,
            env=env,
            timeout=60,
            check=False,
        )
        shown = done.stdout.decode("utf-8", "replace") + done.stderr.decode("utf-8", "replace")
        code = done.returncode
        refused = _printed_reason(done.stdout.decode("utf-8", "replace"))
    else:
        child = _Child(argv, env)
        try:
            if "typeahead" in p:
                child.send(str(p["typeahead"]))
            for key in keys:
                if not child.wait_prompt(PROMPT_TIMEOUT):
                    break
                child.send(_typed(key, child.since))
            code = child.finish(5.0)
        finally:
            if child.proc.poll() is None:
                child.proc.kill()
        shown = child.seen
        refused = None
    after = w.store.read(known.request_id)
    out = StepResult(
        accepted=code == 0,
        exit=code,
        status=None if after is None else after.state.value,
        error=refused,
        cause=_cause(w, mark),
    )
    out.outputs.append(shown)
    return out


StepFn = Callable[["World", Mapping[str, Any]], StepResult]

STEPS: Final[Mapping[str, StepFn]] = {
    "ask": do_ask,
    "create": do_create,
    "hook": do_hook,
    "open": do_open,
    "answer": do_answer,
    "consume": do_consume,
    "cancel": do_cancel,
    "advance": do_advance,
    "jump": do_jump,
    "drain": do_drain,
    "restart": do_restart,
    "crash": do_crash,
    "flood": do_flood,
    "transition": do_transition,
    "lose-job": do_lose_job,
    "render": do_render,
    "keys": do_keys,
    "pending": do_pending,
    "cli": do_cli,
    "frame": do_frame,
    "config": do_config,
}
