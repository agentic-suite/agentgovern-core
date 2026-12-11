"""The filesystem spool bus driver (AP-95, design/approve.md §17.2, PRD 14 §10a).

One file per job under ``spool/jobs/``, written whole (temp file, fsync, link), a single-owner lock
under ``spool/locks/``, finished jobs in ``spool/done/``; directories 0700, files 0600.
"""

from __future__ import annotations

import os
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from agentgovern.approve.bus import Job, new_job
from agentgovern.approve.bus.spool import BusOwnedError, SpoolBus
from agentgovern.clock import FakeClock
from agentgovern.errors import ExitCode
from agentgovern.layout import ensure_store

pytestmark = pytest.mark.req("AP-95")

T0 = datetime(2026, 1, 1, tzinfo=UTC)
Losses = list[tuple[str, str, str]]


@pytest.fixture
def store(tmp_path: Path) -> Path:
    path = tmp_path / "store"
    ensure_store(path)
    return path


def _job(clock: FakeClock, request_id: str = "req_01", not_before: datetime | None = None) -> Job:
    return new_job(
        clock, kind="deliver", request_id=request_id, tier=0, channel="terminal", not_before=not_before
    )


def _open(store: Path, clock: FakeClock | None = None) -> tuple[SpoolBus, Losses]:
    losses: Losses = []
    bus = SpoolBus(store, clock or FakeClock(T0), lambda k, r, c: losses.append((k, r, c)))
    return bus, losses


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.lstat().st_mode)


def test_publish_consume_ack_moves_the_file_to_done(store: Path) -> None:
    bus, losses = _open(store)
    clock = FakeClock(T0)
    job = _job(clock)
    bus.publish(job)
    assert len(os.listdir(store / "spool" / "jobs")) == 1
    assert list(bus.consume()) == [job]
    bus.ack(job)
    assert os.listdir(store / "spool" / "jobs") == []
    assert len(os.listdir(store / "spool" / "done")) == 1
    assert list(bus.consume()) == []
    assert losses == []
    bus.close()


def test_directories_are_0700_and_files_0600(store: Path) -> None:
    bus, _ = _open(store)
    bus.publish(_job(FakeClock(T0)))
    spool = store / "spool"
    for name in ("jobs", "done", "locks"):
        assert _mode(spool / name) == 0o700
    (job_file,) = (spool / "jobs").iterdir()
    assert _mode(job_file) == 0o600
    assert _mode(spool / "locks" / "jobs.lock") == 0o600
    bus.close()


def test_the_job_spool_does_not_share_files_with_the_hook_spool(store: Path) -> None:
    bus, _ = _open(store)
    bus.publish(_job(FakeClock(T0)))
    assert not (store / "spool" / "hook").exists()
    bus.close()


def test_a_second_owner_refuses_to_start(store: Path) -> None:
    """AP-95 / PRD 15 §4: a second spool owner refuses to start; one machine, one owner."""
    first, _ = _open(store)
    with pytest.raises(BusOwnedError) as caught:
        _open(store)
    assert caught.value.reason == "bus_locked"
    assert caught.value.code == ExitCode.FAIL_CLOSED
    first.close()


def test_the_lock_is_free_again_after_close(store: Path) -> None:
    first, _ = _open(store)
    first.close()
    first.close()
    second, _ = _open(store)
    second.close()


def test_an_unacked_job_survives_a_restart(store: Path) -> None:
    clock = FakeClock(T0)
    first, _ = _open(store, clock)
    job = _job(clock)
    first.publish(job)
    assert list(first.consume()) == [job]
    first.close()
    second, _ = _open(store, clock)
    assert list(second.consume()) == [job]
    second.close()


def test_not_before_is_respected_and_survives_a_restart(store: Path) -> None:
    clock = FakeClock(T0)
    bus, _ = _open(store, clock)
    job = _job(clock, not_before=T0 + timedelta(seconds=25))
    bus.publish(job)
    assert list(bus.consume()) == []
    clock.advance(25)
    assert list(bus.consume()) == [job]
    bus.close()


def test_publishing_the_same_job_twice_keeps_one_file(store: Path) -> None:
    bus, _ = _open(store)
    job = _job(FakeClock(T0))
    bus.publish(job)
    bus.publish(job)
    assert len(os.listdir(store / "spool" / "jobs")) == 1
    bus.close()


