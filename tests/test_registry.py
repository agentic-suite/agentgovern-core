"""Agent registry and session model (design/base.md §5, WBS 0.8, D-59, D-37)."""

from __future__ import annotations

import hashlib
import json
import os
import random
import sqlite3
import stat
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from agentgovern import registry
from agentgovern.clock import FakeClock
from agentgovern.context import RunContext
from agentgovern.errors import AgentgovernError
from agentgovern.registry import (
    AgentEntry,
    AgentRegistry,
    agent_id_for,
    derive_agent_id,
    lookup,
    new_run_context,
    registry_db,
)

pytestmark = pytest.mark.req("IN-9", "IN-9a")

T0 = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)


@pytest.fixture
def paths(tmp_path: Path) -> tuple[Path, Path]:
    project = tmp_path / "proj"
    project.mkdir()
    exe = tmp_path / "bin" / "agent"
    exe.parent.mkdir()
    exe.write_text("#!/bin/sh\n")
    return project, exe


def golden(harness: str, project: Path, exe: Path) -> str:
    raw = json.dumps(
        [harness, os.path.realpath(project), os.path.realpath(exe)], separators=(",", ":"), ensure_ascii=False
    ).encode()
    return f"{harness}:" + hashlib.sha256(raw).hexdigest()[:16]


def test_derive_matches_independent_golden(paths: tuple[Path, Path]) -> None:
    project, exe = paths
    got = derive_agent_id("claude_code", project, exe)
    assert got == golden("claude_code", project, exe)
    assert got == derive_agent_id("claude_code", project, exe)


def test_derive_uses_realpath(paths: tuple[Path, Path], tmp_path: Path) -> None:
    project, exe = paths
    link = tmp_path / "link"
    link.symlink_to(project)
    assert derive_agent_id("raw", link, exe) == derive_agent_id("raw", project, exe)


def test_different_project_or_harness_differs(paths: tuple[Path, Path], tmp_path: Path) -> None:
    project, exe = paths
    other = tmp_path / "other"
    other.mkdir()
    base = derive_agent_id("raw", project, exe)
    assert derive_agent_id("raw", other, exe) != base
    assert derive_agent_id("mcp", project, exe) != base


def test_explicit_name_wins_and_is_validated(paths: tuple[Path, Path]) -> None:
    project, exe = paths
    assert agent_id_for("my.agent:1_x-y", "raw", project, exe) == "my.agent:1_x-y"
    assert agent_id_for(None, "raw", project, exe) == derive_agent_id("raw", project, exe)
    for bad in ("", "has space", "a/b", "x" * 129, "naïve"):
        with pytest.raises(AgentgovernError) as err:
            agent_id_for(bad, "raw", project, exe)
        assert err.value.reason == "identifier_invalid"
    assert agent_id_for("x" * 128, "raw", project, exe) == "x" * 128


def test_entry_model_defaults_and_strictness() -> None:
    e = AgentEntry(agent_id="a", first_seen=T0, last_seen=T0)
    assert e.agent_class is None
    assert e.status == "probation"
    assert e.runs == []
    assert e.credential_sessions == []
    assert e.identity is None
    assert AgentEntry.SCHEMA_ID == "agentgovern.agent.v1"
    with pytest.raises(ValidationError):
        AgentEntry(agent_id="a", first_seen=T0, last_seen=T0, bogus=1)
    with pytest.raises(ValidationError):
        AgentEntry(agent_id="a", first_seen=datetime(2026, 1, 1), last_seen=T0)
    with pytest.raises(ValidationError):
        AgentEntry(agent_id="a", first_seen=T0, last_seen=T0, status="nope")


def test_entry_identity_is_stored_as_digest() -> None:
    e = AgentEntry.with_identity("a", T0, {"workload": "spiffe://x"})
    assert e.identity is not None
    assert e.identity.startswith("sha256:")
    assert "spiffe" not in e.model_dump_json()


