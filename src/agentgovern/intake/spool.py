"""Hook spool: write when the daemon is unreachable, drain in order (2.4, IN-13, IN-14, design/intake.md §8).

The write side runs inside the hook process, so this module imports the standard library and the
pydantic-free home modules only (``layout``, ``errors``), never ``agentgovern`` models (Q7). The
caller passes ``observed_at_ms`` and the frame bytes: this module reads no clock and builds no frame.
The daemon wires :func:`drain` to its append path (item 2.3).

Layout: ``<store>/spool/hook/``, mode 0700; one 0600 file per frame, named
``<observed_at ms, 13 digits>-<pid>-<20 hex>.frame``. A frame is published whole (temp file, then a
hard link), so a reader never sees half a frame. ``dropped.json`` counts frames deleted to stay
under ``[capture] spool_max_bytes``.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import secrets
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from agentgovern.errors import AgentgovernError
from agentgovern.layout import (
    create_file_atomic,
    ensure_dir,
    ensure_private_subdir,
    write_file_atomic,
)

__all__ = [
    "DROPPED_NAME",
    "DrainResult",
    "Dropped",
    "SpooledFrame",
    "UnreachableVerdict",
    "drain",
    "read_dropped",
    "spool_dir",
    "spool_frame",
    "unreachable_verdict",
]

DROPPED_NAME = "dropped.json"
_LOCK_NAME = ".dropped.lock"
#: ``[capture] spool_max_bytes`` default.
DEFAULT_MAX_BYTES = 67_108_864
_FRAME = re.compile(r"(\d{13})-(\d+)-([0-9a-f]{20})\.frame")
_SUFFIX = ".frame"


@dataclass(frozen=True)
class SpooledFrame:
    """One spooled frame, as handed to the drain callback. The daemon marks the record ``recovered``."""

    name: str
    observed_at_ms: int
    body: bytes
    recovered: bool = True


@dataclass(frozen=True)
class Dropped:
    """Frames deleted because the spool was full (observed_at in ms)."""

    count: int
    first_observed_at: int
    last_observed_at: int


@dataclass
class DrainResult:
    drained: int = 0
    #: Frame files whose name does not parse as a spool frame; left in place.
    skipped: list[str] = field(default_factory=list)
    #: Set when the drain stopped early: the first frame whose append failed. Later frames wait.
    stopped_at: str | None = None
    #: The drop counter handed to ``on_gap`` and cleared, if any.
    gap: Dropped | None = None


@dataclass(frozen=True)
class UnreachableVerdict:
    """What a hook does when the daemon cannot answer (IN-14, design §9.1 and §9.2)."""

    deny: bool
    #: Reason code of the denial (``engine_unavailable``), or ``None`` when the hook only records.
    deny_reason: str | None
    #: The ``hook-error`` reason to record: ``daemon_unreachable`` or ``daemon_timeout``.
    hook_error_reason: str


def unreachable_verdict(mode: str, *, timed_out: bool = False) -> UnreachableVerdict:
    """Guard mode denies with ``engine_unavailable``; record mode never answers (IN-14).

    Any mode other than ``record`` is treated as guard: failing closed is the safe reading.
    """
    reason = "daemon_timeout" if timed_out else "daemon_unreachable"
    if mode == "record":
        return UnreachableVerdict(deny=False, deny_reason=None, hook_error_reason=reason)
    return UnreachableVerdict(deny=True, deny_reason="engine_unavailable", hook_error_reason=reason)


def spool_dir(store: Path) -> Path:
    """``<store>/spool/hook/``, created 0700 if missing (a link or a loose mode is refused)."""
    return ensure_private_subdir(ensure_dir(store, "spool") / "hook")


def _failed(what: str) -> AgentgovernError:
    return AgentgovernError(
        "spool_failed",
        what=what,
        now="The frame was not spooled",
        next_step="Check that the store is writable and has free space, then run agentgovern doctor",
    )


def _frames(directory: Path) -> list[tuple[int, str, int]]:
    """``(observed_at_ms, name, size)`` for every parseable frame, oldest first."""
    out: list[tuple[int, str, int]] = []
    with os.scandir(directory) as entries:
        for entry in entries:
            match = _FRAME.fullmatch(entry.name)
            if match is None or not entry.is_file(follow_symlinks=False):
                continue
            try:
                size = entry.stat(follow_symlinks=False).st_size
            except FileNotFoundError:  # another process drained or trimmed it
                continue
            out.append((int(match.group(1)), entry.name, size))
    out.sort()
    return out


def read_dropped(directory: Path) -> Dropped | None:
    """The drop counter, or ``None`` when no frame was dropped (or the counter is unreadable)."""
    return read_dropped_file(directory / DROPPED_NAME)


def _dropped_body(d: Dropped) -> bytes:
    body = {
        "count": d.count,
        "first_observed_at": d.first_observed_at,
        "last_observed_at": d.last_observed_at,
    }
    return json.dumps(body).encode("utf-8")


def read_dropped_file(path: Path) -> Dropped | None:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return Dropped(int(raw["count"]), int(raw["first_observed_at"]), int(raw["last_observed_at"]))
    except (OSError, ValueError, KeyError, TypeError):
        return None


@contextlib.contextmanager
def _counter_lock(directory: Path) -> Iterator[None]:
    """One exclusive ``flock`` around every read-modify-write of ``dropped.json``."""
    fd = os.open(directory / _LOCK_NAME, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)  # closing releases the lock


def _note_dropped(directory: Path, observed: list[int]) -> None:
    with _counter_lock(directory):
        _note_dropped_locked(directory, observed)


def _note_dropped_locked(directory: Path, observed: list[int]) -> None:
    previous = read_dropped(directory)
    first, last, count = min(observed), max(observed), len(observed)
    if previous is not None:
        first = min(first, previous.first_observed_at)
        last = max(last, previous.last_observed_at)
        count += previous.count
    body = json.dumps({"count": count, "first_observed_at": first, "last_observed_at": last})
    write_file_atomic(directory / DROPPED_NAME, body.encode("utf-8"))


def spool_frame(store: Path, *, observed_at_ms: int, body: bytes, max_bytes: int) -> Path:
    """Spool one frame; delete the oldest frames first when it would overflow ``max_bytes``.

    Raises ``AgentgovernError`` ``spool_failed`` when nothing could be written (too large for the
    bound, full disk, unwritable store). The caller still denies in guard mode. Concurrent hooks may
    overshoot the bound by one frame each.
    """
    if not 0 <= observed_at_ms < 10**13:
        raise _failed("The frame has an observed_at outside the supported range")
    try:
        directory = spool_dir(store)
        size = len(body)
        if size > max_bytes:
            _note_dropped(directory, [observed_at_ms])
            raise _failed(f"The frame is {size} bytes, over the spool bound of {max_bytes}")
        existing = _frames(directory)
        used = sum(entry[2] for entry in existing)
        dropped: list[int] = []
        while existing and used + size > max_bytes:
            observed, name, length = existing.pop(0)
            try:
                (directory / name).unlink()
            except FileNotFoundError:
                pass
            else:
                dropped.append(observed)
            used -= length
        if dropped:
            _note_dropped(directory, dropped)
        path = directory / f"{observed_at_ms:013d}-{os.getpid()}-{secrets.token_hex(10)}{_SUFFIX}"
        create_file_atomic(path, body)
    except AgentgovernError as exc:
        if exc.reason == "spool_failed":
            raise
        raise _failed(f"The spool could not be written ({exc.message})") from exc
    except OSError as exc:
        raise _failed(f"The spool could not be written ({exc.strerror or 'io error'})") from exc
    return path


def drain(
    store: Path,
    append: Callable[[SpooledFrame], None],
    *,
    on_gap: Callable[[Dropped], None] | None = None,
) -> DrainResult:
    """Replay spooled frames oldest first, ``(observed_at, file name)``, through ``append``.

    ``append`` must return only once the record is durable (it is the normal intake path with
    ``recovered: true``); a frame file is deleted after that and not before. If ``append`` raises,
    the drain stops at that frame so order is kept; it and everything after stay for the next run.
    The drop counter goes to ``on_gap`` (one ``recording-gap``, ``cause: spool_overflow``) and is
    cleared once that returns.
    """
    result = DrainResult()
    directory = store / "spool" / "hook"
    if not directory.is_dir():
        return result
    with os.scandir(directory) as entries:
        result.skipped = sorted(
            e.name for e in entries if e.name.endswith(_SUFFIX) and _FRAME.fullmatch(e.name) is None
        )
    for _observed, name, _size in _frames(directory):
        path = directory / name
        try:
            body = path.read_bytes()
        except FileNotFoundError:  # drained by another process
            continue
        except OSError:  # unreadable: stop here so order is kept; the next run retries
            result.stopped_at = name
            return result
        observed = int(name[:13])
        try:
            append(SpooledFrame(name=name, observed_at_ms=observed, body=body))
        except Exception:
            result.stopped_at = name
            return result
        try:
            path.unlink(missing_ok=True)
        except OSError:  # recorded but not removed: the replay is deduplicated, so stop and retry
            result.stopped_at = name
            return result
        result.drained += 1
    if on_gap is not None:
        result.gap = _report_gap(directory, on_gap)
    return result


def _restore(directory: Path, claimed: Path) -> None:
    """Merge a claimed counter back into ``dropped.json``. Caller holds the lock."""
    mine = read_dropped_file(claimed)
    if mine is not None:
        live = read_dropped(directory)
        if live is not None:
            mine = Dropped(
                mine.count + live.count,
                min(mine.first_observed_at, live.first_observed_at),
                max(mine.last_observed_at, live.last_observed_at),
            )
        write_file_atomic(directory / DROPPED_NAME, _dropped_body(mine))
    claimed.unlink(missing_ok=True)


def _report_gap(directory: Path, on_gap: Callable[[Dropped], None]) -> Dropped | None:
    """Hand the counter to ``on_gap`` and clear it, without losing a drop counted in between.

    The counter is claimed under the lock (renamed away), so a concurrent hook starts a fresh one. If
    ``on_gap`` fails, or a crash left a claim, the claimed counts are merged back.
    """
    claimed = directory / f"{DROPPED_NAME}.claimed"
    with _counter_lock(directory):
        if claimed.exists():
            _restore(directory, claimed)
        try:
            os.replace(directory / DROPPED_NAME, claimed)
        except FileNotFoundError:
            return None
    gap = read_dropped_file(claimed)
    if gap is not None:
        try:
            on_gap(gap)
        except Exception:
            gap = None
    with _counter_lock(directory):
        if gap is None:
            _restore(directory, claimed)
        else:
            claimed.unlink(missing_ok=True)
    return gap
