"""The LangGraph adapter and its tool-call guard (WBS 2.12, IN-31; design/intake.md §16).

:class:`LangGraphAdapter` is the registered ``FrameworkAdapter``: it turns a LangGraph ``ToolCallRequest``
into an Action. :class:`LangGraphGuard` is the guard that runs inside ``ToolNode``'s ``wrap_tool_call``:

1. build the Action and RunContext (design §15);
2. read what the record says about this call: already ran, or started and unfinished, is never run again;
3. ask the one decider, and record the decision before anything runs. A decider that raises is
   ``engine_unavailable``, as in the pipeline (design/decide.md §16, Q32);
4. ``allow`` and ``redact`` record ``tool.started``, run the tool, record ``tool.result`` (Q32);
5. ``ask`` raises one approval request (the store mints ``request_id``, so a re-run node finds the same one)
   and pauses the graph with ``interrupt()``. The resume value is only a pointer: the answer is read from
   the approval stage by ``request_id`` and the approval is consumed once, for the identity of this call
   (I6, I7, design/approve.md §5.8, §9). Through ``GovernedToolNode`` the identity is checked again at
   execute time, on the request that reaches the tool, and a difference is a deny (Q4 part 2);
6. everything else, and any error in this code, returns an error ``ToolMessage`` carrying the one rendered
   refusal, with the Refusal as its ``artifact`` (decide §15.3). The tool is never called after an error
   (R-1). ``GraphBubbleUp`` (interrupts) is re-raised untouched.

This module imports neither ``langgraph`` nor ``langchain_core`` at import time, so the adapter registers
and its version status is readable when the ``[langgraph]`` extra is not installed.
"""

from __future__ import annotations

import asyncio
import contextlib
import threading
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from functools import cache
from importlib import metadata
from typing import Any, TypeVar

from packaging.specifiers import SpecifierSet
from packaging.version import InvalidVersion, Version

from agentgovern._version import __version__
from agentgovern.action import Action
from agentgovern.approve.contract import TERMINAL_STATUSES
from agentgovern.builders import action_from_tool_call, context_from_config
from agentgovern.canonical import digest
from agentgovern.context import HarnessName, RunContext
from agentgovern.decide.engine import Decider, default_decider
from agentgovern.decide.refusal import refusal_for, render_text
from agentgovern.decide.shadow import lets_through
from agentgovern.decision import Criticality, Decision, EnforcedBy, Outcome, RecordPhase
from agentgovern.errors import reason
from agentgovern.intake.contract import AdapterManifest
from agentgovern.intake.langgraph.recorder import Asked, ExecState, LedgerRecorder, Recorder, Stage

__all__ = [
    "PREBUILT_RANGE",
    "TESTED_RANGE",
    "AdapterStatus",
    "LangGraphAdapter",
    "LangGraphGuard",
    "adapter_status",
    "awrap_tool_call",
    "default_guard",
    "set_default_guard",
    "wrap_tool_call",
]

T = TypeVar("T")

#: The tested ``langgraph`` range (Q20). Widening it down needs a check per version.
TESTED_RANGE = ">=1.2.24,<1.3"
#: The tested ``langgraph-prebuilt`` range, where ``ToolNode`` lives.
PREBUILT_RANGE = ">=1.1.3,<1.2"

_MAX_RUNS = 4096


# ---- version range (Q20) ----------------------------------------------------------------------


@dataclass(frozen=True)
class AdapterStatus:
    """``degraded`` when an installed version is outside the tested range. ``reason`` says which."""

    degraded: bool
    reason: str = ""


def _installed(dist: str) -> str | None:
    try:
        return metadata.version(dist)
    except metadata.PackageNotFoundError:
        return None


def _outside(dist: str, found: str | None, spec: str) -> str | None:
    if found is None:
        return f"{dist} is not installed (tested {spec})"
    try:
        inside = SpecifierSet(spec).contains(Version(found), prereleases=True)
    except InvalidVersion:
        inside = False
    return None if inside else f"{dist} {found} is outside the tested range {spec}"


def adapter_status(versions: Mapping[str, str | None] | None = None) -> AdapterStatus:
    """Whether the installed LangGraph is inside the tested range (``versions`` replaces discovery)."""
    found = dict(versions) if versions is not None else {}
    problems = [
        p
        for dist, spec in (("langgraph", TESTED_RANGE), ("langgraph-prebuilt", PREBUILT_RANGE))
        if (p := _outside(dist, found[dist] if dist in found else _installed(dist), spec))
    ]
    return AdapterStatus(bool(problems), "; ".join(problems))