def test_db_created_with_mode_0600(tmp_path: Path) -> None:
    reg = AgentRegistry(tmp_path / "store", FakeClock(T0))
    db = tmp_path / "store" / "registry" / "registry.db"
    assert db.is_file()
    assert stat.S_IMODE(db.stat().st_mode) == 0o600
    assert stat.S_IMODE(db.parent.stat().st_mode) == 0o700
    reg.get_or_create("a", harness="raw")
    for side in db.parent.glob("registry.db-*"):
        assert stat.S_IMODE(side.stat().st_mode) == 0o600
    assert sqlite3.connect(db).execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_existing_loose_db_is_refused(tmp_path: Path) -> None:
    AgentRegistry(tmp_path, FakeClock(T0))
    db = tmp_path / "registry" / "registry.db"
    db.chmod(0o644)
    with pytest.raises(AgentgovernError) as err:
        AgentRegistry(tmp_path, FakeClock(T0))
    assert err.value.reason == "store_mode_loose"


def test_reopen_keeps_entries(tmp_path: Path) -> None:
    AgentRegistry(tmp_path, FakeClock(T0)).get_or_create("a", harness="raw")
    assert AgentRegistry(tmp_path, FakeClock(T0)).get("a") is not None


def test_get_or_create_first_seen_stable_last_seen_moves(tmp_path: Path) -> None:
    clock = FakeClock(T0)
    reg = AgentRegistry(tmp_path, clock)
    first = reg.get_or_create("a", harness="claude_code")
    assert first.first_seen == first.last_seen == T0
    assert first.status == "probation"
    clock.advance(timedelta(minutes=5))
    again = reg.get_or_create("a", harness="claude_code")
    assert again.first_seen == T0
    assert again.last_seen == T0 + timedelta(minutes=5)
    explicit = T0 + timedelta(hours=1)
    assert reg.get_or_create("a", harness="claude_code", now=explicit).last_seen == explicit
    assert len(reg.list()) == 1


def test_last_seen_never_moves_backward(tmp_path: Path) -> None:
    clock = FakeClock(T0)
    reg = AgentRegistry(tmp_path, clock)
    reg.get_or_create("a", harness="raw")
    clock.advance(timedelta(minutes=5))
    reg.get_or_create("a", harness="raw")
    clock.jump_wall(-timedelta(hours=1))
    assert reg.get_or_create("a", harness="raw").last_seen == T0 + timedelta(minutes=5)


def test_two_instances_one_entry(tmp_path: Path) -> None:
    a = AgentRegistry(tmp_path, FakeClock(T0))
    b = AgentRegistry(tmp_path, FakeClock(T0 + timedelta(seconds=1)))
    ea = a.get_or_create("same", harness="raw")
    eb = b.get_or_create("same", harness="raw")
    assert ea.first_seen == eb.first_seen == T0
    assert [e.agent_id for e in a.list()] == ["same"]


def test_threads_produce_one_entry(tmp_path: Path) -> None:
    AgentRegistry(tmp_path, FakeClock(T0))
    errors: list[BaseException] = []
    results: list[AgentEntry] = []

    def work() -> None:
        try:  # eight writers at once: wait as long as an operator command would, not the intake bound
            reg = AgentRegistry(tmp_path, FakeClock(T0), timeout=30)
            for _ in range(5):
                results.append(reg.get_or_create("race", harness="raw"))
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=work) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert len(results) == 40
    assert len(AgentRegistry(tmp_path, FakeClock(T0)).list()) == 1


def test_get_missing_and_list_sorted(tmp_path: Path) -> None:
    reg = AgentRegistry(tmp_path, FakeClock(T0))
    assert reg.get("nope") is None
    reg.get_or_create("b", harness="raw")
    reg.get_or_create("a", harness="raw")
    assert [e.agent_id for e in reg.list()] == ["a", "b"]


