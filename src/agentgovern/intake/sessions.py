"""Sessions, runs and subagents (WBS 2.9, IN-9a, IN-15, IN-16; design/intake.md §10).

The ``session_id -> run`` map is persisted through :class:`~agentgovern.registry.AgentRegistry`,
so a daemon restart keeps every in-flight run. There is one run model: a
:class:`~agentgovern.context.RunContext` made by :func:`~agentgovern.registry.new_run_context`.

Inputs are harness-neutral (session id, agent identity, a source string, an end reason). The
Claude Code adapter (2.5) and the daemon (2.3) call the functions here; the Claude Code end-reason
table is the one harness-specific piece, kept as :func:`claude_code_end_reason`.

Rules this module keeps:

* A start is never synthesized. A tool event for a session with no open run opens a run whose
  ``start`` is ``"absent"``, and no ``session.started`` is produced (IN-15).
* An end reason is one of the five in :data:`EndReason`. ``abandoned`` comes only from
  :meth:`SessionTracker.sweep_abandoned`.
* A resumed or forked session links to its parent only when the harness names it; otherwise the
  start says ``parent: "not_reported_by_harness"``.
* A subagent is a child run: new ``run_id``, ``parent_run_id`` = the session's run, the same
  ``session_id`` and ``agent_id``. Every run of a session shares one trace id (IN-16).
"""

from __future__ import annotations

import random
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Literal

from agentgovern._model import Model
from agentgovern.canonical import digest, text_sha256
from agentgovern.clock import Clock, SystemClock
from agentgovern.context import RandomSource, RunContext
from agentgovern.errors import AgentgovernError
from agentgovern.record.events.definitions_intake import (
    EndReason,
    SessionEnded,
    SessionStarted,
    SubagentStarted,
    SubagentStopped,
)
from agentgovern.registry import AgentRegistry, new_run_context

__all__ = [
    "CLAUDE_CODE_END_GAPS",
    "Closed",
    "EndReason",
    "Observed",
    "Opened",
    "Origin",
    "RunRecord",
    "SessionTracker",
    "SubagentClosed",
    "SubagentOpened",
    "claude_code_end_reason",
    "trace_id_for",
]

PARENT_NOT_REPORTED = "not_reported_by_harness"
_LINKED_SOURCES = frozenset({"resume", "fork"})
_MAX_ID = 256

#: Claude Code ``SessionEnd.reason`` values that mean the user ended or switched the session.
_CLAUDE_CODE_COMPLETED = frozenset({"prompt_input_exit", "logout", "clear", "resume"})
#: End reasons Claude Code never reports at session level; the adapter declares them as gaps (Q10).
CLAUDE_CODE_END_GAPS: tuple[EndReason, ...] = ("interrupted-by-user", "errored")


def claude_code_end_reason(harness_reason: str | None) -> EndReason:
    """Map ``SessionEnd.reason`` (§10 table). Anything else, or nothing, is ``unknown``."""
    if harness_reason in _CLAUDE_CODE_COMPLETED:
        return "completed"
    return "unknown"


def trace_id_for(session_id: str) -> str:
    """The trace id of a session: the first 32 hex characters of ``sha256(session_id)`` (IN-16, §10)."""
    return text_sha256(session_id)[:32]


@dataclass(frozen=True)
class Origin:
    """Who a record is for: the agent, its harness and project. Needed to open a run."""

    agent_id: str
    harness: str
    project: str
    harness_version: str | None = None


class RunRecord(Model):
    """One run as persisted: the RunContext plus its lifecycle."""

    context: RunContext
    kind: Literal["session", "subagent"]
    trace_id: str
    #: ``absent`` when the run was opened by a later event because no start was seen (IN-15).
    start: Literal["seen", "absent"]
    source: str | None = None
    parent_session_id: str | None = None
    parent: str | None = None
    subagent_id: str | None = None
    subagent_type: str | None = None
    started_at: datetime
    last_activity: datetime
    ended_at: datetime | None = None
    end_reason: EndReason | None = None


