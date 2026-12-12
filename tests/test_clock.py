"""0.9 Clock and TimeGuard (AP-5, X-6)."""

# Seeded random.Random is the point of the property tests; broad raises are checked by type.
# ruff: noqa: PT011, S311

from __future__ import annotations

import os
import random
import stat
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from agentgovern.clock import (
    Clock,
    Deadline,
    ExpiryLatch,
    FakeClock,
    SystemClock,
    TimeGuard,
)

pytestmark = pytest.mark.req("AP-5", "X-6")

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def test_system_clock_is_aware_utc_and_monotonic() -> None:
    clock: Clock = SystemClock()
    now = clock.now()
    assert now.tzinfo is not None
    assert now.utcoffset() == timedelta(0)
    a = clock.monotonic_ns()
    b = clock.monotonic_ns()
    assert b >= a


def test_fake_clock_advance_moves_both() -> None:
    clock = FakeClock(T0)
    m0 = clock.monotonic_ns()
    clock.advance(5)
    assert clock.now() == T0 + timedelta(seconds=5)
    assert clock.monotonic_ns() - m0 == 5_000_000_000
    clock.advance(timedelta(seconds=1))
    assert clock.now() == T0 + timedelta(seconds=6)


def test_fake_clock_jump_wall_moves_wall_only() -> None:
    clock = FakeClock(T0)
    m0 = clock.monotonic_ns()
    clock.jump_wall(timedelta(hours=-1))
    assert clock.now() == T0 - timedelta(hours=1)
    assert clock.monotonic_ns() == m0
    clock.jump_wall(timedelta(hours=3))
    assert clock.now() == T0 + timedelta(hours=2)


def test_fake_clock_default_start_and_rejects_negative_advance() -> None:
    assert FakeClock().now().tzinfo is not None
    with pytest.raises(ValueError):
        FakeClock(T0).advance(-1)


def test_naive_datetimes_rejected_everywhere(tmp_path: Path) -> None:
    naive = datetime(2026, 1, 1)
    with pytest.raises(ValueError):
        FakeClock(naive)
    guard = TimeGuard(FakeClock(T0))
    with pytest.raises(ValueError):
        guard.deadline_at(naive)
    with pytest.raises(ValueError):
        Deadline.from_iso(guard, "2026-01-01T00:00:00")
    with pytest.raises(ValueError):
        Deadline.from_iso(guard, "not a date")


def test_non_utc_aware_input_is_normalised() -> None:
    clock = FakeClock(datetime(2026, 1, 1, 5, 0, tzinfo=timezone(timedelta(hours=5))))
    assert clock.now() == T0
    assert clock.now().utcoffset() == timedelta(0)


def test_effective_now_never_moves_back() -> None:
    clock = FakeClock(T0)
    guard = TimeGuard(clock)
    clock.advance(10)
    first = guard.now()
    clock.jump_wall(timedelta(hours=-5))
    assert guard.now() == first
    clock.advance(1)
    assert guard.now() == first  # still behind the high-water mark
    clock.jump_wall(timedelta(hours=10))
    assert guard.now() == clock.now()


def test_deadline_expires_on_wall_time() -> None:
    clock = FakeClock(T0)
    guard = TimeGuard(clock)
    d = guard.deadline_in(60)
    assert not d.expired()
    clock.advance(59)
    assert not d.expired()
    clock.advance(1)
    assert d.expired()
    assert d.at == T0 + timedelta(seconds=60)


def test_backward_jump_does_not_extend_deadline_monotonic_catches_it() -> None:
    clock = FakeClock(T0)
    guard = TimeGuard(clock)
    d = guard.deadline_in(60)
    clock.jump_wall(timedelta(days=-1))
    clock.advance(60)
    assert d.expired()


def test_deadline_at_absolute_instant() -> None:
    clock = FakeClock(T0)
    guard = TimeGuard(clock)
    d = guard.deadline_at(T0 + timedelta(seconds=10))
    clock.advance(10)
    assert d.expired()
    past = guard.deadline_at(T0 - timedelta(seconds=1))
    assert past.expired()


def test_deadline_in_rejects_negative() -> None:
    with pytest.raises(ValueError):
        TimeGuard(FakeClock(T0)).deadline_in(-1)


def test_deadline_iso_roundtrip_has_no_monotonic_anchor() -> None:
    clock = FakeClock(T0)
    guard = TimeGuard(clock)
    d = guard.deadline_in(60)
    text = d.to_iso()
    assert text.endswith("+00:00") or text.endswith("Z")
    restored = Deadline.from_iso(guard, text)
    assert restored.at == d.at
    # No anchor: a wall jump back, then advance, does not trip the monotonic path,
    # but the high-water mark still prevents extension.
    clock.jump_wall(timedelta(days=-1))
    clock.advance(30)
    assert not restored.expired()
    clock.jump_wall(timedelta(days=1, seconds=30))
    assert restored.expired()