def test_an_unreadable_job_file_is_a_loss_reported_once_and_set_aside(store: Path) -> None:
    """Every loss is an event (AP-95): kind and request id come from the file name."""
    bus, losses = _open(store)
    jobs = store / "spool" / "jobs"
    broken = jobs / "01JBROKEN.escalate.req_77.job"
    broken.write_bytes(b"{not json")
    good = _job(FakeClock(T0), "req_02")
    bus.publish(good)
    assert list(bus.consume()) == [good]
    assert losses == [("escalate", "req_77", "unreadable_job_file")]
    assert list(bus.consume()) == [good]
    assert len(losses) == 1
    assert not broken.exists()
    assert (store / "spool" / "done" / "01JBROKEN.escalate.req_77.job.lost").exists()
    bus.close()


def test_a_job_file_whose_name_disagrees_with_its_content_is_a_loss(store: Path) -> None:
    bus, losses = _open(store)
    job = _job(FakeClock(T0), "req_01")
    other = store / "spool" / "jobs" / f"{job.job_id}.deliver.req_99.job"
    other.write_bytes(job.to_bytes())
    assert list(bus.consume()) == []
    assert losses == [("deliver", "req_99", "unreadable_job_file")]
    bus.close()


def test_a_file_with_an_unparseable_name_is_a_loss_with_unknown_kind(store: Path) -> None:
    bus, losses = _open(store)
    (store / "spool" / "jobs" / "weird.job").write_bytes(b"x")
    assert list(bus.consume()) == []
    assert losses == [("unknown", "unknown", "unreadable_job_file")]
    bus.close()


def test_an_oversized_job_file_is_a_loss(store: Path) -> None:
    bus, losses = _open(store)
    (store / "spool" / "jobs" / "01JBIG.deliver.req_5.job").write_bytes(b" " * 70_000)
    assert list(bus.consume()) == []
    assert losses == [("deliver", "req_5", "unreadable_job_file")]
    bus.close()


def test_a_symlinked_job_file_is_not_followed(store: Path, tmp_path: Path) -> None:
    bus, losses = _open(store)
    job = _job(FakeClock(T0), "req_01")
    target = tmp_path / "elsewhere"
    target.write_bytes(job.to_bytes())
    (store / "spool" / "jobs" / f"{job.job_id}.deliver.req_01.job").symlink_to(target)
    assert list(bus.consume()) == []
    assert [loss[2] for loss in losses] == ["unreadable_job_file"]
    bus.close()


def test_a_stale_temp_file_from_a_killed_publish_is_swept_at_start(store: Path) -> None:
    first, _ = _open(store)
    first.close()
    stale = store / "spool" / "jobs" / ".01JX.deliver.req_1.job.abcd"
    stale.write_bytes(b"half")
    second, losses = _open(store)
    assert not stale.exists()
    assert list(second.consume()) == []
    assert losses == []
    second.close()


def test_a_hidden_temp_file_is_never_consumed(store: Path) -> None:
    bus, losses = _open(store)
    (store / "spool" / "jobs" / ".01JX.deliver.req_1.job.abcd").write_bytes(b"half")
    assert list(bus.consume()) == []
    assert losses == []
    bus.close()


def test_publish_failure_is_a_loss_not_an_exception(store: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Intake never blocks on delivery (AP-44): a full disk reports a loss and returns."""
    bus, losses = _open(store)

    def boom(_path: Path, _data: bytes) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("agentgovern.approve.bus.spool.create_file_atomic", boom)
    bus.publish(_job(FakeClock(T0), "req_09"))
    assert losses == [("deliver", "req_09", "publish_failed")]
    bus.close()


def test_use_after_close_is_refused(store: Path) -> None:
    bus, _ = _open(store)
    bus.close()
    with pytest.raises(RuntimeError, match="closed"):
        bus.publish(_job(FakeClock(T0)))


def test_a_loose_lock_file_mode_is_refused(store: Path) -> None:
    first, _ = _open(store)
    first.close()
    os.chmod(store / "spool" / "locks" / "jobs.lock", 0o644)
    with pytest.raises(BusOwnedError, match="mode"):
        _open(store)


def test_ack_of_a_job_that_is_already_gone_is_harmless(store: Path) -> None:
    bus, _ = _open(store)
    job = _job(FakeClock(T0))
    bus.publish(job)
    bus.ack(job)
    bus.ack(job)
    bus.close()


def test_context_manager_releases_the_lock(store: Path) -> None:
    with SpoolBus(store, FakeClock(T0), lambda *_: None):
        pass
    again, _ = _open(store)
    again.close()
