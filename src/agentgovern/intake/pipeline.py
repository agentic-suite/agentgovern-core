"""The intake path: frame -> normalize -> redact -> limits -> decide -> record (2.3, IN-8, X-6).

One class, :class:`Pipeline`, shared by the daemon and library mode (design/intake.md §2, §7). It runs on
one thread, the ledger writer's. The path for each frame, in order:

1. validate the frame and look the adapter up;
2. ``adapter.classify`` gives a tool call, a lifecycle event or nothing the adapter understood;
3. the Action is normalized by the adapter; floats became ``Decimal(repr(f))`` first (Q29) and
   ``args_digest`` is keyed (Q23);
4. redaction (the one redactor), then limits (§5), then sampling (§22);
5. decide, through the one ``Decider`` seam, with every error a deny; an ``ask`` raises an approval request
   (6.2) and is answered as a deny until a human approves it, keeping the failure code when
   ``on_error = ask`` made it (decide Q18). With no approval stage the ask is a deny with
   ``human_approval_required`` and nothing is raised;
6. write the policy events the decision queued, then record through ``dedup.Intake`` (the append is
   durable before the reply);
7. reply.

Every guard-path error is a deny. A frame the adapter cannot classify, or that raises, writes one
``hook-error`` record. A ledger failure is a deny with ``audit_sink_error`` and nothing recorded.

**Policy events (design/decide.md §9.5, §10.4, §20).** The pipeline holds the ledger, so it writes what
the store's policy loader queues: ``policy-loaded``, ``policy-load-failed`` and ``policy-changed``. They
are system records (``ctx`` null), written oldest first before the decision record that used the policy,
never sampled out. Events the ledger could not take stay queued for the next record, so none is lost
or written twice; one it refuses for good (too large, not valid) is replaced by a ``recording-gap``
instead, so it cannot block every later decision. At start the loader is seeded with the last good
version this ledger holds, so a policy changed while nothing ran is a ``policy-changed`` on the first
decision. While that read fails every decision is refused ``audit_sink_error``; it is tried again
before the next decision, never between a decision and its record. A decision made in another process
(a library frame) first lets the loader catch up with the files, so the ledger explains the policy it
names; when the files changed again before the frame arrived, a ``recording-gap`` names that policy as
not recorded, so it is never left unexplained. The ``reload`` phase (``agentgovern reload``, SIGHUP)
reads the policy again whatever its fingerprint says and writes the events at once.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeGuard

from agentgovern.action import Action, keyed_args_digest
from agentgovern.approve.frames import ApprovalFrames, FrameBad, FrameRefused
from agentgovern.approve.intake import ApprovalIntake
from agentgovern.canonical import decimalize, sorted_json
from agentgovern.clock import TimeGuard
from agentgovern.config import Capture
from agentgovern.context import RunContext, new_ulid
from agentgovern.decide.engine import Decider, PolicySource, Settings
from agentgovern.decide.refusal import refusal_code
from agentgovern.decide.shadow import lets_through
from agentgovern.decision import Criticality, Decision, EnforcedBy, Outcome, PolicyRef, RecordPhase
from agentgovern.errors import REASON_CODES, AgentgovernError, ExitCode
from agentgovern.intake.contract import HookAdapter, Lifecycle, ToolCall, Unknown
from agentgovern.intake.limits import Limits, apply_limits
from agentgovern.intake.registry import AdapterRegistry
from agentgovern.intake.sampling import Candidate, Sampler
from agentgovern.intake.sessions import Closed, Origin, RunRecord, SessionTracker, SubagentClosed
from agentgovern.intake.usage import read_usage
from agentgovern.log import get_logger
from agentgovern.record.events.authz import Evidence, derive_authorization
from agentgovern.record.ledger.dedup import Intake, keyed_digest, local_key
from agentgovern.record.ledger.envelope import GAP_TYPE, ts_text
from agentgovern.record.ledger.writer import Ledger, NewRecord
from agentgovern.redact import DEFAULT, Redactor, placeholder_count
from agentgovern.registry import derive_agent_id, new_run_context

if TYPE_CHECKING:
    from agentgovern.decide.policy.load import PolicyLoader
    from agentgovern.record.events.definitions_decide import PolicyVersion
    from agentgovern.record.events.registry import EventPayload

__all__ = [
    "FALLBACK_TYPES",
    "RELOAD_PHASE",
    "Pipeline",
    "PolicyOpener",
    "Reply",
    "denied_by",
    "deny_decision",
    "last_policy_version",
    "unapproved",
]

_P = "agentgovern."
_log = get_logger("intake.pipeline")
T_DECISION = f"{_P}decision.evaluated.v1"
T_DENIED = f"{_P}denied.v1"
T_RESULT = f"{_P}tool.result.v1"
T_HOOK_ERROR = f"{_P}hook-error.v2"
T_USAGE = f"{_P}usage.v1"
T_SUMMARY = f"{_P}sampling-summary.v1"
T_POLICY_LOADED = f"{_P}policy-loaded.v1"
T_POLICY_CHANGED = f"{_P}policy-changed.v1"
T_POLICY_FAILED = f"{_P}policy-load-failed.v1"
#: ``recording-gap`` cause for a policy event the ledger refused for good and that was dropped.
POLICY_EVENT_REFUSED = "policy_event_refused"
#: ``recording-gap`` cause for a decision made in another process with a policy this ledger never
#: recorded a load of (the files changed again before its frame arrived).
POLICY_NOT_RECORDED = "policy_not_recorded"
_POLICY_GAPS = frozenset({POLICY_EVENT_REFUSED, POLICY_NOT_RECORDED})
#: Ledger refusals that the same record always gets again (decide §9.5).
_PERMANENT = frozenset({"record_too_large", "event_invalid", "event_type_unregistered"})

#: The socket phase that forces a policy reload (``agentgovern reload``, SIGHUP; design/decide.md §9.5).
RELOAD_PHASE = "reload"
#: Opens the policy source of the store the pipeline records for; ``None`` when the decider has none.
PolicyOpener = Callable[[], PolicySource | None]
#: Records read per step when the last policy version is looked up; the step doubles up to the cap.
_POLICY_SCAN = 256
_POLICY_SCAN_MAX = 65_536

#: Event types that may be keyed by content and time when the input has no span id (ledger §10, Q15).
FALLBACK_TYPES: tuple[str, ...] = tuple(
    f"{_P}{name}.v1"
    for name in (
        "session.started",
        "session.ended",
        "subagent.started",
        "subagent.stopped",
        "prompt.submitted",
        "harness-event",
        "sampling-summary",
        "usage",
        "run.started",
        "run.ended",
    )
)

#: The dedup step of the hook's static deny when the daemon already recorded an allow for the call.
_HOOK_STEP = "pre.hook"
_PRE_SURFACE = "PreToolUse"
_DENIED_SURFACE = "PermissionDenied"
_USAGE_SURFACES = frozenset({"Stop", "SubagentStop", "SessionEnd"})
_MODES = frozenset({"guard", "record"})
_PHASES = frozenset({"pre", "post", "event"})
_ABSENT = "absent"
_MAX_OFFSETS = 1024
#: Gate for content in a record (design §11): the privacy mode must allow it, and so must the flag.
_CONTENT_MODES = frozenset({"truncated", "full"})


@dataclass(frozen=True)
class Reply:
    """What the pipeline answers for one frame.

    ``recorded`` is False only when the ledger could not take the record (a retryable failure); every
    other outcome, including a recorded ``hook-error``, is ``True`` and must not be replayed.
    """

    ok: bool
    payload: dict[str, Any] = field(default_factory=dict)
    reason: str | None = None
    message: str | None = None
    recorded: bool = True


def deny_decision(reason: str, explanation: str) -> Decision:
    """A deny. Every error on the decide path ends here, never in an allow (R-1, I1)."""
    return Decision(
        outcome=Outcome.DENY, reason_code=reason, criticality=Criticality.HIGH, explanation=explanation
    )


def unapproved(decision: Decision) -> Decision:
    """An ``ask`` answered as a deny, with no approval request raised (intake Q2).

    The pipeline uses it when it has no approval stage, and when the stage failed: a call that cannot be
    asked about is denied, never allowed. The code is ``human_approval_required``, or the failure code when
    ``on_error = ask`` made the ask (decide Q18). The rule, policy, criticality and factors stay, so the
    record still names what asked.
    """
    base = decision.explanation.strip().rstrip(".")
    tail = "No approval can be asked yet, so it is denied."
    return decision.model_copy(
        update={
            "outcome": Outcome.DENY,
            "reason_code": refusal_code(decision),
            "explanation": f"{base}. {tail}" if base else tail,
        }
    )


def _runs(decision: Decision) -> bool:
    """The call may run: an allow, a redact, or a deny or ask that a shadow policy let through."""
    return decision.outcome in (Outcome.ALLOW, Outcome.REDACT) or lets_through(decision)


def denied_by(code: str) -> str:
    """Who denied (decide Q31): ``system`` when agentgovern failed closed, else ``policy``."""
    known = REASON_CODES.get(code)
    return "system" if known is not None and known.exit is ExitCode.FAIL_CLOSED else "policy"


@dataclass(frozen=True)
class _Frame:
    """One frame being taken: its fields, its adapter and whether it is a spool replay."""

    phase: str
    mode: str
    observed_at: int
    raw: dict[str, Any]
    adapter: HookAdapter
    recovered: bool
    #: What the hook printed when it spooled this frame (a static deny), or ``None``.
    hook_answer: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class _Ctx:
    ctx: RunContext
    opened: bool
    subagent: dict[str, str | None] | None


@dataclass(frozen=True)
class _Rec:
    """What one keyed record needs besides the body."""

    type: str
    step: str
    span_id: str | None = None
    cand: Candidate | None = None


_STAGE = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
#: Event types the library frames may write: the decision and tool markers, runs and steps.
_LIBRARY_TYPES = frozenset(
    {T_RESULT, f"{_P}tool.started.v1", f"{_P}run.started.v1", f"{_P}run.ended.v1", f"{_P}step.v1"}
)


class _FrameError(Exception):
    """The frame cannot be taken (malformed)."""


def _valid_ms(value: object) -> TypeGuard[int]:
    """A frame time: an int of milliseconds that fits a spool file name (13 digits)."""
    return type(value) is int and 0 <= value < 10**13


def _iso(ms: int) -> str:
    return ts_text(datetime.fromtimestamp(ms / 1000, tz=UTC))


def _opt(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _full(event_type: str) -> str:
    return event_type if event_type.startswith(_P) else f"{_P}{event_type}.v1"


def _subagent(known: dict[str, str | None] | None, raw: Mapping[str, Any]) -> dict[str, str | None] | None:
    """The subagent identity on a record: the type its run started with, else the input's ``agent_type``.

    intake §10 puts ``{id: agent_id, type: agent_type}`` on every record whose input carries ``agent_id``,
    also when the ``SubagentStart`` was missed. ``agent_type`` is the subagent's type, never the agent
    class (decide Q10).
    """
    if known is None or known.get("type") is not None:
        return known
    kind = raw.get("agent_type")
    return {**known, "type": kind} if isinstance(kind, str) and kind else known


def _origin(adapter: HookAdapter, raw: Mapping[str, Any]) -> Origin:
    harness = adapter.manifest.harness.value
    cwd = raw.get("cwd")
    project = cwd if isinstance(cwd, str) and cwd.startswith("/") else "/"
    return Origin(agent_id=derive_agent_id(harness, project, f"/{harness}"), harness=harness, project=project)


def last_policy_version(ledger: Ledger) -> PolicyVersion | None:
    """The last good policy version ``ledger`` records: a ``policy-loaded`` policy or a ``policy-changed``
    ``to`` (design/decide.md §10.4). Read backward from the tip, a doubling chunk at a time, so a recent
    load costs little; ``None`` when the ledger has none."""
    for lo, hi in _chunks(ledger):
        found: PolicyVersion | None = None
        for line in ledger.sink.read(lo, hi):
            if b'"agentgovern.policy-' not in line:  # most records are not policy events: no parse
                continue
            version = _policy_version(json.loads(line))
            if version is not None:
                found = version
        if found is not None:
            return found
    return None


def _chunks(ledger: Ledger) -> Iterator[tuple[int, int]]:
    """``(lo, hi)`` seq ranges from the tip back to 0, a step that doubles up to the cap."""
    tip = ledger.tip
    hi = -1 if tip is None else tip.seq
    step = _POLICY_SCAN
    while hi >= 0:
        lo = max(0, hi - step + 1)
        yield lo, hi
        hi, step = lo - 1, min(step * 2, _POLICY_SCAN_MAX)


def _ledger_explains(ledger: Ledger, digest: str) -> bool:
    """Whether a policy event or a policy ``recording-gap`` in ``ledger`` names the policy ``digest``.

    Read backward like :func:`last_policy_version`; only lines that hold the digest are parsed. Asked
    only for a decision made in another process whose policy this pipeline has not seen."""
    needle = digest.encode()
    for lo, hi in _chunks(ledger):
        for line in ledger.sink.read(lo, hi):
            if needle in line and _explained(json.loads(line)) == digest:
                return True
    return False


def _explained(record: Mapping[str, Any]) -> str | None:
    """The policy hash a record explains: a policy event's, or the one a policy gap names."""
    body = record.get("payload")
    if not isinstance(body, Mapping):
        return None
    kind = record.get("type")
    if kind == T_POLICY_FAILED:
        held: object = body.get("hash")
        return held if isinstance(held, str) else None
    if kind == GAP_TYPE:
        named = body.get("policy") if body.get("cause") in _POLICY_GAPS else None
        held = named.get("hash") if isinstance(named, Mapping) else None
        return held if isinstance(held, str) else None
    found = _policy_version(record)
    return None if found is None else found.hash


