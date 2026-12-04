"""Hook spool (2.4, IN-13, IN-14, design/intake.md §8)."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from agentgovern.errors import AgentgovernError
from agentgovern.intake import spool
from agentgovern.intake.spool import (
    DROPPED_NAME,
    Dropped,
    SpooledFrame,
    drain,
    read_dropped,
    spool_dir,
    spool_frame,
    unreachable_verdict,
)

pytestmark = pytest.mark.req("IN-14")

BIG = 1 << 20


def mode_of(path: Path) -> int:
    return stat.S_IMODE(path.lstat().st_mode)


@pytest.fixture
def store(tmp_path: Path) -> Path:
    root = tmp_path / "store"
    root.mkdir(mode=0o700)
    return root


def put(store: Path, ms: int, body: bytes = b"{}", cap: int = BIG) -> Path:
    return spool_frame(store, observed_at_ms=ms, body=body, max_bytes=cap)


class Ledger:
    """A fake daemon intake: records frames in the order they were appended."""

    def __init__(self, fail_on: int | None = None) -> None:
        self.frames: list[SpooledFrame] = []
        self.fail_on = fail_on

    def append(self, frame: SpooledFrame) -> None:
        if self.fail_on is not None and len(self.frames) + 1 == self.fail_on:
            self.fail_on = None
            raise OSError("ledger down")
        self.frames.append(frame)


def test_write_modes_and_name(store: Path) -> None:
    path = put(store, 1_700_000_000_123, b'{"a":1}')
    assert path.read_bytes() == b'{"a":1}'
    assert mode_of(path) == 0o600
    assert mode_of(spool_dir(store)) == 0o700
    assert path.name.startswith("1700000000123-")
    assert path.name.endswith(".frame")
    assert [p.name for p in path.parent.iterdir()] == [path.name]  # no temp file left


def test_write_never_prints_or_imports_models() -> None:
    code = (
        "import sys; import agentgovern.intake.spool;"
        "bad=[m for m in ('pydantic','agentgovern.context','agentgovern.decision','agentgovern.action',"
        "'agentgovern.config','agentgovern.record') if m in sys.modules]; print(bad)"
    )
    out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "[]"


def test_same_millisecond_frames_do_not_collide(store: Path) -> None:
    names = {put(store, 5).name for _ in range(20)}
    assert len(names) == 20


def test_loose_spool_dir_is_refused(store: Path) -> None:
    spool_dir(store).chmod(0o755)
    with pytest.raises(AgentgovernError) as exc:
        put(store, 1)
    assert exc.value.reason == "spool_failed"


def test_unwritable_store_raises_spool_failed(tmp_path: Path) -> None:
    with pytest.raises(AgentgovernError) as exc:
        put(tmp_path / "missing" / "store", 1)
    assert exc.value.reason == "spool_failed"


def test_bad_observed_at_raises_spool_failed(store: Path) -> None:
    with pytest.raises(AgentgovernError) as exc:
        put(store, -1)
    assert exc.value.reason == "spool_failed"


def test_os_error_on_write_raises_spool_failed(store: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(_path: Path, _data: bytes) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(spool, "create_file_atomic", boom)
    with pytest.raises(AgentgovernError) as exc:
        put(store, 1)
    assert exc.value.reason == "spool_failed"


def test_bound_drops_oldest_and_counts(store: Path) -> None:
    body = b"x" * 100
    for ms in (10, 20, 30):
        put(store, ms, body, cap=300)
    put(store, 40, body, cap=300)
    names = sorted(p.name[:13] for p in spool_dir(store).glob("*.frame"))
    assert names == ["0000000000020", "0000000000030", "0000000000040"]
    assert read_dropped(spool_dir(store)) == Dropped(1, 10, 10)
    put(store, 50, body * 2, cap=300)  # needs room for 200: drops 20 and 30
    assert read_dropped(spool_dir(store)) == Dropped(3, 10, 30)
    assert mode_of(spool_dir(store) / DROPPED_NAME) == 0o600


def test_frame_over_the_bound_is_counted_and_fails(store: Path) -> None:
    with pytest.raises(AgentgovernError) as exc:
        put(store, 7, b"x" * 50, cap=10)
    assert exc.value.reason == "spool_failed"
    assert read_dropped(spool_dir(store)) == Dropped(1, 7, 7)
    assert list(spool_dir(store).glob("*.frame")) == []


def test_unreadable_counter_reads_as_none(store: Path) -> None:
    directory = spool_dir(store)
    assert read_dropped(directory) is None
    (directory / DROPPED_NAME).write_text("not json")
    assert read_dropped(directory) is None


def test_drain_replays_in_order_with_original_timestamps(store: Path) -> None:
    for ms in (300, 100, 200):
        put(store, ms, json.dumps({"ms": ms}).encode())
    ledger = Ledger()
    result = drain(store, ledger.append)
    assert [f.observed_at_ms for f in ledger.frames] == [100, 200, 300]
    assert [json.loads(f.body)["ms"] for f in ledger.frames] == [100, 200, 300]
    assert all(f.recovered for f in ledger.frames)
    assert result.drained == 3
    assert list(spool_dir(store).iterdir()) == []


def test_same_timestamp_orders_by_file_name(store: Path) -> None:
    for _ in range(5):
        put(store, 42)
    ledger = Ledger()
    drain(store, ledger.append)
    assert [f.name for f in ledger.frames] == sorted(f.name for f in ledger.frames)


def test_failed_append_stops_in_order_and_keeps_frames(store: Path) -> None:
    for ms in (1, 2, 3, 4):
        put(store, ms)
    ledger = Ledger(fail_on=2)
    first = drain(store, ledger.append)
    assert first.drained == 1
    assert first.stopped_at is not None
    assert first.stopped_at.startswith("0000000000002-")
    assert len(list(spool_dir(store).glob("*.frame"))) == 3
    second = drain(store, ledger.append)
    assert second.stopped_at is None
    assert [f.observed_at_ms for f in ledger.frames] == [1, 2, 3, 4]


def test_drain_of_missing_spool_is_empty(store: Path) -> None:
    result = drain(store, Ledger().append)
    assert result.drained == 0
    assert result.stopped_at is None


def test_drain_skips_unparseable_names_and_temp_files(store: Path) -> None:
    put(store, 1)
    directory = spool_dir(store)
    (directory / "garbage.frame").write_bytes(b"x")
    (directory / ".temp.partial").write_bytes(b"x")
    ledger = Ledger()
    result = drain(store, ledger.append)
    assert result.drained == 1
    assert result.skipped == ["garbage.frame"]
    assert (directory / "garbage.frame").exists()


def test_drain_ignores_frame_removed_by_another_process(store: Path) -> None:
    put(store, 1)
    put(store, 2)
    victim = sorted(spool_dir(store).glob("*.frame"))[1]

    def append(frame: SpooledFrame) -> None:
        victim.unlink(missing_ok=True)  # a second drainer got there first
        ledger.append(frame)

    ledger = Ledger()
    result = drain(store, append)
    assert result.drained == 1
    assert [f.observed_at_ms for f in ledger.frames] == [1]


def test_gap_is_reported_once_then_counter_cleared(store: Path) -> None:
    body = b"x" * 100
    for ms in (10, 20, 30, 40):
        put(store, ms, body, cap=200)
    gaps: list[Dropped] = []
    ledger = Ledger()
    result = drain(store, ledger.append, on_gap=gaps.append)
    assert gaps == [Dropped(2, 10, 20)]
    assert result.gap == Dropped(2, 10, 20)
    assert [f.observed_at_ms for f in ledger.frames] == [30, 40]
    assert not (spool_dir(store) / DROPPED_NAME).exists()
    again = drain(store, ledger.append, on_gap=gaps.append)
    assert again.gap is None
    assert len(gaps) == 1


def test_gap_stays_when_recording_it_fails(store: Path) -> None:
    for ms in (1, 2, 3):
        put(store, ms, b"x" * 100, cap=200)

    def bad_gap(_gap: Dropped) -> None:
        raise OSError("ledger down")

    result = drain(store, Ledger().append, on_gap=bad_gap)
    assert result.gap is None
    assert read_dropped(spool_dir(store)) == Dropped(1, 1, 1)


def test_gap_without_callback_is_kept(store: Path) -> None:
    for ms in (1, 2, 3):
        put(store, ms, b"x" * 100, cap=200)
    drain(store, Ledger().append)
    assert read_dropped(spool_dir(store)) == Dropped(1, 1, 1)


def test_symlinked_frame_is_not_drained(store: Path, tmp_path: Path) -> None:
    directory = spool_dir(store)
    target = tmp_path / "secret"
    target.write_bytes(b"secret")
    os.symlink(target, directory / ("0000000000001-1-" + "a" * 20 + ".frame"))
    ledger = Ledger()
    assert drain(store, ledger.append).drained == 0
    assert ledger.frames == []


@pytest.mark.req("IN-13", "IN-14")
def test_kill_daemon_fixture_records_recovered_in_order(store: Path) -> None:
    """Hooks fire while the daemon is dead; frames spool; on restart they drain in order."""
    sent = [(1000 + i * 7, json.dumps({"n": i}).encode()) for i in range(25)]
    daemon_alive = False
    live: list[bytes] = []

    def hook(ms: int, body: bytes) -> None:
        if daemon_alive:
            live.append(body)
        else:
            put(store, ms, body)

    for ms, body in reversed(sent[10:]):  # processes finish out of order
        hook(ms, body)
    daemon_alive = True
    ledger = Ledger()
    result = drain(store, ledger.append)
    assert result.drained == 15
    assert [f.body for f in ledger.frames] == [b for _, b in sent[10:]]
    assert [f.observed_at_ms for f in ledger.frames] == [ms for ms, _ in sent[10:]]
    assert all(f.recovered for f in ledger.frames)
    hook(*sent[0])
    assert live == [sent[0][1]]


@pytest.mark.req("IN-14")
def test_guard_denies_when_daemon_unreachable() -> None:
    verdict = unreachable_verdict("guard")
    assert verdict.deny is True
    assert verdict.deny_reason == "engine_unavailable"
    assert verdict.hook_error_reason == "daemon_unreachable"
    assert unreachable_verdict("guard", timed_out=True).hook_error_reason == "daemon_timeout"


@pytest.mark.req("IN-14")
def test_record_mode_never_answers_when_unreachable() -> None:
    verdict = unreachable_verdict("record")
    assert verdict.deny is False
    assert verdict.deny_reason is None
    assert verdict.hook_error_reason == "daemon_unreachable"


@pytest.mark.req("IN-14")
def test_unknown_mode_fails_closed() -> None:
    assert unreachable_verdict("whatever").deny is True


@pytest.mark.req("IN-13")
def test_spool_failure_in_guard_still_denies(store: Path) -> None:
    """spool_failed is its own hook-error reason; the deny does not depend on the spool."""
    with pytest.raises(AgentgovernError) as exc:
        put(store, 1, b"x" * 10, cap=1)
    assert exc.value.reason == "spool_failed"
    assert unreachable_verdict("guard").deny is True


@pytest.mark.req("IN-14")
def test_concurrent_drops_are_all_counted(store: Path) -> None:
    spool_dir(store)

    def hook(base: int) -> None:
        for i in range(25):
            with pytest.raises(AgentgovernError):
                put(store, base + i, b"x" * 10, cap=1)  # over the bound: counted, then refused

    threads = [threading.Thread(target=hook, args=(n * 100,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    dropped = read_dropped(spool_dir(store))
    assert dropped is not None
    assert dropped.count == 200


@pytest.mark.req("IN-14")
def test_a_drop_counted_while_the_gap_is_reported_is_kept(store: Path) -> None:
    for ms in (10, 20, 30):
        put(store, ms, b"x" * 100, cap=200)

    def late(_gap: Dropped) -> None:
        with pytest.raises(AgentgovernError):
            put(store, 99, b"x" * 10, cap=1)  # a hook drops one more while the gap is being written

    drain(store, Ledger().append, on_gap=late)
    assert read_dropped(spool_dir(store)) == Dropped(1, 99, 99)
