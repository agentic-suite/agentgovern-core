"""Idempotent intake keys (design/ledger.md §10, WBS 1.19, IN-8).

A frame redelivered with the same key ``(session_id, span_id, step_type)`` appends nothing and returns the
original record's ``seq`` and ``hash``. ``Intake`` wraps the one ``Ledger`` writer; the ledger itself is
unchanged.

**Where the state lives.** The key is written into the record's payload as ``intake``, so the chain is the
source of truth. ``index/dedup.sqlite`` is a derived cache (PRD 14 §10a, safe to delete) holding
``key -> (seq, hash, ts)`` for the window only. At open it is verified against the ledger tip and either
caught up (it is behind), or rebuilt by scanning the ledger backward through the window (missing,
unreadable, ahead of, or not matching the chain). "Survives restart" therefore never depends on the file.

**Bounded.** Rows older than ``dedup_window_seconds`` are deleted on every append and are never rebuilt, so
the index holds at most the keys of one window.

**Fallback (Q15).** A frame with no ``span_id`` is keyed ``(session_id, step_type, payload_digest, 1 s
bucket)``, only for event types the caller lists in ``fallback_types``; any other type without a
``span_id`` is refused.

Only :meth:`Intake.append` writes keyed records; a keyed record appended straight to the ledger while an
``Intake`` is open is picked up at the next open. The writer is single-threaded, as is the check-then-append
here: both run under the writer's one-owner rule (design §5).
"""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from agentgovern import canonical, layout
from agentgovern.clock import TimeGuard
from agentgovern.config import Config
from agentgovern.errors import AgentgovernError
from agentgovern.record.ledger import envelope
from agentgovern.record.ledger.writer import Ledger

