"""The JSON Lines sink: the default ledger store (design/ledger.md §4.3, §5.4; WBS 1.3, RE-3).

One record is one line of canonical bytes. Segments are ``seg-<8 digits>.jsonl`` in the ledger
directory; reads span them in name order and appends go to the last one. Checkpoint sidecars
(``checkpoints/cp-<seq>.json``), seals (``seg-<id>.seal.json``), rotation and the tripwire (design §8,
WBS 1.6) are the ``CheckpointStore`` methods at the end of this class; ``checkpoint`` says what they mean.
The sink never hashes: ``chain`` does.

Position, not the ``seq`` field, addresses a line (line ``n`` is record ``n``), so a damaged ledger
can still be read and reported on.
"""

from __future__ import annotations

import contextlib
import errno
import os
import re
import stat
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Literal

from agentgovern import canonical, layout
from agentgovern.errors import AgentgovernError
from agentgovern.record.ledger import checkpoint as cp
from agentgovern.record.ledger.chain import parse_line
from agentgovern.record.ledger.format import check_first_record
from agentgovern.record.ledger.sink import (
    Capabilities,
    Fingerprint,
    RecoveryReport,
    Tip,
    register_sink,
)

_SEGMENT = re.compile(r"seg-(\d{8})\.jsonl")
_CHUNK = 64 * 1024
_TORN_DIR = "torn"
#: An incomplete final line longer than this is not a torn append (the record ceiling is far below).
_MAX_FRAGMENT = 16 * 1024 * 1024
#: Temp files of an interrupted atomic write; one of a segment rewrite can hold an erased payload.
_TEMP = re.compile(r"\.(?:seg-\d{8}(?:\.jsonl|\.seal\.json)|cp-\d{12}\.json)\.[a-z0-9_]{8}")

_Stat = tuple[int, int, int]  # size, mtime_ns, inode: a cache key for a per-file line count


def _segment_name(number: int) -> str:
    return f"seg-{number:08d}.jsonl"


def _sink_error(exc: OSError, path: Path) -> AgentgovernError:
    full = exc.errno in {errno.ENOSPC, errno.EDQUOT}
    return AgentgovernError(
        "store_full" if full else "audit_sink_error",
        what=f"The ledger segment {path.name} could not be written ({exc.strerror or 'I/O error'}).",
        now="Nothing was recorded by this write.",
        next_step="Free disk space or fix the store directory, then restart the writer.",
    )


def _broken(what: str) -> AgentgovernError:
    return AgentgovernError(
        "chain_broken",
        what=what,
        now="The sink did not write.",
        next_step="Run agentgovern verify; the writer repairs only an incomplete final line.",
    )


def _remove_stale_temps(folder: Path) -> None:
    removed = False
    for path in folder.iterdir():
        if _TEMP.fullmatch(path.name) and stat.S_ISREG(path.lstat().st_mode):
            path.unlink()
            removed = True
    if removed:
        layout.fsync_dir(folder)


def _last_newline(fd: int, size: int) -> int:
    """Offset of the last newline, or -1; looks back no further than just past ``_MAX_FRAGMENT``."""
    pos = size
    while pos > 0 and size - pos <= _MAX_FRAGMENT:
        step = min(_CHUNK, pos)
        pos -= step
        at = os.pread(fd, step, pos).rfind(b"\n")
        if at != -1:
            return pos + at
    return -1


def _last_complete_line(path: Path) -> bytes | None:
    """The last newline-terminated line of ``path`` without its newline, read from the end."""
    with path.open("rb") as handle:
        pos = os.fstat(handle.fileno()).st_size
        buf = b""
        while pos > 0:
            step = min(_CHUNK, pos)
            pos -= step
            buf = os.pread(handle.fileno(), step, pos) + buf
            end = buf.rfind(b"\n")
            if end == -1:
                continue
            start = buf.rfind(b"\n", 0, end) + 1
            if start > 0 or pos == 0:
                return buf[start:end]
    return None