def test_from_iso_accepts_z_suffix_and_offsets() -> None:
    guard = TimeGuard(FakeClock(T0))
    a = Deadline.from_iso(guard, "2026-01-01T00:01:00Z")
    b = Deadline.from_iso(guard, "2026-01-01T05:01:00+05:00")
    assert a.at == b.at == T0 + timedelta(minutes=1)


def test_latch_is_sticky() -> None:
    clock = FakeClock(T0)
    guard = TimeGuard(clock)
    latch = ExpiryLatch(guard.deadline_in(10))
    assert not latch.expired()
    assert not latch.latched
    clock.advance(10)
    assert latch.expired()
    assert latch.latched
    clock.jump_wall(timedelta(days=-30))
    assert latch.expired()


def test_high_water_survives_restart_after_backward_jump(tmp_path: Path) -> None:
    path = tmp_path / "hw" / "high_water"
    clock = FakeClock(T0)
    guard = TimeGuard(clock, path)
    clock.advance(100)
    seen = guard.now()
    guard.flush()
    clock.jump_wall(timedelta(days=-7))
    # restart: fresh guard on same file, wall clock still wrong
    restarted = TimeGuard(clock, path)
    assert restarted.now() == seen
    clock.advance(1)
    assert restarted.now() == seen  # wall is still a week behind the high-water mark
    clock.jump_wall(timedelta(days=7))
    assert restarted.now() == clock.now()


def test_high_water_file_mode_0600(tmp_path: Path) -> None:
    path = tmp_path / "high_water"
    clock = FakeClock(T0)
    guard = TimeGuard(clock, path, persist_step=timedelta(0))
    clock.advance(5)
    guard.now()
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    clock.advance(5)
    guard.now()
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert [p.name for p in tmp_path.iterdir()] == ["high_water"]


def test_persist_step_throttles_writes(tmp_path: Path) -> None:
    path = tmp_path / "high_water"
    clock = FakeClock(T0)
    guard = TimeGuard(clock, path, persist_step=timedelta(seconds=10))
    guard.now()
    first = path.read_text()
    clock.advance(3)
    guard.now()
    assert path.read_text() == first
    clock.advance(10)
    guard.now()
    assert path.read_text() != first


@pytest.mark.parametrize("content", [b"", b"garbage", b"2026-01-01T00:00:00", b"\xff\xfe"])
def test_corrupt_file_is_ignored_and_reported(tmp_path: Path, content: bytes) -> None:
    path = tmp_path / "high_water"
    path.write_bytes(content)
    clock = FakeClock(T0)
    guard = TimeGuard(clock, path)
    assert guard.load_error is not None
    assert guard.now() == T0
    guard.flush()
    assert TimeGuard(clock, path).load_error is None  # rewritten cleanly


def test_unreadable_file_is_reported(tmp_path: Path) -> None:
    path = tmp_path / "high_water"
    path.mkdir()  # reading a directory raises OSError
    guard = TimeGuard(FakeClock(T0), path)
    assert guard.load_error is not None
    with pytest.raises(OSError):  # cannot persist over a directory; fails loudly, leaves no temp file
        guard.now()
    assert [p.name for p in tmp_path.iterdir()] == ["high_water"]


def test_missing_file_is_not_an_error(tmp_path: Path) -> None:
    guard = TimeGuard(FakeClock(T0), tmp_path / "nope")
    assert guard.load_error is None


def test_flush_without_path_is_noop() -> None:
    TimeGuard(FakeClock(T0)).flush()


@pytest.mark.parametrize("seed", range(40))
def test_property_backward_jump_never_extends_deadline(seed: int) -> None:
    rng = random.Random(seed)
    clock = FakeClock(T0)
    guard = TimeGuard(clock)
    duration = rng.randint(1, 500)
    d = guard.deadline_in(duration)
    elapsed = 0
    for _ in range(200):
        op = rng.choice(["adv", "back", "fwd"])
        if op == "adv":
            step = rng.randint(0, 20)
            clock.advance(step)
            elapsed += step
        elif op == "back":
            clock.jump_wall(timedelta(seconds=-rng.randint(0, 100_000)))
        else:
            clock.jump_wall(timedelta(seconds=rng.randint(0, 100_000)))
        # Real (monotonic) elapsed time has reached the duration: must be expired,
        # no matter what the wall clock did.
        if elapsed >= duration:
            assert d.expired()


