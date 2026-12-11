"""The SQLite (WAL) sink (design/ledger.md §4.4; WBS 1.3, RE-3).

One file ``ledger.db``. Table ``records`` holds the same canonical line the JSON Lines sink stores,
without its newline, so the verifier reads identical bytes from either sink. Hash and chain are never
computed in SQL: SQLite supplies atomic multi-row commit and nothing more. The ``segments`` and
``checkpoints`` tables hold seals and checkpoints (``CheckpointStore`` methods at the end of the class,
design §8, WBS 1.6); a segment is a logical range of ``records``, so rotation writes only the seal.
"""

from __future__ import annotations

import contextlib
import os
import sqlite3
import stat
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Literal

from agentgovern import layout
from agentgovern.errors import AgentgovernError
from agentgovern.record.ledger.chain import parse_line
from agentgovern.record.ledger.checkpoint import as_blob, lenient_text, segment_paths
from agentgovern.record.ledger.envelope import STORE_FORMAT
from agentgovern.record.ledger.format import check_first_record, require_supported
from agentgovern.record.ledger.sink import (
    Capabilities,
    Fingerprint,
    RecoveryReport,
    Tip,
    register_sink,
)

DB_NAME = "ledger.db"
_SIDECARS = ("-wal", "-shm")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS records (seq INTEGER PRIMARY KEY, line BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS segments (id TEXT PRIMARY KEY, body BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS checkpoints (seq INTEGER PRIMARY KEY, body BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def _unwritable(path: Path, why: str) -> AgentgovernError:
    return AgentgovernError(
        "store_unwritable",
        what=f"The ledger database {path} cannot be used ({why}).",
        now="The ledger did not open and nothing was changed.",
        next_step="Pick a writable store with --home or AGENTGOVERN_HOME, or repair the file.",
    )


def _loose(path: Path, mode: int) -> AgentgovernError:
    return AgentgovernError(
        "store_mode_loose",
        what=f"{path} has mode {mode:o}, not {layout.FILE_MODE:o}.",
        now="The ledger was not opened and nothing was changed.",
        next_step=f"Run chmod {layout.FILE_MODE:o} on it and try again.",
    )


def _write_error(exc: sqlite3.Error, path: Path) -> AgentgovernError:
    full = getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL
    return AgentgovernError(
        "store_full" if full else "audit_sink_error",
        what=f"The ledger database {path.name} could not be written ({exc.__class__.__name__}).",
        now="Nothing was recorded by this write.",
        next_step="Free disk space or fix the store directory, then restart the writer.",
    )


def _create_db_file(path: Path) -> None:
    """Create the database 0600 if missing, never through a link."""
    old = layout.hold_umask(0o077)
    try:
        fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, layout.FILE_MODE)
    except OSError as exc:
        raise _unwritable(path, exc.strerror or "create failed") from exc
    finally:
        layout.release_umask(old)
    try:
        info = os.fstat(fd)
    finally:
        os.close(fd)
    if not stat.S_ISREG(info.st_mode):
        raise _unwritable(path, "it is not a regular file")
    if stat.S_IMODE(info.st_mode) != layout.FILE_MODE:
        raise _loose(path, stat.S_IMODE(info.st_mode))


def _check_sidecars(path: Path) -> None:
    """The ``-wal`` and ``-shm`` files hold record data too: same mode rule, never a link."""
    for suffix in _SIDECARS:
        side = path.with_name(path.name + suffix)
        try:
            info = side.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode):
            raise _unwritable(side, "it is a link or not a regular file")
        if stat.S_IMODE(info.st_mode) != layout.FILE_MODE:
            raise _loose(side, stat.S_IMODE(info.st_mode))


class SqliteSink:
    """Records in one WAL database; every append batch is one transaction."""

    capabilities = Capabilities(single_writer=True, atomic_issue=True, cluster_safe=False)

    def __init__(self) -> None:
        self._path: Path | None = None
        self._con: sqlite3.Connection | None = None

    # -- lifecycle ------------------------------------------------------------------------

    def open(self, ledger_dir: Path) -> None:
        if not ledger_dir.is_dir():
            layout.make_private_dir(ledger_dir)
        path = ledger_dir / DB_NAME
        if segment_paths(ledger_dir):
            raise AgentgovernError(
                "ledger_unsupported",
                what="The store holds JSON Lines segments (seg-*.jsonl), not a SQLite ledger.",
                now="The ledger did not start and nothing was changed.",
                next_step='Set [ledger] sink = "jsonl", or move the other ledger out of the store.',
            )
        _create_db_file(path)
        try:
            con = sqlite3.connect(
                f"{path.absolute().as_uri()}?mode=rw", uri=True, timeout=30, isolation_level=None
            )
            con.text_factory = lenient_text
            con.execute("PRAGMA journal_mode=WAL").fetchone()
            con.execute("PRAGMA synchronous=FULL")
            con.executescript(_SCHEMA)
            con.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('format', ?)", (str(STORE_FORMAT),))
            found = con.execute("SELECT value FROM meta WHERE key = 'format'").fetchone()[0]
        except sqlite3.Error as exc:
            raise _unwritable(path, exc.__class__.__name__) from exc
        _check_sidecars(path)
        try:
            require_supported(int(found) if found.isdigit() else found)
            first = con.execute("SELECT line FROM records WHERE seq = 0").fetchone()
            check_first_record(None if first is None else parse_line(as_blob(first[0])))
        except AgentgovernError:
            con.close()
            raise
        self._path, self._con = path, con

    def close(self) -> None:
        if self._con is not None:
            self._con.close()
        self._con = None

    def _db(self) -> sqlite3.Connection:
        if self._con is None:
            raise RuntimeError("the sink is not open")
        return self._con

    @contextlib.contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        """One write transaction: commit on success, roll back on any failure."""
        con = self._db()
        assert self._path is not None  # noqa: S101 - set together with the connection
        try:
            con.execute("BEGIN IMMEDIATE")
            try:
                _check_sidecars(self._path)
                yield con
            except BaseException:
                if con.in_transaction:  # SQLite already rolled back on some errors (disk full)
                    con.execute("ROLLBACK")
                raise
            con.execute("COMMIT")
        except sqlite3.Error as exc:
            raise _write_error(exc, self._path) from exc

    # -- reads ----------------------------------------------------------------------------

    def tip(self) -> Tip | None:
        row = self._db().execute("SELECT line FROM records ORDER BY seq DESC LIMIT 1").fetchone()
        if row is None:
            return None
        record = parse_line(as_blob(row[0]))
        if (
            record is None
            or not isinstance(record.get("seq"), int)
            or not isinstance(record.get("hash"), str)
        ):
            raise AgentgovernError(
                "chain_broken",
                what="The last stored line is not a ledger record.",
                now="The sink did not write.",
                next_step="Run agentgovern verify.",
            )
        return Tip(seq=record["seq"], hash=record["hash"])

    def recover(self) -> RecoveryReport:
        """WAL replay already restored the last committed transaction: there is no torn record (§5.4)."""
        self._db()
        return RecoveryReport()

    def read(self, first_seq: int = 0, last_seq: int | None = None) -> Iterator[bytes]:
        con = self._db()
        if last_seq is None:
            rows = con.execute("SELECT line FROM records WHERE seq >= ? ORDER BY seq", (first_seq,))
        else:
            rows = con.execute(
                "SELECT line FROM records WHERE seq BETWEEN ? AND ? ORDER BY seq", (first_seq, last_seq)
            )
        for (line,) in rows:
            yield as_blob(line)

    def fingerprint(self) -> Fingerprint:
        count, size = (
            self._db().execute("SELECT COUNT(*), COALESCE(SUM(LENGTH(line)), 0) FROM records").fetchone()
        )
        return Fingerprint(records=count, size=size)

    # -- writes ---------------------------------------------------------------------------

    def append(self, lines: Sequence[bytes], *, sync: bool) -> None:
        """One transaction per batch; ``synchronous=FULL`` always applies, so ``sync`` changes nothing."""
        if not lines:
            self._db()
            return
        with self._tx() as con:
            nxt = con.execute("SELECT COALESCE(MAX(seq) + 1, 0) FROM records").fetchone()[0]
            con.executemany(
                "INSERT INTO records(seq, line) VALUES (?, ?)",
                [(nxt + i, line.rstrip(b"\n")) for i, line in enumerate(lines)],
            )

    def replace_line(self, seq: int, line: bytes) -> None:
        """Tombstoning: an ``UPDATE`` of the line inside one transaction."""
        with self._tx() as con:
            changed = con.execute(
                "UPDATE records SET line = ? WHERE seq = ?", (line.rstrip(b"\n"), seq)
            ).rowcount
            if changed == 0:
                raise IndexError(f"no record at seq {seq}")

    # -- checkpoints, seals, rotation, tripwire (CheckpointStore, design §8) ------------------

    def tripwire(self) -> object:
        """``PRAGMA data_version`` (changes when another connection commits) and the file stamps.

        The stamps catch an edit made to ``ledger.db`` or its ``-wal`` file behind SQLite's back; ``ctime``
        cannot be set back. A monitoring aid, not a security boundary (§8.4).
        """
        assert self._path is not None  # noqa: S101 - set together with the connection
        version = self._db().execute("PRAGMA data_version").fetchone()[0]
        stamps: list[tuple[int, int, int, int]] = []
        for suffix in ("", *_SIDECARS[:1]):
            try:
                info = self._path.with_name(self._path.name + suffix).stat()
            except FileNotFoundError:
                stamps.append((0, 0, 0, 0))
            else:
                stamps.append((info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino))
        return (version, tuple(stamps))

    def last_line(self) -> bytes | None:
        row = self._db().execute("SELECT line FROM records ORDER BY seq DESC LIMIT 1").fetchone()
        return None if row is None else as_blob(row[0])

    def put_checkpoint(self, seq: int, body: bytes) -> bytes | None:
        return self._put_once("checkpoints", "seq", seq, body)

    def put_seal(self, ident: str, body: bytes) -> bytes | None:
        return self._put_once("segments", "id", ident, body)

    def _put_once(self, table: str, key: str, value: int | str, body: bytes) -> bytes | None:
        """Write-once: the body already stored is returned, never replaced."""
        with self._tx() as con:
            row = con.execute(f"SELECT body FROM {table} WHERE {key} = ?", (value,)).fetchone()  # noqa: S608
            if row is not None:
                return as_blob(row[0])
            con.execute(f"INSERT INTO {table}({key}, body) VALUES (?, ?)", (value, body))  # noqa: S608
        return None

    def discard_torn(self, kind: Literal["checkpoint", "segment"], key: int | str) -> bool:
        """Rows are written in one transaction and are never torn: a bad body is damage and stays."""
        return False

    def checkpoint_bodies(self) -> list[tuple[int, bytes]]:
        rows = self._db().execute("SELECT seq, body FROM checkpoints ORDER BY seq")
        return [(int(seq), as_blob(body)) for seq, body in rows]

    def seal_bodies(self) -> list[tuple[str, bytes]]:
        rows = self._db().execute("SELECT id, body FROM segments ORDER BY id")
        return [(str(ident), as_blob(body)) for ident, body in rows]

    def segment_files(self) -> list[tuple[str, int]]:
        return []  # segments are logical ranges of ``records``

    def active_bytes(self, first_seq: int) -> int:
        row = (
            self._db()
            .execute("SELECT COALESCE(SUM(LENGTH(line)), 0) FROM records WHERE seq >= ?", (first_seq,))
            .fetchone()
        )
        return int(row[0])

    def rotate(self, ident: str) -> None:
        """Nothing to do: the next segment begins at the next ``seq``."""
        self._db()


register_sink("sqlite", SqliteSink)
