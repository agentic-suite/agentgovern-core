"""The Python SDK: ``evaluate``, ``enforce``, ``ask``, ``trace_agent`` and span helpers (WBS 2.11, IN-30).

    import agentgovern

    decision = agentgovern.evaluate(action, ctx)          # -> Decision
    try:
        agentgovern.enforce(action, ctx)                  # -> Decision, or raises agentgovern.Refused
    except agentgovern.Refused as exc:
        tool_result = str(exc)                            # the refusal the model reads
    with agentgovern.trace_agent("triage", version="1.2"):
        with agentgovern.span("tool", "lookup"):
            ...

Every function has an async twin with an ``a`` prefix (``aevaluate``, ``aenforce``, ``aask``). Decide and
record are local and do no network I/O (Q13), so both forms run one implementation; the async one runs it off
the event loop. design/intake.md §13; ``enforce`` is design/decide.md §15.3 (Q22).

Rules this module keeps:

* The decide path fails closed: any error becomes a deny (``audit_sink_error`` when the record could not be
  written), never an allow. :func:`evaluate` and :func:`ask` do not raise for it. :func:`enforce` raises
  exactly one exception, :class:`~agentgovern.decide.refusal.Refused`, for every outcome but ``allow`` and
  ``redact``, failures included.
* No function returns a secret. Results are typed models with reason codes.
* ``ask`` returns an :class:`ApprovalRequest` whose ``wait()`` gives the ``resolution/1.0`` document, and
  whose ``cancel()`` withdraws the request (design/approve.md §6.3). A request is bound to the exact
  action; a timeout is a deny.
* Records are written synchronously. An ``atexit`` hook closes runs and spans still open as ``interrupted``
  and then frees the ledger, so a normal process exit loses no span.
* ``stop`` is 0.1.1 (IN-30).

The decider is the store's policy engine, one per store (``decide.engine.default_decider``, design/decide.md
§16); :func:`configure` injects another decider, for tests.
"""

from __future__ import annotations

import asyncio
import atexit
import contextlib
import functools
import inspect
import threading
from collections.abc import Callable
from contextvars import ContextVar, Token
from datetime import datetime
from types import TracebackType
from typing import TYPE_CHECKING, Any, Literal, ParamSpec, Self, TypeVar, get_args

from pydantic import Field, PrivateAttr

from agentgovern._model import Model
from agentgovern.action import Action
from agentgovern.clock import SystemClock
from agentgovern.context import RunContext, new_ulid
from agentgovern.decide.refusal import RETRYABLE, Refused
from agentgovern.decide.shadow import lets_through
from agentgovern.decision import Criticality, Decision, Outcome
from agentgovern.errors import AgentgovernError, reason
from agentgovern.intake import library

if TYPE_CHECKING:
    from pathlib import Path

    from agentgovern.decide.engine import Decider

__all__ = [
    "ApprovalRequest",
    "ApprovalResolution",
    "Span",
    "TraceAgent",
    "aask",
    "aenforce",
    "aevaluate",
    "ask",
    "configure",
    "enforce",
    "evaluate",
    "span",
    "trace_agent",
]

P = ParamSpec("P")
R = TypeVar("R")

StepKind = Literal["plan", "tool", "retrieval", "memory", "approval"]
Status = Literal["ok", "error", "interrupted"]

_CLOCK = SystemClock()
_STEP = "agentgovern.step.v1"
_RUN_STARTED = "agentgovern.run.started.v1"
_RUN_ENDED = "agentgovern.run.ended.v1"
_DEFAULT_AGENT = "agentgovern-sdk"
_NS = 1_000_000
_NOT_AN_ACTION = "intake_adapter_failed"  # evaluate and ask: a value that is not an Action


# ---- configuration and the shared engine -------------------------------------------------------


