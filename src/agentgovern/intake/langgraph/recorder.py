"""What the LangGraph guard writes and reads (WBS 2.12, design/intake.md §16.2, §16.3).

:class:`Recorder` is the seam between the guard and the ledger. The guard records a decision before it
runs a tool, a ``tool.started`` marker just before ``execute``, and a ``tool.result`` after, and reads
those markers back on re-entry so a resumed graph never runs a tool twice (IN-31, Q19).

:class:`LedgerRecorder` is the one implementation that writes the ledger. It holds no ledger code of its
own: every call is a library frame to :mod:`agentgovern.intake.library`, the engine ``agentgovern.evaluate``
also uses, so library mode and this wrapper share one ledger-backed recorder, one worker thread and one
pipeline. Every record uses the intake key ``(thread_id, tool_call_id, step)``, so a record written twice
is one record.

Approval truth belongs to the approval stage (0.1.0-M6). Until it exists :meth:`LedgerRecorder.resolution`
finds nothing, so an ``ask`` ends as a deny with ``human_approval_required``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal, Protocol

from agentgovern.action import Action
from agentgovern.context import RunContext
from agentgovern.decision import Decision
from agentgovern.intake import library

__all__ = ["ExecState", "LedgerRecorder", "Recorder", "Resolution", "Stage"]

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
class Resolution:
    """A human's answer, as the approval stage recorded it (never taken from a resume value)."""

    outcome: Literal["allow", "deny"]
    action_digest: str


class Recorder(Protocol):
    """Everything the guard needs from the record. Any failure raises; the guard then denies."""

    def keyed(self, value: object) -> str:
        """A digest of ``value`` under the store-local key (for ``request_id``)."""
        ...

    def decision(
        self, ctx: RunContext, action: Action, decision: Decision, *, request_id: str | None, stage: Stage
    ) -> None: ...

    def execution_state(self, ctx: RunContext, call_id: str) -> ExecState: ...

    def recorded_args_digest(self, ctx: RunContext, call_id: str) -> str | None:
        """The argument digest the ``started`` marker of ``call_id`` holds; ``None`` if it holds none."""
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

    def resolution(self, request_id: str) -> Resolution | None: ...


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

    def keyed(self, value: object) -> str:
        return str(self._engine().call("keyed", value=value)["digest"])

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

    def resolution(self, request_id: str) -> Resolution | None:
        return None  # the approval stage is 0.1.0-M6
