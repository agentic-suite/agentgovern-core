"""A minimal file sink for tests, used until the JSON Lines sink (1.3) merges.

It is the Sink protocol over one file: ``ledger.jsonl``. ``recover`` saves an incomplete final line aside
under ``torn/`` and truncates, as design/ledger.md §5.4 says the real sink must. ``crash_child`` is the
body of the subprocess the ``kill -9`` test starts.
"""

from __future__ import annotations

import json
import os
import sys
import time
from collections.abc import Iterator, Sequence
from pathlib import Path

from agentgovern.record.ledger.sink import Capabilities, Fingerprint, RecoveryReport, Sink, Tip

NAME = "ledger.jsonl"


class FileSink:
    capabilities = Capabilities(single_writer=True, atomic_issue=False, cluster_safe=False)

    def __init__(self) -> None:
        self.dir = Path()
        self.fd = -1

    @property
    def path(self) -> Path:
        return self.dir / NAME

    def open(self, ledger_dir: Path) -> None:
        self.dir = ledger_dir
        self.fd = os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_APPEND, 0o600)

    def _complete(self) -> bytes:
        data = self.path.read_bytes()
        return data[: data.rfind(b"\n") + 1]

    def tip(self) -> Tip | None:
        lines = self._complete().splitlines()
        if not lines:
            return None
        last = json.loads(lines[-1])
        return Tip(seq=last["seq"], hash=last["hash"])

    def recover(self) -> RecoveryReport:
        data = self.path.read_bytes()
        keep = data.rfind(b"\n") + 1
        fragment = data[keep:]
        if not fragment:
            return RecoveryReport()
        torn = self.dir / "torn"
        torn.mkdir(exist_ok=True)
        after = data.count(b"\n")
        saved = torn / f"{after}-{int(time.time())}.bin"
        saved.write_bytes(fragment)
        os.ftruncate(self.fd, keep)
        os.fsync(self.fd)
        return RecoveryReport(torn_bytes=len(fragment), saved_to=saved)

    def append(self, lines: Sequence[bytes], *, sync: bool) -> None:
        os.write(self.fd, b"".join(lines))
        if sync:
            os.fsync(self.fd)

    def read(self, first_seq: int = 0, last_seq: int | None = None) -> Iterator[bytes]:
        stop = None if last_seq is None else last_seq + 1
        yield from self._complete().splitlines()[first_seq:stop]

    def replace_line(self, seq: int, line: bytes) -> None:
        raise NotImplementedError

    def fingerprint(self) -> Fingerprint:
        raise NotImplementedError

    def close(self) -> None:
        if self.fd >= 0:
            os.close(self.fd)
            self.fd = -1


class HalfWritingSink(FileSink):
    """Appends normally ``healthy`` times, then writes half a line, says READY and waits to be killed."""

    def __init__(self, healthy: int) -> None:
        super().__init__()
        self.healthy = healthy

    def append(self, lines: Sequence[bytes], *, sync: bool) -> None:
        if self.healthy > 0:
            self.healthy -= 1
            super().append(lines, sync=sync)
            return
        line = b"".join(lines)
        os.write(self.fd, line[: len(line) // 2])
        os.fsync(self.fd)
        sys.stdout.write("READY\n")
        sys.stdout.flush()
        time.sleep(120)


def _half_writing_jsonl(healthy: int) -> Sink:
    """The real JSON Lines sink (1.3), dying half way through a line like ``HalfWritingSink``."""
    from agentgovern.record.ledger.jsonl import JsonlSink  # noqa: PLC0415

    class HalfWritingJsonl(JsonlSink):
        def __init__(self) -> None:
            super().__init__()
            self.healthy = healthy

        def append(self, lines: Sequence[bytes], *, sync: bool) -> None:
            if self.healthy > 0:
                self.healthy -= 1
                super().append(lines, sync=sync)
                return
            fd, _path = self._live()
            line = b"".join(lines)
            os.write(fd, line[: len(line) // 2])
            os.fsync(fd)
            sys.stdout.write("READY\n")
            sys.stdout.flush()
            time.sleep(120)

    return HalfWritingJsonl()


def crash_child(ledger_dir: str, complete: int, kind: str = "file") -> None:
    """Open a ledger, write genesis plus ``complete`` records, then die half way through the next."""
    from agentgovern.clock import SystemClock, TimeGuard  # noqa: PLC0415
    from agentgovern.record.ledger.envelope import GENESIS_TYPE  # noqa: PLC0415
    from agentgovern.record.ledger.writer import Ledger  # noqa: PLC0415

    sink = HalfWritingSink(healthy=1 + complete) if kind == "file" else _half_writing_jsonl(1 + complete)
    ledger = Ledger.open(
        Path(ledger_dir), sink=sink, guard=TimeGuard(SystemClock()), is_registered=lambda _t: True
    )
    ledger.append(GENESIS_TYPE, {"format": 1})
    for i in range(complete):
        ledger.append("test.event.v1", {"i": i})
    ledger.append("test.event.v1", {"i": complete, "pad": "x" * 200})


if __name__ == "__main__":
    crash_child(sys.argv[1], int(sys.argv[2]), *sys.argv[3:4])
