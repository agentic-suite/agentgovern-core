"""SQLite sink: WAL, modes, format check, atomic commit (design/ledger.md §4.4; WBS 1.3)."""

from __future__ import annotations

import os
import sqlite3
import stat
from pathlib import Path

import pytest

from agentgovern.errors import AgentgovernError
from agentgovern.record.ledger import sink as sk
from agentgovern.record.ledger.envelope import GENESIS_PREV, Envelope
from agentgovern.record.ledger.sqlite import SqliteSink

pytestmark = pytest.mark.req("RE-3")


def _chain(n: int) -> list[bytes]:
    out: list[bytes] = []
    prev = GENESIS_PREV
    for seq in range(n):
        rec = Envelope.build(
            seq=seq, ts="2026-01-01T00:00:00.000000Z", type="t", payload={"n": seq}, prev_hash=prev
        )
        out.append(rec.to_line())
        prev = rec.hash
    return out


def _open(root: Path) -> SqliteSink:
    sink = SqliteSink()
    sink.open(root)
    return sink


def test_registered_under_its_config_name() -> None:
    assert isinstance(sk.get_sink("sqlite"), SqliteSink)


def test_open_creates_private_wal_database(tmp_path: Path) -> None:
    root = tmp_path / "ledger"
    sink = _open(root)
    db = root / "ledger.db"
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    assert stat.S_IMODE(db.stat().st_mode) == 0o600
    sink.append(_chain(2), sync=True)
    for suffix in ("-wal", "-shm"):
        side = root / ("ledger.db" + suffix)
        if side.exists():
            assert stat.S_IMODE(side.stat().st_mode) == 0o600
    con = sqlite3.connect(db)
    assert con.execute("PRAGMA journal_mode").fetchone() == ("wal",)
    tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"records", "segments", "checkpoints", "meta"} <= tables
    assert con.execute("SELECT value FROM meta WHERE key='format'").fetchone() == ("1",)
    con.close()
    sink.close()


def test_stores_the_same_canonical_line_without_newline(tmp_path: Path) -> None:
    sink = _open(tmp_path)
    lines = _chain(3)
    sink.append(lines, sync=True)
    con = sqlite3.connect(tmp_path / "ledger.db")
    rows = [row[0] for row in con.execute("SELECT line FROM records ORDER BY seq")]
    con.close()
    assert rows == [ln.rstrip(b"\n") for ln in lines]
    sink.close()


def test_a_database_with_an_unknown_format_is_refused(tmp_path: Path) -> None:
    _open(tmp_path).close()
    con = sqlite3.connect(tmp_path / "ledger.db")
    con.execute("UPDATE meta SET value='2' WHERE key='format'")
    con.commit()
    con.close()
    with pytest.raises(AgentgovernError) as err:
        _open(tmp_path)
    assert err.value.reason == "store_format_unsupported"
    assert "2" in err.value.message


def test_loose_database_mode_is_refused(tmp_path: Path) -> None:
    _open(tmp_path).close()
    os.chmod(tmp_path / "ledger.db", 0o644)
    with pytest.raises(AgentgovernError) as err:
        _open(tmp_path)
    assert err.value.reason == "store_mode_loose"


def test_loose_sidecar_mode_is_refused(tmp_path: Path) -> None:
    sink = _open(tmp_path)
    sink.append(_chain(1), sync=True)
    wal = tmp_path / "ledger.db-wal"
    assert wal.exists()
    os.chmod(wal, 0o644)
    with pytest.raises(AgentgovernError) as err:
        sink.append(_chain(2)[1:], sync=True)
    assert err.value.reason == "store_mode_loose"
    sink.close()


def test_a_linked_sidecar_is_refused(tmp_path: Path) -> None:
    sink = _open(tmp_path)
    sink.close()
    target = tmp_path / "elsewhere"
    target.write_text("x")
    (tmp_path / "ledger.db-shm").symlink_to(target)
    with pytest.raises(AgentgovernError) as err:
        _open(tmp_path)
    assert err.value.reason == "store_unwritable"


def test_a_linked_database_is_refused(tmp_path: Path) -> None:
    real = tmp_path / "real.db"
    real.write_bytes(b"")
    os.chmod(real, 0o600)
    (tmp_path / "ledger.db").symlink_to(real)
    with pytest.raises(AgentgovernError) as err:
        _open(tmp_path)
    assert err.value.reason == "store_unwritable"


def test_a_directory_named_like_the_database_is_refused(tmp_path: Path) -> None:
    (tmp_path / "ledger.db").mkdir()
    with pytest.raises(AgentgovernError) as err:
        _open(tmp_path)
    assert err.value.reason == "store_unwritable"


def test_a_corrupt_database_is_refused(tmp_path: Path) -> None:
    db = tmp_path / "ledger.db"
    db.write_bytes(b"this is not a sqlite database" * 20)
    os.chmod(db, 0o600)
    with pytest.raises(AgentgovernError) as err:
        _open(tmp_path)
    assert err.value.reason == "store_unwritable"


def test_a_batch_commits_all_or_nothing(tmp_path: Path) -> None:
    sink = _open(tmp_path)
    lines = _chain(4)
    sink.append(lines[:1], sync=True)
    con = sqlite3.connect(tmp_path / "ledger.db")
    con.execute(
        "CREATE TRIGGER too_big BEFORE INSERT ON records WHEN length(NEW.line) > 100000 "
        "BEGIN SELECT RAISE(ABORT, 'too big'); END"
    )
    con.close()
    with pytest.raises(AgentgovernError) as err:
        sink.append([*lines[1:3], b"x" * 200_000], sync=True)
    assert err.value.reason == "audit_sink_error"
    assert [ln + b"\n" for ln in sink.read()] == lines[:1]  # the two good rows rolled back
    sink.append(lines[1:], sync=True)
    assert len(list(sink.read())) == 4
    sink.close()


def test_disk_full_is_store_full(tmp_path: Path) -> None:
    sink = _open(tmp_path)
    assert sink._con is not None
    sink._con.execute("PRAGMA max_page_count=8")
    with pytest.raises(AgentgovernError) as err:
        sink.append([b"x" * 200_000], sync=True)
    assert err.value.reason == "store_full"
    sink.close()


def test_tip_of_a_damaged_line_is_chain_broken(tmp_path: Path) -> None:
    sink = _open(tmp_path)
    sink.append([b"not json"], sync=True)
    with pytest.raises(AgentgovernError) as err:
        sink.tip()
    assert err.value.reason == "chain_broken"
    sink.close()


def test_recover_is_always_empty(tmp_path: Path) -> None:
    sink = _open(tmp_path)
    sink.append(_chain(2), sync=True)
    assert sink.recover() == sk.RecoveryReport()
    sink.close()


def test_use_before_open_and_after_close(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError):
        SqliteSink().tip()
    sink = _open(tmp_path)
    sink.close()
    sink.close()
    with pytest.raises(RuntimeError):
        sink.tip()


def test_fingerprint_sees_a_row_edited_behind_the_sink(tmp_path: Path) -> None:
    sink = _open(tmp_path)
    sink.append(_chain(2), sync=True)
    before = sink.fingerprint()
    con = sqlite3.connect(tmp_path / "ledger.db")
    con.execute("UPDATE records SET line = line || x'20' WHERE seq = 1")
    con.commit()
    con.close()
    assert sink.fingerprint() != before
    sink.close()
