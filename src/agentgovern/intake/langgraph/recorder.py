"""What the LangGraph guard writes and reads (WBS 2.12, design/intake.md §16.2, §16.3).

:class:`Recorder` is the seam between the guard and the ledger. The guard records a decision before it
runs a tool, a ``tool.started`` marker just before ``execute``, and a ``tool.result`` after, and reads
those markers back on re-entry so a resumed graph never runs a tool twice (IN-31, Q19).

:class:`LedgerRecorder` is the one implementation that writes the ledger. Every record uses the intake
key ``(thread_id, tool_call_id, step)``, so a record written twice is one record. It runs all ledger work
on one worker thread, because the dedup index and the ledger writer belong to the thread that opened
them and parallel tool calls arrive on many threads.

Approval truth belongs to the approval stage (0.1.0-M6). Until it exists :meth:`LedgerRecorder.resolution`
finds nothing, so an ``ask`` ends as a deny with ``human_approval_required``.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal, Protocol, TypeVar

from agentgovern.action import Action
from agentgovern.clock import SystemClock, TimeGuard
from agentgovern.context import RunContext
from agentgovern.decision import Decision, Outcome
from agentgovern.record.ledger.dedup import Intake, keyed_digest, local_key
from agentgovern.record.ledger.writer import Ledger

__all__ = ["ExecState", "LedgerRecorder", "Recorder", "Resolution", "Stage"]

T = TypeVar("T")

Stage = Literal["pre", "resolved", "reentry"]

DECISION_EVALUATED = "agentgovern.decision.evaluated.v1"
DENIED = "agentgovern.denied.v1"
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
    """Writes and reads the guard's records through one open ledger and its intake index."""

    def __init__(self, opener: Callable[[], tuple[Ledger, Intake]]) -> None:
        self._opener = opener
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="agentgovern-langgraph")
        self._ledger: Ledger | None = None
        self._intake: Intake | None = None

    @classmethod
    def for_store(cls, store: Path | None = None) -> LedgerRecorder:
        """A recorder for ``store``, or for the store the CLI would pick (flag > env > project > user)."""
        return cls(lambda: _open_store(store))

    def close(self) -> None:
        """Release the ledger's writer lock."""

        def shut() -> None:
            if self._intake is not None:
                self._intake.close()
            if self._ledger is not None:
                self._ledger.close()
            self._intake = self._ledger = None

        self._run(shut)
        self._pool.shutdown(wait=True)

    # ---- plumbing --------------------------------------------------------------------------

    def _run(self, fn: Callable[[], T]) -> T:
        return self._pool.submit(fn).result()

    def _open(self) -> tuple[Ledger, Intake]:
        if self._ledger is None or self._intake is None:
            self._ledger, self._intake = self._opener()
        return self._ledger, self._intake

    def _append(self, ctx: RunContext, type_: str, payload: dict[str, Any], call_id: str, step: str) -> None:
        def go() -> None:
            _, intake = self._open()
            intake.append(
                type_,
                payload,
                session_id=ctx.session_id,
                ctx=ctx.model_dump(mode="json"),
                **_step(call_id, step),
            )

        self._run(go)

    # ---- Recorder --------------------------------------------------------------------------

    def keyed(self, value: object) -> str:
        def go() -> str:
            ledger, _ = self._open()
            return keyed_digest(local_key(ledger)[0], value)

        return self._run(go)

    def decision(
        self, ctx: RunContext, action: Action, decision: Decision, *, request_id: str | None, stage: Stage
    ) -> None:
        refused = decision.outcome not in (Outcome.ALLOW, Outcome.ASK)
        payload: dict[str, Any] = {
            "action": action.model_dump(mode="json"),
            "decision": decision.model_dump(mode="json"),
            "record_phase": decision.record_phase.value,
            "enforced_by": decision.enforced_by.value,
        }
        if request_id is not None:
            payload["request_id"] = request_id
        self._append(ctx, DENIED if refused else DECISION_EVALUATED, payload, action.id, f"decision.{stage}")

    def execution_state(self, ctx: RunContext, call_id: str) -> ExecState:
        def has(step: str) -> bool:
            _, intake = self._open()
            return intake.lookup(session_id=ctx.session_id, **_step(call_id, step)) is not None

        def go() -> ExecState:
            for step, state in (
                ("result", ExecState.DONE),
                ("interrupted", ExecState.INTERRUPTED),
                ("started", ExecState.STARTED),
            ):
                if has(step):
                    return state
            return ExecState.NONE

        return self._run(go)

    def started(self, ctx: RunContext, action: Action, request_id: str | None) -> None:
        self._append(
            ctx, TOOL_STARTED, {"action_id": action.id, "request_id": request_id}, action.id, "started"
        )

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
        self._append(ctx, TOOL_RESULT, payload, action.id, "interrupted" if is_interrupt else "result")

    def resolution(self, request_id: str) -> Resolution | None:
        return None  # the approval stage is 0.1.0-M6


def _open_store(store: Path | None) -> tuple[Ledger, Intake]:
    """Open the ledger and its intake index as the daemon-less library path does."""
    from agentgovern.config import load_default  # noqa: PLC0415 - lazy: only when recording
    from agentgovern.layout import ensure_store, resolve_store  # noqa: PLC0415
    from agentgovern.record.ledger.dedup import open_intake  # noqa: PLC0415
    from agentgovern.record.ledger.writer import open_ledger  # noqa: PLC0415

    env = dict(os.environ)
    cwd, home = Path.cwd(), Path.home()
    path = store or resolve_store(flag=None, env=env, cwd=cwd, home=home).path
    ensure_store(path)
    config = load_default(cwd=cwd, home=home, env=env, flags={}, home_flag=path).config
    guard = TimeGuard(SystemClock())
    ledger = open_ledger(path, config, guard=guard)
    try:
        return ledger, open_intake(path, config, ledger, guard=guard)
    except BaseException:
        ledger.close()
        raise