def _policy_version(record: Mapping[str, Any]) -> PolicyVersion | None:
    from agentgovern.record.events.definitions_decide import PolicyVersion  # noqa: PLC0415

    body = record.get("payload")
    if not isinstance(body, Mapping):
        return None
    kind = record.get("type")
    held = (
        body.get("policy")
        if kind == T_POLICY_LOADED
        else body.get("to")
        if kind == T_POLICY_CHANGED
        else None
    )
    if not isinstance(held, Mapping):
        return None
    version, digest = held.get("version"), held.get("hash")
    if isinstance(version, str) and isinstance(digest, str):
        return PolicyVersion(version=version, hash=digest)
    return None


def _new_record(event: EventPayload) -> NewRecord:
    return NewRecord(str(event.SCHEMA_ID), event.model_dump(mode="json"))


def _event_policy(event: EventPayload) -> dict[str, str] | None:
    """``{version, hash}`` of the policy a policy event is about, for the gap that stands in for it. A
    failed load's version is ``unavailable``, as in the ``PolicyRef`` its decisions carry (decide §10.1)."""
    body = event.model_dump(mode="json")
    kind = str(event.SCHEMA_ID)
    if kind == T_POLICY_FAILED:
        digest = body.get("hash")
        return {"version": "unavailable", "hash": digest} if isinstance(digest, str) else None
    found = _policy_version({"type": kind, "payload": body})
    return None if found is None else {"version": found.version, "hash": found.hash}


def _config_state(reader: Callable[[], Settings], loader: PolicyLoader) -> str:
    """Whether the config's ``[policy]`` and ``[vocabulary]`` are the settings the loader decides with:
    ``same``, ``changed`` (a restart applies them; reload reads policy files only in 0.1.0) or
    ``unreadable``. Compared by digest (the ``config`` pin, decide §10.2), never loaded into the engine.
    """
    from agentgovern.decide.policy.digest import config_digest  # noqa: PLC0415

    try:
        now = config_digest(reader())
    except Exception:  # an unreadable config cannot be compared, so it is not called the same
        return "unreadable"
    return "same" if now == config_digest(loader.settings) else "changed"