@pytest.mark.parametrize("seed", range(40))
def test_property_forward_jump_never_revives_latched_deadline(seed: int) -> None:
    rng = random.Random(1000 + seed)
    clock = FakeClock(T0)
    guard = TimeGuard(clock)
    latch = ExpiryLatch(guard.deadline_in(rng.randint(1, 200)))
    was_expired = False
    previous = guard.now()
    for _ in range(300):
        op = rng.choice(["adv", "back", "fwd"])
        if op == "adv":
            clock.advance(rng.randint(0, 10))
        elif op == "back":
            clock.jump_wall(timedelta(seconds=-rng.randint(0, 5_000)))
        else:
            clock.jump_wall(timedelta(seconds=rng.randint(0, 5_000)))
        now = guard.now()
        assert now >= previous
        previous = now
        if was_expired:
            assert latch.expired()
        was_expired = latch.expired() or was_expired


@pytest.mark.parametrize("seed", range(20))
def test_property_restart_never_moves_effective_time_back(seed: int, tmp_path: Path) -> None:
    rng = random.Random(2000 + seed)
    path = tmp_path / "high_water"
    clock = FakeClock(T0)
    guard = TimeGuard(clock, path, persist_step=timedelta(0))
    high = guard.now()
    for _ in range(100):
        op = rng.choice(["adv", "back", "fwd", "restart"])
        if op == "adv":
            clock.advance(rng.randint(0, 10))
        elif op == "back":
            clock.jump_wall(timedelta(seconds=-rng.randint(0, 5_000)))
        elif op == "fwd":
            clock.jump_wall(timedelta(seconds=rng.randint(0, 5_000)))
        else:
            guard = TimeGuard(clock, path, persist_step=timedelta(0))
        now = guard.now()
        assert now >= high
        high = now


# --- review fixes: M0-CR-07, M0-CR-08 -----------------------------------------------------------


def test_failed_write_keeps_raising_and_retries(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """M0-CR-07: a failed persist must not be forgotten; every later due persist retries and surfaces."""
    path = tmp_path / "high_water"
    clock = FakeClock(T0)
    guard = TimeGuard(clock, path, persist_step=timedelta(seconds=1))
    real_replace = os.replace
    monkeypatch.setattr(os, "replace", lambda *a, **k: (_ for _ in ()).throw(PermissionError("ro")))
    for _ in range(3):
        with pytest.raises(PermissionError):
            guard.now()
    assert not path.exists()
    monkeypatch.setattr(os, "replace", real_replace)
    guard.now()  # recovered: persists now
    assert path.read_text(encoding="ascii").strip() == T0.isoformat()


def test_high_water_ignores_preexisting_loose_temp_file(tmp_path: Path) -> None:
    """M0-CR-08: a planted 0666 temp file at the old predictable name must not leak its mode."""
    path = tmp_path / "high_water"
    planted = tmp_path / f".high_water.{os.getpid()}.tmp"
    planted.write_text("x")
    planted.chmod(0o666)
    TimeGuard(FakeClock(T0), path, persist_step=timedelta(0)).now()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_high_water_refuses_symlinked_path(tmp_path: Path) -> None:
    """M0-CR-08: a symlink at the high-water path is refused, and its target is untouched."""
    target = tmp_path / "target"
    target.write_text("keep")
    path = tmp_path / "high_water"
    path.symlink_to(target)
    guard = TimeGuard(FakeClock(T0), path, persist_step=timedelta(0))
    with pytest.raises(OSError):
        guard.now()
    assert target.read_text() == "keep"


def test_now_elapsed_keeps_up_with_real_time_after_a_backward_wall_jump(tmp_path: Path) -> None:
    """Design §10.4, M7-CR-4: effective time never goes back and never runs slower than real time."""
    clock = FakeClock()
    guard = TimeGuard(clock, tmp_path / "hw", persist_step=timedelta(minutes=10))
    start = guard.now_elapsed()  # the first reading anchors it
    clock.advance(5)
    assert guard.now_elapsed() == start + timedelta(seconds=5)  # the wall clock leads: nothing to raise
    clock.jump_wall(timedelta(hours=-1))
    clock.advance(3)
    assert guard.now_elapsed() == start + timedelta(seconds=8)  # raised, not yet due to persist
    assert guard.now() == start + timedelta(seconds=8)  # the raised mark holds for every reader
    clock.advance(timedelta(minutes=11).total_seconds())
    later = guard.now_elapsed()
    assert later == start + timedelta(seconds=8 + 660)
    assert (tmp_path / "hw").read_text(encoding="ascii").strip() == later.isoformat()  # persisted
