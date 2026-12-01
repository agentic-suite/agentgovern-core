"""Regression tests for the 0.1.0-M1 code review of the ledger core (#225), one section per finding."""

from __future__ import annotations

import contextlib
import errno
import json
import os
import signal
import sqlite3
import stat
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest

from agentgovern import layout
from agentgovern.clock import FakeClock
from agentgovern.config import load_config
from agentgovern.errors import AgentgovernError
from agentgovern.record.ledger import checkpoint as cp
from agentgovern.record.ledger import jsonl, recovery
from agentgovern.record.ledger.envelope import GAP_TYPE, PURGED_TYPE, TOMBSTONED_TYPE
from agentgovern.record.ledger.jsonl import JsonlSink
from agentgovern.record.ledger.lock import WriterLock
from agentgovern.record.ledger.sink import MemorySink
from agentgovern.record.ledger.sqlite import DB_NAME
from agentgovern.record.ledger.transaction import recover_transactions
from agentgovern.record.ledger.writer import NewRecord
from tests.checkpoint_support import SINKS, START, TYPE, fill, make_sink, open_ledger
from tests.tx_participant import FilePart


@contextlib.contextmanager
def no_hang(seconds: int = 5) -> Iterator[None]:
    """Fail instead of blocking for ever (a FIFO named like a ledger file)."""

    def _alarm(_signum: int, _frame: object) -> None:
        raise TimeoutError("blocked")

    previous = signal.signal(signal.SIGALRM, _alarm)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def _enospc(*_args: object, **_kwargs: object) -> Any:
    raise OSError(errno.ENOSPC, "No space left on device")


def _filled(root: Path, kind: str = "jsonl", total: int = 12, **kw: Any) -> None:
    root.mkdir(mode=0o700, exist_ok=True)
    with open_ledger(root, kind, **kw) as ledger:
        fill(ledger, total)


def _lock_state(root: Path) -> str:
    return str(json.loads((root / "writer.lock").read_text())["state"])


# ------------------------------------------------------------------------- CORE-01: a failed seal write


@pytest.mark.parametrize("kind", SINKS)
@pytest.mark.parametrize("failures", [1, 3])
def test_a_failed_seal_write_is_retried_with_the_same_range(tmp_path: Path, kind: str, failures: int) -> None:
    sink = make_sink(kind)
    real = sink.put_seal  # type: ignore[attr-defined]
    left = [failures]

    def flaky(ident: str, body: bytes) -> bytes | None:
        if left[0]:
            left[0] -= 1
            _enospc()
        return real(ident, body)  # type: ignore[no-any-return]

    sink.put_seal = flaky  # type: ignore[attr-defined]
    with open_ledger(tmp_path, sink=sink) as ledger:  # every=5, two checkpoints a segment
        fill(ledger, 10)  # the second checkpoint (seq 9) rotates; its seal write fails
        assert (ledger.health.state, ledger.health.reason) == ("degraded", "store_full")
        fill(ledger, 27)
        assert ledger.health.state == "degraded"
    side = cp.read_sidecars(tmp_path)
    assert [(s.id, s.first_seq, s.last_seq) for s in side.seals][:2] == [
        ("00000001", 0, 9),
        ("00000002", 10, 19),
    ]
    assert cp.check_directory(tmp_path).breaks == ()
    with open_ledger(tmp_path, kind) as again:
        assert again.health.state == "recording"


def test_a_seal_still_unwritten_at_close_is_written_at_the_next_start(tmp_path: Path) -> None:
    sink = JsonlSink()
    sink.put_seal = _enospc  # type: ignore[method-assign]
    with open_ledger(tmp_path, sink=sink) as ledger:
        fill(ledger, 14)
        assert ledger.health.reason == "store_full"
    with open_ledger(tmp_path) as again:
        assert again.health.state == "recording"
    assert [(s.first_seq, s.last_seq) for s in cp.read_sidecars(tmp_path).seals] == [(0, 9)]
    assert cp.check_directory(tmp_path).breaks == ()


# ------------------------------------------------------------------------- CORE-02: atomic sidecars


