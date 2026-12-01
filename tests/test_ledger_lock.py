"""Writer lock: owner pid, fail-fast second writer, stale detection (design/ledger.md §5.2; WBS 1.2)."""

from __future__ import annotations

import json
import os
import signal
import stat
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agentgovern.clock import FakeClock
from agentgovern.errors import AgentgovernError, ExitCode
from agentgovern.record.ledger.lock import WriterLock

pytestmark = pytest.mark.req("RE-2")

CLOCK = FakeClock(datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC))


def _lock(tmp_path: Path) -> WriterLock:
    return WriterLock(tmp_path / "writer.lock", CLOCK)


def _dead_pid() -> int:
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


def test_first_start_writes_owner_and_is_not_stale(tmp_path: Path) -> None:
    lock = _lock(tmp_path)
    lock.acquire()
    info = json.loads((tmp_path / "writer.lock").read_text())
    assert info["pid"] == os.getpid()
    assert info["state"] == "running"
    assert info["started_at"] == "2026-11-30T12:00:00.000000Z"
    assert isinstance(info["host"], str)
    assert stat.S_IMODE((tmp_path / "writer.lock").stat().st_mode) == 0o600
    assert lock.stale is False
    assert lock.previous is None
    lock.release()


def test_second_writer_fails_fast_with_owner_in_message(tmp_path: Path) -> None:
    first = _lock(tmp_path)
    first.acquire()
    with pytest.raises(AgentgovernError) as err:
        _lock(tmp_path).acquire()
    assert err.value.reason == "ledger_locked"
    assert err.value.code == ExitCode.FAIL_CLOSED
    assert str(os.getpid()) in err.value.message
    assert "2026-11-30T12:00:00.000000Z" in err.value.message
    first.release()


def test_clean_stop_writes_stopped_and_next_start_is_not_stale(tmp_path: Path) -> None:
    first = _lock(tmp_path)
    first.acquire()
    first.release()
    assert json.loads((tmp_path / "writer.lock").read_text())["state"] == "stopped"
    second = _lock(tmp_path)
    second.acquire()
    assert second.stale is False
    assert second.previous is not None
    assert second.previous.state == "stopped"
    second.release()


def test_release_is_idempotent_and_lock_can_be_retaken(tmp_path: Path) -> None:
    lock = _lock(tmp_path)
    lock.release()  # never acquired: nothing to do
    lock.acquire()
    lock.release()
    lock.release()
    lock.acquire()
    lock.release()


def test_running_state_with_dead_pid_is_stale(tmp_path: Path) -> None:
    path = tmp_path / "writer.lock"
    path.write_text(json.dumps({"pid": _dead_pid(), "started_at": "x", "state": "running", "host": "h"}))
    lock = _lock(tmp_path)
    lock.acquire()
    assert lock.stale is True
    assert lock.previous is not None
    assert lock.previous.state == "running"
    lock.release()


def test_running_state_with_live_pid_but_free_lock_is_not_stale(tmp_path: Path) -> None:
    path = tmp_path / "writer.lock"
    path.write_text(json.dumps({"pid": os.getppid(), "started_at": "x", "state": "running", "host": "h"}))
    lock = _lock(tmp_path)
    lock.acquire()
    assert lock.stale is False
    lock.release()


@pytest.mark.parametrize(
    "content", ["", "not json", "[1]", '{"pid": "x"}', '{"pid": 1}', '{"pid": 1, "state": "weird"}']
)
def test_unreadable_owner_file_is_tolerated(tmp_path: Path, content: str) -> None:
    (tmp_path / "writer.lock").write_text(content)
    lock = _lock(tmp_path)
    lock.acquire()
    assert lock.previous is None
    assert lock.stale is False
    lock.release()


def test_second_writer_message_when_owner_file_is_unreadable(tmp_path: Path) -> None:
    first = _lock(tmp_path)
    first.acquire()
    (tmp_path / "writer.lock").write_text("garbage")
    with pytest.raises(AgentgovernError) as err:
        _lock(tmp_path).acquire()
    assert err.value.reason == "ledger_locked"
    assert "unknown" in err.value.message
    first.release()


def test_kill_9_of_the_holder_frees_the_lock_and_marks_it_stale(tmp_path: Path) -> None:
    code = (
        "import sys, time, pathlib; from datetime import UTC, datetime; "
        "from agentgovern.clock import FakeClock; from agentgovern.record.ledger.lock import WriterLock; "
        "l = WriterLock(pathlib.Path(sys.argv[1]), FakeClock(datetime(2026,1,1,tzinfo=UTC))); "
        "l.acquire(); print('HELD', flush=True); time.sleep(120)"
    )
    path = tmp_path / "writer.lock"
    proc = subprocess.Popen([sys.executable, "-c", code, str(path)], stdout=subprocess.PIPE, text=True)
    try:
        assert proc.stdout is not None
        assert proc.stdout.readline().strip() == "HELD"
        with pytest.raises(AgentgovernError) as err:
            _lock(tmp_path).acquire()
        assert str(proc.pid) in err.value.message
        proc.send_signal(signal.SIGKILL)
        proc.wait()
    finally:
        proc.kill()
    after = _lock(tmp_path)
    after.acquire()
    assert after.stale is True
    assert after.previous is not None
    assert after.previous.pid == proc.pid
    after.release()


def test_symlinked_lock_file_is_refused(tmp_path: Path) -> None:
    target = tmp_path / "elsewhere"
    target.write_text("")
    (tmp_path / "writer.lock").symlink_to(target)
    with pytest.raises(AgentgovernError) as err:
        _lock(tmp_path).acquire()
    assert err.value.reason == "store_unwritable"


def test_acquire_twice_on_one_object_is_a_noop(tmp_path: Path) -> None:
    lock = _lock(tmp_path)
    lock.acquire()
    lock.acquire()
    lock.release()


def test_pid_zero_is_not_alive_and_permission_denied_means_alive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "writer.lock"
    path.write_text(json.dumps({"pid": 0, "started_at": "x", "state": "running", "host": "h"}))
    first = _lock(tmp_path)
    first.acquire()
    assert first.stale is True
    first.release()

    def denied(pid: int, sig: int) -> None:
        raise PermissionError

    path.write_text(json.dumps({"pid": 99999, "started_at": "x", "state": "running", "host": "h"}))
    monkeypatch.setattr(os, "kill", denied)
    second = _lock(tmp_path)
    second.acquire()
    assert second.stale is False
    second.release()