class _State:
    """Which store and decider this process uses, and the engine it holds while it records."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.store: Path | None = None
        self.decider: Decider | None = None
        self.engine: library.Library | None = None
        self.default_ctx: RunContext | None = None
        self.open: dict[int, Callable[[], None]] = {}
        self.exit_hooked = False


_STATE = _State()
_RUN: ContextVar[RunContext | None] = ContextVar("agentgovern_run", default=None)
_SPAN: ContextVar[str | None] = ContextVar("agentgovern_span", default=None)


def configure(*, store: Path | None = None, decider: Decider | None = None) -> None:
    """Choose the store and, for tests, the decider. Closes the engine so the next call reopens it."""
    with _STATE.lock:
        engine, _STATE.engine = _STATE.engine, None
        _STATE.store, _STATE.decider = store, decider
        _STATE.default_ctx = None
    if engine is not None:
        library.release(engine)


def _engine() -> library.Library:
    with _STATE.lock:
        if _STATE.engine is None:
            _STATE.engine = library.acquire(_STATE.store, decider=_STATE.decider)
            if not _STATE.exit_hooked:
                _STATE.exit_hooked = True
                atexit.register(_at_exit)
        return _STATE.engine


def _at_exit() -> None:
    """Close what is still open as ``interrupted``, then free the ledger. Never raises."""
    with _STATE.lock:
        closers = list(_STATE.open.values())
        _STATE.open.clear()
    for close in reversed(closers):  # inner spans first
        with contextlib.suppress(Exception):  # exit must finish; the run shows ``end: absent`` if this fails
            close()
    with _STATE.lock:
        engine, _STATE.engine = _STATE.engine, None
    if engine is not None:
        library.release(engine)


def _now_ms() -> int:
    return int(_CLOCK.now().timestamp() * 1000)


def _default_ctx() -> RunContext:
    from agentgovern.builders import context  # noqa: PLC0415 - lazy, with the SDK's first use

    with _STATE.lock:
        if _STATE.default_ctx is None:
            _STATE.default_ctx = context(agent=_DEFAULT_AGENT)
        return _STATE.default_ctx


def _current_ctx() -> RunContext:
    """The context of the innermost ``trace_agent``, else this process's default."""
    return _RUN.get() or _default_ctx()


# ---- evaluate and ask --------------------------------------------------------------------------


def _deny(code: str) -> Decision:
    try:
        summary = reason(code).summary
    except KeyError:
        summary = "The call was refused."
    return Decision(outcome=Outcome.DENY, reason_code=code, criticality=Criticality.HIGH, explanation=summary)


def _failure_code(exc: Exception) -> str:
    return exc.reason if isinstance(exc, library.LibraryError) else "audit_sink_error"


def evaluate(action: Action, ctx: RunContext | None = None) -> Decision:
    """Decide ``action`` and record the decision, in this process. Any failure is a deny.

    ``ctx`` defaults to the innermost :func:`trace_agent`, then to the action's own context.
    """
    return _evaluate(action, ctx)


def _evaluate(action: Action, ctx: RunContext | None, expires_in: int | None = None) -> Decision:
    """:func:`evaluate`, with the caller's deadline for the request an ask raises (``ask``, Q3)."""
    try:
        if not isinstance(action, Action):
            return _deny(_NOT_AN_ACTION)
        context = ctx if ctx is not None else (_RUN.get() or action.ctx)
        extra = {} if expires_in is None else {"expires_in": expires_in}
        reply = _engine().call(
            "evaluate",
            ctx=context.model_dump(mode="json"),
            action=action.model_dump(mode="json"),
            **extra,
        )
        decided: Decision = Decision.model_validate(reply["decision"])
        return decided
    except Exception as exc:  # fail closed (R-1): the caller never sees an allow it was not given
        return _deny(_failure_code(exc))


async def aevaluate(action: Action, ctx: RunContext | None = None) -> Decision:
    """:func:`evaluate`, awaitable: the same implementation, run off the event loop."""
    return await asyncio.to_thread(evaluate, action, ctx)


def enforce(action: Action, ctx: RunContext | None = None) -> Decision:
    """Decide ``action`` like :func:`evaluate`; raise ``Refused`` unless the call may run.

    Returns the Decision for ``allow`` and ``redact``, and for a deny or ask that a shadow policy let
    through (``decision.shadow`` is true and ``decision.outcome`` keeps what the policy decided; flipping
    ``shadow = false`` in the manifest makes the same call raise, with no change here). Every other
    outcome, and every failure (which :func:`evaluate` turns into a deny), raises
    :class:`~agentgovern.decide.refusal.Refused`: ``str(exc)`` is the refusal to hand the model,
    ``exc.refusal`` its fields and ``exc.decision`` the full Decision. The decision is recorded before it
    raises.
    """
    decision = evaluate(action, ctx)
    if decision.outcome in (Outcome.ALLOW, Outcome.REDACT) or lets_through(decision):
        return decision
    raise Refused(decision)