def test_set_class_classifies(tmp_path: Path) -> None:
    reg = AgentRegistry(tmp_path, FakeClock(T0))
    reg.get_or_create("a", harness="raw")
    out = reg.set_class("a", "coder")
    assert out.agent_class == "coder"
    assert out.status == "classified"
    assert reg.get("a") == out
    with pytest.raises(AgentgovernError) as err:
        reg.set_class("missing", "coder")
    assert err.value.reason == "identifier_invalid"
    with pytest.raises(AgentgovernError):
        reg.set_class("a", "bad class!")


def test_set_class_keeps_retired(tmp_path: Path) -> None:
    reg = AgentRegistry(tmp_path, FakeClock(T0))
    reg.get_or_create("a", harness="raw")
    reg.retire("a")
    assert reg.set_class("a", "coder").status == "retired"
    with pytest.raises(AgentgovernError):
        reg.retire("missing")


def test_corrupt_row_fails_closed(tmp_path: Path) -> None:
    reg = AgentRegistry(tmp_path, FakeClock(T0))
    reg.get_or_create("a", harness="raw")
    con = sqlite3.connect(tmp_path / "registry" / "registry.db")
    con.execute("UPDATE agents SET doc = '{not json'")
    con.commit()
    con.close()
    with pytest.raises(AgentgovernError) as err:
        reg.get("a")
    assert err.value.reason == "store_unwritable"


def ctx(**kw: object) -> RunContext:
    base: dict[str, object] = {
        "agent_id": "a",
        "harness": "claude_code",
        "project": "/p",
        "now_ms": 1_700_000_000_000,
        "rng": random.Random(7),  # noqa: S311
    }
    base.update(kw)
    return new_run_context(**base)  # type: ignore[arg-type]


def test_run_context_deterministic_with_fixed_time_and_seed() -> None:
    a, b = ctx(), ctx()
    assert a == b
    assert a.run_id != ctx(rng=random.Random(8)).run_id  # noqa: S311
    assert a.run_id != ctx(now_ms=1_700_000_000_001).run_id


def test_session_id_passthrough_vs_generated() -> None:
    assert ctx(session_id="harness-sess-1").session_id == "harness-sess-1"
    generated = ctx()
    assert generated.session_id != generated.run_id
    assert len(generated.session_id) == 26


def test_subagent_parent_link_and_fields() -> None:
    parent = ctx()
    child = ctx(parent_run_id=parent.run_id, session_id=parent.session_id, rng=random.Random(9))  # noqa: S311
    assert child.parent_run_id == parent.run_id
    assert child.session_id == parent.session_id
    assert child.run_id != parent.run_id
    assert parent.parent_run_id is None
    assert parent.harness.name == "claude_code"
    assert parent.project == "/p"
    labelled = ctx(labels={"k": "v"}, harness_version="1.2")
    assert labelled.labels == {"k": "v"}
    assert labelled.harness.version == "1.2"


def test_default_time_and_rng_work() -> None:
    c = new_run_context(agent_id="a", harness="raw", project="/p")
    assert len(c.run_id) == 26


def test_get_or_create_validates_inputs(tmp_path: Path) -> None:
    reg = AgentRegistry(tmp_path, FakeClock(T0))
    with pytest.raises(AgentgovernError) as err:
        reg.get_or_create("bad id", harness="raw")
    assert err.value.reason == "identifier_invalid"
    with pytest.raises(AgentgovernError) as unknown:
        reg.get_or_create("a", harness="nope")
    assert unknown.value.reason == "unknown_harness"  # M0-CR-17
    assert reg.list() == []


def test_naive_now_is_rejected(tmp_path: Path) -> None:  # M0-CR-17
    reg = AgentRegistry(tmp_path, FakeClock(T0))
    with pytest.raises(ValueError, match="naive"):
        reg.get_or_create("a", harness="raw", now=datetime(2026, 1, 1, 12, 0))
    assert reg.list() == []


