"""Test participants for ledger transactions (design/ledger.md §6) and the kill -9 child process.

``FilePart`` keeps one JSON file per change under ``pending/``, ``committed/`` or ``aborted/``;
``SqlitePart`` keeps the same state in a SQLite file that is not the ledger's. Both follow the
``Participant`` protocol: ``prepare`` is durable, ``finalize`` and ``abort`` are idempotent.

Run as a script this is the child of the kill -9 tests: it opens the real ledger, runs one
transaction and kills itself with SIGKILL at the named step boundary.
"""

from __future__ import annotations

import json
import os
import signal
import sqlite3
import sys
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path

from agentgovern.clock import FakeClock, TimeGuard
from agentgovern.record.ledger.jsonl import JsonlSink
from agentgovern.record.ledger.sink import Sink
from agentgovern.record.ledger.sqlite import SqliteSink
from agentgovern.record.ledger.writer import Ledger

TYPE = "agentgovern.test.event.v1"
START = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)


class FilePart:
    def __init__(self, root: Path) -> None:
        self.root = root
        for state in ("pending", "committed", "aborted"):
            (root / state).mkdir(parents=True, exist_ok=True)

    def prepare(self, tx_id: str, key: tuple[str, str]) -> None:
        path = self.root / "pending" / f"{tx_id}.json"
        path.write_text(json.dumps({"key": list(key)}))
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def _move(self, tx_id: str, state: str) -> None:
        src = self.root / "pending" / f"{tx_id}.json"
        if src.exists():
            src.rename(self.root / state / f"{tx_id}.json")

    def finalize(self, tx_id: str) -> None:
        self._move(tx_id, "committed")

    def abort(self, tx_id: str) -> None:
        self._move(tx_id, "aborted")

    def pending(self) -> Iterable[tuple[str, tuple[str, str]]]:
        for path in sorted((self.root / "pending").glob("*.json")):
            k = json.loads(path.read_text())["key"]
            yield path.stem, (k[0], k[1])

    def states(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for state in ("pending", "committed", "aborted"):
            for path in (self.root / state).glob("*.json"):
                out[json.loads(path.read_text())["key"][1]] = state
        return out


class SqlitePart:
    def __init__(self, root: Path) -> None:
        root.mkdir(parents=True, exist_ok=True)
        self.path = root / "part.db"
        db = self._db()
        db.execute(
            "CREATE TABLE IF NOT EXISTS changes(tx_id TEXT PRIMARY KEY, kt TEXT, kid TEXT, state TEXT)"
        )
        db.close()

    def _db(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, isolation_level=None)

    def _run(self, sql: str, args: tuple[str, ...] = ()) -> list[tuple[str, ...]]:
        db = self._db()
        try:
            return db.execute(sql, args).fetchall()
        finally:
            db.close()

    def prepare(self, tx_id: str, key: tuple[str, str]) -> None:
        self._run("INSERT INTO changes VALUES (?, ?, ?, 'pending')", (tx_id, *key))

    def _set(self, tx_id: str, state: str) -> None:
        self._run("UPDATE changes SET state=? WHERE tx_id=? AND state='pending'", (state, tx_id))

    def finalize(self, tx_id: str) -> None:
        self._set(tx_id, "committed")

    def abort(self, tx_id: str) -> None:
        self._set(tx_id, "aborted")

    def pending(self) -> Iterable[tuple[str, tuple[str, str]]]:
        for tx_id, kt, kid in self._run("SELECT tx_id, kt, kid FROM changes WHERE state='pending'"):
            yield tx_id, (kt, kid)

    def states(self) -> dict[str, str]:
        return {row[0]: row[1] for row in self._run("SELECT kid, state FROM changes")}


PARTS: dict[str, type[FilePart] | type[SqlitePart]] = {"file": FilePart, "sqlite": SqlitePart}
SINKS: dict[str, type[Sink]] = {"jsonl": JsonlSink, "sqlite": SqliteSink}


def open_ledger(directory: Path, sink: str) -> Ledger:
    directory.mkdir(parents=True, exist_ok=True)
    return Ledger.open(
        directory,
        sink=SINKS[sink](),
        guard=TimeGuard(FakeClock(START)),
        is_registered=lambda _t: True,
    )


def _kill() -> None:
    os.kill(os.getpid(), signal.SIGKILL)


class _Crashing:
    """Delegates to a participant and kills the process at ``finalize`` when asked."""

    def __init__(self, inner: FilePart | SqlitePart, crash: str) -> None:
        self.inner, self.crash = inner, crash

    def prepare(self, tx_id: str, key: tuple[str, str]) -> None:
        self.inner.prepare(tx_id, key)

    def finalize(self, tx_id: str) -> None:
        if self.crash == "before_finalize":
            _kill()
        self.inner.finalize(tx_id)

    def abort(self, tx_id: str) -> None:
        self.inner.abort(tx_id)

    def pending(self) -> Iterable[tuple[str, tuple[str, str]]]:
        return self.inner.pending()


def main(argv: list[str]) -> None:
    ledger_dir, part_dir, sink, part, crash, ident = argv
    part_obj = PARTS[part](Path(part_dir))
    with open_ledger(Path(ledger_dir), sink) as ledger:
        if ledger.tip is None:
            ledger.append("agentgovern.ledger.genesis.v1", {"format": 1})
        key = (TYPE, ident)
        with ledger.transaction(_Crashing(part_obj, crash), key=key) as tx:
            tx.stage(key)
            if crash == "before_append":
                _kill()
            tx.append(TYPE, {"id": ident, "n": 1})


if __name__ == "__main__":
    main(sys.argv[1:])