class Pipeline:
    """Normalize, redact, limit, decide and record one frame at a time. Not thread safe: one worker."""

    def __init__(  # noqa: PLR0913 - one keyword per collaborator, all injected
        self,
        *,
        ledger: Ledger,
        intake: Intake,
        adapters: AdapterRegistry,
        decider: Decider,
        tracker: SessionTracker,
        capture: Capture,
        guard: TimeGuard,
        redactor: Redactor = DEFAULT,
        home: Path | None = None,
        policy: PolicyOpener | None = None,
        config_settings: Callable[[], Settings] | None = None,
        approvals: ApprovalIntake | None = None,
        approvals_unavailable: bool = False,
    ) -> None:
        self._ledger = ledger
        self._intake = intake
        self._adapters = adapters
        self._decider = decider
        self._tracker = tracker
        self._capture = capture
        self._guard = guard
        self._redactor = redactor
        self._home = home
        self._limits = Limits.from_capture(capture)
        self._key = local_key(ledger)[0]
        self._sampler = (
            Sampler(self._key, capture.sample_per_10000) if capture.sample_per_10000 < 10_000 else None
        )
        self._offsets: dict[str, int] = {}
        self._policy = policy
        #: Reads the config's ``[policy]`` and ``[vocabulary]`` now (the daemon); reload compares them.
        self._config_settings = config_settings
        #: Raises an approval request for an ``ask`` (6.2). ``None``: every ask is only denied.
        self._approvals = approvals
        #: The stage was meant to open and could not (§19): an ask is ``approval_store_unavailable``, not the
        #: ``human_approval_required`` of a pipeline that has no stage by design.
        self._approvals_unavailable = approvals_unavailable
        self._frames = None if approvals is None else ApprovalFrames(approvals, self._policy_decision)
        self._loader: PolicyLoader | None = None
        self._policy_queue: list[EventPayload] = []
        #: Policy hashes this ledger is known to explain: the seed, and every policy event or policy gap
        #: written since. A hash not here is looked up in the ledger before a gap is written for it.
        self._explains: set[str] = set()
        self._policy_loader()  # seeded before the first decision can load (decide §10.4)

    # ------------------------------------------------------------------ entry

    def handle(self, phase: str, payload: object, *, recovered: bool = False) -> Reply:  # noqa: PLR0911 - one early answer per kind of frame
        """Take one frame body payload and answer it. Total: it never raises."""
        if phase == RELOAD_PHASE:
            return self.reload_policy()
        if isinstance(payload, Mapping) and "library" in payload:
            return self._library(payload["library"])
        if (
            phase == "event"
            and isinstance(payload, Mapping)
            and isinstance(payload.get("hook_error"), Mapping)
        ):
            return self._client_error(payload, recovered)
        try:
            f = self._parse(phase, payload, recovered)
        except _FrameError as bad:
            return self._reject(payload, "socket_protocol_error", str(bad))
        except AgentgovernError as err:
            return self._reject(payload, err.reason, err.message)
        try:
            return self._take(f)
        except Exception as exc:  # the decide path never raises: any failure is a deny
            return self._failed(f, exc)

    def deny_reply(self, phase: str, payload: object, reason: str, explanation: str) -> Reply:
        """The immediate deny a full queue answers (backpressure). Records nothing."""
        refused = Reply(False, reason=reason, message=explanation)
        try:
            f = self._parse(phase, payload, False)
        except (_FrameError, AgentgovernError):
            return refused
        if phase == "pre" and f.mode == "guard":
            return self._answer(f, deny_decision(reason, explanation), _PRE_SURFACE, None) or refused
        return refused

    # ------------------------------------------------------------------ parse

    def _parse(self, phase: str, payload: object, recovered: bool) -> _Frame:
        if phase not in _PHASES or not isinstance(payload, Mapping):
            raise _FrameError("the frame has no usable payload")
        name, mode, observed, raw = (payload.get(k) for k in ("adapter", "mode", "observed_at", "raw"))
        if not isinstance(name, str) or mode not in _MODES or not isinstance(raw, dict):
            raise _FrameError("the frame payload needs adapter, mode and raw")
        if not _valid_ms(observed):
            raise _FrameError("observed_at must be an integer in milliseconds")
        given = payload.get("hook_answer")
        answer = given if isinstance(given, Mapping) else None
        return _Frame(phase, str(mode), observed, raw, self._hook_adapter(name), recovered, answer)

    def _hook_adapter(self, name: str) -> HookAdapter:
        adapter = self._adapters.get(name)
        if adapter.manifest.kind != "hook":
            raise AgentgovernError(
                "adapter_invalid",
                what=f"Adapter {name!r} is not a hook adapter",
                now="The frame was refused",
                next_step="Send hook frames only to hook adapters",
            )
        return adapter  # type: ignore[return-value]

    # ------------------------------------------------------------------ the path

    def _take(self, f: _Frame) -> Reply:
        session_id = f.raw.get("session_id")
        if not isinstance(session_id, str) or not session_id:
            return self._hook_error(f, "classify", "no session_id")
        origin = _origin(f.adapter, f.raw)
        agent = f.raw.get("agent_id")
        subagent_id = agent if isinstance(agent, str) and agent else None
        known = self._tracker.current_run(session_id)
        provisional = known.context if known is not None else self._provisional(origin, session_id)
        try:
            with keyed_args_digest(self._key):
                inbound = f.adapter.classify(sorted_json(f.raw).encode("utf-8"), provisional)
        except Exception as exc:
            return self._hook_error(f, "classify", f"adapter raised {type(exc).__name__}")
        if isinstance(inbound, Lifecycle):
            return self._lifecycle(f, inbound, origin, subagent_id)
        if not isinstance(inbound, ToolCall):
            reason = inbound.reason[:200] if isinstance(inbound, Unknown) else "unknown inbound type"
            return self._hook_error(f, "classify", reason, getattr(inbound, "surface", None))
        observed = self._tracker.observe(session_id, origin, subagent_id=subagent_id)
        c = _Ctx(observed.run.context, observed.opened, _subagent(observed.subagent, f.raw))
        if inbound.surface == _DENIED_SURFACE:
            return self._denied(f, inbound, c)
        return self._pre(f, inbound, c) if f.phase == "pre" else self._post(f, inbound, c)

    def _provisional(self, origin: Origin, session_id: str) -> RunContext:
        """A context for ``classify`` when the session has no run yet. Never stored."""
        return new_run_context(
            agent_id=origin.agent_id, harness=origin.harness, project=origin.project, session_id=session_id
        )

    # ------------------------------------------------------------------ tool calls

    def _decide(self, action: Action, ctx: RunContext, expires_in: int | None = None) -> Decision:
        self._fresh_policy()
        try:
            decision = self._decider.decide(action, ctx)
        except Exception:  # any decider failure is a deny (R-1)
            return deny_decision("engine_unavailable", "The decision engine failed, so the call is denied.")
        if decision.outcome is Outcome.ASK and not lets_through(decision):
            # A shadow ask runs, so it stays an ask and raises nothing (4.3, C3).
            return self._asked(action, ctx, decision, expires_in)
        return decision

    def _policy_decision(self, action: Action, ctx: RunContext) -> Decision:
        """The policy's own decision for ``action``: no approval stage behind it, nothing raised or used."""
        self._fresh_policy()
        return self._decider.decide(action, ctx)

    def _asked(
        self, action: Action, ctx: RunContext, decision: Decision, expires_in: int | None = None
    ) -> Decision:
        """The decision for an ``ask`` that must be answered: a request raised, an approved call allowed
        once, or a deny. Total: a failure of the stage is a deny, never an allow (R-1, I1).

        ``expires_in`` is the caller's deadline from the library ``ask`` (Q3): the request this call raises
        gets it, clamped to the class floor and ceiling."""
        if self._approvals is None:
            denied = unapproved(decision)
            if not self._approvals_unavailable:
                return denied
            return denied.model_copy(
                update={
                    "reason_code": "approval_store_unavailable",
                    "explanation": "The approval store could not be opened, so the call is denied.",
                }
            )
        try:
            return self._approvals.raise_request(action, ctx, decision, expires_in=expires_in).decision
        except AgentgovernError as err:
            denied = unapproved(decision)
            return denied.model_copy(update={"reason_code": err.reason, "explanation": err.message})
        except Exception:  # the store, the ledger or the clock failed: nothing was asked, so deny
            denied = unapproved(decision)
            return denied.model_copy(
                update={
                    "reason_code": "approval_store_unavailable",
                    "explanation": "The approval stage failed, so the call is denied.",
                }
            )

    def _enforcer(self, f: _Frame, surface: str) -> EnforcedBy:
        if f.recovered:
            return EnforcedBy.UNKNOWN  # nobody answered this frame, so who enforced it is not observed
        if f.mode == "guard" and f.adapter.manifest.can_guard(surface):
            return EnforcedBy.HOOK
        return EnforcedBy.NONE

    def _hook_denied(self, f: _Frame, call: ToolCall, c: _Ctx, given: Mapping[str, Any]) -> Reply:
        """A spooled guard frame the hook already denied: record what happened, do not decide again.

        The daemon may have decided the live frame and recorded an allow whose reply reached the hook after
        its deadline. The call did not run, so the hook's deny is then appended under its own step,
        ``pre.hook``; a replay of it is still written once. After a recorded deny nothing is added.
        """
        action = call.action.model_copy(update={"ctx": c.ctx})
        code = given.get("deny_reason")
        decision = deny_decision(
            code if isinstance(code, str) and code else "engine_unavailable",
            "The hook denied this call because the daemon gave no answer in time.",
        ).model_copy(update={"record_phase": RecordPhase.PRE, "enforced_by": EnforcedBy.HOOK})
        body = {
            "action": self._action_doc(action),
            "decision": decision.model_dump(mode="json"),
            "record_phase": "pre",
            "enforced_by": "hook",
            "authorization": derive_authorization(Evidence(denied_by="system")).model_dump(
                mode="json", exclude_none=True
            ),
            "hook_answer": {"exit": given.get("exit"), "deny_reason": decision.reason_code},
        }
        step = "pre"
        if call.span_id:
            live = self._intake.lookup(session_id=c.ctx.session_id, span_id=call.span_id, step_type=step)
            if live is not None and self._stored_type(live.seq) != T_DENIED:
                step = _HOOK_STEP
        out = self._record(f, c, body, _Rec(T_DENIED, step, call.span_id))
        return out if isinstance(out, Reply) else Reply(True, {"ack": True, "seq": out})

    def _pre(self, f: _Frame, call: ToolCall, c: _Ctx) -> Reply:
        if f.hook_answer is not None:
            return self._hook_denied(f, call, c, f.hook_answer)
        action = call.action.model_copy(update={"ctx": c.ctx})
        decided = self._decide(action, c.ctx)
        # A call a shadow policy let through runs, and nothing enforced the outcome that was recorded.
        enforced = EnforcedBy.NONE if lets_through(decided) else self._enforcer(f, call.surface)
        decision = decided.model_copy(update={"record_phase": RecordPhase.PRE, "enforced_by": enforced})
        failed = self._policy_events()
        if failed is not None:
            return self._guard_deny(f, call.surface, failed)
        allowed = _runs(decision)
        body = self._decision_body(action, decision)
        rec = _Rec(
            T_DECISION if allowed else T_DENIED,
            "pre",
            call.span_id,
            Candidate("decision.evaluated", outcome=decision.outcome.value),
        )
        out = self._record(f, c, body, rec)
        if isinstance(out, Reply):
            return self._guard_deny(f, call.surface, out)
        if f.mode == "guard":
            # The adapter answers what the call may do: a shadow deny or ask is answered as an allow.
            said = (
                decision.model_copy(update={"outcome": Outcome.ALLOW}) if lets_through(decision) else decision
            )
            return self._answer(f, said, call.surface, out) or Reply(
                False, reason="intake_adapter_failed", message="The adapter could not answer."
            )
        return Reply(True, {"ack": True, "seq": out})

    def _decision_body(self, action: Action, decision: Decision) -> dict[str, Any]:
        """The body of a decision record: what was asked, what was decided and how it was authorized."""
        if lets_through(decision):  # run only because shadow let it through: no source is observed (C5)
            evidence = Evidence()
        elif decision.outcome in (Outcome.ALLOW, Outcome.REDACT):
            evidence = Evidence(rule_effect="allow")
        else:
            evidence = Evidence(denied_by=denied_by(decision.reason_code))
        if decision.ask_id is not None and decision.reason_code == "allow_approved":
            evidence = Evidence(approver="human", approval_request_id=decision.ask_id)  # human-once
        elif decision.reason_code == "deny_denied":
            evidence = Evidence(denied_by="human", approver="human")
        body: dict[str, Any] = {
            "action": self._action_doc(action),
            "decision": decision.model_dump(mode="json"),
            "record_phase": decision.record_phase.value,
            "enforced_by": decision.enforced_by.value,
            "authorization": derive_authorization(evidence).model_dump(mode="json", exclude_none=True),
        }
        if decision.ask_id is not None:
            body["request_id"] = decision.ask_id  # the record names the request it raised or used
        return body

    def _denied(self, f: _Frame, call: ToolCall, c: _Ctx) -> Reply:
        """``PermissionDenied``: the harness's classifier denied the call (record only)."""
        action = call.action.model_copy(update={"ctx": c.ctx})
        decision = deny_decision(
            "default_deny", "The harness's auto-mode classifier denied the call."
        ).model_copy(update={"record_phase": RecordPhase.PRE, "enforced_by": EnforcedBy.NONE})
        evidence = Evidence(denied_by="classifier")
        body = {
            "action": self._action_doc(action),
            "decision": decision.model_dump(mode="json"),
            "record_phase": "pre",
            "enforced_by": "none",
            "authorization": derive_authorization(evidence).model_dump(mode="json", exclude_none=True),
        }
        out = self._record(f, c, body, _Rec(T_DENIED, "denied", call.span_id))
        return out if isinstance(out, Reply) else Reply(True, {"ack": True, "seq": out})

    def _post(self, f: _Frame, call: ToolCall, c: _Ctx) -> Reply:
        result = call.action.result
        if result is None:
            return self._hook_error(f, "classify", "no result on a post event", call.surface)
        body: dict[str, Any] = {
            "action_id": call.action.id,
            "ok": result.ok,
            "content_digest": result.content_digest,
            "error": result.error,
            "record_phase": "post",
            "authorization": derive_authorization(Evidence()).model_dump(mode="json", exclude_none=True),
        }
        if result.content is not None and self._content_allowed(self._capture.capture_arguments):
            body["content"] = decimalize(result.content)
        cand = Candidate("tool.result", ok=result.ok, error=not result.ok)
        out = self._record(f, c, body, _Rec(T_RESULT, "post", call.span_id, cand))
        return out if isinstance(out, Reply) else Reply(True, {"ack": True, "seq": out})

    def _action_doc(self, action: Action) -> dict[str, Any]:
        doc = action.model_dump(mode="json")
        if not self._content_allowed(self._capture.capture_arguments):
            doc["arguments"] = {}  # the digest stays; arguments are metadata-only by default (§11)
        return doc

    def _content_allowed(self, flag: bool) -> bool:
        return flag and self._capture.privacy in _CONTENT_MODES

    # ------------------------------------------------------------------ lifecycle

    def _lifecycle(self, f: _Frame, event: Lifecycle, origin: Origin, subagent_id: str | None) -> Reply:
        session_id = str(f.raw["session_id"])
        short = event.event_type.removeprefix(_P).removesuffix(".v1")
        payload = decimalize(event.payload)
        t = self._tracker
        opened = False
        subagent: dict[str, str | None] | None = None
        if short == "session.started":
            seen = self._intake.lookup(session_id=session_id, span_id=self._span(f, short), step_type=short)
            if seen is not None:  # the same frame again (spool replay): it must not end the run it started
                return Reply(True, {"ack": True, "seq": seen.seq})
            started = t.start_session(
                session_id,
                origin,
                source=str(payload.get("source", "unknown")),
                model=_opt(payload.get("model")),
                parent_session_id=_opt(payload.get("parent_session_id")),
            )
            run, payload = started.run, started.event.model_dump(mode="json")
            if started.previous is not None:  # a resume or clear: the old run ends before the new one starts
                self._cancel_ended(started.previous.run, *(s.run for s in started.previous.subagents))
                failed = self._record_ends(f, started.previous)
                if failed is not None:
                    return failed
        elif short == "subagent.started":
            sub = t.start_subagent(
                session_id,
                origin,
                subagent_id=str(payload.get("subagent_id") or subagent_id or ""),
                subagent_type=_opt(payload.get("subagent_type")),
            )
            run, payload = sub.run, sub.event.model_dump(mode="json")
        elif short == "session.ended":
            ended = t.end_session(
                session_id,
                origin,
                reason=payload.get("reason", "unknown"),
                harness_reason=_opt(payload.get("harness_reason")),
            )
            run, payload = ended.run, ended.event.model_dump(mode="json")
            self._cancel_ended(ended.run, *(s.run for s in ended.subagents))
            for stop in ended.subagents:  # runs still open end with the session (§10)
                failed = self._record_stopped(f, stop)
                if failed is not None:
                    return failed
        else:
            observed = t.observe(session_id, origin, subagent_id=subagent_id)
            run, opened, subagent = observed.run, observed.opened, _subagent(observed.subagent, f.raw)
            if short == "prompt.submitted" and not self._content_allowed(self._capture.capture_prompts):
                payload = {k: v for k, v in payload.items() if k != "content"}
        c = _Ctx(run.context, opened, subagent)
        cand = Candidate(short) if short in {"usage", "step"} else None
        out = self._record(
            f, c, dict(payload), _Rec(_full(event.event_type), short, self._span(f, short), cand)
        )
        if isinstance(out, Reply):
            return out
        self._after_lifecycle(f, event, short, c)
        return Reply(True, {"ack": True, "seq": out})

    def _record_ends(self, f: _Frame, closed: Closed) -> Reply | None:
        """A run a later ``SessionStart`` ended: its subagent stops, then its ``session.ended``."""
        for sub in closed.subagents:
            failed = self._record_stopped(f, sub)
            if failed is not None:
                return failed
        c = _Ctx(closed.run.context, False, None)
        rec = _Rec(f"{_P}session.ended.v1", "session.ended", self._end_span(closed.run.context.run_id))
        out = self._record_at(f.observed_at, f.recovered, c, closed.event.model_dump(mode="json"), rec)
        if isinstance(out, Reply):
            return out
        summary = None if self._sampler is None else self._sampler.take_summary(c.ctx.session_id)
        if summary is not None:
            self._append(c, _Rec(T_SUMMARY, "sampling-summary", self._end_span(c.ctx.run_id)), summary)
        return None

    def _record_stopped(self, f: _Frame, sub: SubagentClosed) -> Reply | None:
        """``subagent.stopped`` for a subagent run that ended without its own ``SubagentStop``."""
        who: dict[str, str | None] = {"id": sub.event.subagent_id, "type": sub.event.subagent_type}
        body = {**sub.event.model_dump(mode="json"), "reason": sub.run.end_reason}
        rec = _Rec(f"{_P}subagent.stopped.v1", "subagent.stopped", self._end_span(sub.run.context.run_id))
        out = self._record_at(f.observed_at, f.recovered, _Ctx(sub.run.context, False, who), body, rec)
        return out if isinstance(out, Reply) else None

    def _end_span(self, run_id: str) -> str:
        """The dedup id of an end record the pipeline wrote for a run, not for a frame."""
        return keyed_digest(self._key, ["run-end", run_id])

    def _span(self, f: _Frame, short: str) -> str:
        """The dedup id of a lifecycle frame: a keyed digest of the event, its time and its input.

        The same frame delivered twice (live, then replayed from the spool) has one id, whatever the run
        state says by then. Nothing in it is readable from the ledger without the store-local key.
        """
        return keyed_digest(self._key, ["lifecycle", short, f.observed_at, decimalize(f.raw)])

    def _after_lifecycle(self, f: _Frame, event: Lifecycle, short: str, c: _Ctx) -> None:
        """Run-end work that follows a recorded lifecycle event: the sampling summary and usage."""
        session_id = c.ctx.session_id
        if short == "session.ended" and self._sampler is not None:
            summary = self._sampler.take_summary(session_id)
            if summary is not None:
                self._append(c, _Rec(T_SUMMARY, "sampling-summary"), summary)
        if event.surface in _USAGE_SURFACES:
            self._usage(f, c)

    def _usage(self, f: _Frame, c: _Ctx) -> None:
        """One ``usage`` record per assistant turn, from the allow-listed transcript fields only (§12)."""
        for key in ("transcript_path", "agent_transcript_path"):
            path = f.raw.get(key)
            if not isinstance(path, str):
                continue
            read = read_usage(path, self._offsets.get(path, 0), home=self._home)
            if read is None:
                continue
            if len(self._offsets) >= _MAX_OFFSETS and path not in self._offsets:
                self._offsets.pop(next(iter(self._offsets)))
            self._offsets[path] = read.next_offset
            for turn in read.turns:
                self._append(c, _Rec(T_USAGE, "usage", turn.turn_id), turn.payload())
            if any(turn.drift for turn in read.turns):
                now = ts_text(self._guard.now())
                self._gap(now, now, "gap:transcript-format-drift")

    # ------------------------------------------------------------------ recording

    def _record(self, f: _Frame, c: _Ctx, body: dict[str, Any], rec: _Rec) -> int | Reply | None:
        """Redact, limit, sample, then append. The seq, ``None`` if sampled out, or a Reply."""
        return self._record_at(f.observed_at, f.recovered, c, body, rec)

    def _record_at(
        self, observed_at: int, recovered: bool, c: _Ctx, body: dict[str, Any], rec: _Rec
    ) -> int | Reply | None:
        body = {**body, "observed_at": observed_at}
        if recovered:
            body["recovered"] = True
        if c.opened:
            body["start"] = _ABSENT
        if c.subagent is not None:
            body["subagent"] = c.subagent
        red = self._redactor.value(body)  # redact first: a cut secret would escape the redactor (§7.2)
        body = self._bounded(red.value)
        if self._sampler is not None and rec.cand is not None:
            seen = replace(rec.cand, redaction_hits=len(red.receipts) + placeholder_count(red.value))
            if not self._sampler.admit(c.ctx.session_id, seen):
                return None
        try:
            return self._append(c, rec, body)
        except Exception:  # the ledger refused or failed: the frame is not recorded
            return Reply(
                False, reason="audit_sink_error", message="The record could not be written.", recorded=False
            )

    def _bounded(self, redacted: Any) -> dict[str, Any]:  # noqa: ANN401 - the redacted record body
        """Apply the size limits to an already redacted body; the cuts are listed in ``truncated``."""
        limited = apply_limits(redacted, self._limits)
        body = limited.value
        if limited.truncated:  # field paths can carry untrusted key names, so they are redacted too
            cuts = [t.model_dump(mode="json") for t in limited.truncated]
            body["truncated"] = self._redactor.value(cuts, "$.truncated").value
        return body

    def _append(self, c: _Ctx, rec: _Rec, body: Mapping[str, Any]) -> int:
        return self._intake.append(
            rec.type,
            body,
            session_id=c.ctx.session_id,
            step_type=rec.step,
            span_id=rec.span_id,
            ctx=c.ctx.model_dump(mode="json"),
        ).seq

    def _gap(self, start: str, end: str, cause: str, **extra: Any) -> None:  # noqa: ANN401
        tip = self._ledger.tip
        payload = {
            "from": start,
            "to": end,
            "last_seq": 0 if tip is None else tip.seq,
            "cause": cause,
            **extra,
        }
        self._ledger.append_reserved(GAP_TYPE, payload)

    def spool_gap(self, count: int, first_ms: int, last_ms: int) -> None:
        """One ``recording-gap`` for frames the spool dropped (``cause: spool_overflow``, §8)."""
        self._gap(_iso(first_ms), _iso(last_ms), "spool_overflow", dropped=count)

    # ------------------------------------------------------------------ library frames (2.11, 2.25)

    def _library(self, body: object) -> Reply:
        """One library frame: the SDK and the LangGraph recorder use the same path as hooks (§13.3).

        ``body`` is ``{"op": ..., "observed_at": <ms>, ...}``. The caller names its own RunContext and
        builds its own Action, so nothing here consults the session tracker or an adapter. Total: it
        never raises, and a failure to record is ``audit_sink_error``, never an allow.
        """
        try:
            if not isinstance(body, Mapping):
                raise _FrameError("the library frame needs an object")
            op, at = body.get("op"), body.get("observed_at")
            if type(at) is not int or at < 0:
                raise _FrameError("observed_at must be an integer in milliseconds")
            handler = _LIBRARY_OPS.get(op) if isinstance(op, str) else None
            if handler is None:
                raise _FrameError("unknown library operation")
            return handler(self, body, at)
        except (_FrameError, ValueError, TypeError, AgentgovernError) as bad:
            return Reply(False, reason="socket_protocol_error", message=str(bad)[:200])
        except Exception as exc:  # the library path never raises: a failure is a refusal
            return Reply(
                False, reason="audit_sink_error", message=f"raised {type(exc).__name__}", recorded=False
            )

    def _lib_approval(  # noqa: PLR0911 - one return per failure kind
        self, name: str, body: Mapping[str, Any], *, at: int | None = None
    ) -> Reply:
        """One of the approval frames (``ask``, ``resolve``, ``consume``, ``cancel``; §5.6, §6.3).

        They go to the approval stage and write no decision record of their own: the request is recorded by
        the stage (``approval.requested``, ``approval.decided``, ...), and the decision the call ends in is
        recorded by the ``evaluate`` or ``decision`` frame around them. ``ask`` is the one frame that decides
        (the stage decides the action itself), so with ``at`` its decision, a refusal's included, is recorded
        here exactly as ``evaluate`` records one. A stage that is not wired, or that fails, is a refusal and
        never an allow (I1).
        """
        if self._frames is None:
            return Reply(
                False,
                reason="approval_store_unavailable",
                message="No approval stage is open, so no request can be asked or read.",
            )
        try:
            payload = getattr(self._frames, name)(body)
            if at is not None:
                failed = self._lib_ask_record(body, Decision.model_validate(payload.pop("decision")), at)
                if failed is not None:
                    return failed
            return Reply(True, payload)
        except FrameRefused as refused:
            if at is not None:
                said = refused.decision or deny_decision(refused.reason, refused.message)
                failed = self._lib_ask_record(body, said, at)
                if failed is not None:
                    return failed
            return Reply(False, reason=refused.reason, message=refused.message)
        except FrameBad as bad:
            raise _FrameError(str(bad)) from None
        except AgentgovernError as err:
            return Reply(False, reason=err.reason, message=err.message)
        except (ValueError, TypeError):  # a body that is not the frame's shape: the caller's fault
            raise
        except Exception:  # the store, the ledger or the clock failed
            return Reply(
                False,
                reason="approval_store_unavailable",
                message="The approval stage failed, so the frame is refused.",
            )

    def _lib_ask(self, body: Mapping[str, Any], at: int) -> Reply:
        return self._lib_approval("ask", body, at=at)

    def _lib_ask_record(self, body: Mapping[str, Any], decision: Decision, at: int) -> Reply | None:
        """Record the decision an ``ask`` ended in, as ``evaluate`` does. ``None`` when it is on record, else
        the refusal (a decision that cannot be recorded is not answered, so the ask is a deny)."""
        c = self._lib_ctx(body)
        action = Action.model_validate(body.get("action")).model_copy(update={"ctx": c.ctx})
        decision = decision.model_copy(
            update={"record_phase": RecordPhase.PRE, "enforced_by": EnforcedBy.NONE}
        )
        reply = self._lib_decision_record(
            action, decision, c, at=at, stage="pre", request_id=decision.ask_id, fresh=True
        )
        return None if reply.ok else reply

    def _lib_resolve(self, body: Mapping[str, Any], _at: int) -> Reply:
        return self._lib_approval("resolve", body)

    def _lib_consume(self, body: Mapping[str, Any], _at: int) -> Reply:
        return self._lib_approval("consume", body)

    def _lib_cancel(self, body: Mapping[str, Any], _at: int) -> Reply:
        return self._lib_approval("cancel", body)

    @staticmethod
    def _lib_ctx(body: Mapping[str, Any]) -> _Ctx:
        return _Ctx(RunContext.model_validate(body.get("ctx")), False, None)

    def _lib_evaluate(self, body: Mapping[str, Any], at: int) -> Reply:
        """Decide one Action through the one Decider and record the decision before answering."""
        c = self._lib_ctx(body)
        action = Action.model_validate(body.get("action")).model_copy(update={"ctx": c.ctx})
        expires_in = body.get("expires_in")
        if expires_in is not None and (type(expires_in) is not int or expires_in <= 0):
            raise _FrameError("expires_in must be a positive number of seconds")
        decision = self._decide(action, c.ctx, expires_in).model_copy(
            update={"record_phase": RecordPhase.PRE, "enforced_by": EnforcedBy.NONE}
        )
        return self._lib_decision_record(
            action, decision, c, at=at, stage="pre", request_id=decision.ask_id, fresh=True
        )

    def _lib_decision(self, body: Mapping[str, Any], at: int) -> Reply:
        """Record a decision someone else made (the LangGraph guard decides, then records here)."""
        c = self._lib_ctx(body)
        action = Action.model_validate(body.get("action")).model_copy(update={"ctx": c.ctx})
        decision = Decision.model_validate(body.get("decision"))
        stage, request_id = body.get("stage"), body.get("request_id")
        if not isinstance(stage, str) or not _STAGE.match(stage):
            raise _FrameError("stage is not a valid step name")
        if request_id is not None and not isinstance(request_id, str):
            raise _FrameError("request_id must be text")
        self._catch_up(decision.policy)
        return self._lib_decision_record(
            action, decision, c, at=at, stage=stage, request_id=request_id, fresh=False, elsewhere=True
        )

    def _lib_decision_record(  # noqa: PLR0913 - one keyword per record field
        self,
        action: Action,
        decision: Decision,
        c: _Ctx,
        *,
        at: int,
        stage: str,
        request_id: str | None,
        fresh: bool,
        elsewhere: bool = False,
    ) -> Reply:
        failed = self._policy_events()
        if failed is not None:
            return failed
        doc = self._decision_body(action, decision)
        if request_id is not None:
            doc["request_id"] = request_id
        step = f"decision.{stage}"
        span = self._decision_span(c, action.id, step, decision, at=at, fresh=fresh)
        if isinstance(span, int):  # this decision is already on record
            return Reply(True, {"decision": decision.model_dump(mode="json"), "seq": span})
        if elsewhere and decision.policy is not None:
            try:
                self._unexplained_gap(decision.policy)
            except Exception:  # the ledger refused or failed: the decision is not recorded either
                return Reply(
                    False,
                    reason="audit_sink_error",
                    message="The record could not be written.",
                    recorded=False,
                )
        shown = decision.outcome in (Outcome.ALLOW, Outcome.ASK, Outcome.REDACT) or lets_through(decision)
        rec = _Rec(
            T_DECISION if shown else T_DENIED,
            step,
            span,
            Candidate("decision.evaluated", outcome=decision.outcome.value),
        )
        out = self._record_at(at, False, c, doc, rec)
        if isinstance(out, Reply):
            return out
        return Reply(True, {"decision": decision.model_dump(mode="json"), "seq": out})

    def _decision_span(  # noqa: PLR0913 - the key parts and how to treat a taken key
        self, c: _Ctx, action_id: str, step: str, decision: Decision, *, at: int, fresh: bool
    ) -> str | int:
        """The span to record a library decision under, or the seq of the record that already holds it.

        The first decision for an action is keyed by its id. A later one must not be lost to that key:
        a loop retries the same Action when a refusal says ``retryable``, and the allow it then gets
        lets the tool run. ``fresh`` (``evaluate``) is a new decision every time, so it gets a span of its
        own. A decision made elsewhere and sent again (a LangGraph node run again) is written once: the
        same outcome and reason code as the record already there is that record; a different one is
        keyed by its own digest, so it is written once too.
        """
        found = self._intake.lookup(session_id=c.ctx.session_id, span_id=action_id, step_type=step)
        if found is None:
            return action_id
        if fresh:
            return f"{action_id}~{new_ulid(at)}"
        said = (decision.outcome.value, decision.reason_code)
        if self._stored_said(found.seq) == said:
            return found.seq
        digest = keyed_digest(self._key, ["library.decision", step, action_id, *said])
        return f"{action_id}~{digest.removeprefix('hmac-sha256:')[:20]}"

    def _lib_record(self, body: Mapping[str, Any], at: int) -> Reply:
        """Record one library event (run, step, tool marker or result) under the caller's context."""
        c = self._lib_ctx(body)
        type_, step, span = body.get("type"), body.get("step"), body.get("span_id")
        payload = body.get("payload")
        if type_ not in _LIBRARY_TYPES or not isinstance(payload, Mapping):
            raise _FrameError("not a library event")
        if not isinstance(step, str) or not _STAGE.match(step) or not isinstance(span, str) or not span:
            raise _FrameError("step and span_id are required")
        out = self._record_at(at, False, c, dict(payload), _Rec(str(type_), step, span))
        if isinstance(out, Reply):
            return out
        return Reply(True, {"seq": out})

    def _lib_lookup(self, body: Mapping[str, Any], at: int) -> Reply:
        """Whether a keyed record exists: ``(session_id, span_id, step)``.

        ``field`` asks for one text field of it: ``args_digest`` of a ``started`` marker, or ``request_id``
        of a decision (the request it asked)."""
        found = self._intake.lookup(
            session_id=str(body["session_id"]), span_id=str(body["span_id"]), step_type=str(body["step"])
        )
        reply: dict[str, Any] = {"found": found is not None}
        field = body.get("field")
        if found is not None and field in ("args_digest", "request_id"):
            reply[field] = self._stored_text(found.seq, field)
        return Reply(True, reply)

    def _stored_type(self, seq: int) -> str | None:
        """The event type of a stored record, or ``None`` if it cannot be read."""
        for line in self._ledger.sink.read(seq, seq):
            value = json.loads(line).get("type")
            return value if isinstance(value, str) else None
        return None

    def _stored_said(self, seq: int) -> tuple[object, object] | None:
        """The outcome and reason code of a stored decision record, or ``None`` if it has none."""
        for line in self._ledger.sink.read(seq, seq):
            payload = json.loads(line).get("payload")
            said = payload.get("decision") if isinstance(payload, Mapping) else None
            return (said.get("outcome"), said.get("reason_code")) if isinstance(said, Mapping) else None
        return None

    def _stored_text(self, seq: int, name: str) -> str | None:
        """One text field of a stored record's payload; ``None`` if it is absent or was removed."""
        for line in self._ledger.sink.read(seq, seq):
            payload = json.loads(line).get("payload")
            value = payload.get(name) if isinstance(payload, Mapping) else None
            return value if isinstance(value, str) else None
        return None

    def _lib_keyed(self, body: Mapping[str, Any], at: int) -> Reply:
        """A digest of ``value`` under the store-local key (for ``request_id``)."""
        return Reply(True, {"digest": keyed_digest(self._key, decimalize(body.get("value")))})

    # ------------------------------------------------------------------ policy events (decide §9.5, §20)

    def _policy_loader(self) -> PolicyLoader | None:
        """The store's policy loader, opened through the engine and seeded from this ledger once.

        ``None`` while the decider reads no policy files (an injected decider or source). When opening
        fails it is tried again at the next use; the decision itself then fails closed in the engine.

        When the loader opens but the last policy version cannot be read from the ledger, the engine
        still decides with it, so ``_unseeded`` is set and every decision is refused
        (``audit_sink_error``) until a later call seeds it. Only construction, the steps before a
        decision and a reload call this; the write after a decision never does, because a seed drops
        what the loader queued and the decision may have used it (decide §9.5).
        """
        if self._loader is not None or self._policy is None:
            return self._loader
        from agentgovern.decide.policy.load import PolicyLoader  # noqa: PLC0415 - policy code loads on use

        try:
            source = self._policy()
        except Exception:  # the config could not be read: the engine fails closed too
            self._policy_failed = True
            return None
        if not isinstance(source, PolicyLoader):
            return None
        try:
            last = last_policy_version(self._ledger)
            source.seed(last)
        except Exception:  # the ledger could not be read: no decision can be placed after its policy
            self._policy_failed = self._unseeded = True
            return None
        if last is not None:
            self._explains.add(last.hash)
        self._policy_failed = self._unseeded = False
        self._loader = source
        return source

    _policy_failed = False
    _unseeded = False

    def _policy_events(self) -> Reply | None:
        """Write the policy events queued so far, oldest first, before a decision record (§20).

        ``None`` when they are written or there are none; a refusal when the ledger could not take them.
        They then stay queued and go with the next record: none is lost and none is written twice.
        """
        try:
            self._write_policy_events()
        except Exception:  # the ledger refused or failed: the decision is not recorded either
            return Reply(
                False, reason="audit_sink_error", message="The record could not be written.", recorded=False
            )
        return None

    def _write_policy_events(self) -> list[str]:
        """Append the queued policy events as one batch (all or none); the types written, in order.

        A refusal the same record would always get again (:data:`_PERMANENT`: too large, not valid) must
        not keep the event at the head of the queue, where it would refuse every later decision. The
        events are then written one at a time, and one the ledger refuses for good is replaced by a
        ``recording-gap`` that names it. Any other failure raises and leaves the queue as it was.
        """
        if self._unseeded:
            raise AgentgovernError(
                "audit_sink_error",
                what="The last policy version in the ledger could not be read",
                now="The policy events cannot be placed, so nothing was written",
                next_step="Run agentgovern verify; the next decision reads the ledger again",
            )
        loader = self._loader  # never opened or seeded here (see _policy_loader)
        if loader is not None:
            self._policy_queue.extend(loader.drain_events())
        if not self._policy_queue:
            return []
        batch = [_new_record(e) for e in self._policy_queue]
        try:
            self._ledger.append_batch(batch)
        except AgentgovernError as exc:
            if exc.reason not in _PERMANENT:
                raise
            return self._write_one_at_a_time()
        for event in self._policy_queue:
            self._note_explained(_event_policy(event))
        self._policy_queue.clear()
        return [r.type for r in batch]

    def _note_explained(self, version: Mapping[str, str] | None) -> None:
        if version is not None:
            self._explains.add(version["hash"])

    def _write_one_at_a_time(self) -> list[str]:
        """Each queued event alone, oldest first; one refused for good becomes a gap. An event leaves the
        queue only once it, or its gap, is written, so none is lost or written twice."""
        written: list[str] = []
        while self._policy_queue:
            event = self._policy_queue[0]
            record = _new_record(event)
            try:
                self._ledger.append_batch([record])
            except AgentgovernError as exc:
                if exc.reason not in _PERMANENT:
                    raise
                now = ts_text(self._guard.now())
                version = _event_policy(event)
                extra: dict[str, Any] = {"event": record.type, "reason": exc.reason}
                if version is not None:
                    extra["policy"] = version
                self._gap(now, now, POLICY_EVENT_REFUSED, **extra)
                record = NewRecord(GAP_TYPE, {})
            self._note_explained(_event_policy(event))  # by its event, or as missing by its gap
            written.append(record.type)
            self._policy_queue.pop(0)
        return written

    def _fresh_policy(self) -> None:
        """Before deciding: open and seed the loader if that has not happened yet (so a seed never comes
        between a decision and its record), then check the policy files, so a changed policy is read here
        and not inside the decision (decide §8.3): the engine's own check then finds nothing new."""
        loader = self._policy_loader()
        if loader is not None:
            loader.current()  # never raises (decide §8)

    def _catch_up(self, used: PolicyRef | None) -> None:
        """A decision made in another process names its policy. When this store's loader holds another one
        it reads the files first, so the ledger explains that policy before the decision (§20). If the
        files moved on again, the policy may still be unexplained: :meth:`_unexplained_gap` says so."""
        loader = self._policy_loader()
        if loader is None or used is None:
            return
        held = loader.result
        if held is None or held.policy.hash != used.hash:
            loader.current()  # never raises (decide §8)

    def _unexplained_gap(self, used: PolicyRef) -> None:
        """A ``recording-gap`` before a decision made elsewhere whose policy this ledger has no event for,
        even after catching up: the files changed again before its frame arrived, so the load it used
        was never seen here (decide §9.5). Written once per policy; nothing is invented about it."""
        if used.hash in self._explains or _ledger_explains(self._ledger, used.hash):
            self._explains.add(used.hash)
            return
        now = ts_text(self._guard.now())
        self._gap(now, now, POLICY_NOT_RECORDED, policy={"version": used.version, "hash": used.hash})
        self._explains.add(used.hash)

    def reload_policy(self) -> Reply:
        """Read the policy again whatever its fingerprint says, and write its events now (``agentgovern
        reload``, SIGHUP; decide §9.5, Q13). The reply says which policy is in force, or why none is.

        Policy files only: in 0.1.0 the ``[policy]`` and ``[vocabulary]`` settings stay the ones the
        loader was opened with. With a config reader, ``config`` says whether the file still matches."""
        from agentgovern.decide.policy.load import Failed, listed_errors  # noqa: PLC0415

        loader = self._policy_loader()
        if loader is None:
            if self._unseeded:
                return Reply(
                    False,
                    reason="audit_sink_error",
                    message="The last policy version could not be read from the ledger.",
                )
            if self._policy_failed:
                return Reply(False, reason="engine_unavailable", message="The policy could not be opened.")
            return Reply(True, {"reloaded": False})
        loader.reload()
        refused: str | None = None
        try:
            written = self._write_policy_events()
        except Exception as exc:  # the ledger refused or failed: the events stay queued
            written = []
            refused = exc.reason if isinstance(exc, AgentgovernError) else "audit_sink_error"
        result = loader.result
        out: dict[str, Any] = {
            "reloaded": True,
            "loaded": not isinstance(result, Failed),
            "root": str(loader.root.path),
            "events": written,
            "policy": None if result is None else result.policy.model_dump(mode="json"),
        }
        if refused is not None:
            out["refused"] = refused
        if isinstance(result, Failed):  # listed as the event lists them, so the reply fits one frame
            out["code"] = result.code
            out["errors"] = [e.model_dump(mode="json") for e in listed_errors(result.errors)]
        if self._config_settings is not None:
            out["config"] = _config_state(self._config_settings, loader)
        return Reply(True, out)

    def flush_policy_events(self) -> None:
        """Write the policy events still queued (a clean stop or close). Never raises."""
        self._policy_events()

    # ------------------------------------------------------------------ failures

    def _hook_error(self, f: _Frame, stage: str, detail: str, surface: str | None = None) -> Reply:
        """Write exactly one ``hook-error``; a guard pre frame is denied."""
        reason = "intake_adapter_failed"
        body = {
            "reason": reason,
            "harness": f.adapter.manifest.harness.value,
            "event": surface,
            "mode": f.mode,
            "stage": stage,
            "detail": self._redactor.text(detail).value,
        }
        try:
            seq = self._ledger.append(T_HOOK_ERROR, body).seq
        except Exception:  # the ledger refused or failed: the frame is not recorded
            failed = Reply(
                False, reason="audit_sink_error", message="Nothing could be recorded.", recorded=False
            )
            return self._guard_deny(f, surface, failed)
        explanation = f"The intake failed at {stage}."
        if f.phase == "pre" and f.mode == "guard":
            answered = self._answer(f, deny_decision(reason, explanation), surface, seq)
            if answered is not None:
                return answered
        return Reply(False, reason=reason, message=explanation)

    def _reject(self, payload: object, reason: str, detail: str) -> Reply:
        """A frame that never became a ``_Frame``: one ``hook-error`` so the loss is on record."""
        body = payload if isinstance(payload, Mapping) else {}
        name, mode = body.get("adapter"), body.get("mode")
        record = {
            "reason": reason,
            "harness": name[:64] if isinstance(name, str) and name else "unknown",
            "event": None,
            "mode": mode if mode in _MODES else "record",
            "stage": "frame",
            "detail": self._redactor.text(detail).value,
        }
        try:
            self._ledger.append(T_HOOK_ERROR, record)
        except Exception:  # the ledger refused or failed: the frame is not recorded
            return Reply(False, reason=reason, message=detail, recorded=False)
        return Reply(False, reason=reason, message=detail)

    def _client_error(self, payload: Mapping[str, Any], recovered: bool) -> Reply:
        """A ``hook-error`` frame from the hook client (IN-13): record it as given, once."""
        err = payload["hook_error"]
        text = [err.get(k) for k in ("reason", "harness", "stage")]
        mode, event, detail = err.get("mode"), err.get("event"), err.get("detail")
        observed = payload.get("observed_at")
        if not all(isinstance(t, str) and t for t in text) or mode not in _MODES or not _valid_ms(observed):
            return self._reject(payload, "socket_protocol_error", "the hook-error frame is malformed")
        body: dict[str, Any] = {
            "reason": text[0],
            "harness": text[1],
            "event": event if isinstance(event, str) else None,
            "mode": mode,
            "stage": text[2],
            "detail": self._redactor.text(detail).value if isinstance(detail, str) else None,
            "observed_at": observed,
        }
        if recovered:
            body["recovered"] = True
        body = self._bounded(self._redactor.value(body).value)  # the client's text is untrusted (R-5)
        try:
            seq = self._ledger.append(T_HOOK_ERROR, body).seq
        except Exception:  # the ledger refused or failed: the frame is not recorded
            return Reply(
                False, reason="audit_sink_error", message="The record could not be written.", recorded=False
            )
        return Reply(True, {"ack": True, "seq": seq})

    def sweep(self, abandoned_after_seconds: int) -> int:
        """End runs with no activity as ``abandoned`` and record each ``session.ended`` (§10)."""
        count = 0
        orphans: list[SubagentClosed] = []
        for closed in self._tracker.sweep_abandoned(abandoned_after_seconds, orphans=orphans):
            self._cancel_ended(closed.run, *(s.run for s in closed.subagents))
            c = _Ctx(closed.run.context, False, None)
            for sub in closed.subagents:
                self._append_stopped(sub)
            self._append(
                c, _Rec(f"{_P}session.ended.v1", "session.ended"), closed.event.model_dump(mode="json")
            )
            summary = None if self._sampler is None else self._sampler.take_summary(c.ctx.session_id)
            if summary is not None:
                self._append(c, _Rec(T_SUMMARY, "sampling-summary"), summary)
            count += 1
        for sub in orphans:
            self._cancel_ended(sub.run)
            self._append_stopped(sub)
        return count

    def _cancel_ended(self, *runs: RunRecord) -> None:
        """AP-7, Q23 (b): the runs that just ended no longer have an agent to ask for, so their pending
        approval requests are cancelled (never another run's). A failure is logged and never stops the end
        from being recorded: the request still expires at its deadline, which is a deny."""
        if self._approvals is None:
            return
        for run in runs:
            try:
                self._approvals.cancel_run(run.context.run_id)
            except Exception as exc:
                _log.warning("run-end cancel failed", extra={"cause": type(exc).__name__})

    def _append_stopped(self, sub: SubagentClosed) -> None:
        who: dict[str, str | None] = {"id": sub.event.subagent_id, "type": sub.event.subagent_type}
        body = {**sub.event.model_dump(mode="json"), "reason": sub.run.end_reason, "subagent": who}
        self._append(
            _Ctx(sub.run.context, False, who),
            _Rec(f"{_P}subagent.stopped.v1", "subagent.stopped", self._end_span(sub.run.context.run_id)),
            body,
        )

    def _failed(self, f: _Frame, exc: Exception) -> Reply:
        """An unexpected exception inside the path: a hook-error, and a deny on a guard pre frame."""
        if isinstance(exc, AgentgovernError | OSError):
            failed = Reply(
                False, reason="audit_sink_error", message="The record could not be written.", recorded=False
            )
            return self._guard_deny(f, None, failed)
        return self._hook_error(f, "pipeline", f"raised {type(exc).__name__}")

    def _guard_deny(self, f: _Frame, surface: str | None, failed: Reply) -> Reply:
        """A failed record on a guard pre frame is a deny, never an allow (the append precedes the reply)."""
        if f.phase == "pre" and f.mode == "guard":
            decision = deny_decision(failed.reason or "audit_sink_error", "The record could not be written.")
            answered = self._answer(f, decision, surface, None)
            if answered is not None:
                return replace(answered, recorded=failed.recorded)
        return failed

    def _answer(self, f: _Frame, decision: Decision, surface: str | None, seq: int | None) -> Reply | None:
        """The harness-native answer for ``decision``; ``None`` if the adapter cannot produce one."""
        try:
            answer = f.adapter.answer(decision, surface or _PRE_SURFACE)
        except Exception:
            return None
        return Reply(True, {"answer": answer.stdout, "exit": answer.exit_code, "decision_ref": {"seq": seq}})


_LIBRARY_OPS: dict[str, Callable[[Pipeline, Mapping[str, Any], int], Reply]] = {
    "evaluate": Pipeline._lib_evaluate,
    "decision": Pipeline._lib_decision,
    "record": Pipeline._lib_record,
    "lookup": Pipeline._lib_lookup,
    "keyed": Pipeline._lib_keyed,
    "ask": Pipeline._lib_ask,
    "resolve": Pipeline._lib_resolve,
    "consume": Pipeline._lib_consume,
    "cancel": Pipeline._lib_cancel,
}