async def aenforce(action: Action, ctx: RunContext | None = None) -> Decision:
    """:func:`enforce`, awaitable: the same implementation, run off the event loop."""
    return await asyncio.to_thread(enforce, action, ctx)


#: ``resolution/1.0`` statuses (design/approve.md §6.1): five terminal, ``pending`` and ``unknown``.
_STATUSES = Literal["approved", "denied", "expired", "cancelled", "flood_denied", "pending", "unknown"]
_TERMINAL = frozenset({"approved", "denied", "expired", "cancelled", "flood_denied"})
#: The request id of an ask that raised no request (a policy deny, a failure): there is nothing to wait for.
_NO_REQUEST = "unrecorded"
_POLL_SECONDS = 0.25
_WAKE = threading.Event()  # never set: ``_WAKE.wait(n)`` is a sleep that reads no clock


class ApprovalResolution(Model):
    """How an approval request ended: the ``resolution/1.0`` document (design/approve.md §6, AP-6).

    ``outcome`` and ``reason_code`` are the fields every caller reads and the ones this type has always had.
    ``status`` is ``pending`` until a human answers; ``outcome`` is ``allow`` only for ``approved``. When no
    request was raised (a policy deny, a failure) ``request_id`` is ``None`` and ``status`` is ``denied``:
    the contract has no status for "refused before a request" (design §6.1 lists none), so this is the
    nearest honest value, and ``reason_code`` carries the real cause.
    """

    schema_: Literal["resolution/1.0"] = Field(default="resolution/1.0", alias="schema")
    outcome: Literal["allow", "deny"]
    reason_code: str
    status: _STATUSES = "denied"
    request_id: str | None = None
    explanation: str = ""
    retryable: bool = False
    rescope_hint: str | None = None
    #: The principal of the answer, or ``None`` when no person answered. Never made up (I3).
    answered_by: str | None = None
    action_identity: str | None = None
    decided_at: str | None = None

    @property
    def resolved(self) -> bool:
        """True once the request reached a terminal state (it will not change again)."""
        return self.status in _TERMINAL

    @classmethod
    def from_document(cls, document: object) -> ApprovalResolution:
        """Read a ``resolution/1.0`` document from the approval stage. A document the contract refuses is
        an error, which the callers turn into a deny."""
        from agentgovern.approve.contract import Resolution  # noqa: PLC0415 - lazy, with the first ask

        resolution: ApprovalResolution = cls.model_validate(
            Resolution.model_validate(document).model_dump(mode="json")
        )
        return resolution


def _refused(code: str, explanation: str | None = None) -> ApprovalResolution:
    """A deny for an ask that raised no request, with the real cause as ``reason_code``."""
    try:
        text = explanation or reason(code).summary
    except KeyError:
        text = explanation or "The call was refused."
    return ApprovalResolution(
        outcome="deny", reason_code=code, status="denied", explanation=text, retryable=code in RETRYABLE
    )


def _timed_out(request: ApprovalRequest) -> ApprovalResolution:
    """Timeout is deny (AP-3). The store expires a request at its deadline; this is the answer when the
    store could not be read, or did not, by the time the deadline passed."""
    from agentgovern.approve.contract import resolution_for  # noqa: PLC0415

    stamp = _CLOCK.now().isoformat()
    if request.action_identity is None or not request.request_id.startswith("req_"):
        return _refused("human_approval_timeout")
    return ApprovalResolution.from_document(
        resolution_for(
            "expired",
            request_id=request.request_id,
            action_identity=request.action_identity,
            decided_at=stamp,
        ).model_dump(mode="json")
    )