# ---- the registered adapter -------------------------------------------------------------------


class LangGraphAdapter:
    """``FrameworkAdapter`` for LangGraph tool calls."""

    def __init__(self) -> None:
        self.manifest = AdapterManifest(
            name="langgraph",
            harness=HarnessName.LANGGRAPH,
            kind="framework",
            version=__version__,
            tested_versions=TESTED_RANGE,
            capabilities=frozenset({"guard:tool_call", "record:tool_call", "approve:interrupt"}),
            known_gaps=frozenset(
                {
                    "surface:tools_called_outside_toolnode",
                    "credential:not-built",
                    "stop:not-built",
                }
            ),
        )

    def to_action(self, call: object, ctx: RunContext) -> Action:
        """An Action from a ``ToolCallRequest`` (``tool_call`` and ``tool``) or a bare tool call dict.

        Anything that is not a well-formed call raises; the guard turns that into a deny.
        """
        tool_call = getattr(call, "tool_call", call)
        tool = getattr(call, "tool", None)
        if not isinstance(tool_call, Mapping):
            raise TypeError("a tool call must be a mapping with name, args and id")
        name, args, call_id = tool_call.get("name"), tool_call.get("args"), tool_call.get("id")
        if not isinstance(name, str) or not name:
            raise TypeError("a tool call needs a non-empty string name")
        if not isinstance(args, Mapping):
            raise TypeError("a tool call needs an args mapping")
        if not isinstance(call_id, str) or not call_id:
            raise TypeError("a tool call needs a non-empty string id")
        return action_from_tool_call({"name": name, "args": args, "id": call_id}, tool=tool, ctx=ctx)


# ---- the guard --------------------------------------------------------------------------------


class _Deny(Exception):  # noqa: N818 - control flow inside the guard, never leaves it
    """The call is refused with ``code``. ``record`` says whether the denial is still to be written."""

    def __init__(
        self,
        code: str,
        *,
        record: bool = True,
        decision: Decision | None = None,
        request_id: str | None = None,
    ) -> None:
        super().__init__(code)
        self.code = code
        self.record = record
        self.decision = decision
        #: The approval request the denial is about, so its record links to it.
        self.request_id = request_id


@dataclass
class _State:
    ctx: RunContext | None = None
    action: Action | None = None
    stage: Stage = "pre"


@dataclass
class _Watch:
    """What an approved call is held to at execute time (design/approve.md §9, Q4 part 2)."""

    request_id: str
    #: The identity the approval was given for and consumed against.
    identity: str
    #: Set when the request that reached the tool had another identity: the tool was not run.
    mismatch: bool = False


@dataclass(frozen=True)
class _Go:
    ctx: RunContext
    action: Action
    #: The action the ``started`` and ``result`` markers are keyed by: ``action`` itself for the first
    #: attempt, a copy with an attempt-numbered id after the tool paused on its own ``interrupt()``.
    marker: Action
    #: Set for a call a person approved; ``None`` for every other call, which is not re-checked.
    watch: _Watch | None = None


def _graph_config(config: Mapping[str, Any]) -> Mapping[str, Any]:
    """``config`` with the tool node's own segment dropped from ``checkpoint_ns``.

    LangGraph's namespace ends in the node that is running (``tools:<id>`` at the root graph,
    ``sub:<id>|tools:<id>`` inside a subgraph). A governed call belongs to the graph that holds that
    node, so the root graph's calls sit at level ``""`` and a subgraph's calls sit one level down, as a
    child of the run the root graph's calls used (design §15, D-65).
    """

    def trimmed(ns: object) -> str:
        return "|".join(str(ns).split("|")[:-1]) if ns else ""

    configurable = config.get("configurable")
    out: dict[str, Any] = dict(config)
    if isinstance(configurable, Mapping):
        out["configurable"] = dict(configurable)
        if "checkpoint_ns" in configurable:
            out["configurable"]["checkpoint_ns"] = trimmed(configurable["checkpoint_ns"])
    if "checkpoint_ns" in config:
        out["checkpoint_ns"] = trimmed(config["checkpoint_ns"])
    return out


class _RunIds(OrderedDict[tuple[str, str], str]):
    """Run ids by ``(session, namespace)``, so a child names its real parent. Oldest dropped first."""

    def __setitem__(self, key: tuple[str, str], value: str) -> None:
        super().__setitem__(key, value)
        self.move_to_end(key)
        while len(self) > _MAX_RUNS:
            self.popitem(last=False)


