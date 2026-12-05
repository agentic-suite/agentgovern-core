"""Session state read from the registry (design/decide.md §6.2, §6.4; Q10, Q11; WBS 3.8).

:func:`open_reader` is the seam the engine opens once per store. In 0.1.0 session state is the
agent's registry ``status`` and whether the run is a subagent; the agent's ``agent_class`` comes from
the same registry read, because a human sets it there (Q10). The class a harness reports (Claude
Code's ``agent_type``, carried in ``principal.agent_class``) is never used.

The session store is the registry. The entry is read once per decision with no cache, so no cached
value can change an outcome (PRD 12 §4). Any failure to read it raises
:class:`SessionStoreUnavailable`, which the engine denies ``session_store_unavailable`` (§8.1). An
agent the registry does not know reads as ``unknown``.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

from agentgovern.decide.candidate import SessionState
from agentgovern.registry import AgentRegistry, lookup, registry_db

if TYPE_CHECKING:
    from agentgovern.action import Action
    from agentgovern.clock import Clock
    from agentgovern.context import RunContext

__all__ = ["UNKNOWN", "RegistrySessions", "SessionStoreUnavailable", "StaticSessions", "open_reader"]

#: The status and class of an agent the registry has no entry or no class for.
UNKNOWN = "unknown"


class SessionStoreUnavailable(Exception):  # noqa: N818 - named for its reason code
    """The registry could not be read; the decision is denied ``session_store_unavailable``."""

    reason_code: ClassVar[str] = "session_store_unavailable"


class RegistrySessions:
    """Session state from the registry of one store (``<store>/registry/registry.db``).

    Every read is :func:`agentgovern.registry.lookup`: read only, no write lock, a short busy wait,
    and nothing created or repaired. Only on the first read, and only when the store has no registry
    file at all, is an empty registry created, as the daemon and library mode do when they start
    (a LangGraph store has none until then). A registry removed or damaged after that is unavailable.
    """

    def __init__(self, store: Path, clock: Clock | None = None) -> None:
        self._store = store
        self._clock = clock
        self._ready = False
        self._lock = threading.Lock()

    def prepare(self) -> None:
        """Open the store: create an empty registry when the store has none. Once; the engine times it
        as loading, not evaluation (Q17), so a first decision on a slow disk is not a timeout."""
        with self._lock:
            if self._ready:
                return
            if not os.path.lexists(registry_db(self._store)):
                AgentRegistry(self._store, self._clock)
            self._ready = True

    def read(self, action: Action, ctx: RunContext) -> SessionState:
        try:
            self.prepare()
            entry = lookup(self._store, ctx.agent_id)
        except Exception as exc:  # any read failure fails closed (design §6.4)
            raise SessionStoreUnavailable(type(exc).__name__) from exc
        subagent = ctx.parent_run_id is not None
        if entry is None:
            return SessionState(agent_status=UNKNOWN, agent_class=UNKNOWN, is_subagent=subagent)
        return SessionState(
            agent_status=entry.status, agent_class=entry.agent_class or UNKNOWN, is_subagent=subagent
        )


class StaticSessions:
    """A fixed session state, for offline replays (golden decisions take it from the case, §17.2)."""

    def __init__(self, state: SessionState) -> None:
        self._state = state

    def read(self, action: Action, ctx: RunContext) -> SessionState:
        return self._state


def open_reader(store: Path, clock: Clock) -> RegistrySessions:
    """The session reader for ``store``: the agent's registry entry, once per decision."""
    return RegistrySessions(store, clock)