class ApprovalRequest(Model):
    """A request for a human to approve one action. ``wait()`` returns how it ended; ``cancel()`` withdraws
    it."""

    request_id: str
    action_id: str
    expires_in: int
    #: How the request stood when it was raised: ``pending``, or already terminal (a flood denial, a repeat
    #: of an answered request). :meth:`wait` returns the final one.
    resolution: ApprovalResolution
    #: The identity the approval is bound to (design §9): the same on every retry of the same call.
    action_identity: str | None = None
    expires_at: str | None = None
    #: The run that raised the request. Only that run may cancel it (design §7.5).
    run_id: str | None = None

    @property
    def has_request(self) -> bool:
        """False when the ask raised no request (a policy deny or a failure): ``resolution`` is final."""
        return self.request_id != _NO_REQUEST

    #: The action and context the request was raised for. ``wait`` needs them to consume the approval; a
    #: request built without them can never yield an allow.
    _bound: tuple[Action, RunContext] | None = PrivateAttr(default=None)

    async def wait(self) -> ApprovalResolution:
        """Resolve the request: return when a human answered, the deadline passed or it was cancelled. A
        timeout is a deny (AP-3). An approval is used once here: the first ``wait`` after the approval gets
        the allow, any later one, and one after the deadline, gets a deny (AP-2, G7)."""
        return await asyncio.to_thread(self.wait_sync)

    def wait_sync(self) -> ApprovalResolution:
        """The sync wrapper of :meth:`wait`. Always bounded by the request's own deadline (design §10.5).

        Only ``consume`` yields an allow (§9.2): an ``approved`` answer is used once, with the identity, the
        deadline and the ledger cross-check, exactly as the enforcer does.
        """
        current = self.resolution
        if not self.has_request:
            return current
        deadline = datetime.fromisoformat(self.expires_at) if self.expires_at else None
        started = _CLOCK.monotonic_ns()
        while True:
            if current.status == "approved":
                return self._consume()
            if current.resolved:
                return current
            try:
                current = self._read("status")
            except Exception as exc:  # fail closed: a store that cannot be read is a deny
                return _refused(_failure_code(exc))
            if current.resolved:
                continue
            over = (
                _CLOCK.now() >= deadline
                if deadline is not None
                else _CLOCK.monotonic_ns() - started >= self.expires_in * 1_000_000_000
            )
            if over:  # the store expires a request at its deadline; reaching here means it did not
                return _timed_out(self)
            _WAKE.wait(_POLL_SECONDS)

    def _consume(self) -> ApprovalResolution:
        """Use the approval once. An allow only when the stage says so; every other answer is a deny."""
        if self._bound is None:
            return _refused("request_not_decisionable")
        context, action = self._bound[1], self._bound[0]
        try:
            reply = _engine().call(
                "consume",
                ctx=context.model_dump(mode="json"),
                action=action.model_dump(mode="json"),
                request_id=self.request_id,
            )
            if reply["outcome"] == "allow":
                used = ApprovalResolution.from_document(reply["resolution"])
                return used if used.status == "approved" else _refused("request_not_decisionable")
            code = str(reply["reason_code"])
            if code == "human_approval_timeout":
                return _timed_out(self)
            if reply.get("resolution") is not None:
                said = ApprovalResolution.from_document(reply["resolution"])
                if said.outcome == "deny":
                    return said
            return _refused(code)
        except Exception as exc:  # fail closed: an approval that could not be used is a deny
            return _refused(_failure_code(exc))

    def cancel(self) -> ApprovalResolution:
        """Withdraw the request (AP-7): it ends ``cancelled`` and is never left pending. When it already ended
        the stored resolution is returned and nothing changes. Only the run that raised it may cancel."""
        if not self.has_request:
            return self.resolution
        try:
            reply = _engine().call("cancel", request_id=self.request_id, run_id=self.run_id)
            return ApprovalResolution.from_document(reply["resolution"])
        except Exception as exc:  # fail closed: the caller is told it could not be cancelled
            return _refused(_failure_code(exc))

    async def acancel(self) -> ApprovalResolution:
        """:meth:`cancel`, awaitable."""
        return await asyncio.to_thread(self.cancel)

    def _read(self, read: Literal["status", "enforcer"]) -> ApprovalResolution:
        reply = _engine().call("resolve", request_id=self.request_id, read=read)
        return ApprovalResolution.from_document(reply["resolution"])


