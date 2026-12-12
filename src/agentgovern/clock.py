"""0.9 Clock and TimeGuard (AP-5, design base.md section 9).

This is the only module in the package that reads the wall clock or the monotonic
clock. Everything else takes a ``Clock`` (or a ``TimeGuard``) by injection.

Rules enforced here:

* every datetime is aware and in UTC; naive datetimes raise ``ValueError``;
* effective time is ``max(clock.now(), high_water)``, so a backward wall jump
  (at runtime or across a restart) never extends a deadline;
* a ``Deadline`` created in this process also checks monotonic elapsed time;
* the persisted form of a deadline is its absolute UTC instant only.
"""

from __future__ import annotations

import os
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Protocol

__all__ = [
    "Clock",
    "Deadline",
    "ExpiryLatch",
    "FakeClock",
    "SystemClock",
    "TimeGuard",
]

_NS = 1_000_000_000


def _to_utc(value: datetime) -> datetime:
    """Return ``value`` in UTC; reject naive datetimes."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("naive datetime rejected: an aware datetime is required")
    return value.astimezone(UTC)


class Clock(Protocol):
    """Source of time. ``now`` is aware UTC; ``monotonic_ns`` never goes backward."""

    def now(self) -> datetime: ...

    def monotonic_ns(self) -> int: ...


class SystemClock:
    """The real clocks. The only place in the package that reads them."""

    def now(self) -> datetime:
        return datetime.now(UTC)

    def monotonic_ns(self) -> int:
        return time.monotonic_ns()


class FakeClock:
    """Settable clock for tests and deterministic runs."""

    def __init__(self, start: datetime | None = None) -> None:
        self._wall = _to_utc(start) if start is not None else datetime(2026, 1, 1, tzinfo=UTC)
        self._mono = 0

    def now(self) -> datetime:
        return self._wall

    def monotonic_ns(self) -> int:
        return self._mono

    def advance(self, delta: float | timedelta) -> None:
        """Move real time forward: both the wall clock and the monotonic clock."""
        td = delta if isinstance(delta, timedelta) else timedelta(seconds=delta)
        if td < timedelta(0):
            raise ValueError("advance() cannot go backward; use jump_wall() for wall jumps")
        self._wall += td
        self._mono += td // timedelta(microseconds=1) * 1000

    def jump_wall(self, delta: timedelta) -> None:
        """Move the wall clock only (forward or backward), as an NTP step or a set-date would."""
        self._wall += delta


class TimeGuard:
    """Wall-time high-water mark over a ``Clock``, optionally persisted.

    ``now()`` returns ``max(clock.now(), high_water)`` and raises the high-water mark.
    With ``high_water_path`` the mark is written atomically (temp file created with
    mode 0600, then ``os.replace``) and reloaded on construction.

    The mark is written when it has advanced by at least ``persist_step`` since the
    last write (default 1 s, so an unclean exit can lose at most that much), and on
    ``flush()``. A failed write raises ``OSError``: a guard that cannot persist must
    not pretend it can.

    A missing file is normal (first run). A file that is unreadable or not a valid
    aware ISO UTC instant is ignored: the guard starts from the current clock, and
    ``load_error`` holds the reason so callers (``doctor``) can report it. It does
    not crash, and the next write replaces the bad file. This cannot be made
    fail-closed without refusing to start, which would turn one bad file into an
    outage; the cost is that a corrupted mark gives no protection until the next write.
    """

    def __init__(
        self,
        clock: Clock,
        high_water_path: Path | None = None,
        persist_step: timedelta = timedelta(seconds=1),
    ) -> None:
        self._clock = clock
        self._path = high_water_path
        self._step = persist_step
        self._high: datetime | None = None
        self._persisted: datetime | None = None
        #: Effective now and the monotonic clock at this guard's first ``now_elapsed`` (§10.4).
        self._anchor: tuple[datetime, int] | None = None
        self.load_error: str | None = None
        if high_water_path is not None:
            self._load(high_water_path)

    def _load(self, path: Path) -> None:
        try:
            text = path.read_text(encoding="ascii").strip()
        except FileNotFoundError:
            return
        except (OSError, UnicodeDecodeError) as exc:
            self.load_error = f"unreadable high-water file: {exc.__class__.__name__}"
            return
        try:
            value = _to_utc(datetime.fromisoformat(text))
        except ValueError:
            self.load_error = "high-water file is not an aware ISO UTC instant"
            return
        self._high = self._persisted = value

    @property
    def clock(self) -> Clock:
        return self._clock

    @property
    def high_water(self) -> datetime | None:
        """The loaded or current high-water mark; ``None`` when there is none (read-only view)."""
        return self._high

    def now(self) -> datetime:
        """Effective now: never earlier than any time this guard has returned or loaded."""
        raw = _to_utc(self._clock.now())
        if self._high is None or raw > self._high:
            self._high = raw
        if self._persisted is None or self._high - self._persisted >= self._step:
            self._write()
        return self._high

    def now_elapsed(self) -> datetime:
        """:meth:`now`, and never behind the first reading plus the monotonic time since (§10.4).

        A backward wall jump then does not slow time in this process: a deadline falls due after the real
        time it names, not when the wall clock catches up. The raised mark is persisted like any other.
        """
        effective = self.now()
        mono = self._clock.monotonic_ns()
        if self._anchor is None:
            self._anchor = (effective, mono)
            return effective
        floor = self._anchor[0] + timedelta(microseconds=(mono - self._anchor[1]) // 1000)
        if floor <= effective:
            return effective
        self._high = floor
        if self._persisted is None or self._high - self._persisted >= self._step:
            self._write()
        return floor

    def flush(self) -> None:
        """Force the current high-water mark to disk (no-op without a path)."""
        self.now()
        self._write()

    def _write(self) -> None:
        if self._high is None:  # pragma: no cover - callers always set it first
            raise RuntimeError("no high-water mark to write")
        if self._path is None:
            self._persisted = self._high
            return
        value = self._high
        path = self._path
        if not os.path.lexists(path.parent):
            from agentgovern.layout import make_private_dir  # noqa: PLC0415 - avoid import at module load

            make_private_dir(path.parent)
        if path.is_symlink():
            raise OSError(f"refusing symlinked high-water path: {path}")
        # mkstemp creates the temp file O_EXCL with mode 0600 and an unpredictable name.
        fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="ascii") as fh:
                fh.write(value.isoformat() + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, path)
        except BaseException:
            Path(tmp_name).unlink(missing_ok=True)
            raise
        # Only after the replace succeeded: a failed write is retried by every later due persist.
        self._persisted = value

    def deadline_at(self, at: datetime) -> Deadline:
        """A deadline at an absolute instant, anchored to this process's monotonic clock."""
        return Deadline(self, _to_utc(at), anchored=True)

    def deadline_in(self, seconds: float) -> Deadline:
        """A deadline ``seconds`` from effective now."""
        if seconds < 0:
            raise ValueError("deadline_in() needs a non-negative duration")
        return self.deadline_at(self.now() + timedelta(seconds=seconds))