@cache
def _bubble_up() -> type[BaseException]:
    """LangGraph's ``GraphBubbleUp`` (interrupts); a class nothing raises when LangGraph is absent."""
    try:
        from langgraph.errors import GraphBubbleUp  # noqa: PLC0415 - optional dependency
    except ImportError:  # pragma: no cover - the guard is only reached with LangGraph installed

        class _Never(BaseException):
            pass

        return _Never
    return GraphBubbleUp


def _attempt_id(call_id: str, attempt: int) -> str:
    return call_id if attempt == 0 else f"{call_id}~{attempt}"


def _attempt(rec: Recorder, ctx: RunContext, call_id: str) -> tuple[ExecState, int]:
    """What the record says about the latest attempt at a call, and that attempt's number.

    A tool that paused on its own ``interrupt()`` runs again on resume (LangGraph re-runs the node), and
    each run is an attempt with its own ``started`` and ``result`` markers. Without that, a crash after
    the second run's side effects would still read as "interrupted" and run the tool a third time.
    """
    attempt = 0
    while (state := rec.execution_state(ctx, _attempt_id(call_id, attempt))) is ExecState.INTERRUPTED:
        attempt += 1
    return state, attempt


def _summary(code: str) -> str:
    try:
        return reason(code).summary
    except KeyError:
        return "The call was refused."


def _identity(action: Action) -> str:
    """What an approval binds to (design/approve.md §9, Q4 part 1): the tool, the server, the canonical
    pair, the keyed argument digest, the run, the session and the tool-declaration digest. The harness
    call id is not part of it, so a re-run node or a retried call finds its approval. The one function that
    computes it is the stage's, so the guard and the store cannot disagree."""
    from agentgovern.approve.lifecycle import action_identity  # noqa: PLC0415 - lazy: loads on the first ask

    return action_identity(action)


def _refusal(code: str) -> Decision:
    return Decision(
        outcome=Outcome.DENY,
        reason_code=code,
        criticality=Criticality.HIGH,
        explanation=_summary(code),
        enforced_by=EnforcedBy.HOOK,
        record_phase=RecordPhase.PRE,
    )


