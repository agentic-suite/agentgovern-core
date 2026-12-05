"""Session state for a decision: read from the registry once per decision, never cached; any read
failure is ``session_store_unavailable`` (design/decide.md §6.2, §6.4, §8.4; Q10, Q11).
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from agentgovern.action import Action, ActionName, Producer
from agentgovern.clock import FakeClock
from agentgovern.context import RunContext
from agentgovern.decide import session
from agentgovern.decide.candidate import SessionState
from agentgovern.decide.session import (
    RegistrySessions,
    SessionStoreUnavailable,
    StaticSessions,
    open_reader,
)
from agentgovern.registry import AgentRegistry, new_run_context

pytestmark = pytest.mark.req("DE-13", "DE-7")

PARENT = "01JF0000000000000000000000"


def _ctx(agent: str = "agent-a", *, parent: str | None = None) -> RunContext:
    return new_run_context(agent_id=agent, harness="raw", project="/p", parent_run_id=parent, now_ms=1)


def _action(ctx: RunContext) -> Action:
    """An action whose principal carries a harness-reported class the reader must ignore (Q10)."""
    return Action.build(
        id="call-1",
        principal={"agent_id": ctx.agent_id, "agent_class": "general-purpose"},
        action=ActionName(domain="fs", verb="read"),
        resource={"tool": "read", "target": "/p/a.txt"},
        arguments={},
        ctx=ctx,
        producer=Producer(kind="hook", name="test", version="1"),
    )


def _read(sessions: RegistrySessions | StaticSessions, ctx: RunContext) -> SessionState:
    return sessions.read(_action(ctx), ctx)


def _registry(store: Path) -> AgentRegistry:
    reg = AgentRegistry(store)
    reg.get_or_create("agent-a", harness="raw")
    return reg


def _db(store: Path) -> Path:
    return store / "registry" / "registry.db"


# ---- what the state holds ------------------------------------------------------------------------


def test_a_new_agent_is_on_probation_with_no_class(tmp_path: Path) -> None:
    _registry(tmp_path)
    assert _read(RegistrySessions(tmp_path), _ctx()) == SessionState(
        agent_status="probation", is_subagent=False, agent_class="unknown"
    )


def test_class_and_status_come_from_the_registry(tmp_path: Path) -> None:
    _registry(tmp_path).set_class("agent-a", "support")
    state = _read(RegistrySessions(tmp_path), _ctx())
    assert (state.agent_status, state.agent_class) == ("classified", "support")


def test_a_retired_agent_reads_retired(tmp_path: Path) -> None:
    _registry(tmp_path).retire("agent-a")
    assert _read(RegistrySessions(tmp_path), _ctx()).agent_status == "retired"


def test_an_agent_the_registry_does_not_know_is_unknown(tmp_path: Path) -> None:
    _registry(tmp_path)
    state = _read(RegistrySessions(tmp_path), _ctx("someone-else"))
    assert (state.agent_status, state.agent_class) == ("unknown", "unknown")


def test_is_subagent_comes_from_the_run_context(tmp_path: Path) -> None:
    _registry(tmp_path)
    sessions = RegistrySessions(tmp_path)
    assert _read(sessions, _ctx(parent=PARENT)).is_subagent is True
    assert _read(sessions, _ctx()).is_subagent is False


def test_every_read_goes_to_the_registry(tmp_path: Path) -> None:
    """PRD 12 §4: no cached value can change an outcome, so a class change shows on the next call."""
    reg = _registry(tmp_path)
    sessions = RegistrySessions(tmp_path)
    assert _read(sessions, _ctx()).agent_class == "unknown"
    reg.set_class("agent-a", "billing")
    assert _read(sessions, _ctx()).agent_class == "billing"


def test_a_store_that_never_had_a_registry_gets_one(tmp_path: Path) -> None:
    """LangGraph stores have no registry until something opens it, as the daemon and library do."""
    state = _read(RegistrySessions(tmp_path / "store"), _ctx())
    assert state.agent_status == "unknown"
    assert _db(tmp_path / "store").is_file()


# ---- failures: session_store_unavailable (§8.4) -------------------------------------------------


def test_the_failure_carries_its_reason_code() -> None:
    assert SessionStoreUnavailable.reason_code == "session_store_unavailable"


def test_a_registry_removed_after_start_is_unavailable_and_not_recreated(tmp_path: Path) -> None:
    _registry(tmp_path)
    sessions = RegistrySessions(tmp_path)
    _read(sessions, _ctx())
    for name in ("", "-wal", "-shm"):
        _db(tmp_path).with_name(f"registry.db{name}").unlink(missing_ok=True)
    with pytest.raises(SessionStoreUnavailable):
        _read(sessions, _ctx())
    assert not _db(tmp_path).exists()


def test_a_locked_registry_is_unavailable(tmp_path: Path) -> None:
    _registry(tmp_path)
    sessions = RegistrySessions(tmp_path)
    holder = sqlite3.connect(_db(tmp_path), isolation_level=None)
    try:
        holder.execute("PRAGMA locking_mode=EXCLUSIVE")
        holder.execute("BEGIN EXCLUSIVE")
        holder.execute("UPDATE agents SET doc = doc")
        with pytest.raises(SessionStoreUnavailable):
            _read(sessions, _ctx())
    finally:
        holder.execute("ROLLBACK")
        holder.close()


@pytest.mark.parametrize("damage", ["garbage", "wrong_schema"])
def test_a_corrupt_or_foreign_registry_is_unavailable(tmp_path: Path, damage: str) -> None:
    _registry(tmp_path)
    if damage == "garbage":
        for name in ("-wal", "-shm"):
            _db(tmp_path).with_name(f"registry.db{name}").unlink(missing_ok=True)
        _db(tmp_path).write_bytes(b"not sqlite" * 100)
    else:
        con = sqlite3.connect(_db(tmp_path), isolation_level=None)
        try:
            con.execute("ALTER TABLE agents RENAME TO other")
        finally:
            con.close()
    with pytest.raises(SessionStoreUnavailable):
        _read(RegistrySessions(tmp_path), _ctx())


def test_a_store_that_cannot_be_opened_is_unavailable_until_it_can(tmp_path: Path) -> None:
    blocker = tmp_path / "store"
    blocker.write_text("a file where the store should be")
    sessions = RegistrySessions(blocker)
    with pytest.raises(SessionStoreUnavailable):
        _read(sessions, _ctx())
    blocker.unlink()
    assert _read(sessions, _ctx()).agent_status == "unknown"  # the next decision tries again


def test_any_error_inside_the_read_is_unavailable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _registry(tmp_path)

    def boom(*_a: object, **_k: object) -> None:
        raise RuntimeError("not a registry error")

    monkeypatch.setattr(session, "lookup", boom)
    with pytest.raises(SessionStoreUnavailable):
        _read(RegistrySessions(tmp_path), _ctx())


# ---- a fixed state, for offline replays (golden decisions, §17.2) --------------------------------


def test_open_reader_is_the_engine_seam(tmp_path: Path) -> None:
    _registry(tmp_path).set_class("agent-a", "support")
    reader = open_reader(tmp_path, FakeClock())
    assert isinstance(reader, RegistrySessions)
    assert _read(reader, _ctx()).agent_class == "support"


def test_the_class_a_harness_reports_is_never_used(tmp_path: Path) -> None:
    _registry(tmp_path)
    assert _read(RegistrySessions(tmp_path), _ctx()).agent_class == "unknown"  # not "general-purpose"


def test_static_sessions_return_their_state() -> None:
    state = SessionState(agent_status="classified", is_subagent=True, agent_class="support")
    assert _read(StaticSessions(state), _ctx()) == state
