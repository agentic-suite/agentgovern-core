"""Idempotent intake keys (design/ledger.md §10, WBS 1.19, IN-8).

A frame redelivered with the same key ``(session_id, span_id, step_type)`` appends nothing and returns the
original record's ``seq`` and ``hash``. ``Intake`` wraps the one ``Ledger`` writer; the ledger itself is
unchanged.

**Where the state lives.** The key is written into the record's payload as ``intake``, so the chain is the
source of truth. ``index/dedup.sqlite`` is a derived cache (PRD 14 §10a, safe to delete) holding
``key -> (seq, hash, ts)`` for the window only. At every open the window is read back from the ledger and
the index is replaced unless its rows are exactly what the records say, so a missing, tampered or stale row
never decides anything. The first record of a key wins. "Survives restart" never depends on the file.

**Redaction (design §3.3).** The key is formed from the caller's raw fields, but the ledger stores them
redacted. When redaction would change them, ``intake`` also carries ``ref``, an HMAC of the raw fields under
the store-local key (:func:`local_key`), and the key is ``ref``: it is the same after a rebuild, distinct
ids stay distinct, and no raw id reaches the ledger or the index. The fallback's ``content_digest`` is an
HMAC under the same key. A plain digest of an unredacted value is never stored.

**A caller's own ``intake`` field** is kept, nested as ``intake.caller``.

**Bounded.** Rows older than ``dedup_window_seconds`` are deleted on every append and are never rebuilt, so
the index holds at most the keys of one window.

**Fallback (Q15).** A frame with no ``span_id`` is keyed ``(session_id, step_type, content_digest, 1 s
bucket)``, only for event types the caller lists in ``fallback_types`` (a caller set in this milestone, not
a registry flag); any other type without a ``span_id`` is refused. The bucket is the whole second, so
identical frames either side of a second boundary both append. Age is read from the wall clock, so a
forward jump larger than the window drops every key early.

Only :meth:`Intake.append` writes keyed records; a keyed record appended straight to the ledger while an
``Intake`` is open is picked up at the next open. The writer is single-threaded, as is the check-then-append
here: both run under the writer's one-owner rule (design §5).
"""

from __future__ import annotations

import contextlib
import hmac
import json
import os
import secrets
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
from agentgovern.record.ledger.writer import Ledger

INDEX_NAME = "dedup.sqlite"
#: The store-local secret, in ``secrets/``, that keys digests of unredacted values.
LOCAL_KEY_NAME = "local-digest.key"
_KEY_BYTES = 32
#: Used for a ledger that is not in a store (embedding, tests): it dies with the process.
_PROCESS_KEY = secrets.token_bytes(_KEY_BYTES)
#: Records read per step when a rebuild scans back through the window.
_CHUNK = 1000
_SCHEMA = """
CREATE TABLE IF NOT EXISTS dedup (key TEXT PRIMARY KEY, seq INTEGER NOT NULL, hash TEXT NOT NULL,
                                  ts REAL NOT NULL);
CREATE INDEX IF NOT EXISTS dedup_ts ON dedup(ts);
"""
_Row = tuple[str, int, str, float]


def local_key(ledger: Ledger) -> tuple[bytes, bool]:
    """``(key, persistent)`` for keyed digests of values the ledger only stores redacted.

    For a ledger in a store (its directory is ``<store>/ledger``) the key is 32 random bytes in
    ``<store>/secrets/local-digest.key``, ``0600``, created on first use and never put in the ledger.
    A damaged key is replaced. Any other ledger gets a key that lasts this process only.
    """
    ledger_dir = ledger._lock.path.parent  # the writer exposes no public directory
    if ledger_dir.name != "ledger":
        return _PROCESS_KEY, False
    path = layout.ensure_dir(ledger_dir.parent, "secrets") / LOCAL_KEY_NAME
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as handle:
            key = handle.read()
    except FileNotFoundError:
        key = b""
    except OSError as exc:
        raise AgentgovernError(
            "store_unwritable",
            what=f"The local digest key {path} cannot be used ({exc.strerror or 'open failed'}).",
            now="Nothing was recorded.",
            next_step="Fix or delete the file; a new key is made on the next use.",
        ) from exc
    if len(key) != _KEY_BYTES:
        key = secrets.token_bytes(_KEY_BYTES)
        layout.write_file_atomic(path, key)  # the ledger lock makes this the only writer
    return key, True


def keyed_digest(key: bytes, obj: Any) -> str:  # noqa: ANN401 - any JSON-like value
    """``"hmac-sha256:" + hex`` of the canonical bytes of ``obj`` under ``key``."""
    return "hmac-sha256:" + hmac.new(key, canonical.canonical_bytes(obj), "sha256").hexdigest()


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


