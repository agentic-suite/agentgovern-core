"""What the LangGraph guard writes and reads (WBS 2.12, design/intake.md §16.2, §16.3).

:class:`Recorder` is the seam between the guard and the ledger. The guard records a decision before it
runs a tool, a ``tool.started`` marker just before ``execute``, and a ``tool.result`` after, and reads
those markers back on re-entry so a resumed graph never runs a tool twice (IN-31, Q19).

:class:`LedgerRecorder` is the one implementation that writes the ledger. It holds no ledger code of its
own: every call is a library frame to :mod:`agentgovern.intake.library`, the engine ``agentgovern.evaluate``
also uses, so library mode and this wrapper share one ledger-backed recorder, one worker thread and one
pipeline. Every record uses the intake key ``(thread_id, tool_call_id, step)``, so a record written twice
is one record.

Approval truth belongs to the approval stage (0.1.0-M6, design/approve.md §5.8, §9). The recorder asks it
through library frames: :meth:`~LedgerRecorder.ask` raises the request (the store mints ``request_id``, so a
re-run node finds the same one), :meth:`~LedgerRecorder.resolution` reads what was stored, and
:meth:`~LedgerRecorder.consume` uses the approval once. Nothing here reads a resume value.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal, Protocol

from agentgovern.action import Action
from agentgovern.approve.contract import Resolution
from agentgovern.context import RunContext
from agentgovern.decision import Decision
from agentgovern.intake import library

__all__ = ["Asked", "Consumed", "ExecState", "LedgerRecorder", "Recorder", "Resolution", "Stage"]

Stage = Literal["pre", "resolved", "reentry"]

TOOL_STARTED = "agentgovern.tool.started.v1"
TOOL_RESULT = "agentgovern.tool.result.v1"


class ExecState(StrEnum):
    """What the record says about one tool call (design §16.3)."""

    NONE = "none"  # never started: it may run
    STARTED = "started"  # started, no result: the outcome is unknown, it is not run again
    INTERRUPTED = "interrupted"  # the tool itself paused on interrupt(): it may run again
    DONE = "done"  # a result is recorded: it is not run again


@dataclass(frozen=True)
class Asked:
    """A request the approval stage holds for one call (design §5.7, §5.8).

    ``request_id`` is the store's, the same on every ask of the same call (IN-63). ``action_identity`` is
    what the approval is bound to (§9). ``resolution`` is how the request stands now: ``pending``, or
    already terminal (a flood denial, or an answer that came before this re-run).
    """

    request_id: str
    action_identity: str
    resolution: Resolution


@dataclass(frozen=True)
class Consumed:
    """The single use of an approval (§9.2). ``allow`` only the first time, for the approved identity."""

    outcome: Literal["allow", "deny"]
    reason_code: str


class Recorder(Protocol):
    """Everything the guard needs from the record. Any failure raises; the guard then denies."""

    def ask(
        self, ctx: RunContext, action: Action, decision: Decision, *, expires_in: int | None = None
    ) -> Asked:
        """Raise the approval request for ``action``, or get the one already raised for it (IN-63)."""
        ...

    def decision(
        self, ctx: RunContext, action: Action, decision: Decision, *, request_id: str | None, stage: Stage
    ) -> None: ...

    def execution_state(self, ctx: RunContext, call_id: str) -> ExecState: ...

    def recorded_args_digest(self, ctx: RunContext, call_id: str) -> str | None:
        """The argument digest the ``started`` marker of ``call_id`` holds; ``None`` if it holds none."""
        ...

    def recorded_request_id(self, ctx: RunContext, call_id: str) -> str | None:
        """The approval request the first decision recorded for ``call_id`` asked, or ``None`` if the call has
        no recorded ask. A node that LangGraph runs again after its ``interrupt()`` reads the request it
        paused for here, instead of asking again (AP-6)."""
        ...

    def started(self, ctx: RunContext, action: Action, request_id: str | None) -> None: ...

    def result(  # noqa: PLR0913 - one keyword per tool.result field
        self,
        ctx: RunContext,
        action: Action,
        *,
        ok: bool,
        is_interrupt: bool = False,
        content_digest: str | None = None,
        error: str | None = None,
    ) -> None: ...

    def resolution(self, request_id: str) -> Resolution:
        """What the approval stage stored for ``request_id`` (``resolution/1.0``). Never a resume value. An
        id the store does not hold reads ``unknown``, a deny."""
        ...

    def consume(self, ctx: RunContext, action: Action, request_id: str) -> Consumed:
        """Use the approval once, for the call about to run (AP-2): ``allow`` only while it is approved, not
        yet used, inside its deadline and when the identity of ``action`` is the one approved. The stage
        computes that identity itself from ``action``; nothing the caller says about it is trusted."""
        ...


def _step(call_id: str, step: str) -> dict[str, str]:
    return {"span_id": call_id, "step_type": step}


class LedgerRecorder:
    """Writes and reads the guard's records through the shared library engine for one store."""

    def __init__(self, opener: Callable[[], library.Library]) -> None:
        self._opener = opener
        self._library: library.Library | None = None

    @classmethod
    def for_store(cls, store: Path | None = None) -> LedgerRecorder:
        """A recorder for ``store``, or for the store the CLI would pick (flag > env > project > user)."""
        return cls(lambda: library.acquire(store))

    def close(self) -> None:
        """Give the engine back; the last user releases the ledger's writer lock."""
        engine, self._library = self._library, None
        if engine is not None:
            library.release(engine)

    # ---- plumbing --------------------------------------------------------------------------

    def _engine(self) -> library.Library:
        if self._library is None:
            self._library = self._opener()
        return self._library

    def _record(self, ctx: RunContext, type_: str, payload: dict[str, Any], call_id: str, step: str) -> None:
        self._engine().call(
            "record", ctx=ctx.model_dump(mode="json"), type=type_, payload=payload, span_id=call_id, step=step
        )

    # ---- Recorder --------------------------------------------------------------------------

    def ask(
        self, ctx: RunContext, action: Action, decision: Decision, *, expires_in: int | None = None
    ) -> Asked:
        body: dict[str, Any] = {
            "ctx": ctx.model_dump(mode="json"),
            "action": action.model_dump(mode="json"),
            "decision": decision.model_dump(mode="json"),
        }
        if expires_in is not None:
            body["expires_in"] = expires_in
        reply = self._engine().call("ask", **body)
        return Asked(
            request_id=str(reply["request_id"]),
            action_identity=str(reply["action_identity"]),
            resolution=Resolution.model_validate(reply["resolution"]),
        )

    def decision(
        self, ctx: RunContext, action: Action, decision: Decision, *, request_id: str | None, stage: Stage
    ) -> None:
        self._engine().call(
            "decision",
            ctx=ctx.model_dump(mode="json"),
            action=action.model_dump(mode="json"),
            decision=decision.model_dump(mode="json"),
            request_id=request_id,
            stage=stage,
        )

    def execution_state(self, ctx: RunContext, call_id: str) -> ExecState:
        def has(step: str) -> bool:
            found = self._engine().call("lookup", session_id=ctx.session_id, span_id=call_id, step=step)
            return found["found"] is True

        for step, state in (
            ("result", ExecState.DONE),
            ("interrupted", ExecState.INTERRUPTED),
            ("started", ExecState.STARTED),
        ):
            if has(step):
                return state
        return ExecState.NONE

    def recorded_args_digest(self, ctx: RunContext, call_id: str) -> str | None:
        found = self._engine().call(
            "lookup", session_id=ctx.session_id, span_id=call_id, step="started", field="args_digest"
        )
        digest = found.get("args_digest")
        return digest if isinstance(digest, str) else None

    def recorded_request_id(self, ctx: RunContext, call_id: str) -> str | None:
        found = self._engine().call(
            "lookup", session_id=ctx.session_id, span_id=call_id, step="decision.pre", field="request_id"
        )
        request_id = found.get("request_id")
        return request_id if isinstance(request_id, str) else None

    def started(self, ctx: RunContext, action: Action, request_id: str | None) -> None:
        payload = {"action_id": action.id, "request_id": request_id, "args_digest": action.args_digest}
        self._record(ctx, TOOL_STARTED, payload, action.id, "started")

    def result(  # noqa: PLR0913 - one keyword per tool.result field
        self,
        ctx: RunContext,
        action: Action,
        *,
        ok: bool,
        is_interrupt: bool = False,
        content_digest: str | None = None,
        error: str | None = None,
    ) -> None:
        payload: dict[str, Any] = {"action_id": action.id, "ok": ok, "is_interrupt": is_interrupt}
        if content_digest is not None:
            payload["content_digest"] = content_digest
        if error is not None:
            payload["error"] = error
        self._record(ctx, TOOL_RESULT, payload, action.id, "interrupted" if is_interrupt else "result")

    def resolution(self, request_id: str) -> Resolution:
        reply = self._engine().call("resolve", request_id=request_id, read="enforcer")
        found: Resolution = Resolution.model_validate(reply["resolution"])
        return found

    def consume(self, ctx: RunContext, action: Action, request_id: str) -> Consumed:
        reply = self._engine().call(
            "consume",
            ctx=ctx.model_dump(mode="json"),
            action=action.model_dump(mode="json"),
            request_id=request_id,
        )
        outcome = reply["outcome"]
        if outcome not in ("allow", "deny"):
            raise ValueError("the approval stage gave an outcome that is neither allow nor deny")
        return Consumed(outcome, str(reply["reason_code"]))
