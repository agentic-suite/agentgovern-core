"""The writer lock (design/ledger.md §5.2, RE-2).

One advisory ``flock`` on ``ledger/writer.lock`` for the life of the writer. The kernel drops it when the
process dies, so a ``kill -9`` never leaves a lock that blocks the next start. The file also holds the
owner (``pid``, ``started_at``, ``state``, ``host``) so a second writer can say who has the lock and the
next writer can tell a crash (``running`` and the pid is gone) from a clean stop (``stopped``). The pid
check is a hint; the kernel lock is the authority.
"""

from __future__ import annotations

import fcntl
import json
import os
import socket
from dataclasses import dataclass
from pathlib import Path

from agentgovern import canonical
from agentgovern.clock import Clock
from agentgovern.errors import AgentgovernError
from agentgovern.layout import FILE_MODE
from agentgovern.record.ledger.envelope import ts_text

RUNNING = "running"
STOPPED = "stopped"


@dataclass(frozen=True)
class LockOwner:
    """What the lock file said when it was read."""

    pid: int
    started_at: str
    state: str
    host: str


def _read_owner(path: Path) -> LockOwner | None:
    """The owner recorded in ``path``, or ``None`` when the file is empty, torn or not an owner record."""
    try:
        data = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    pid, state = data.get("pid"), data.get("state")
    if not isinstance(pid, int) or isinstance(pid, bool) or state not in (RUNNING, STOPPED):
        return None
    return LockOwner(pid, str(data.get("started_at", "")), state, str(data.get("host", "")))


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class WriterLock:
    """Exclusive, non-blocking writer lock with an owner record.

    ``stale`` and ``previous`` are set by ``acquire``: stale means the previous owner recorded
    ``running`` and its pid is gone, so it died without a clean stop.
    """

    def __init__(self, path: Path, clock: Clock) -> None:
        self.path = path
        self._clock = clock
        self._fd: int | None = None
        self._started_at = ""
        self._previous_raw = b""
        self.stale = False
        self.previous: LockOwner | None = None

    def acquire(self) -> None:
        """Take the lock or raise ``ledger_locked`` at once. No waiting, no retry."""
        if self._fd is not None:
            return
        try:
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, FILE_MODE)
        except OSError as exc:
            raise AgentgovernError(
                "store_unwritable",
                what=f"The ledger lock file {self.path} cannot be opened ({exc.strerror}).",
                now="The ledger did not start.",
                next_step="Remove the link or fix the permissions on the ledger directory.",
            ) from exc
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            owner = _read_owner(self.path)
            os.close(fd)
            raise _locked(owner) from None
        self._fd = fd
        self._previous_raw = os.pread(fd, 4096, 0)
        self.previous = _read_owner(self.path)
        self.stale = (
            self.previous is not None and self.previous.state == RUNNING and not _pid_alive(self.previous.pid)
        )
        self._started_at = ts_text(self._clock.now())
        self._write(RUNNING)

    def release(self) -> None:
        """Mark a clean stop and drop the lock. Safe to call twice."""
        if self._fd is None:
            return
        self._write(STOPPED)
        fcntl.flock(self._fd, fcntl.LOCK_UN)
        os.close(self._fd)
        self._fd = None

    def abandon(self) -> None:
        """Drop the lock and put back what the previous owner left: a start that failed after recovery
        is not a clean stop, so the next start must still see the stale lock (design §7.1)."""
        if self._fd is None:
            return
        os.ftruncate(self._fd, 0)
        os.pwrite(self._fd, self._previous_raw, 0)
        os.fsync(self._fd)
        fcntl.flock(self._fd, fcntl.LOCK_UN)
        os.close(self._fd)
        self._fd = None

    def _write(self, state: str) -> None:
        assert self._fd is not None  # noqa: S101 - callers hold the lock
        body = canonical.canonical_bytes(
            {
                "pid": os.getpid(),
                "started_at": self._started_at,
                "state": state,
                "host": socket.gethostname(),
            }
        )
        os.ftruncate(self._fd, 0)
        os.pwrite(self._fd, body, 0)
        os.fsync(self._fd)


def _locked(owner: LockOwner | None) -> AgentgovernError:
    if owner is None:
        who = "an owner that is unknown (the lock file is unreadable)"
        stop = "Stop the other writer"
    else:
        who = (
            f"process {owner.pid} on {owner.host or 'unknown host'}, started {owner.started_at or 'unknown'}"
        )
        stop = f"Stop process {owner.pid} (for example `kill {owner.pid}`)"
    return AgentgovernError(
        "ledger_locked",
        what=f"Another writer holds the ledger lock: {who}.",
        now="Nothing was written.",
        next_step=f"{stop}, then try again.",
    )