def _ref_key(ref: str) -> str:
    return canonical.canonical_bytes(["r", ref]).decode()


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
    ref = intake.get("ref")
    if isinstance(ref, str):  # the stored fields are redacted; the ref is the key
        key = _ref_key(ref)
    elif isinstance(span, str):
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
        key, intake = self._key_parts(type, payload, session_id, step_type, span_id)
        cutoff = self._guard.now().timestamp() - self.window_seconds
        with self._con:
            self._con.execute("DELETE FROM dedup WHERE ts <= ?", (cutoff,))
        found = self._con.execute("SELECT seq, hash FROM dedup WHERE key = ?", (key,)).fetchone()
        if found is not None:
            return IntakeResult(found[0], found[1], True)
        env = self._ledger.append(type, {**payload, "intake": intake}, ctx=ctx)
        with self._con:
            self._con.execute(
                "INSERT OR REPLACE INTO dedup(key, seq, hash, ts) VALUES (?, ?, ?, ?)",
                (key, env.seq, env.hash, _epoch(env.ts)),
            )
        return IntakeResult(env.seq, env.hash, False)

    def lookup(self, *, session_id: str, span_id: str, step_type: str) -> IntakeResult | None:
        """The record that holds this key inside the window, or ``None``. Appends nothing."""
        key, _ = self._key_parts("", {}, session_id, step_type, span_id)
        cutoff = self._guard.now().timestamp() - self.window_seconds
        found = self._con.execute(
            "SELECT seq, hash FROM dedup WHERE key = ? AND ts > ?", (key, cutoff)
        ).fetchone()
        return None if found is None else IntakeResult(found[0], found[1], True)

    def _key_parts(
        self, type: str, payload: Mapping[str, Any], session_id: str, step_type: str, span_id: str | None
    ) -> tuple[str, dict[str, Any]]:
        """The index key and the ``intake`` object to store."""
        for name, value in (("session_id", session_id), ("step_type", step_type)):
            if not isinstance(value, str) or not value:
                raise ValueError(f"{name} must be a non-empty string")
        intake: dict[str, Any] = {"session_id": session_id, "span_id": span_id, "step_type": step_type}
        if span_id is not None:
            if not isinstance(span_id, str) or not span_id:
                raise ValueError("span_id must be a non-empty string or absent")
            key = _primary_key(session_id, span_id, step_type)
        else:
            if type not in self._fallback_types:
                raise ValueError(
                    f"span_id is required: event type {type!r} has not opted in "
                    "to the content-and-time fallback"
                )
            digest = keyed_digest(local_key(self._ledger)[0], dict(payload))
            bucket = int(self._guard.now().timestamp())
            intake.update(content_digest=digest, bucket=bucket)
            key = _fallback_key(session_id, step_type, digest, bucket)
        if self._ledger._redactor.value(intake).value != intake:  # it will not be stored as given
            intake["ref"] = keyed_digest(local_key(self._ledger)[0], ["intake-ref", key])
            key = _ref_key(intake["ref"])
        if "intake" in payload:
            intake["caller"] = payload["intake"]
        return key, intake

    # ------------------------------------------------------------------ index agrees with the chain

    def _sync_with_ledger(self) -> None:
        """Replace the index unless its rows are exactly what the ledger's window says."""
        tip = self._ledger.tip
        expected = {} if tip is None else self._window_rows(tip.seq)
        held = {row[0]: tuple(row) for row in self._con.execute("SELECT key, seq, hash, ts FROM dedup")}
        if held != expected:
            with self._con:
                self._con.execute("DELETE FROM dedup")
                self._con.executemany("INSERT INTO dedup VALUES (?, ?, ?, ?)", expected.values())

    def _window_rows(self, tip_seq: int) -> dict[str, _Row]:
        """Scan the ledger backward, a chunk at a time, until a record falls outside the window."""
        cutoff = self._guard.now().timestamp() - self.window_seconds
        found: dict[str, _Row] = {}
        hi = tip_seq
        while hi >= 0:
            lo = max(0, hi - _CHUNK + 1)
            # newest first, so an earlier record replaces a later one: the first record of a key wins
            for row in reversed(self._rows(lo, hi)):
                if row[3] > cutoff:
                    found[row[0]] = row
            if self._first_ts(lo) <= cutoff:
                break
            hi = lo - 1
        return found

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
    old = layout.hold_umask(0o077)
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
        layout.release_umask(old)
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