class JsonlSink:
    """Append-only JSON Lines segments. Single writer (the lock is the caller's), atomic tombstone."""

    capabilities = Capabilities(single_writer=True, atomic_issue=True, cluster_safe=False)

    def __init__(self) -> None:
        self._dir: Path | None = None
        self._fd: int | None = None
        self._active: Path | None = None
        self._counts: dict[Path, tuple[_Stat, int]] = {}

    # -- lifecycle ------------------------------------------------------------------------

    def open(self, ledger_dir: Path) -> None:
        if not ledger_dir.is_dir():
            layout.make_private_dir(ledger_dir)
        self._dir = ledger_dir
        if os.path.lexists(ledger_dir / cp.DB_NAME):
            raise AgentgovernError(
                "ledger_unsupported",
                what=f"The store holds a SQLite ledger ({cp.DB_NAME}), not JSON Lines segments.",
                now="The ledger did not start and nothing was changed.",
                next_step='Set [ledger] sink = "sqlite", or move the other ledger out of the store.',
            )
        for name in (cp.CHECKPOINT_DIR, _TORN_DIR):  # refuse a link or a loose mode before anything
            if os.path.lexists(ledger_dir / name):
                layout.ensure_private_subdir(ledger_dir / name)
        _remove_stale_temps(ledger_dir)
        if (ledger_dir / cp.CHECKPOINT_DIR).is_dir():
            _remove_stale_temps(ledger_dir / cp.CHECKPOINT_DIR)
        segments = self._segments()
        if segments:
            with segments[0].open("rb") as handle:
                head = handle.readline()
            if head.endswith(b"\n"):
                check_first_record(parse_line(head))
        if not segments:
            first = ledger_dir / _segment_name(1)
            layout.create_file(first, b"")
            self._fsync_dir()
            segments = [first]
        self._open_active(segments[-1])

    def close(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
        self._fd = None

    def _root(self) -> Path:
        if self._dir is None:
            raise RuntimeError("the sink is not open")
        return self._dir

    def _segments(self) -> list[Path]:
        root = self._root()
        found = sorted(p for p in root.iterdir() if _SEGMENT.fullmatch(p.name))
        for path in found:
            if not stat.S_ISREG(path.lstat().st_mode):  # a link, directory or FIFO is never opened
                raise _broken(f"{path.name} is not a regular file.")
        return found

    def _open_active(self, path: Path) -> None:
        self.close()
        try:
            self._fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_NOFOLLOW)
        except OSError as exc:
            raise _sink_error(exc, path) from exc
        self._active = path

    def _fsync_dir(self) -> None:
        layout.fsync_dir(self._root())

    def _live(self) -> tuple[int, Path]:
        if self._fd is None or self._active is None:
            raise RuntimeError("the sink is not open")
        return self._fd, self._active

    # -- reads ----------------------------------------------------------------------------

    def tip(self) -> Tip | None:
        for path in reversed(self._segments()):
            line = _last_complete_line(path)
            if line is None:
                continue
            record = parse_line(line)
            if (
                record is None
                or not isinstance(record.get("seq"), int)
                or not isinstance(record.get("hash"), str)
            ):
                raise _broken(f"The last complete line of {path.name} is not a ledger record.")
            return Tip(seq=record["seq"], hash=record["hash"])
        return None

    def read(self, first_seq: int = 0, last_seq: int | None = None) -> Iterator[bytes]:
        index = 0
        segments = self._segments()
        for number, path in enumerate(segments):
            if first_seq > index and number < len(segments) - 1:  # skip a whole segment we do not need
                count = self._line_count(path)
                if index + count <= first_seq:
                    index += count
                    continue
            with path.open("rb") as handle:
                for raw in handle:
                    if not raw.endswith(b"\n"):
                        break  # torn tail: bytes after the last newline are not a record (§5.4)
                    if last_seq is not None and index > last_seq:
                        return
                    if index >= first_seq:
                        yield raw[:-1]
                    index += 1

    def fingerprint(self) -> Fingerprint:
        records = size = 0
        for path in self._segments():
            records += self._line_count(path)
            size += path.stat().st_size
        return Fingerprint(records=records, size=size)

    def _line_count(self, path: Path) -> int:
        """Complete lines of one segment, cached by (size, mtime, inode) so sealed ones are read once."""
        info = path.stat()
        key = (info.st_size, info.st_mtime_ns, info.st_ino)
        cached = self._counts.get(path)
        if cached is None or cached[0] != key:
            cached = (key, self._count_lines(path))
            self._counts[path] = cached
        return cached[1]

    @staticmethod
    def _count_lines(path: Path) -> int:
        total = 0
        with path.open("rb") as handle:
            while chunk := handle.read(_CHUNK):
                total += chunk.count(b"\n")
        return total

    # -- writes ---------------------------------------------------------------------------

    def append(self, lines: Sequence[bytes], *, sync: bool) -> None:
        fd, path = self._live()
        if not lines:
            return
        size = os.fstat(fd).st_size
        if size and os.pread(fd, 1, size - 1) != b"\n":
            raise _broken(f"{path.name} ends in an incomplete line; recover() was not run.")
        data = b"".join(line.rstrip(b"\n") + b"\n" for line in lines)
        try:
            view = memoryview(data)
            while view:  # one write in the normal case; a short write is finished, never abandoned
                view = view[os.write(fd, view) :]
            if sync:
                os.fsync(fd)
        except OSError as exc:
            # Nothing was recorded: cut back to the last complete line, so a full disk stays a full disk
            # and not a torn ledger. If even this fails, the next append refuses and start-up recovers.
            with contextlib.suppress(OSError):
                os.ftruncate(fd, size)
                os.fsync(fd)
            raise _sink_error(exc, path) from exc

    def recover(self) -> RecoveryReport:
        """Save an incomplete final line aside and truncate to the last complete record (§5.4)."""
        fd, path = self._live()
        size = os.fstat(fd).st_size
        if size == 0 or os.pread(fd, 1, size - 1) == b"\n":
            return RecoveryReport()
        keep = _last_newline(fd, size) + 1
        if size - keep > _MAX_FRAGMENT:
            raise _broken(f"{path.name} ends in an incomplete line longer than {_MAX_FRAGMENT} bytes.")
        fragment = os.pread(fd, size - keep, keep)
        tip = self.tip()
        saved = self._save_fragment(fragment, "none" if tip is None else str(tip.seq))
        os.ftruncate(fd, keep)
        os.fsync(fd)
        return RecoveryReport(torn_bytes=len(fragment), saved_to=saved)

    def _save_fragment(self, fragment: bytes, after: str) -> Path:
        torn = layout.ensure_private_subdir(self._root() / _TORN_DIR)
        target = torn / f"{after}-{canonical.digest(fragment.hex())[7:23]}.bin"
        try:
            layout.create_file_atomic(target, fragment)
        except FileExistsError:
            pass  # the same fragment after the same record is the same file
        except OSError as exc:
            raise _sink_error(exc, target) from exc
        return target

    def replace_line(self, seq: int, line: bytes) -> None:
        """Atomically replace one line (tombstone); an incomplete tail, if any, is left untouched."""
        self._live()
        base = 0
        for path in self._segments():
            parts = path.read_bytes().split(b"\n")  # the last part is the (maybe empty) tail
            complete = len(parts) - 1
            if 0 <= seq - base < complete:
                parts[seq - base] = line.rstrip(b"\n")
                try:
                    layout.write_file_atomic(path, b"\n".join(parts))
                except AgentgovernError as exc:
                    if isinstance(exc.__cause__, OSError):  # keep a full disk a full disk
                        raise _sink_error(exc.__cause__, path) from exc
                    raise
                if path == self._active:
                    self._open_active(path)  # the old descriptor points at the replaced inode
                return
            base += complete
        raise IndexError(f"no record at seq {seq}")

    # -- checkpoints, seals, rotation, tripwire (CheckpointStore, design §8) ------------------

    def tripwire(self) -> object:
        """Name, size, mtime, ctime and inode of every segment and seal file, plus the checkpoint folder.

        ``ctime`` cannot be set back with ``utime``, so restoring ``mtime`` after an edit does not hide it;
        replacing a file changes its inode. It is a monitoring aid, not a security boundary (§8.4).
        """
        root = self._root()
        entries: list[tuple[str, int, int, int, int]] = []
        with os.scandir(root) as scan:
            for entry in scan:
                if _SEGMENT.fullmatch(entry.name) or entry.name.endswith(".seal.json"):
                    info = entry.stat(follow_symlinks=False)
                    entries.append(
                        (entry.name, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino)
                    )
        folder = root / cp.CHECKPOINT_DIR
        try:
            held = folder.lstat()
            marks = (held.st_mtime_ns, held.st_ctime_ns, held.st_ino)
        except FileNotFoundError:
            marks = (0, 0, 0)
        return (tuple(sorted(entries)), marks)

    def last_line(self) -> bytes | None:
        for path in reversed(self._segments()):
            line = _last_complete_line(path)
            if line is not None:
                return line
        return None

    def put_checkpoint(self, seq: int, body: bytes) -> bytes | None:
        folder = layout.ensure_private_subdir(self._root() / cp.CHECKPOINT_DIR)
        return self._put_once(folder / cp.checkpoint_name(seq), body)

    def put_seal(self, ident: str, body: bytes) -> bytes | None:
        return self._put_once(self._root() / cp.seal_name(ident), body)

    def _put_once(self, path: Path, body: bytes) -> bytes | None:
        """Write-once and atomic: the body already stored is returned, never replaced."""
        try:
            layout.create_file_atomic(path, body)
        except FileExistsError:
            try:
                return cp.read_sidecar_file(path)
            except ValueError as exc:
                raise _broken(f"{path.name} is {exc}.") from exc
        except OSError as exc:
            raise _sink_error(exc, path) from exc
        return None

    def discard_torn(self, kind: Literal["checkpoint", "segment"], key: int | str) -> bool:
        """Copy a torn sidecar into ``torn/``, then remove it so the writer can write it again."""
        if kind == "checkpoint":
            path = self._root() / cp.CHECKPOINT_DIR / cp.checkpoint_name(int(key))
        else:
            path = self._root() / cp.seal_name(str(key))
        self._save_fragment(cp.read_sidecar_file(path), f"sidecar-{path.name}")
        path.unlink()
        layout.fsync_dir(path.parent)
        return True

    def _sidecars(self) -> tuple[list[tuple[int, bytes]], list[tuple[str, bytes]]]:
        checkpoints, seals, problems = cp.scan_jsonl(self._root())
        if problems:
            raise _broken(f"A sidecar cannot be read: {problems[0]}.")
        return checkpoints, seals

    def checkpoint_bodies(self) -> list[tuple[int, bytes]]:
        return self._sidecars()[0]

    def seal_bodies(self) -> list[tuple[str, bytes]]:
        return self._sidecars()[1]

    def segment_files(self) -> list[tuple[str, int]]:
        return [
            (path.name[len("seg-") : -len(".jsonl")], self._line_count(path)) for path in self._segments()
        ]

    def active_bytes(self, first_seq: int) -> int:
        fd, _ = self._live()
        return os.fstat(fd).st_size

    def rotate(self, ident: str) -> None:
        """Make ``seg-<ident>.jsonl`` the file appends go to, creating it empty if it is not there."""
        path = self._root() / _segment_name(int(ident))
        if not path.exists():
            layout.create_file(path, b"")
            self._fsync_dir()
        if path != self._active:
            self._open_active(path)


register_sink("jsonl", JsonlSink)