@dataclass(frozen=True)
class SubagentOpened:
    run: RunRecord
    event: SubagentStarted


@dataclass(frozen=True)
class Observed:
    """The run a tool event belongs to. ``subagent`` is ``{id, type}`` when the input carried one."""

    run: RunRecord
    opened: bool
    subagent: dict[str, str | None] | None = None


@dataclass(frozen=True)
class SubagentClosed:
    run: RunRecord
    event: SubagentStopped


@dataclass(frozen=True)
class Closed:
    """A session run that ended, and its subagent runs that ended with it (each needs a stop record)."""

    run: RunRecord
    event: SessionEnded
    subagents: tuple[SubagentClosed, ...] = ()


@dataclass(frozen=True)
class Opened:
    """A run that started. ``previous`` is the run a second ``SessionStart`` ended first (resume, clear)."""

    run: RunRecord
    event: SessionStarted
    previous: Closed | None = None


def _bad_session_id() -> AgentgovernError:
    return AgentgovernError(
        "identifier_invalid",
        what="The session id is empty or too long",
        now="Nothing was changed",
        next_step=f"Pass the harness's own session id (1 to {_MAX_ID} characters)",
    )


def _stored_invalid() -> AgentgovernError:
    return AgentgovernError(
        "store_unwritable",
        what="A stored run record is not valid",
        now="Nothing was changed",
        next_step="Check the store with `agentgovern doctor`",
    )