def test_recreated_db_is_0600(tmp_path: Path) -> None:  # M0-CR-16
    reg = AgentRegistry(tmp_path, FakeClock(T0))
    db = tmp_path / "registry" / "registry.db"
    for name in ("", "-wal", "-shm"):
        (tmp_path / "registry" / f"registry.db{name}").unlink(missing_ok=True)
    old = os.umask(0o022)
    try:
        with pytest.raises(AgentgovernError):
            reg.get("a")  # the recreated db is empty, so the call fails, but the file is private
    finally:
        os.umask(old)
    assert stat.S_IMODE(db.stat().st_mode) == 0o600


def test_symlinked_db_is_refused(tmp_path: Path) -> None:  # M0-CR-16
    store = tmp_path / "store"
    (store / "registry").mkdir(parents=True, mode=0o700)
    victim = tmp_path / "victim.db"
    victim.write_bytes(b"")
    victim.chmod(0o600)
    (store / "registry" / "registry.db").symlink_to(victim)
    with pytest.raises(AgentgovernError) as err:
        AgentRegistry(store, FakeClock(T0))
    assert err.value.reason == "store_unwritable"
    assert victim.read_bytes() == b""


def test_loose_wal_sidecar_is_refused(tmp_path: Path) -> None:  # M0-CR-16
    reg = AgentRegistry(tmp_path, FakeClock(T0))
    wal = tmp_path / "registry" / "registry.db-wal"
    wal.write_bytes(b"")
    wal.chmod(0o644)
    with pytest.raises(AgentgovernError) as err:
        reg.get("a")
    assert err.value.reason == "store_mode_loose"


def test_db_create_failure_is_store_unwritable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_a: object, **_k: object) -> int:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(os, "open", boom)
    with pytest.raises(AgentgovernError) as err:
        AgentRegistry(tmp_path, FakeClock(T0))
    assert err.value.reason == "store_unwritable"


def test_sqlite_failure_is_store_unwritable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reg = AgentRegistry(tmp_path, FakeClock(T0))

    def boom(*_a: object, **_k: object) -> sqlite3.Connection:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(sqlite3, "connect", boom)
    with pytest.raises(AgentgovernError) as err:
        reg.list()
    assert err.value.reason == "store_unwritable"
    with pytest.raises(AgentgovernError):
        AgentRegistry(tmp_path, FakeClock(T0))