INDEX_NAME = "dedup.sqlite"
#: Records read per step when a rebuild scans back through the window.
_CHUNK = 1000
_SCHEMA = """
CREATE TABLE IF NOT EXISTS dedup (key TEXT PRIMARY KEY, seq INTEGER NOT NULL, hash TEXT NOT NULL,
                                  ts REAL NOT NULL);
CREATE INDEX IF NOT EXISTS dedup_ts ON dedup(ts);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
_Row = tuple[str, int, str, float]


@dataclass(frozen=True)
class IntakeResult:
    """The record that holds the key: new (``duplicate`` False) or the original one (True)."""

    seq: int
    hash: str
    duplicate: bool


def _primary_key(session_id: str, span_id: str, step_type: str) -> str:
    return canonical.canonical_bytes(["k", session_id, span_id, step_type]).decode()


def _fallback_key(session_id: str, step_type: str, digest: str, bucket: int) -> str:
    return canonical.canonical_bytes(["f", session_id, step_type, digest, bucket]).decode()


def _epoch(ts: str) -> float:
    return datetime.fromisoformat(ts).timestamp()


def _row_of(record: Mapping[str, Any]) -> _Row | None:
    """The index row a stored record stands for, or ``None`` when it carries no intake key."""
    payload = record.get("payload")
    intake = payload.get("intake") if isinstance(payload, Mapping) else None
    if not isinstance(intake, Mapping):
        return None
    session, step, span = intake.get("session_id"), intake.get("step_type"), intake.get("span_id")
    if not (isinstance(session, str) and isinstance(step, str)):
        return None
    if isinstance(span, str):
        key = _primary_key(session, span, step)
    else:
        digest, bucket = intake.get("content_digest"), intake.get("bucket")
        if span is not None or not isinstance(digest, str) or not isinstance(bucket, int):
            return None
        key = _fallback_key(session, step, digest, bucket)
    return key, record["seq"], record["hash"], _epoch(record["ts"])


class Intake:
    """Keyed append in front of one open :class:`Ledger`. Build with :meth:`open`."""

    def __init__(
        self,
        ledger: Ledger,
        con: sqlite3.Connection,
        guard: TimeGuard,
        window_seconds: int,
        fallback_types: Collection[str],
    ) -> None:
        self._ledger = ledger
        self._con = con
        self._guard = guard
        self.window_seconds = window_seconds
        self._fallback_types = frozenset(fallback_types)

    # ------------------------------------------------------------------ open and close

    @classmethod
    def open(
        cls,
        ledger: Ledger,
        index_dir: Path,
        *,
        guard: TimeGuard,
        window_seconds: int,
        fallback_types: Collection[str] = (),
    ) -> Intake:
        """Open the index in ``index_dir`` and make it agree with the ledger (catch up or rebuild)."""
        path = index_dir / INDEX_NAME
        try:
            con = _connect(path)
        except sqlite3.DatabaseError:  # not a database: it is derived, so start again
            _remove(path)
            con = _connect(path)
        intake = cls(ledger, con, guard, window_seconds, fallback_types)
        intake._sync_with_ledger()
        return intake

    def close(self) -> None:
        self._con.close()

    # ------------------------------------------------------------------ append

    def append(  # noqa: PLR0913 - the key is three parts plus the record
        self,
        type: str,
        payload: Mapping[str, Any],
        *,
        session_id: str,
        step_type: str,
        span_id: str | None = None,
        ctx: Mapping[str, Any] | None = None,
    ) -> IntakeResult:
        """Append once per key: a second delivery inside the window returns the first record's seq/hash."""
        extra = self._key_parts(type, payload, session_id, step_type, span_id)
        now = self._guard.now()
        cutoff = now.timestamp() - self.window_seconds
        key = (
            _primary_key(session_id, span_id, step_type)
            if span_id is not None
            else _fallback_key(session_id, step_type, extra["content_digest"], extra["bucket"])
        )
        with self._con:
            self._con.execute("DELETE FROM dedup WHERE ts <= ?", (cutoff,))
        found = self._con.execute("SELECT seq, hash FROM dedup WHERE key = ?", (key,)).fetchone()
        if found is not None:
            return IntakeResult(found[0], found[1], True)
        env = self._ledger.append(type, {**payload, "intake": extra["intake"]}, ctx=ctx)
        with self._con:
            self._con.execute(
                "INSERT OR REPLACE INTO dedup(key, seq, hash, ts) VALUES (?, ?, ?, ?)",
                (key, env.seq, env.hash, _epoch(env.ts)),
            )
            self._set_meta(env.seq, env.hash)
        return IntakeResult(env.seq, env.hash, False)

    def _key_parts(
        self, type: str, payload: Mapping[str, Any], session_id: str, step_type: str, span_id: str | None
    ) -> dict[str, Any]:
        for name, value in (("session_id", session_id), ("step_type", step_type)):
            if not isinstance(value, str) or not value:
                raise ValueError(f"{name} must be a non-empty string")
        if "intake" in payload:
            raise ValueError("the payload may not carry its own 'intake' key")
        if span_id is not None:
            if not isinstance(span_id, str) or not span_id:
                raise ValueError("span_id must be a non-empty string or absent")
            return {"intake": {"session_id": session_id, "span_id": span_id, "step_type": step_type}}
        if type not in self._fallback_types:
            raise ValueError(
                f"span_id is required: event type {type!r} has not opted in to the content-and-time fallback"
            )
        digest = envelope.payload_digest(payload)
        bucket = int(self._guard.now().timestamp())
        intake = {
            "session_id": session_id,
            "span_id": None,
            "step_type": step_type,
            "content_digest": digest,
            "bucket": bucket,
        }
        return {"intake": intake, "content_digest": digest, "bucket": bucket}

    # ------------------------------------------------------------------ index agrees with the chain

    def _set_meta(self, seq: int, hash_: str) -> None:
        self._con.executemany(
            "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
            [("last_seq", str(seq)), ("last_hash", hash_)],
        )

    def _meta(self) -> tuple[int, str] | None:
        rows = dict(self._con.execute("SELECT key, value FROM meta"))
        try:
            return int(rows["last_seq"]), rows["last_hash"]
        except (KeyError, ValueError):
            return None

    def _sync_with_ledger(self) -> None:
        tip = self._ledger.tip
        meta = self._meta()
        if tip is None:
            self._reset(None)
        elif meta is None or meta[0] > tip.seq or not self._matches(*meta):
            self._rebuild(tip.seq, tip.hash)
        elif meta[0] < tip.seq:
            self._catch_up(meta[0] + 1, tip.seq, tip.hash)

    def _matches(self, seq: int, hash_: str) -> bool:
        """Does the ledger hold the record the index last saw?"""
        line = next(iter(self._ledger.sink.read(seq, seq)), None)
        return line is not None and json.loads(line).get("hash") == hash_

    def _reset(self, tip: tuple[int, str] | None) -> None:
        with self._con:
            self._con.execute("DELETE FROM dedup")
            self._con.execute("DELETE FROM meta")
            if tip is not None:
                self._set_meta(*tip)

    def _catch_up(self, first: int, last: int, tip_hash: str) -> None:
        cutoff = self._guard.now().timestamp() - self.window_seconds
        rows = [row for row in self._rows(first, last) if row[3] > cutoff]
        with self._con:
            self._con.executemany("INSERT OR REPLACE INTO dedup VALUES (?, ?, ?, ?)", rows)
            self._set_meta(last, tip_hash)

    def _rebuild(self, tip_seq: int, tip_hash: str) -> None:
        """Scan the ledger backward, a chunk at a time, until a record falls outside the window."""
        cutoff = self._guard.now().timestamp() - self.window_seconds
        self._reset((tip_seq, tip_hash))
        hi = tip_seq
        while hi >= 0:
            lo = max(0, hi - _CHUNK + 1)
            chunk = {row[0]: row for row in self._rows(lo, hi)}  # later records win
            with self._con:  # newer chunks are already in; an older one never replaces them
                self._con.executemany(
                    "INSERT OR IGNORE INTO dedup VALUES (?, ?, ?, ?)",
                    [row for row in chunk.values() if row[3] > cutoff],
                )
            if self._first_ts(lo) <= cutoff:
                return
            hi = lo - 1

    def _first_ts(self, seq: int) -> float:
        line = next(iter(self._ledger.sink.read(seq, seq)))
        return _epoch(json.loads(line)["ts"])

    def _rows(self, first: int, last: int) -> list[_Row]:
        rows: list[_Row] = []
        for line in self._ledger.sink.read(first, last):
            row = _row_of(json.loads(line))
            if row is not None:
                rows.append(row)
        return rows