class LangGraphGuard:
    """Guards each tool call that passes through a ``ToolNode`` (parallel calls each pass through it)."""

    def __init__(  # noqa: PLR0913 - one keyword per setting
        self,
        *,
        decider: Decider | None = None,
        recorder: Recorder | None = None,
        agent: str = "langgraph",
        version: str | None = None,
        end_user: str | None = None,
        versions: Mapping[str, str | None] | None = None,
    ) -> None:
        self.adapter = LangGraphAdapter()
        self.status = adapter_status(versions)
        self._decider = decider if decider is not None else default_decider()
        self._recorder = recorder
        self._agent, self._version, self._end_user = agent, version, end_user
        self._runs = _RunIds()
        self._lock = threading.Lock()

    # ---- public wrappers (ToolNode's wrap_tool_call and awrap_tool_call) -------------------

    def wrap_tool_call(
        self,
        request: Any,  # noqa: ANN401
        execute: Callable[[Any], Any],
        inner: Callable[[Any, Callable[[Any], Any]], Any] | None = None,
    ) -> Any:  # noqa: ANN401
        """Guard one tool call. ``inner`` is a wrapper the builder passed to ``GovernedToolNode``: it runs
        inside this guard, and an approved call is checked again on the request that finally reaches
        ``execute``. A wrapper this guard cannot see (one the caller composed below ``execute``) can still
        change the arguments after the check; that is a documented limit (design/approve.md §24, Q4)."""
        begun = self._begin(request)
        if not isinstance(begun, _Go):
            return begun
        seen = self._watched(begun, execute)
        run = seen if inner is None else (lambda req: inner(req, seen))
        try:
            out = run(request)
        except _bubble_up():
            self._end(begun, ok=False, interrupt=True)
            raise
        except Exception as exc:
            self._end(begun, ok=False, error=type(exc).__name__)
            raise
        self._finish(begun, out)
        return out

    async def awrap_tool_call(
        self,
        request: Any,  # noqa: ANN401
        execute: Callable[[Any], Awaitable[Any]],
        inner: Callable[[Any, Callable[[Any], Awaitable[Any]]], Awaitable[Any]] | None = None,
        sync_inner: Callable[[Any, Callable[[Any], Any]], Any] | None = None,
    ) -> Any:  # noqa: ANN401
        """:meth:`wrap_tool_call`, awaitable. A builder's sync wrapper runs on a thread, as ``ToolNode``
        does."""
        # The recorder does file and sqlite work, so it runs off the event loop. ``to_thread`` copies the
        # context, so ``interrupt()`` still finds its graph config.
        begun = await asyncio.to_thread(self._begin, request)
        if not isinstance(begun, _Go):
            return begun
        seen = self._awatched(begun, execute)
        if inner is not None:
            run: Callable[[Any], Awaitable[Any]] = lambda req: inner(req, seen)  # noqa: E731
        elif sync_inner is not None:
            run = lambda req: run_sync_in_loop(sync_inner, req, seen)  # noqa: E731
        else:
            run = seen
        try:
            out = await run(request)
        except _bubble_up():
            await asyncio.to_thread(self._end, begun, ok=False, interrupt=True)
            raise
        except Exception as exc:
            await asyncio.to_thread(self._end, begun, ok=False, error=type(exc).__name__)
            raise
        await asyncio.to_thread(self._finish, begun, out)
        return out

    # ---- internals --------------------------------------------------------------------------

    def _rec(self) -> Recorder:
        with self._lock:
            if self._recorder is None:
                self._recorder = LedgerRecorder.for_store()
            return self._recorder

    @staticmethod
    def _io(fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:  # noqa: ANN401
        """A record read or write; any failure is an audit sink error and the call is denied."""
        try:
            return fn(*args, **kwargs)
        except _bubble_up():  # pragma: no cover - recorders do not raise interrupts
            raise
        except Exception as exc:
            raise _Deny("audit_sink_error", record=False) from exc

    def _begin(self, request: Any) -> _Go | Any:  # noqa: ANN401
        state = _State()
        try:
            return self._admit(request, state)
        except _bubble_up():
            raise
        except _Deny as deny:
            return self._refuse(request, state, deny)
        except Exception:
            return self._refuse(request, state, _Deny("intake_adapter_failed"))

    def _admit(self, request: Any, st: _State) -> _Go:  # noqa: ANN401
        config = getattr(getattr(request, "runtime", None), "config", None) or {}
        st.ctx = context_from_config(
            _graph_config(config),
            agent=self._agent,
            version=self._version,
            end_user=self._end_user,
            runs=self._runs,
        )
        st.action = self.adapter.to_action(request, st.ctx)
        ctx, action = st.ctx, st.action
        if self.status.degraded:
            raise _Deny("adapter_degraded")
        rec = self._rec()
        state, attempt = self._io(_attempt, rec, ctx, action.id)
        if state in {ExecState.DONE, ExecState.STARTED}:
            seen = self._io(rec.recorded_args_digest, ctx, _attempt_id(action.id, attempt))
            if seen is not None and seen != action.args_digest:  # the id is taken by a different call
                raise _Deny("tool_call_id_reused")
        if state is ExecState.DONE:
            raise _Deny("already_executed")
        if state is ExecState.STARTED:
            raise _Deny("outcome_unknown")
        try:
            decided = self._decider.decide(action, ctx)
        except Exception as exc:  # any decider failure is a deny, as in the pipeline (Q32)
            raise _Deny("engine_unavailable") from exc
        let = lets_through(decided)  # a shadow deny or ask runs, and nothing enforced it (4.3, C3)
        decision = decided.model_copy(
            update={
                "enforced_by": EnforcedBy.NONE if let else EnforcedBy.HOOK,
                "record_phase": RecordPhase.PRE,
            }
        )
        asking = decision.outcome is Outcome.ASK and not let
        asked = self._asked(rec, ctx, action, decision) if asking else None
        request_id = asked.request_id if asked is not None else None
        self._io(rec.decision, ctx, action, decision, request_id=request_id, stage="pre")
        watch = None
        if asked is not None:
            st.stage = "resolved"
            watch = self._ask(rec, ctx, action, decision, asked)
        elif not let and decision.outcome not in (
            Outcome.ALLOW,
            Outcome.REDACT,
        ):  # redact runs, like allow (Q32)
            raise _Deny(decision.reason_code, record=False, decision=decision)
        marker = action if attempt == 0 else action.model_copy(update={"id": _attempt_id(action.id, attempt)})
        self._io(rec.started, ctx, marker, request_id)
        return _Go(ctx, action, marker, watch)

    def _asked(self, rec: Recorder, ctx: RunContext, action: Action, decision: Decision) -> Asked:
        """The request for this call: the one it already paused for if that has expired, else ``ask``.

        LangGraph runs the node again on resume, so this is reached twice for one call. The first pass
        recorded its decision with the request id, keyed by the call id, so a resumed node reads that id back
        from the record. A request past its deadline no longer matches an identical ask (Q22 (a)), so asking
        again would raise a new request and tell a human again; the resumed node uses the expired request's
        own resolution instead: deny, ``human_approval_timeout``, not retryable (AP-6). Any other state is
        what ``ask`` finds anyway, so it asks.
        """
        earlier = self._io(rec.recorded_request_id, ctx, action.id)
        if earlier is not None:
            found = self._io(rec.resolution, earlier)
            if found.status == "expired" and found.action_identity == _identity(action):
                return Asked(earlier, found.action_identity, found)
        return self._io(rec.ask, ctx, action, decision)

    def _ask(
        self, rec: Recorder, ctx: RunContext, action: Action, decision: Decision, asked: Asked
    ) -> _Watch:
        """Pause for a human; return only if the approval stage holds an approval for exactly this action,
        and has now used it (design/approve.md §5.8, §9). Anything else is a deny, and the tool never runs."""
        from langgraph.types import interrupt  # noqa: PLC0415 - optional dependency

        bound, request_id = _identity(action), asked.request_id
        if bound != asked.action_identity:  # the store and this guard disagree about which action this is
            raise _Deny("deny_action_identity_mismatch", request_id=request_id)
        if asked.resolution.status not in TERMINAL_STATUSES:  # still pending: a person has to answer
            card = {
                "tool": action.resource.tool,
                "action": f"{action.action.domain}.{action.action.verb}",
                "reason_code": decision.reason_code,
                "criticality": decision.criticality.value,
            }
            interrupt({"agentgovern": {"request_id": request_id, "action_identity": bound, "card": card}})
        # Only here after a resume, or when the answer came before this run. The resume value is never read:
        # it is a pointer, not an answer. What a person answered is what the store holds.
        found = self._io(rec.resolution, request_id)
        if found.status != "approved":  # pending, denied, expired, cancelled, flood-denied, unknown
            raise _Deny(found.reason_code, request_id=request_id)
        used = self._io(rec.consume, ctx, action, request_id)  # single use (AP-2): a second run finds it used
        if used.outcome != "allow":
            raise _Deny(used.reason_code, request_id=request_id)
        allowed = Decision(
            outcome=Outcome.ALLOW,
            reason_code="allow_approved",
            criticality=decision.criticality,
            explanation=_summary("allow_approved"),
            enforced_by=EnforcedBy.HOOK,
            record_phase=RecordPhase.PRE,
        )
        self._io(rec.decision, ctx, action, allowed, request_id=request_id, stage="resolved")
        return _Watch(request_id, bound)

    # ---- execute time (Q4 part 2) ------------------------------------------------------------

    def _watched(self, go: _Go, execute: Callable[[Any], Any]) -> Callable[[Any], Any]:
        """``execute`` for a call a person approved: the request that reaches it is re-digested first. Any
        other call gets ``execute`` unchanged."""
        watch = go.watch
        if watch is None:
            return execute

        def seen(req: Any) -> Any:  # noqa: ANN401
            refused = self._differs(go, watch, req)
            return refused if refused is not None else execute(req)

        return seen

    def _awatched(self, go: _Go, execute: Callable[[Any], Awaitable[Any]]) -> Callable[[Any], Awaitable[Any]]:
        watch = go.watch
        if watch is None:
            return execute

        async def seen(req: Any) -> Any:  # noqa: ANN401
            refused = self._differs(go, watch, req)
            return refused if refused is not None else await execute(req)

        return seen

    def _differs(self, go: _Go, watch: _Watch, req: Any) -> Any:  # noqa: ANN401
        """``None`` when ``req`` is the call that was approved; else the refusal to return instead of running
        the tool. A request that cannot be read is a different call (R-1)."""
        try:
            same = _identity(self.adapter.to_action(req, go.ctx)) == watch.identity
        except Exception:
            same = False
        if same:
            return None
        watch.mismatch = True
        return self._message(req, _refusal("deny_action_identity_mismatch"))

    def _finish(self, go: _Go, out: object) -> None:
        """Record the end of a call that returned. A call whose arguments changed after the approval did not
        run: it is recorded as a denial, and its result is an error."""
        if go.watch is not None and go.watch.mismatch:
            with contextlib.suppress(Exception):  # evidence of the denial, never a reason to hide it
                self._rec().decision(
                    go.ctx,
                    go.action,
                    _refusal("deny_action_identity_mismatch"),
                    request_id=go.watch.request_id,
                    stage="resolved",
                )
            self._end(go, ok=False, error="deny_action_identity_mismatch")
            return
        self._end(go, out=out)

    def _refuse(self, request: Any, st: _State, deny: _Deny) -> Any:  # noqa: ANN401
        """An error ToolMessage: the one rendered refusal, with the Refusal as its ``artifact``.

        The content is what the model reads; it never carries argument text or a rule id (BX-4, Q21).
        The artifact is the Refusal's JSON form, which a checkpointer keeps as it is and which is not
        sent to the model (``ToolMessage.artifact``).
        """
        decided = deny.decision or _refusal(deny.code)
        if deny.record and st.ctx is not None and st.action is not None:
            try:  # best effort: evidence of the denial, never a reason to run the tool
                stage: Stage = (
                    "reentry"
                    if deny.code in {"already_executed", "outcome_unknown", "tool_call_id_reused"}
                    else st.stage
                )
                self._rec().decision(st.ctx, st.action, decided, request_id=deny.request_id, stage=stage)
            except Exception:  # noqa: S110
                pass
        return self._message(request, decided)

    @staticmethod
    def _message(request: Any, decided: Decision) -> Any:  # noqa: ANN401
        """The error ``ToolMessage`` for ``decided`` (see :meth:`_refuse`)."""
        from langchain_core.messages import ToolMessage  # noqa: PLC0415 - optional dependency

        call = request.tool_call
        shown = refusal_for(decided)
        return ToolMessage(
            content=render_text(shown),
            artifact=shown.model_dump(mode="json"),
            name=str(call.get("name", "")),
            tool_call_id=str(call.get("id", "")),
            status="error",
        )

    def _end(
        self,
        go: _Go,
        *,
        out: object = None,
        ok: bool = True,
        interrupt: bool = False,
        error: str | None = None,
    ) -> None:
        """Record ``tool.result``. The tool already ran, so a failure here never hides its result."""
        content_digest = None
        if error is None and not interrupt:
            status = getattr(out, "status", None)
            ok = status != "error"
            content = getattr(out, "content", None)
            if content is not None:
                content_digest = digest({"content": str(content)})
        # a started marker without a result reads as outcome_unknown on the next entry
        with contextlib.suppress(Exception):
            self._rec().result(
                go.ctx, go.marker, ok=ok, is_interrupt=interrupt, content_digest=content_digest, error=error
            )


# ---- default guard ----------------------------------------------------------------------------

_default: LangGraphGuard | None = None
_default_lock = threading.Lock()


def default_guard() -> LangGraphGuard:
    """The guard ``wrap_tool_call`` uses: the one decider, and the store the CLI would pick."""
    global _default  # noqa: PLW0603
    with _default_lock:
        if _default is None:
            _default = LangGraphGuard()
        return _default


def set_default_guard(guard: LangGraphGuard | None) -> None:
    """Replace (or with ``None``, reset) the guard behind the module-level wrappers."""
    global _default  # noqa: PLW0603
    with _default_lock:
        _default = guard


def wrap_tool_call(request: Any, execute: Callable[[Any], Any]) -> Any:  # noqa: ANN401
    """``ToolNode(tools, wrap_tool_call=agentgovern.langgraph.wrap_tool_call)``."""
    return default_guard().wrap_tool_call(request, execute)


async def awrap_tool_call(request: Any, execute: Callable[[Any], Awaitable[Any]]) -> Any:  # noqa: ANN401
    """``ToolNode(tools, awrap_tool_call=agentgovern.langgraph.awrap_tool_call)``."""
    return await default_guard().awrap_tool_call(request, execute)


def run_sync_in_loop(
    fn: Callable[..., Any],
    request: object,
    execute: Callable[[Any], Awaitable[Any]],
) -> Awaitable[Any]:
    """Run a sync wrapper ``fn(request, sync_execute)`` from async code: the sync ``execute`` hands the
    coroutine back to the running loop, so nothing blocks the loop itself."""
    loop = asyncio.get_running_loop()

    async def awaited(req: Any) -> Any:  # noqa: ANN401
        return await execute(req)

    def sync_execute(req: Any) -> Any:  # noqa: ANN401
        return asyncio.run_coroutine_threadsafe(awaited(req), loop).result()

    return asyncio.to_thread(fn, request, sync_execute)