def test_a_locked_registry_fails_fast_for_intake_and_decide(tmp_path: Path) -> None:
    """LEAD-2: every AgentRegistry is on a latency-bound path. The daemon's one intake worker reads and
    writes run records for each hook frame (SessionTracker), library mode opens one, and the decision
    path creates a missing one. A registry another process holds the write lock on fails within the
    busy bound with store_unwritable (the frame is denied), instead of stalling the worker for 30 s."""
    reg = AgentRegistry(tmp_path, FakeClock(T0))
    holder = sqlite3.connect(_db(tmp_path), isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")
    try:
        for call in (
            lambda: reg.get_or_create("a", harness="raw"),
            lambda: reg.load_run("01HF7YAT000000000000000000"),
            lambda: reg.save_run("01HF7YAT000000000000000000", "s1", "{}", is_open=True),
        ):
            start = time.monotonic()
            with pytest.raises(AgentgovernError) as err:
                call()
            assert err.value.reason == "store_unwritable"
            assert time.monotonic() - start < 1.0
    finally:
        holder.execute("ROLLBACK")
        holder.close()
    assert reg.get_or_create("a", harness="raw").agent_id == "a"  # and works once the lock is gone
    assert 0 < registry.BUSY_TIMEOUT_S <= 0.1


# ---- read-only lookup for the decision path (design/decide.md §6.4, §8.4) ----------------------


def _db(store: Path) -> Path:
    return store / "registry" / "registry.db"


def test_registry_db_is_where_the_registry_writes(tmp_path: Path) -> None:
    assert registry_db(tmp_path / "store") == _db(tmp_path / "store")
    assert not (tmp_path / "store").exists()  # pure: nothing is made


def test_lookup_makes_nothing_in_a_store_without_a_registry(tmp_path: Path) -> None:
    with pytest.raises(AgentgovernError) as err:
        lookup(tmp_path / "store", "a")
    assert err.value.reason == "store_unwritable"
    assert not (tmp_path / "store").exists()


def test_lookup_reads_while_a_writer_holds_the_write_lock(tmp_path: Path) -> None:
    reg = AgentRegistry(tmp_path, FakeClock(T0))
    reg.get_or_create("a", harness="raw")
    reg.set_class("a", "support")
    writer = sqlite3.connect(_db(tmp_path), isolation_level=None)
    try:
        writer.execute("BEGIN IMMEDIATE")  # get() would wait for this lock; a decision must not
        found = lookup(tmp_path, "a")
        missing = lookup(tmp_path, "nobody")
    finally:
        writer.execute("ROLLBACK")
        writer.close()
    assert found is not None
    assert (found.agent_class, found.status) == ("support", "classified")
    assert missing is None


def test_lookup_never_creates_a_missing_database(tmp_path: Path) -> None:
    AgentRegistry(tmp_path, FakeClock(T0))
    for name in ("", "-wal", "-shm"):
        _db(tmp_path).with_name(f"registry.db{name}").unlink(missing_ok=True)
    with pytest.raises(AgentgovernError) as err:
        lookup(tmp_path, "a")
    assert err.value.reason == "store_unwritable"
    assert not _db(tmp_path).exists()


def test_lookup_fails_fast_on_a_locked_database(tmp_path: Path) -> None:
    reg = AgentRegistry(tmp_path, FakeClock(T0))
    reg.get_or_create("a", harness="raw")
    holder = sqlite3.connect(_db(tmp_path), isolation_level=None)
    try:
        holder.execute("PRAGMA locking_mode=EXCLUSIVE")
        holder.execute("BEGIN EXCLUSIVE")
        holder.execute("UPDATE agents SET doc = doc")
        with pytest.raises(AgentgovernError) as err:
            lookup(tmp_path, "a", timeout=0.01)
    finally:
        holder.execute("ROLLBACK")
        holder.close()
    assert err.value.reason == "store_unwritable"


@pytest.mark.parametrize("damage", ["garbage", "no_table", "bad_doc"])
def test_lookup_refuses_a_corrupt_or_foreign_database(tmp_path: Path, damage: str) -> None:
    reg = AgentRegistry(tmp_path, FakeClock(T0))
    reg.get_or_create("a", harness="raw")
    if damage == "garbage":
        for name in ("-wal", "-shm"):
            _db(tmp_path).with_name(f"registry.db{name}").unlink(missing_ok=True)
        _db(tmp_path).write_bytes(b"this is not a database" * 64)
    else:
        con = sqlite3.connect(_db(tmp_path), isolation_level=None)
        try:
            if damage == "no_table":
                con.execute("DROP TABLE agents")
            else:
                con.execute("UPDATE agents SET doc = '{\"agent_id\": 7}'")
        finally:
            con.close()
    with pytest.raises(AgentgovernError) as err:
        lookup(tmp_path, "a")
    assert err.value.reason == "store_unwritable"


def test_lookup_refuses_a_loose_or_linked_database(tmp_path: Path) -> None:
    AgentRegistry(tmp_path, FakeClock(T0))
    _db(tmp_path).chmod(0o644)
    with pytest.raises(AgentgovernError) as loose:
        lookup(tmp_path, "a")
    assert loose.value.reason == "store_mode_loose"
    _db(tmp_path).chmod(0o600)
    real = tmp_path / "elsewhere.db"
    _db(tmp_path).rename(real)
    _db(tmp_path).symlink_to(real)
    with pytest.raises(AgentgovernError) as linked:
        lookup(tmp_path, "a")
    assert linked.value.reason == "store_unwritable"
