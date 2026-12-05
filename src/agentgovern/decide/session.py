"""Session state for one decision (design/decide.md §6.2, §6.4; Q10, Q11).

In 0.1.0 session state is the agent's registry ``status`` and whether the run is a subagent; the
agent's ``agent_class`` comes from the same registry read, because a human sets it there (Q10). The
class a harness reports (Claude Code's ``agent_type``) is never used.

The session store is the registry. The entry is read once per decision with no cache, so no cached
value can change an outcome (PRD 12 §4). Any failure to read it raises
:class:`SessionStoreUnavailable`, which the engine turns into a deny with
``session_store_unavailable`` (§8.1). An agent the registry does not know reads as ``unknown``.
"""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, Protocol

from agentgovern.context import RunContext
from agentgovern.registry import AgentRegistry, lookup, registry_db

__all__ = [
    "UNKNOWN",
    "RegistrySessions",
    "SessionReader",
    "SessionState",
    "SessionStoreUnavailable",
    "StaticSessions",
]

#: The status and class of an agent the registry has no entry or no class for.
UNKNOWN = "unknown"


@dataclass(frozen=True)
class SessionState:
    """What the registry and the run context say about the agent, for one decision."""

    #: ``probation``, ``classified``, ``retired``, or ``unknown`` when the registry has no entry.
    agent_status: str
    #: ``RunContext.parent_run_id is not None``.
    is_subagent: bool
    #: The class a human set in the registry, else ``unknown``.
    agent_class: str = UNKNOWN


class SessionStoreUnavailable(Exception):  # noqa: N818 - named for its reason code
    """The registry could not be read; the decision is denied ``session_store_unavailable``."""

    reason_code: ClassVar[str] = "session_store_unavailable"


class SessionReader(Protocol):
    """Reads the session state of one decision. Raises :class:`SessionStoreUnavailable` only."""

    def read(self, ctx: RunContext) -> SessionState: ...


class RegistrySessions:
    """Session state from the registry of one store (``<store>/registry/registry.db``).

    Every read is :func:`agentgovern.registry.lookup`: read only, no write lock, a short busy wait,
    and nothing created or repaired. Only on the first read, and only when the store has no registry
    file at all, is an empty registry created, as the daemon and library mode do when they start
    (a LangGraph store has none until then). A registry removed or damaged after that is unavailable.
    """

    def __init__(self, store: Path) -> None:
        self._store = store
        self._ready = False
        self._lock = threading.Lock()

    def _prepare(self) -> None:
        with self._lock:
            if self._ready:
                return
            if not os.path.lexists(registry_db(self._store)):
                AgentRegistry(self._store)
            self._ready = True

    def read(self, ctx: RunContext) -> SessionState:
        try:
            self._prepare()
            entry = lookup(self._store, ctx.agent_id)
        except Exception as exc:  # any read failure fails closed (design §6.4)
            raise SessionStoreUnavailable(type(exc).__name__) from exc
        subagent = ctx.parent_run_id is not None
        if entry is None:
            return SessionState(agent_status=UNKNOWN, is_subagent=subagent)
        return SessionState(
            agent_status=entry.status, is_subagent=subagent, agent_class=entry.agent_class or UNKNOWN
        )


class StaticSessions:
    """A fixed session state, for offline replays (golden decisions take it from the case)."""

    def __init__(self, state: SessionState) -> None:
        self._state = state

    def read(self, ctx: RunContext) -> SessionState:
        return self._state