def test_create_file_atomic_is_whole_or_absent_and_never_overwrites(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "f"
    synced: list[int] = []
    real_fsync = os.fsync

    def counting(fd: int) -> None:
        synced.append(fd)
        real_fsync(fd)

    monkeypatch.setattr(os, "fsync", counting)
    layout.create_file_atomic(path, b"one")
    assert path.read_bytes() == b"one"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert len(synced) == 2  # the file, then the directory
    with pytest.raises(FileExistsError):
        layout.create_file_atomic(path, b"two")
    assert path.read_bytes() == b"one"
    monkeypatch.setattr(os, "link", _enospc)
    with pytest.raises(OSError, match="No space"):
        layout.create_file_atomic(tmp_path / "g", b"x")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["f"]


def test_a_sidecar_write_that_dies_leaves_no_partial_sidecar(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with open_ledger(tmp_path) as ledger:
        fill(ledger, 3)
        monkeypatch.setattr(os, "link", _enospc)
        fill(ledger, 6)  # the checkpoint at seq 4 cannot be published
        assert (ledger.health.state, ledger.health.reason) == ("degraded", "store_full")
        monkeypatch.undo()
    assert list((tmp_path / "checkpoints").iterdir()) == []
    with open_ledger(tmp_path) as again:
        assert again.health.state == "recording"


@pytest.mark.parametrize("torn", [b"", b"\x00" * 40, b'{"alg":"ed25519","at":"2026-1'])
@pytest.mark.parametrize(
    "name", ["checkpoints/cp-000000000004.json", "checkpoints/cp-000000000019.json", "seg-00000001.seal.json"]
)
def test_a_torn_sidecar_from_an_older_build_is_saved_aside_and_rewritten(
    tmp_path: Path, name: str, torn: bytes
) -> None:
    _filled(tmp_path, total=23)
    before = cp.read_sidecars(tmp_path)
    (tmp_path / name).write_bytes(torn)
    with open_ledger(tmp_path) as again:
        assert (again.health.state, again.health.reason) == ("degraded", "sidecar_recovered")
        fill(again, 26)
    after = cp.read_sidecars(tmp_path)
    assert after.problems == []
    assert [p.core() for p in after.checkpoints][:4] == [p.core() for p in before.checkpoints]
    assert [s.core() for s in after.seals][:2] == [s.core() for s in before.seals]
    assert [p.read_bytes() for p in (tmp_path / "torn").glob("sidecar-*")] == ([torn] if torn else [b""])
    assert cp.check_directory(tmp_path).breaks == ()


@pytest.mark.parametrize("body", [b'{"seq":4}', b"not a sidecar", b'{"seq":4,"x":"}'])
def test_a_complete_but_wrong_sidecar_is_not_repaired(tmp_path: Path, body: bytes) -> None:
    _filled(tmp_path)
    path = tmp_path / "checkpoints" / "cp-000000000004.json"
    path.write_bytes(body)
    with open_ledger(tmp_path) as again:
        assert again.health.state == "stopped"
    assert path.read_bytes() == body


def test_a_torn_sidecar_on_a_broken_ledger_is_left_alone(tmp_path: Path) -> None:
    _filled(tmp_path)
    path = tmp_path / "checkpoints" / "cp-000000000004.json"
    path.write_bytes(b"")
    segment = tmp_path / "seg-00000001.jsonl"
    segment.write_bytes(segment.read_bytes().replace(b'"n":3', b'"n":8'))
    with open_ledger(tmp_path) as again:
        assert again.health.state == "stopped"
    assert path.read_bytes() == b""


def test_a_torn_sidecar_under_a_running_writer_stops_it(tmp_path: Path) -> None:
    with open_ledger(tmp_path, full_verify_every=1) as ledger:
        fill(ledger, 8)
        (tmp_path / "checkpoints" / "cp-000000000004.json").write_bytes(b"")
        ledger.append(TYPE, {"n": 8})  # the periodic full verify after this append sees it
        assert ledger.health.state == "stopped"
    assert (tmp_path / "checkpoints" / "cp-000000000004.json").read_bytes() == b""


def test_a_sqlite_sidecar_row_is_never_torn_so_stays_a_break(tmp_path: Path) -> None:
    _filled(tmp_path, "sqlite")
    with contextlib.closing(sqlite3.connect(tmp_path / DB_NAME)) as con, con:
        con.execute("UPDATE checkpoints SET body = ? WHERE seq = 4", (b"",))
    with open_ledger(tmp_path, "sqlite") as again:
        assert again.health.state == "stopped"


def test_write_file_atomic_fsyncs_the_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Path] = []
    monkeypatch.setattr(layout, "fsync_dir", seen.append)
    layout.write_file_atomic(tmp_path / "f", b"x")
    assert seen == [tmp_path]


# ------------------------------------------------------------------------- CORE-04, 05, 15: the lock


def _lock_record(root: Path, state: str, pid: int) -> None:
    path = root / "writer.lock"
    path.write_text(json.dumps({"pid": pid, "started_at": "x", "state": state, "host": "h"}))
    path.chmod(0o600)


def test_running_state_is_stale_even_when_the_pid_was_reused(tmp_path: Path) -> None:
    _lock_record(tmp_path, "running", os.getpid())
    lock = WriterLock(tmp_path / "writer.lock", FakeClock(START))
    lock.acquire()
    assert lock.stale
    lock.release()


def test_a_start_that_fails_after_recovery_keeps_the_stale_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _filled(tmp_path, total=4)
    _lock_record(tmp_path, "running", 12345)
    monkeypatch.setattr(recovery, "finish_tombstones", _enospc)
    with pytest.raises(OSError, match="No space"):
        open_ledger(tmp_path)
    assert _lock_state(tmp_path) == "running"


def test_a_failed_first_lock_write_closes_the_descriptor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[int] = []
    real_open = os.open

    def spy(*args: Any, **kw: Any) -> int:
        opened.append(real_open(*args, **kw))
        return opened[-1]

    monkeypatch.setattr(os, "open", spy)
    monkeypatch.setattr(os, "pwrite", _enospc)
    lock = WriterLock(tmp_path / "writer.lock", FakeClock(START))
    with pytest.raises(AgentgovernError) as info:
        lock.acquire()
    assert info.value.reason == "store_unwritable"
    with pytest.raises(OSError, match="Bad file descriptor"):
        os.fstat(opened[-1])


def test_a_flock_error_is_wrapped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def no_locks(*_a: object) -> None:
        raise OSError(errno.ENOLCK, "No locks available")

    monkeypatch.setattr("fcntl.flock", no_locks)
    with pytest.raises(AgentgovernError) as info:
        WriterLock(tmp_path / "writer.lock", FakeClock(START)).acquire()
    assert info.value.reason == "store_unwritable"


@pytest.mark.parametrize(("make", "reason"), [("fifo", "store_unwritable"), ("loose", "store_mode_loose")])
def test_a_special_or_loose_lock_file_is_refused(tmp_path: Path, make: str, reason: str) -> None:
    path = tmp_path / "writer.lock"
    if make == "fifo":
        os.mkfifo(path, 0o600)
    else:
        path.write_text("{}")
        path.chmod(0o644)
    with no_hang(), pytest.raises(AgentgovernError) as info:
        WriterLock(path, FakeClock(START)).acquire()
    assert info.value.reason == reason


@pytest.mark.parametrize("line", [b"{not json", b"[1]", b"[" * 100_000])
def test_a_malformed_stored_record_is_chain_broken_not_a_raw_error(tmp_path: Path, line: bytes) -> None:
    sink = MemorySink()
    sink.lines = [line]
    participant = FilePart(tmp_path)
    participant.prepare("t1", (TYPE, "a"))
    for call in (
        lambda: recovery.recover_pending(sink, participant),
        lambda: recovery.null_target(
            sink,
            {"type": TOMBSTONED_TYPE, "seq": 1, "ts": "t", "payload": _named(0)},
        ),
    ):
        with pytest.raises(AgentgovernError) as info:
            call()
        assert info.value.reason == "chain_broken"
    sink.lines = [b'{"x":"' + TOMBSTONED_TYPE.encode()]
    with pytest.raises(AgentgovernError):
        recovery.finish_tombstones(sink)


def _named(seq: int) -> dict[str, Any]:
    return {"seq": seq, "reason": "x", "hold_checked": True}


# ------------------------------------------------------------------------- CORE-06: sink failures


def test_a_short_write_on_a_full_disk_is_truncated_and_stays_store_full(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with open_ledger(tmp_path, every=50) as ledger:
        fill(ledger, 3)
        real_write, calls = os.write, [0]

        def half_then_full(fd: int, data: Any) -> int:
            calls[0] += 1
            if calls[0] > 1:
                _enospc()
            return real_write(fd, bytes(data[: len(data) // 2]))

        for _ in range(2):  # the second attempt must still say the disk is full, not that the chain broke
            calls[0] = 0
            monkeypatch.setattr(os, "write", half_then_full)
            with pytest.raises(AgentgovernError) as info:
                ledger.append(TYPE, {"n": 3})
            monkeypatch.undo()
            assert info.value.reason == "store_full"
            assert (ledger.health.state, ledger.health.reason) == ("degraded", "store_full")
        assert ledger.append(TYPE, {"n": 3}).seq == 3  # space is back
    assert cp.check_directory(tmp_path).breaks == ()


@pytest.mark.parametrize("kind", SINKS)
@pytest.mark.parametrize("reason", ["store_full", "audit_sink_error"])
def test_a_sink_that_raises_its_own_error_degrades_the_writer(tmp_path: Path, kind: str, reason: str) -> None:
    sink = make_sink(kind)
    with open_ledger(tmp_path, sink=sink) as ledger:

        def refuse(lines: Sequence[bytes], *, sync: bool) -> None:
            raise AgentgovernError(reason, what="w", now="n", next_step="s")

        sink.append = refuse  # type: ignore[method-assign]
        with pytest.raises(AgentgovernError):
            ledger.append(TYPE, {"n": 1})
        assert (ledger.health.state, ledger.health.reason) == ("degraded", reason)


def test_a_failed_tombstone_replace_degrades_the_writer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with open_ledger(tmp_path, every=50) as ledger:
        fill(ledger, 4)
        monkeypatch.setattr(os, "replace", _enospc)
        with pytest.raises(AgentgovernError) as info:
            ledger.tombstone(2, "x", hold_checked=True)
        assert info.value.reason == "store_full"
        assert (ledger.health.state, ledger.health.reason) == ("degraded", "store_full")


# ------------------------------------------------------------------------- CORE-07 / EVT-26: reserved types

_RESERVED = [
    (TOMBSTONED_TYPE, _named(1)),
    (PURGED_TYPE, {"session_id": "s", "seqs": [1]}),
    (GAP_TYPE, {"cause": "unclean-stop"}),
    ("agentgovern.key.rotated.v1", {"purpose": "ledger"}),
]


@pytest.mark.parametrize(("event_type", "payload"), _RESERVED, ids=[t for t, _p in _RESERVED])
def test_a_caller_cannot_append_a_ledger_owned_record(
    tmp_path: Path, event_type: str, payload: dict[str, Any]
) -> None:
    with open_ledger(tmp_path) as ledger:
        fill(ledger, 3)
        for call in (
            lambda: ledger.append(event_type, payload),
            lambda: ledger.append_batch([NewRecord(TYPE, {"n": 1}), NewRecord(event_type, payload)]),
        ):
            with pytest.raises(AgentgovernError) as info:
                call()
            assert info.value.reason == "event_type_reserved"
        assert ledger.tip is not None
        assert ledger.tip.seq == 2


def test_a_rotation_record_the_new_key_did_not_sign_is_refused(tmp_path: Path) -> None:
    from agentgovern.record.sign.rotation import build_rotation_payload  # noqa: PLC0415
    from agentgovern.record.sign.signer import create_signer  # noqa: PLC0415

    layout.ensure_store(tmp_path / "s")
    clock = FakeClock(START)
    old, new = create_signer(tmp_path / "s", "ledger", clock), create_signer(tmp_path / "s", "ledger", clock)
    payload = build_rotation_payload(old, new, "2026-11-30T12:00:00.000000Z")
    (tmp_path / "l").mkdir(mode=0o700)
    with open_ledger(tmp_path / "l") as ledger:
        with pytest.raises(AgentgovernError) as info:
            ledger.append("agentgovern.key.rotated.v1", {**payload, "sig_new": payload["sig_old"]})
        assert info.value.reason == "event_type_reserved"
        assert ledger.append("agentgovern.key.rotated.v1", payload).seq == 1


def test_append_reserved_takes_only_reserved_types(tmp_path: Path) -> None:
    with open_ledger(tmp_path) as ledger, pytest.raises(ValueError, match="not a reserved"):
        ledger.append_reserved(TYPE, {})
    with pytest.raises(RuntimeError):
        ledger.append_reserved(GAP_TYPE, {})


# ------------------------------------------------------------------------- CORE-08: sidecar directories


@pytest.mark.parametrize("name", ["checkpoints", "torn"])
@pytest.mark.parametrize("make", ["symlink", "loose", "file"])
def test_a_linked_loose_or_wrong_sidecar_directory_is_refused(tmp_path: Path, name: str, make: str) -> None:
    root, target = tmp_path / "l", tmp_path / "elsewhere"
    _filled(root, total=3)
    target.mkdir(mode=0o700)
    if make == "symlink":
        (root / name).symlink_to(target)
    elif make == "loose":
        (root / name).mkdir()
        (root / name).chmod(0o755)
    else:
        (root / name).write_text("x")
    with pytest.raises(AgentgovernError) as info:
        open_ledger(root)
    assert info.value.reason == ("store_mode_loose" if make == "loose" else "store_unwritable")
    assert list(target.iterdir()) == []


def test_a_directory_that_turns_into_a_link_gets_no_checkpoint(tmp_path: Path) -> None:
    target = tmp_path / "elsewhere"
    target.mkdir(mode=0o700)
    (tmp_path / "l").mkdir(mode=0o700)
    with open_ledger(tmp_path / "l") as ledger:
        (tmp_path / "l" / "checkpoints").symlink_to(target)
        with contextlib.suppress(AgentgovernError):
            fill(ledger, 6)
        assert ledger.health.state != "recording"
    assert list(target.iterdir()) == []


# ------------------------------------------------------------------------- CORE-09: special sidecar files


@pytest.mark.parametrize("name", ["checkpoints/cp-000000000014.json", "seg-00000009.seal.json"])
@pytest.mark.parametrize("make", ["directory", "fifo", "huge", "unreadable"])
def test_a_special_file_named_like_a_sidecar_is_a_problem_not_a_crash_or_hang(
    tmp_path: Path, name: str, make: str
) -> None:
    _filled(tmp_path)
    path = tmp_path / name
    if make == "directory":
        path.mkdir()
    elif make == "fifo":
        os.mkfifo(path)
    elif make == "huge":
        path.write_bytes(b"{" * (cp.MAX_SIDECAR_BYTES + 1))
    else:
        path.write_bytes(b"{}")
        path.chmod(0)
    with no_hang():
        assert cp.read_sidecars(tmp_path).problems
        assert cp.check_directory(tmp_path).breaks
        with open_ledger(tmp_path) as again:
            assert (again.health.state, again.health.reason) == ("stopped", "chain_broken")
            with pytest.raises(AgentgovernError):
                again.append(TYPE, {"n": 99})


@pytest.mark.parametrize("make", ["directory", "fifo"])
def test_a_special_file_named_like_a_segment_is_not_opened(tmp_path: Path, make: str) -> None:
    _filled(tmp_path, total=3)
    path = tmp_path / "seg-00000002.jsonl"
    path.mkdir() if make == "directory" else os.mkfifo(path)
    with no_hang():
        assert cp.check_directory(tmp_path).unreadable
        with pytest.raises(AgentgovernError):
            open_ledger(tmp_path)


def test_a_linked_checkpoint_folder_is_reported_by_the_reader(tmp_path: Path) -> None:
    _filled(tmp_path / "l")
    (tmp_path / "l" / "checkpoints").rename(tmp_path / "moved")
    (tmp_path / "l" / "checkpoints").symlink_to(tmp_path / "moved")
    assert any("real directory" in p for p in cp.read_sidecars(tmp_path / "l").problems)


def test_an_unlistable_checkpoint_folder_is_a_problem(tmp_path: Path) -> None:
    _filled(tmp_path)
    folder = tmp_path / "checkpoints"
    folder.chmod(0)
    try:
        assert cp.read_sidecars(tmp_path).problems
    finally:
        folder.chmod(0o700)


# ------------------------------------------------------------------------- CORE-10: TEXT rows


def _sql(root: Path, statement: str, *args: object) -> None:
    with contextlib.closing(sqlite3.connect(root / DB_NAME)) as con, con:
        con.execute(statement, args)


@pytest.mark.parametrize("value", ["CAST(line AS TEXT)", "CAST(X'ff22' AS TEXT)", "7"])
@pytest.mark.parametrize("seq", [3, 11])
def test_a_record_row_that_is_not_a_blob_is_a_break(tmp_path: Path, value: str, seq: int) -> None:
    _filled(tmp_path, "sqlite")
    _sql(tmp_path, f"UPDATE records SET line = {value} WHERE seq = ?", seq)  # noqa: S608
    assert any(b.kind == "invalid_record" for b in cp.check_directory(tmp_path).breaks)
    assert _health_or_reason(tmp_path) in {"stopped", "chain_broken"}


def _health_or_reason(root: Path) -> str:
    """``chain_broken`` when the tip itself cannot be read, else the health the writer opened with."""
    try:
        with open_ledger(root, "sqlite") as again:
            return again.health.state
    except AgentgovernError as exc:
        return exc.reason


@pytest.mark.parametrize("table", ["checkpoints", "segments"])
def test_a_sidecar_row_that_is_not_a_blob_is_a_break(tmp_path: Path, table: str) -> None:
    _filled(tmp_path, "sqlite")
    _sql(tmp_path, f"UPDATE {table} SET body = CAST(body AS TEXT)")  # noqa: S608
    assert cp.read_sidecars(tmp_path).problems
    assert cp.check_directory(tmp_path).breaks
    with open_ledger(tmp_path, "sqlite") as again:
        assert again.health.state == "stopped"


# ------------------------------------------------------------------------- CORE-12: one sink per store


@pytest.mark.parametrize(("first", "second"), [("jsonl", "sqlite"), ("sqlite", "jsonl")])
def test_the_other_sink_never_starts_a_second_chain_beside_the_first(
    tmp_path: Path, first: str, second: str
) -> None:
    _filled(tmp_path, first, total=3)
    names = sorted(p.name for p in tmp_path.iterdir())
    with pytest.raises(AgentgovernError) as info:
        open_ledger(tmp_path, second)
    assert info.value.reason == "ledger_unsupported"
    assert sorted(p.name for p in tmp_path.iterdir()) == names


def test_a_mixed_store_is_reported(tmp_path: Path) -> None:
    _filled(tmp_path / "a", "sqlite")
    _filled(tmp_path / "b", "jsonl", total=3)
    (tmp_path / "b" / "seg-00000001.jsonl").rename(tmp_path / "a" / "seg-00000001.jsonl")
    assert any(p.startswith("store_mixed") for p in cp.read_sidecars(tmp_path / "a").problems)
    assert any(b.kind == "store_mixed" for b in cp.check_directory(tmp_path / "a").breaks)
    for kind in SINKS:
        with pytest.raises(AgentgovernError):
            open_ledger(tmp_path / "a", kind)


# ------------------------------------------------------------------------- CORE-13: bounded recover


@pytest.mark.parametrize(
    "name", [".seg-00000001.jsonl.ab12_cd3", ".seg-00000001.seal.json.abcd1234", "checkpoints"]
)
def test_temp_files_of_an_interrupted_write_are_removed_at_start(tmp_path: Path, name: str) -> None:
    _filled(tmp_path)
    if name == "checkpoints":
        name = "checkpoints/.cp-000000000004.json.abcd1234"
    (tmp_path / name).write_text("the erased payload")
    keep = tmp_path / ".unrelated"
    keep.write_text("x")
    with open_ledger(tmp_path):
        assert not (tmp_path / name).exists()
        assert keep.exists()


def test_recover_reads_only_the_tail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _filled(tmp_path, total=3, every=50)
    segment = tmp_path / "seg-00000001.jsonl"
    with segment.open("ab") as handle:
        handle.write(b'{"half')
    monkeypatch.setattr(Path, "read_bytes", lambda self: pytest.fail(f"read all of {self}"))
    sink = JsonlSink()
    sink.open(tmp_path)
    assert sink.recover().torn_bytes == 6
    sink.close()


def test_an_oversize_incomplete_line_is_not_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _filled(tmp_path, total=3, every=50)
    with (tmp_path / "seg-00000001.jsonl").open("ab") as handle:
        handle.write(b"x" * 200_000)
    monkeypatch.setattr(jsonl, "_MAX_FRAGMENT", 100_000)
    with pytest.raises(AgentgovernError) as info:
        open_ledger(tmp_path)
    assert info.value.reason == "chain_broken"


# ------------------------------------------------------------------------- CORE-14: the memory sink


def test_the_memory_sink_cannot_be_configured(tmp_path: Path) -> None:
    store = tmp_path / ".agentgovern"
    layout.ensure_store(store)
    layout.create_file(store / "config.toml", b'[ledger]\nsink = "memory"\n')
    with pytest.raises(AgentgovernError) as info:
        load_config(system=None, user=None, project=store / "config.toml", env={}, flags={})
    assert info.value.reason == "config_invalid"


# ------------------------------------------------------------------------- CORE-16: tombstoned commit marker


def test_recovery_does_not_abort_when_the_commit_marker_may_be_the_tombstoned_record(tmp_path: Path) -> None:
    participant = FilePart(tmp_path / "p")
    (tmp_path / "l").mkdir(mode=0o700)
    with open_ledger(tmp_path / "l", every=50) as ledger:
        participant.prepare("t1", (TYPE, "a1"))  # committed, then the crash came before finalize
        ledger.append(TYPE, {"id": "a1"})
        participant.prepare("t2", ("agentgovern.test.other.v1", "b1"))  # never committed, another type
        ledger.tombstone(1, "erasure", hold_checked=True)
        found = recover_transactions(ledger, participant)
    assert (found.finalized, found.aborted, found.unresolved) == ((), ("t2",), ("t1",))
    assert [tx for tx, _key in participant.pending()] == ["t1"]


# ------------------------------------------------------------------------- doctor


@pytest.mark.parametrize("name", ["checkpoints", "torn"])
def test_doctor_fails_a_linked_sidecar_directory(
    tmp_path: Path, name: str, check_chain: Callable[[Path], tuple[str, str, str | None]]
) -> None:
    layout.ensure_store(tmp_path / "s")
    folder = layout.ensure_dir(tmp_path / "s", "ledger")
    _filled(folder, total=3)
    (tmp_path / "t").mkdir()
    (folder / name).symlink_to(tmp_path / "t")
    status, detail, _fix = check_chain(tmp_path / "s")
    assert status == "fail"
    assert "symbolic link" in detail


@pytest.fixture
def check_chain() -> Callable[[Path], tuple[str, str, str | None]]:
    from types import SimpleNamespace  # noqa: PLC0415

    from agentgovern.doctor import check_ledger_chain  # noqa: PLC0415

    def run(store: Path) -> tuple[str, str, str | None]:
        ctx: Any = SimpleNamespace(store=SimpleNamespace(path=store))
        return check_ledger_chain(ctx)

    return run