def ask(action: Action, ctx: RunContext | None = None, *, expires_in: int = 300) -> ApprovalRequest:
    """Ask a human to approve ``action`` (design/approve.md §5.8, §6.3, Q6).

    The stage decides the action itself, and never uses an approval to do it. A policy ``deny`` is never
    upgraded: it returns a deny resolution and raises no request. Any other outcome raises one request,
    bound to the exact action and kept in the approval store, because the caller asked for a human.
    ``expires_in`` is a positive number of seconds, clamped to the class ceiling (§10.2). The same action
    asked again inside the dedup window returns the same request (IN-63). Any failure is a deny and never
    an allow.
    """
    if type(expires_in) is not int or expires_in <= 0:
        raise ValueError("expires_in must be a positive number of seconds")
    if not isinstance(action, Action):
        return _unrecorded(action, expires_in, _NOT_AN_ACTION)
    context = ctx if ctx is not None else (_RUN.get() or action.ctx)
    try:
        reply = _engine().call(
            "ask",
            ctx=context.model_dump(mode="json"),
            action=action.model_dump(mode="json"),
            expires_in=expires_in,
        )
        raised = ApprovalRequest(
            request_id=str(reply["request_id"]),
            action_id=action.id,
            expires_in=expires_in,
            resolution=ApprovalResolution.from_document(reply["resolution"]),
            action_identity=str(reply["action_identity"]),
            expires_at=str(reply["expires_at"]),
            run_id=context.run_id,
        )
        raised._bound = (action, context)  # what wait() consumes the approval for
        return raised
    except Exception as exc:  # fail closed: a request that cannot be raised is a deny
        return _unrecorded(action, expires_in, _failure_code(exc))


def _unrecorded(
    action: object, expires_in: int, code: str, explanation: str | None = None
) -> ApprovalRequest:
    """An ask that raised no request. It resolves ``deny`` with ``code``, never ``allow``."""
    return ApprovalRequest(
        request_id=_NO_REQUEST,
        action_id=str(getattr(action, "id", "")),
        expires_in=expires_in,
        resolution=_refused(code, explanation),
    )


async def aask(action: Action, ctx: RunContext | None = None, *, expires_in: int = 300) -> ApprovalRequest:
    """:func:`ask`, awaitable."""
    return await asyncio.to_thread(ask, action, ctx, expires_in=expires_in)


# ---- runs and spans ----------------------------------------------------------------------------


def _write(ctx: RunContext, type_: str, step: str, span_id: str, payload: dict[str, Any]) -> None:
    try:
        _engine().call(
            "record", ctx=ctx.model_dump(mode="json"), type=type_, step=step, span_id=span_id, payload=payload
        )
    except Exception as exc:
        raise AgentgovernError(
            _failure_code(exc),
            what="A run or span record could not be written",
            now="The record is missing from the ledger",
            next_step="Run `agentgovern doctor` and check the store is writable",
        ) from exc


def _status(exc_type: type[BaseException] | None) -> Status:
    if exc_type is None:
        return "ok"
    if issubclass(exc_type, KeyboardInterrupt | asyncio.CancelledError | GeneratorExit):
        return "interrupted"
    return "error"


def _wrap(make: Callable[[], Any], fn: Callable[P, R]) -> Callable[P, R]:
    """Use a fresh scope per call, for sync and async functions alike."""
    if inspect.iscoroutinefunction(fn):

        @functools.wraps(fn)
        async def awrapped(*args: P.args, **kwargs: P.kwargs) -> Any:  # noqa: ANN401
            async with make():
                return await fn(*args, **kwargs)

        return awrapped  # type: ignore[return-value]

    @functools.wraps(fn)
    def wrapped(*args: P.args, **kwargs: P.kwargs) -> R:
        with make():
            return fn(*args, **kwargs)

    return wrapped


class _Scope:
    """A context manager (sync and async) that is also a decorator. One scope is entered once."""

    def __enter__(self) -> Self:
        self._open()
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self._close(_status(exc_type), failing=exc_type is not None)

    async def __aenter__(self) -> Self:
        self._open()
        return self

    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self._close(_status(exc_type), failing=exc_type is not None)

    def __call__(self, fn: Callable[P, R]) -> Callable[P, R]:
        return _wrap(self._fresh, fn)

    def _fresh(self) -> _Scope:  # pragma: no cover - overridden
        raise NotImplementedError

    def _open(self) -> None:  # pragma: no cover - overridden
        raise NotImplementedError

    def _close(self, status: Status, *, failing: bool) -> None:  # pragma: no cover - overridden
        raise NotImplementedError