class Deadline:
    """An absolute UTC instant plus, when created in this process, a monotonic anchor.

    ``expired()`` is a pure check: true when effective now >= ``at``, or (anchored)
    when monotonic elapsed >= ``at - created_at``. Stickiness lives in the caller;
    see ``ExpiryLatch``. The persisted form is ``to_iso()`` only; a deadline restored
    with ``from_iso`` has no anchor and relies on effective wall time (which the
    high-water mark protects).
    """

    def __init__(self, guard: TimeGuard, at: datetime, *, anchored: bool = False) -> None:
        self._guard = guard
        self.at = _to_utc(at)
        if anchored:
            self._created_mono: int | None = guard.clock.monotonic_ns()
            self._span_ns: int = max(0, (self.at - guard.now()) // timedelta(microseconds=1) * 1000)
        else:
            self._created_mono = None
            self._span_ns = 0

    def expired(self) -> bool:
        if self._guard.now() >= self.at:
            return True
        if self._created_mono is None:
            return False
        return self._guard.clock.monotonic_ns() - self._created_mono >= self._span_ns

    def to_iso(self) -> str:
        return self.at.isoformat()

    @classmethod
    def from_iso(cls, guard: TimeGuard, text: str) -> Deadline:
        """Restore from the persisted form. Naive or malformed input raises ``ValueError``."""
        return cls(guard, datetime.fromisoformat(text))


class ExpiryLatch:
    """Once ``expired()`` has returned true it returns true forever.

    Callers that must never revive an expired item (M6 state machines) wrap the
    deadline in a latch and record the terminal state when it first fires.
    """

    def __init__(self, deadline: Deadline) -> None:
        self.deadline = deadline
        self.latched = False

    def expired(self) -> bool:
        if not self.latched and self.deadline.expired():
            self.latched = True
        return self.latched