def _connect(path: Path) -> sqlite3.Connection:
    """Open the index, creating it ``0600`` if missing and never through a link."""
    old = os.umask(0o077)
    try:
        fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, layout.FILE_MODE)
    except OSError as exc:
        raise AgentgovernError(
            "store_unwritable",
            what=f"The dedup index {path} cannot be used ({exc.strerror or 'create failed'}).",
            now="Nothing was recorded.",
            next_step="Fix the index directory in the store, or delete the file; it is rebuilt on start.",
        ) from exc
    finally:
        os.umask(old)
    os.close(fd)
    con = sqlite3.connect(path, timeout=30)
    try:
        con.executescript(_SCHEMA)
        con.execute("SELECT count(*) FROM dedup").fetchone()
    except sqlite3.DatabaseError:
        con.close()
        raise
    return con


def _remove(path: Path) -> None:
    for suffix in ("", "-journal", "-wal", "-shm"):
        with contextlib.suppress(FileNotFoundError):
            path.with_name(path.name + suffix).unlink()


def open_intake(
    store: Path,
    config: Config,
    ledger: Ledger,
    *,
    guard: TimeGuard,
    fallback_types: Collection[str] = (),
) -> Intake:
    """Open the intake of ``store`` as ``config`` says (``[ledger] dedup_window_seconds``)."""
    return Intake.open(
        ledger,
        layout.ensure_dir(store, "index"),
        guard=guard,
        window_seconds=config.ledger.dedup_window_seconds,
        fallback_types=fallback_types,
    )