class SessionTracker:
    """Opens, finds and closes runs. State lives in the registry database, none in memory."""

    def __init__(
        self,
        registry: AgentRegistry,
        clock: Clock | None = None,
        rng: RandomSource | None = None,
    ) -> None:
        self.registry = registry
        self._clock: Clock = clock if clock is not None else SystemClock()
        self._rng: RandomSource = rng if rng is not None else random.SystemRandom()

    # ----- storage -------------------------------------------------------------------------

    def _now(self) -> datetime:
        return self._clock.now().astimezone(UTC)

    @staticmethod
    def _decode(text: str) -> RunRecord:
        try:
            record = RunRecord.model_validate_json(text)
        except ValueError as exc:
            raise _stored_invalid() from exc
        assert isinstance(record, RunRecord)  # noqa: S101 - narrows model_validate's Any
        return record

    def _save(self, run: RunRecord) -> RunRecord:
        self.registry.save_run(
            run.context.run_id,
            run.context.session_id,
            run.model_dump_json(),
            is_open=run.ended_at is None,
        )
        return run

    def get_run(self, run_id: str) -> RunRecord | None:
        text = self.registry.load_run(run_id)
        return None if text is None else self._decode(text)

    def _session_runs(self, session_id: str) -> list[RunRecord]:
        return [self._decode(t) for t in self.registry.load_session_runs(session_id)]

    def _open_session_run(self, session_id: str) -> RunRecord | None:
        """The newest open session-level run of ``session_id``."""
        for run in reversed(self._session_runs(session_id)):
            if run.kind == "session" and run.ended_at is None:
                return run
        return None

    def current_run(self, session_id: str) -> RunRecord | None:
        """The open session-level run for ``session_id``, if any."""
        return self._open_session_run(session_id)

    def _open_child(self, session_id: str, subagent_id: str) -> RunRecord | None:
        for run in reversed(self._session_runs(session_id)):
            if run.kind == "subagent" and run.subagent_id == subagent_id and run.ended_at is None:
                return run
        return None

    # ----- building ------------------------------------------------------------------------

    def _new_run(  # noqa: PLR0913 - one keyword per RunRecord input
        self,
        session_id: str,
        origin: Origin,
        *,
        kind: Literal["session", "subagent"],
        start: Literal["seen", "absent"],
        parent_run_id: str | None = None,
        source: str | None = None,
        parent_session_id: str | None = None,
        parent: str | None = None,
        subagent_id: str | None = None,
        subagent_type: str | None = None,
    ) -> RunRecord:
        if not session_id or len(session_id) > _MAX_ID:
            raise _bad_session_id()
        now = self._now()
        self.registry.get_or_create(origin.agent_id, harness=origin.harness, now=now)
        trace_id = trace_id_for(session_id)
        bare = new_run_context(
            agent_id=origin.agent_id,
            harness=origin.harness,
            project=origin.project,
            harness_version=origin.harness_version,
            session_id=session_id,
            parent_run_id=parent_run_id,
            now_ms=int(now.timestamp() * 1000),
            rng=self._rng,
        )
        span_id = digest(bare.run_id).removeprefix("sha256:")[:16]
        context = bare.model_copy(update={"traceparent": f"00-{trace_id}-{span_id}-01"})
        return self._save(
            RunRecord(
                context=context,
                kind=kind,
                trace_id=trace_id,
                start=start,
                source=source,
                parent_session_id=parent_session_id,
                parent=parent,
                subagent_id=subagent_id,
                subagent_type=subagent_type,
                started_at=now,
                last_activity=now,
            )
        )

    def _touch(self, run: RunRecord) -> RunRecord:
        now = self._now()
        if now <= run.last_activity:  # activity time never moves backward
            return run
        return self._save(run.model_copy(update={"last_activity": now}))

    def _ensure_session_run(self, session_id: str, origin: Origin) -> tuple[RunRecord, bool]:
        existing = self._open_session_run(session_id)
        if existing is not None:
            return self._touch(existing), False
        return self._new_run(session_id, origin, kind="session", start="absent"), True

    # ----- lifecycle -----------------------------------------------------------------------

    def start_session(
        self,
        session_id: str,
        origin: Origin,
        *,
        source: str,
        model: str | None = None,
        parent_session_id: str | None = None,
    ) -> Opened:
        """Open a run for a ``SessionStart`` (a new ULID every time, §10).

        A run still open for ``session_id`` (a resume or clear, with no ``SessionEnd`` before it) is ended
        first, and returned as ``previous`` so the caller writes its end records before this start. Its
        reason follows ``source`` (§10 table: ``resume`` and ``clear`` are ``completed``, else ``unknown``).

        ``parent_session_id`` is passed only when the harness exposes it. For ``resume`` and
        ``fork`` without it, the parent is ``null`` with ``parent: "not_reported_by_harness"``.
        """
        previous = self._end_open_run(session_id, claude_code_end_reason(source))
        parent_run_id: str | None = None
        parent: str | None = None
        if parent_session_id is not None:
            known = self._session_runs(parent_session_id)
            if known:
                parent_run_id = known[-1].context.run_id
        elif source in _LINKED_SOURCES:
            parent = PARENT_NOT_REPORTED
        run = self._new_run(
            session_id,
            origin,
            kind="session",
            start="seen",
            parent_run_id=parent_run_id,
            source=source,
            parent_session_id=parent_session_id,
            parent=parent,
        )
        event = SessionStarted(source=source, model=model, parent_session_id=parent_session_id, parent=parent)
        return Opened(run, event, previous)

    def observe(self, session_id: str, origin: Origin, *, subagent_id: str | None = None) -> Observed:
        """The run a tool event belongs to; opens one (``start: absent``) if there is none."""
        session_run, opened = self._ensure_session_run(session_id, origin)
        if subagent_id is None:
            return Observed(session_run, opened)
        child = self._open_child(session_id, subagent_id)
        if child is None:
            return Observed(session_run, opened, {"id": subagent_id, "type": None})
        child = self._touch(child)
        return Observed(child, opened, {"id": subagent_id, "type": child.subagent_type})

    def start_subagent(
        self,
        session_id: str,
        origin: Origin,
        *,
        subagent_id: str,
        subagent_type: str | None,
    ) -> SubagentOpened:
        """Open a child run for ``SubagentStart``. A repeated start returns the open child."""
        parent, _ = self._ensure_session_run(session_id, origin)
        child = self._open_child(session_id, subagent_id)
        if child is None:
            child = self._new_run(
                session_id,
                origin,
                kind="subagent",
                start="seen",
                parent_run_id=parent.context.run_id,
                subagent_id=subagent_id,
                subagent_type=subagent_type,
            )
        return SubagentOpened(child, SubagentStarted(subagent_id=subagent_id, subagent_type=subagent_type))

    def stop_subagent(
        self, session_id: str, *, subagent_id: str, subagent_type: str | None
    ) -> SubagentClosed | None:
        """Close the open child run. ``None`` when no such child is open (nothing is invented)."""
        child = self._open_child(session_id, subagent_id)
        if child is None:
            return None
        ended = self._save(child.model_copy(update={"ended_at": self._now(), "end_reason": "completed"}))
        kind = subagent_type if subagent_type is not None else child.subagent_type
        return SubagentClosed(ended, SubagentStopped(subagent_id=subagent_id, subagent_type=kind))

    def _close(self, run: RunRecord, reason: EndReason) -> Closed:
        """End ``run`` and its open children; each child's end is returned, for its ``subagent.stopped``."""
        now = self._now()
        stopped: list[SubagentClosed] = []
        for child in self._session_runs(run.context.session_id):
            if child.kind == "subagent" and child.ended_at is None:
                ended = self._save(child.model_copy(update={"ended_at": now, "end_reason": reason}))
                stopped.append(self._stopped(ended))
        ended_run = self._save(run.model_copy(update={"ended_at": now, "end_reason": reason}))
        return Closed(ended_run, SessionEnded(reason=reason), tuple(stopped))

    @staticmethod
    def _stopped(child: RunRecord) -> SubagentClosed:
        assert child.subagent_id is not None  # noqa: S101 - every subagent run has one
        return SubagentClosed(
            child, SubagentStopped(subagent_id=child.subagent_id, subagent_type=child.subagent_type)
        )

    def _end_open_run(self, session_id: str, reason: EndReason) -> Closed | None:
        run = self._open_session_run(session_id)
        return None if run is None else self._close(run, reason)

    def end_session(
        self,
        session_id: str,
        origin: Origin,
        *,
        reason: EndReason,
        harness_reason: str | None = None,
    ) -> Closed:
        """End the open run with ``reason``. A run opened here has ``start: absent`` (no invented start)."""
        run, _ = self._ensure_session_run(session_id, origin)
        closed = self._close(run, reason)
        return replace(closed, event=SessionEnded(reason=reason, harness_reason=harness_reason))

    def sweep_abandoned(
        self, abandoned_after_seconds: int, *, orphans: list[SubagentClosed] | None = None
    ) -> list[Closed]:
        """End runs with no end and no activity for the limit as ``abandoned`` (the daemon sweep).

        Each :class:`Closed` carries the subagent runs it ended. A stale subagent run whose session run
        had already ended is closed too; it is appended to ``orphans`` when the caller passes a list.
        """
        cutoff = self._now() - timedelta(seconds=abandoned_after_seconds)
        closed: list[Closed] = []
        stale = [r for r in map(self._decode, self.registry.load_open_runs()) if r.last_activity <= cutoff]
        for run in stale:
            if run.kind == "session":
                current = self.get_run(run.context.run_id)
                if current is not None and current.ended_at is None:
                    closed.append(self._close(current, "abandoned"))
        for run in stale:  # a child whose session run was already ended
            current = self.get_run(run.context.run_id)
            if current is not None and current.ended_at is None:
                ended = self._save(
                    current.model_copy(update={"ended_at": self._now(), "end_reason": "abandoned"})
                )
                if orphans is not None and ended.kind == "subagent":
                    orphans.append(self._stopped(ended))
        return closed

    def parent_chain(self, run_id: str) -> list[RunRecord]:
        """The ancestors of ``run_id`` by ``parent_run_id``, nearest first. Stops on a cycle."""
        chain: list[RunRecord] = []
        seen = {run_id}
        run = self.get_run(run_id)
        next_id = None if run is None else run.context.parent_run_id
        while next_id is not None and next_id not in seen:
            seen.add(next_id)
            parent = self.get_run(next_id)
            if parent is None:
                break
            chain.append(parent)
            next_id = parent.context.parent_run_id
        return chain