class TraceAgent(_Scope):
    """One agent run: writes ``run.started`` and ``run.ended`` and sets the run's context (IN-30)."""

    def __init__(
        self,
        name: str,
        version: str | None = None,
        *,
        session_id: str | None = None,
        end_user: str | None = None,
    ) -> None:
        if not isinstance(name, str) or not name.strip():
            raise ValueError("trace_agent needs a non-empty name")
        self.name, self.version, self.session_id, self.end_user = name, version, session_id, end_user
        self.ctx: RunContext | None = None
        self._token: Token[RunContext | None] | None = None
        self._span_token: Token[str | None] | None = None
        self._done = False

    def _fresh(self) -> TraceAgent:
        return TraceAgent(self.name, self.version, session_id=self.session_id, end_user=self.end_user)

    def _open(self) -> None:
        from agentgovern.builders import context  # noqa: PLC0415 - lazy, with the SDK's first use

        parent = _RUN.get()
        made = context(
            agent=self.name,
            version=self.version,
            session_id=self.session_id or (parent.session_id if parent else None),
            end_user=self.end_user,
        )
        if parent is not None:  # a nested run is a child run
            made = made.model_copy(update={"parent_run_id": parent.run_id})
        self.ctx = made
        payload: dict[str, Any] = {"name": self.name}
        if self.version is not None:
            payload["version"] = self.version
        _write(made, _RUN_STARTED, "run.started", made.run_id, payload)
        self._token, self._span_token = _RUN.set(made), _SPAN.set(None)
        with _STATE.lock:
            _STATE.open[id(self)] = lambda: self._close("interrupted", failing=True)

    def _close(self, status: Status, *, failing: bool) -> None:
        if self._done or self.ctx is None:
            return
        self._done = True
        with _STATE.lock:
            _STATE.open.pop(id(self), None)
        if self._token is not None:
            with contextlib.suppress(ValueError):  # closed from another context (exit hook)
                _RUN.reset(self._token)
                if self._span_token is not None:
                    _SPAN.reset(self._span_token)
        try:
            _write(self.ctx, _RUN_ENDED, "run.ended", self.ctx.run_id, {"status": status})
        except AgentgovernError:
            if not failing:  # an error is already on its way up: do not hide it
                raise


class Span(_Scope):
    """One step (plan, tool, retrieval, memory or approval): a ``step`` record at exit (IN-30)."""

    def __init__(self, kind: StepKind, name: str) -> None:
        if kind not in get_args(StepKind):
            raise ValueError(f"span kind must be one of {', '.join(get_args(StepKind))}")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("span needs a non-empty name")
        self.kind, self.name = kind, name
        self.span_id = new_ulid(_now_ms())
        self._ctx: RunContext | None = None
        self._parent: str | None = None
        self._started = 0
        self._token: Token[str | None] | None = None
        self._done = False

    def _fresh(self) -> Span:
        return Span(self.kind, self.name)

    def _open(self) -> None:
        self._ctx = _current_ctx()
        self._parent = _SPAN.get()
        self._started = _CLOCK.monotonic_ns()
        self._token = _SPAN.set(self.span_id)
        with _STATE.lock:
            _STATE.open[id(self)] = lambda: self._close("interrupted", failing=True)

    def _close(self, status: Status, *, failing: bool) -> None:
        if self._done or self._ctx is None:
            return
        self._done = True
        with _STATE.lock:
            _STATE.open.pop(id(self), None)
        if self._token is not None:
            with contextlib.suppress(ValueError):  # closed from another context (exit hook)
                _SPAN.reset(self._token)
        payload: dict[str, Any] = {
            "step_type": self.kind,
            "name": self.name,
            "span_id": self.span_id,
            "duration_ms": max(0, (_CLOCK.monotonic_ns() - self._started) // _NS),
            "status": status,
        }
        if self._parent is not None:
            payload["parent_span_id"] = self._parent
        try:
            _write(self._ctx, _STEP, "step", self.span_id, payload)
        except AgentgovernError:
            if not failing:
                raise


def trace_agent(
    name: str, version: str | None = None, *, session_id: str | None = None, end_user: str | None = None
) -> TraceAgent:
    """A run of the agent ``name``: a context manager (sync or async) and a decorator."""
    return TraceAgent(name, version, session_id=session_id, end_user=end_user)


def span(kind: StepKind, name: str) -> Span:
    """A step of the current run: a context manager (sync or async) and a decorator."""
    return Span(kind, name)
