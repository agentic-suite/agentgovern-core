"""6.5 The SQLite approval store: files, create, CAS, consume, timers, events (AP-1, AP-8; §8.2 to §8.4)."""

from __future__ import annotations

import os
import sqlite3
import stat
import threading
from collections.abc import Callable, Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from agentgovern.approve.contract import Quorum, State, resolution_for
from agentgovern.approve.store import Event
from agentgovern.approve.store import sqlite as sqlite_store
from agentgovern.approve.store.sqlite import CLAIMS_KEY_NAME, DB_NAME
from agentgovern.errors import AgentgovernError
from tests.approve.store.support import START, Env, make_request, open_env

pytestmark = pytest.mark.req("AP-1", "AP-8")

THREADS = 8


@pytest.fixture
def env(tmp_path: Path) -> Iterator[Env]:
    e = open_env(tmp_path)
    yield e
    e.close()


def db_path(env: Env) -> Path:
    return env.root / "approvals" / DB_NAME


def race(work: Callable[[int], Any], n: int = THREADS) -> list[Any]:
    """Run ``work(i)`` on ``n`` threads released together; return each result in order."""
    out: list[Any] = [None] * n
    gate = threading.Barrier(n)

    def run(i: int) -> None:
        gate.wait()
        try:
            out[i] = work(i)
        except BaseException as exc:
            out[i] = exc

    threads = [threading.Thread(target=run, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return out


# ---------------------------------------------------------------- the files (§8.2)


def test_the_database_is_0600_in_a_0700_directory_in_wal_mode(env: Env) -> None:
    path = db_path(env)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    con = sqlite3.connect(path)
    try:
        assert con.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    finally:
        con.close()


def test_a_loose_database_is_refused(tmp_path: Path) -> None:
    e = open_env(tmp_path)
    e.store.create_or_get_by_identity(make_request())
    e.close()
    os.chmod(db_path(e), 0o644)
    with pytest.raises(AgentgovernError) as err:
        open_env(tmp_path)
    assert err.value.reason == "store_mode_loose"


def test_a_loose_sidecar_is_refused(tmp_path: Path) -> None:
    e = open_env(tmp_path)
    holder = sqlite3.connect(db_path(e))  # an open reader keeps the -wal and -shm files alive
    try:
        holder.execute("BEGIN")
        holder.execute("SELECT COUNT(*) FROM requests").fetchone()
        e.store.create_or_get_by_identity(make_request())
        wal = db_path(e).with_name(DB_NAME + "-wal")
        assert wal.exists()
        os.chmod(wal, 0o644)
        with pytest.raises(AgentgovernError) as err:
            e.store.create_or_get_by_identity(make_request("other"))
        assert err.value.reason == "store_mode_loose"
    finally:
        holder.close()
        e.close()


def test_a_symlinked_database_is_refused(tmp_path: Path) -> None:
    e = open_env(tmp_path)
    e.close()
    real = tmp_path / "elsewhere.db"
    real.write_bytes(b"")
    os.chmod(real, 0o600)
    db_path(e).unlink()
    db_path(e).symlink_to(real)
    with pytest.raises(AgentgovernError) as err:
        open_env(tmp_path)
    assert err.value.reason == "approval_store_unavailable"


def test_a_database_that_is_not_sqlite_is_unavailable(tmp_path: Path) -> None:
    e = open_env(tmp_path)
    e.close()
    for suffix in ("", "-wal", "-shm"):
        db_path(e).with_name(DB_NAME + suffix).unlink(missing_ok=True)
    db_path(e).write_bytes(b"this is not a database" * 100)
    os.chmod(db_path(e), 0o600)
    with pytest.raises(AgentgovernError) as err:
        open_env(tmp_path)
    assert err.value.reason == "approval_store_unavailable"


def test_there_is_no_event_table_events_live_in_the_ledger(env: Env) -> None:
    """Q17 (a): the store has requests, claims, answers, the outbox and meta, and no history of its own."""
    con = sqlite3.connect(db_path(env))
    try:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    finally:
        con.close()
    assert {"requests", "claims", "answers", "outbox", "meta"} <= tables
    assert not {t for t in tables if "event" in t and t != "outbox"}


def test_a_closed_store_refuses_work(env: Env) -> None:
    env.store.close()
    with pytest.raises(RuntimeError, match="closed"):
        env.store.read("req_0123456789abcdef")


# ---------------------------------------------------------------- create (IN-63, Q22)


def test_a_new_request_is_pending_with_its_ids_and_trust(env: Env) -> None:
    created = env.store.create(make_request())
    rec = created.record
    assert created.created is True
    assert rec.state is State.PENDING
    assert rec.request_id.startswith("req_")
    assert len(rec.request_id) == 20
    assert (rec.tier, rec.graph_version) == (1, 1)
    assert rec.created_at == START.isoformat()
    assert rec.session_id == "s1"
    assert rec.trust["reason_code"].value == "unverified"
    assert env.store.read(rec.request_id) == rec


def test_the_same_identity_and_session_return_the_same_request(env: Env) -> None:
    first = env.store.create(make_request())
    again = env.store.create(make_request())
    assert (again.created, again.record.request_id) == (False, first.record.request_id)
    assert env.store.create_or_get_by_identity(make_request()).request_id == first.record.request_id
    assert len(env.store.list_pending()) == 1


def test_a_different_session_or_identity_is_a_new_request(env: Env) -> None:
    base = env.store.create_or_get_by_identity(make_request())
    other_session = env.store.create_or_get_by_identity(make_request(session="s2"))
    other_action = env.store.create_or_get_by_identity(make_request(identity="drop-other"))
    assert len({base.request_id, other_session.request_id, other_action.request_id}) == 3


def test_concurrent_identical_asks_make_one_request(env: Env) -> None:
    ids = race(lambda _i: env.store.create_or_get_by_identity(make_request()).request_id)
    assert len(set(ids)) == 1
    assert len(env.store.list_pending()) == 1


def test_the_window_is_the_requests_own_life_q22(env: Env) -> None:
    first = env.store.create_or_get_by_identity(make_request())
    env.advance(301)  # past expires_at: the window closed
    second = env.store.create_or_get_by_identity(make_request())
    assert second.request_id != first.request_id


def test_a_denied_request_is_returned_again_inside_the_window(env: Env) -> None:
    """Q22 (a): after a human deny an identical retry inside the window asks nobody again."""
    first = env.store.create_or_get_by_identity(make_request())
    assert env.store.cas_status(first.request_id, "pending", "denied")
    again = env.store.create_or_get_by_identity(make_request())
    assert (again.request_id, again.state) == (first.request_id, State.DENIED)


def test_an_approved_and_consumed_request_is_not_returned(env: Env) -> None:
    first = env.store.create_or_get_by_identity(make_request())
    assert env.store.cas_status(first.request_id, "pending", "approved")
    assert env.store.create_or_get_by_identity(make_request()).request_id == first.request_id
    assert env.store.consume(first.request_id, first.action_identity)
    assert env.store.create_or_get_by_identity(make_request()).request_id != first.request_id


def test_a_new_request_keeps_the_timers_and_quorum_it_is_given(env: Env) -> None:
    rec = env.store.create_or_get_by_identity(
        make_request(),
        quorum=Quorum(required=2, of=3),
        warn_at="2030-01-01T00:04:00+00:00",
        escalate_at="2030-01-01T00:02:00+00:00",
    )
    assert (rec.warn_at, rec.escalate_at) == ("2030-01-01T00:04:00+00:00", "2030-01-01T00:02:00+00:00")
    assert rec.quorum == Quorum(required=2, of=3)


def test_a_request_with_an_unknown_id_reads_as_none(env: Env) -> None:
    assert env.store.read("req_ffffffffffffffff") is None
    assert env.store.get("req_ffffffffffffffff") is None


def test_expires_at_is_immutable_in_the_database(env: Env) -> None:
    """§8.3: no SQL path updates it, and a test tries."""
    rec = env.store.create_or_get_by_identity(make_request())
    con = sqlite3.connect(db_path(env))
    try:
        with pytest.raises(sqlite3.DatabaseError, match="immutable"):
            con.execute(
                "UPDATE requests SET expires_us = expires_us + 1000 WHERE request_id = ?", (rec.request_id,)
            )
    finally:
        con.close()
    assert env.store.read(rec.request_id) == rec


def test_no_store_method_moves_expires_at(env: Env) -> None:
    rec = env.store.create_or_get_by_identity(make_request())
    env.store.cas_status(rec.request_id, "pending", "denied")
    after = env.store.read(rec.request_id)
    assert after is not None
    assert after.expires_at == rec.expires_at


# ---------------------------------------------------------------- compare and set (AP-1)


def test_cas_wins_once_among_many_threads(env: Env) -> None:
    rec = env.store.create_or_get_by_identity(make_request())
    wins = race(lambda _i: env.store.cas_status(rec.request_id, "pending", "denied"))
    assert wins.count(True) == THREADS - wins.count(False) == 1
    got = env.store.read(rec.request_id)
    assert got is not None
    assert got.state is State.DENIED


def test_cas_from_the_wrong_state_or_an_unknown_request_changes_nothing(env: Env) -> None:
    rec = env.store.create_or_get_by_identity(make_request())
    assert env.store.cas_status(rec.request_id, "approved", "denied") is False
    assert env.store.cas_status("req_ffffffffffffffff", "pending", "denied") is False
    with pytest.raises(ValueError, match="not a valid"):
        env.store.cas_status(rec.request_id, "pending", "half_approved")
    got = env.store.read(rec.request_id)
    assert got is not None
    assert got.state is State.PENDING


def test_cas_writes_the_resolution_and_queues_its_event_in_one_commit(env: Env) -> None:
    rec = env.store.create_or_get_by_identity(make_request())
    stamp = env.store.now().isoformat()
    res = resolution_for(
        "cancelled", request_id=rec.request_id, action_identity=rec.action_identity, decided_at=stamp
    )
    event = Event(
        "agentgovern.approval.cancelled.v1", {"request_id": rec.request_id}, rec.ctx.model_dump(mode="json")
    )
    assert env.store.cas_status(rec.request_id, "pending", "cancelled", resolution=res, event=event)
    got = env.store.read(rec.request_id)
    assert got is not None
    assert (got.state, got.resolution, got.decided_at) == (State.CANCELLED, res, stamp)
    assert "agentgovern.approval.cancelled.v1" not in env.types()  # queued, not yet in the ledger
    assert env.store.flush_outbox() == 0
    assert env.types().count("agentgovern.approval.cancelled.v1") == 1
    assert env.store.flush_outbox() == 0
    assert env.types().count("agentgovern.approval.cancelled.v1") == 1


def test_a_down_ledger_leaves_the_event_queued_and_the_change_held(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    rec = env.store.create_or_get_by_identity(make_request())
    event = Event(
        "agentgovern.approval.cancelled.v1", {"request_id": rec.request_id}, rec.ctx.model_dump(mode="json")
    )
    assert env.store.cas_status(rec.request_id, "pending", "cancelled", event=event)

    def down(*_a: Any, **_k: Any) -> None:
        raise AgentgovernError("audit_sink_error", what="down", now="nothing", next_step="fix")

    monkeypatch.setattr(env.ledger, "append", down)
    assert env.store.flush_outbox() == 1  # still queued, no exception
    monkeypatch.undo()
    assert env.store.flush_outbox() == 0
    assert env.types().count("agentgovern.approval.cancelled.v1") == 1


# ---------------------------------------------------------------- consume (AP-2, §9.2)


def approved(env: Env, **over: Any) -> Any:
    rec = env.store.create_or_get_by_identity(make_request(**over))
    assert env.store.cas_status(rec.request_id, "pending", "approved")
    return rec


def test_consume_is_single_use(env: Env) -> None:
    rec = approved(env)
    assert env.store.consume(rec.request_id, rec.action_identity) is True
    assert env.store.consume(rec.request_id, rec.action_identity) is False
    got = env.store.read(rec.request_id)
    assert got is not None
    assert got.consumed_at == START.isoformat()


def test_consume_wins_once_among_many_threads(env: Env) -> None:
    rec = approved(env)
    wins = race(lambda _i: env.store.consume(rec.request_id, rec.action_identity))
    assert wins.count(True) == 1


def test_consume_needs_the_same_identity_and_an_approved_request(env: Env) -> None:
    rec = approved(env)
    other = "sha256:" + "01" * 32
    assert env.store.consume(rec.request_id, other) is False
    pend = env.store.create_or_get_by_identity(make_request(identity="not-approved"))
    assert env.store.consume(pend.request_id, pend.action_identity) is False
    assert env.store.consume("req_ffffffffffffffff", other) is False


def test_consume_refuses_an_approval_past_its_deadline_with_no_scheduler(env: Env) -> None:
    """§9.2: without the deadline check an unconsumed approval would outlive its request."""
    rec = approved(env)
    env.advance(301)
    assert env.store.consume(rec.request_id, rec.action_identity) is False


# ---------------------------------------------------------------- lazy expiry (§10.3)


def test_a_read_after_the_deadline_expires_a_pending_request(env: Env) -> None:
    rec = env.store.create_or_get_by_identity(make_request())
    env.advance(300)
    got = env.store.get(rec.request_id)
    assert got is not None
    assert got.state is State.EXPIRED
    assert got.resolution is not None
    assert (got.resolution.status, got.resolution.reason_code) == ("expired", "human_approval_timeout")
    assert env.types().count("agentgovern.approval.expired.v1") == 1
    assert env.store.get(rec.request_id) == got  # idempotent: no second event
    assert env.types().count("agentgovern.approval.expired.v1") == 1


def test_a_read_before_the_deadline_leaves_it_pending(env: Env) -> None:
    rec = env.store.create_or_get_by_identity(make_request())
    env.advance(299)
    got = env.store.get(rec.request_id)
    assert got is not None
    assert got.state is State.PENDING


def test_list_pending_leaves_out_an_overdue_request(env: Env) -> None:
    env.store.create_or_get_by_identity(make_request())
    assert len(env.store.list_pending()) == 1
    env.advance(301)
    assert env.store.list_pending() == []


# ---------------------------------------------------------------- events (Q17)


def test_append_event_returns_the_ledger_seq(env: Env) -> None:
    rec = env.store.create_or_get_by_identity(make_request())
    event = Event(
        "agentgovern.approval.requested.v1", {"request_id": rec.request_id}, rec.ctx.model_dump(mode="json")
    )
    seq = env.store.append_event(event)
    assert env.records()[seq]["type"] == "agentgovern.approval.requested.v1"
    assert env.store.append_event(event) == seq + 1


def test_event_seqs_have_no_gap_under_concurrent_writers(env: Env) -> None:
    rec = env.store.create_or_get_by_identity(make_request())
    ctx = rec.ctx.model_dump(mode="json")

    def write(i: int) -> list[int]:
        return [
            env.store.append_event(Event("agentgovern.approval.requested.v1", {"i": i, "n": n}, ctx))
            for n in range(5)
        ]

    seqs = sorted(s for got in race(write) for s in got)
    assert seqs == list(range(seqs[0], seqs[0] + THREADS * 5))


def test_export_session_reads_the_ledger_by_session(env: Env) -> None:
    a = env.store.create_or_get_by_identity(make_request(session="s1"))
    b = env.store.create_or_get_by_identity(make_request(session="s2"))
    for rec in (a, b, a):
        env.store.append_event(
            Event(
                "agentgovern.approval.requested.v1",
                {"request_id": rec.request_id},
                rec.ctx.model_dump(mode="json"),
            )
        )
    got = list(env.store.export_session("s1"))
    assert [e.payload["request_id"] for e in got] == [a.request_id, a.request_id]
    assert all(e.seq is not None for e in got)
    assert list(env.store.export_session("nobody")) == []


# ---------------------------------------------------------------- timers (AP-5)


def test_due_lists_overdue_timers_oldest_first(env: Env) -> None:
    rec = env.store.create_or_get_by_identity(
        make_request(), warn_at="2030-01-01T00:04:00+00:00", escalate_at="2030-01-01T00:02:00+00:00"
    )
    assert env.store.due(START) == []
    got = env.store.due(START + timedelta(seconds=250))
    assert [(d.request_id, d.kind) for d in got] == [(rec.request_id, "escalate"), (rec.request_id, "warn")]
    assert [d.kind for d in env.store.due(START + timedelta(seconds=300))] == ["escalate", "warn", "expire"]
    assert [d.kind for d in env.store.due(START + timedelta(seconds=300), frozenset({"warn"}))] == ["warn"]


def test_mark_fired_is_exactly_once_and_survives_a_reopen(tmp_path: Path) -> None:
    e = open_env(tmp_path)
    rec = e.store.create_or_get_by_identity(make_request(), warn_at="2030-01-01T00:04:00+00:00")
    late = START + timedelta(seconds=270)
    e2 = e.reopen()
    assert [d.kind for d in e2.store.due(late)] == ["warn"]  # the timer is persisted, not in memory
    wins = race(lambda _i: e2.store.mark_fired(rec.request_id, "warn"))
    assert wins.count(True) == 1
    e3 = e2.reopen()
    assert e3.store.due(late) == []
    assert e3.store.mark_fired(rec.request_id, "warn") is False
    e3.close()


def test_expiry_is_not_a_fired_timer(env: Env) -> None:
    rec = env.store.create_or_get_by_identity(make_request())
    with pytest.raises(ValueError, match="state change"):
        env.store.mark_fired(rec.request_id, "expire")
    assert env.store.mark_fired(rec.request_id, "warn") is False  # no warn timer was set


def test_a_resolved_request_has_no_timers(env: Env) -> None:
    rec = env.store.create_or_get_by_identity(make_request(), warn_at="2030-01-01T00:04:00+00:00")
    env.store.cas_status(rec.request_id, "pending", "denied")
    assert env.store.due(START + timedelta(hours=1)) == []
    assert env.store.mark_fired(rec.request_id, "warn") is False
    assert env.store.next_timer() is None


def test_next_timer_is_the_earliest_unfired_instant(env: Env) -> None:
    assert env.store.next_timer() is None
    env.store.create_or_get_by_identity(make_request(), warn_at="2030-01-01T00:04:00+00:00")
    assert env.store.next_timer() == START + timedelta(minutes=4)
    first = env.store.create_or_get_by_identity(
        make_request(identity="x"), warn_at="2030-01-01T00:01:00+00:00"
    )
    assert env.store.next_timer() == START + timedelta(minutes=1)
    env.store.mark_fired(first.request_id, "warn")
    assert env.store.next_timer() == START + timedelta(minutes=4)


# ---------------------------------------------------------------- the decided seq (Q20)


def test_the_decided_seq_is_remembered(env: Env) -> None:
    rec = env.store.create_or_get_by_identity(make_request())
    assert env.store.decided_seq(rec.request_id) is None
    env.store.note_decided(rec.request_id, 12)
    assert env.store.decided_seq(rec.request_id) == 12
    assert env.store.decided_seq("req_ffffffffffffffff") is None


def test_the_claims_key_is_made_0600_on_first_use(env: Env) -> None:
    key = env.root / "secrets" / CLAIMS_KEY_NAME
    assert stat.S_ISREG(key.stat().st_mode)
    assert stat.S_IMODE(key.stat().st_mode) == 0o600
    assert len(key.read_bytes()) == 32


# ---------------------------------------------------------------- files that are not what they claim (7.C)


def test_a_sidecar_that_is_a_link_is_refused(tmp_path: Path) -> None:
    db = tmp_path / DB_NAME
    (tmp_path / "elsewhere").write_bytes(b"")
    (tmp_path / (DB_NAME + "-wal")).symlink_to(tmp_path / "elsewhere")
    with pytest.raises(AgentgovernError) as err:
        sqlite_store._check_sidecars(db)
    assert err.value.reason == "approval_store_unavailable"


def claims_key(e: Env) -> Path:
    return e.root / "secrets" / CLAIMS_KEY_NAME


def test_a_claims_key_that_is_a_link_is_refused(tmp_path: Path) -> None:
    e = open_env(tmp_path)
    e.close()
    key = claims_key(e)
    key.unlink()
    (tmp_path / "planted").write_bytes(b"k" * 32)
    key.symlink_to(tmp_path / "planted")
    with pytest.raises(AgentgovernError) as err:
        sqlite_store._load_claims_key(e.root)
    assert err.value.reason == "approval_store_unavailable"


def test_a_loose_claims_key_is_refused(tmp_path: Path) -> None:
    e = open_env(tmp_path)
    e.close()
    os.chmod(claims_key(e), 0o644)
    with pytest.raises(AgentgovernError) as err:
        sqlite_store._load_claims_key(e.root)
    assert err.value.reason == "store_mode_loose"


def test_a_damaged_claims_key_is_replaced(tmp_path: Path) -> None:
    e = open_env(tmp_path)
    e.close()
    key = claims_key(e)
    key.write_bytes(b"short")
    fresh = sqlite_store._load_claims_key(e.root)
    assert len(fresh) == 32
    assert key.read_bytes() == fresh
    assert stat.S_IMODE(key.stat().st_mode) == 0o600


def test_a_database_from_another_version_is_refused(tmp_path: Path) -> None:
    e = open_env(tmp_path)
    e.close()
    con = sqlite3.connect(db_path(e))
    try:
        con.execute("UPDATE meta SET value = '999' WHERE key = 'schema_version'")
        con.commit()
    finally:
        con.close()
    with pytest.raises(AgentgovernError) as err:
        open_env(tmp_path)
    assert err.value.reason == "approval_store_unavailable"
    assert "another version" in str(err.value)
