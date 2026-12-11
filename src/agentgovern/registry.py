"""Agent registry and session model (``agentgovern.agent.v1``, design/base.md §5, WBS 0.8).

Agent ids (D-59): an explicit name always wins; otherwise
``"<harness>:" + sha256(canonical_bytes([harness, realpath(project), realpath(executable)]))[:16]``.
Since agent ids persist in every ledger, this encoding is tier 0 once 0.1.0 ships.

The registry is SQLite (stdlib, WAL) at ``<store>/registry/registry.db``, mode 0600. Store
internals are tier 3: only this module reads or writes the file. ``AgentRegistry.get_or_create``
is the only creation path, so two intake paths that see one agent produce one entry.

Session model (IN-9a): there is one session type, the :class:`~agentgovern.context.RunContext`.
Approvals, credential sessions and stops take ``session_id`` and ``run_id`` from the RunContext
and from nowhere else; :func:`new_run_context` is how a RunContext is made.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import shlex
import sqlite3
import stat
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, field_validator

from agentgovern import layout
from agentgovern._model import Model
from agentgovern.canonical import canonical_bytes, digest
from agentgovern.clock import Clock, SystemClock
from agentgovern.context import Harness, HarnessName, RandomSource, RunContext, new_ulid
from agentgovern.errors import AgentgovernError
from agentgovern.layout import FILE_MODE, ensure_dir, ensure_store, store_subpath

__all__ = [
    "AgentEntry",
    "AgentRegistry",
    "agent_id_for",
    "derive_agent_id",
    "lookup",
    "new_run_context",
    "registry_db",
]

AGENT_ID_PATTERN = r"^[a-zA-Z0-9_.:-]{1,128}$"
_AGENT_ID = re.compile(AGENT_ID_PATTERN, re.ASCII)
_CLASS = re.compile(r"^[a-zA-Z0-9_.-]{1,64}$", re.ASCII)

AgentStatus = Literal["probation", "classified", "retired"]
#: How long :func:`lookup` waits for a locked database: well inside the 50 ms decide
#: budget, so a locked registry is ``session_store_unavailable``, not a timeout (design/decide.md §8).
LOOKUP_TIMEOUT_S = 0.02
#: How long :class:`AgentRegistry` waits for a locked database by default. Every caller is on a
#: latency-bound path: the daemon's one intake worker reads and writes run records for each hook frame
#: (a hook waits 100 ms by default), library mode opens a registry, and the decision path creates a
#: missing one. A registry held locked longer fails ``store_unwritable`` and the frame is denied; it never
#: stalls the worker. Its writes take milliseconds, so ordinary contention stays inside the bound.
BUSY_TIMEOUT_S = 0.05


def _invalid(what: str) -> AgentgovernError:
    return AgentgovernError(
        "identifier_invalid",
        what=what,
        now="Nothing was changed",
        next_step="Use 1 to 128 characters from letters, digits and _ . : -",
    )


def derive_agent_id(harness: str, project: str | os.PathLike[str], executable: str | os.PathLike[str]) -> str:
    """Deterministic agent id (D-59). Paths are resolved with ``realpath`` first."""
    payload = [harness, os.path.realpath(project), os.path.realpath(executable)]
    return f"{harness}:{hashlib.sha256(canonical_bytes(payload)).hexdigest()[:16]}"


def agent_id_for(
    explicit_name: str | None,
    harness: str,
    project: str | os.PathLike[str],
    executable: str | os.PathLike[str],
) -> str:
    """An explicit name wins (validated); otherwise the derived id."""
    if explicit_name is None:
        return derive_agent_id(harness, project, executable)
    if not _AGENT_ID.fullmatch(explicit_name):
        raise _invalid("The agent name is not a valid identifier")
    return explicit_name


class AgentEntry(Model):
    """One registry entry, PRD 14 §1a. ``runs`` and ``credential_sessions`` stay empty in 0.1.0."""

    SCHEMA_ID = "agentgovern.agent.v1"

    agent_id: str = Field(pattern=AGENT_ID_PATTERN)
    agent_class: str | None = None
    status: AgentStatus = "probation"
    first_seen: datetime
    last_seen: datetime
    runs: list[dict[str, Any]] = Field(default_factory=list)
    credential_sessions: list[dict[str, Any]] = Field(default_factory=list)
    #: Under ``metadata-only`` only a ``sha256:`` digest of the identity reference is kept.
    identity: str | None = None

    @field_validator("first_seen", "last_seen")
    @classmethod
    def _aware_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("an aware datetime is required")
        return value.astimezone(UTC)

    @classmethod
    def with_identity(cls, agent_id: str, now: datetime, identity: Any) -> AgentEntry:  # noqa: ANN401
        """Build an entry whose identity reference is stored as a digest only."""
        return cls(agent_id=agent_id, first_seen=now, last_seen=now, identity=digest(identity))


_SCHEMA = "CREATE TABLE IF NOT EXISTS agents (agent_id TEXT PRIMARY KEY, doc TEXT NOT NULL) WITHOUT ROWID"
# Run records (session map, IN-9a, intake design §10). ``seq`` keeps insertion order within a session.
_RUNS_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS runs (seq INTEGER PRIMARY KEY, run_id TEXT NOT NULL UNIQUE, "
    "session_id TEXT NOT NULL, open INTEGER NOT NULL, doc TEXT NOT NULL)"
)
_RUNS_INDEX = "CREATE INDEX IF NOT EXISTS runs_session ON runs (session_id)"


_SIDECARS = ("-wal", "-shm")


def _create_db_file(path: Path) -> None:
    """Create the db 0600 if missing (never through a link) and verify it and its -wal/-shm files."""
    try:
        fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, FILE_MODE)
    except OSError as exc:
        raise _unwritable(path, exc.strerror or "create failed") from exc
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise _unwritable(path, "it is not a regular file")
        if stat.S_IMODE(os.fstat(fd).st_mode) != FILE_MODE:
            raise _loose(path, stat.S_IMODE(os.fstat(fd).st_mode))
    finally:
        os.close(fd)
    _check_sidecars(path)


def _check_sidecars(path: Path) -> None:
    for suffix in _SIDECARS:
        side = path.with_name(path.name + suffix)
        try:
            info = side.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode):
            raise _unwritable(side, "it is a link or not a regular file")
        if stat.S_IMODE(info.st_mode) != FILE_MODE:
            raise _loose(side, stat.S_IMODE(info.st_mode))


def _loose(path: Path, mode: int) -> AgentgovernError:
    return AgentgovernError(
        "store_mode_loose",
        what=f"{path} has mode {mode:o}, not {FILE_MODE:o}",
        now="The registry was not opened and nothing was changed",
        next_step=f"Run chmod {FILE_MODE:o} {shlex.quote(str(path))} and try again",
    )


def _unwritable(path: Path, why: str) -> AgentgovernError:
    return AgentgovernError(
        "store_unwritable",
        what=f"The registry at {path} cannot be used ({why})",
        now="Nothing was changed",
        next_step="Check the store with `agentgovern doctor`",
    )


def registry_db(store: Path) -> Path:
    """Where the registry database of ``store`` lives. Pure: touches no file."""
    return store_subpath(store, "registry") / "registry.db"


def _decode_entry(path: Path, text: str) -> AgentEntry:
    try:
        entry = AgentEntry.model_validate_json(text)
    except ValueError as exc:
        raise _unwritable(path, "a stored entry is not valid") from exc
    assert isinstance(entry, AgentEntry)  # noqa: S101 - narrows model_validate's Any
    return entry


def lookup(store: Path, agent_id: str, *, timeout: float = LOOKUP_TIMEOUT_S) -> AgentEntry | None:
    """One entry for the decision path (design/decide.md §6.4): read only, never waits long.

    Unlike :meth:`AgentRegistry.get` it creates, initializes and locks nothing: no store or table is
    made, no write lock is taken, and a registry removed or replaced is not silently rebuilt. A
    missing, linked, loose, locked, corrupt or foreign database raises within ``timeout`` seconds.
    """
    path = registry_db(store)
    try:
        info = path.lstat()
    except OSError as exc:
        raise _unwritable(path, exc.strerror or "it cannot be read") from exc
    if not stat.S_ISREG(info.st_mode):
        raise _unwritable(path, "it is a link or not a regular file")
    if stat.S_IMODE(info.st_mode) != FILE_MODE:
        raise _loose(path, stat.S_IMODE(info.st_mode))
    _check_sidecars(path)
    uri = f"{path.absolute().as_uri()}?mode=rw"  # no "c": SQLite never creates it here
    try:
        con = sqlite3.connect(uri, uri=True, timeout=timeout, isolation_level=None)
        try:
            row = con.execute("SELECT doc FROM agents WHERE agent_id = ?", (agent_id,)).fetchone()
        finally:
            con.close()
    except sqlite3.Error as exc:
        raise _unwritable(path, exc.__class__.__name__) from exc
    return None if row is None else _decode_entry(path, row[0])


class AgentRegistry:
    """SQLite-backed agent registry. Each call opens its own connection, so it is thread safe.

    ``timeout`` is how long a call waits for a locked database before it fails ``store_unwritable``:
    :data:`BUSY_TIMEOUT_S` unless a caller off the hook and decide paths chooses to wait longer.
    """

    def __init__(
        self, store_path: Path, clock: Clock | None = None, *, timeout: float = BUSY_TIMEOUT_S
    ) -> None:
        self._clock: Clock = clock if clock is not None else SystemClock()
        self._timeout = timeout
        ensure_store(store_path)
        ensure_dir(store_path, "registry")
        self._path = registry_db(store_path)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        """Open the db read-write only (SQLite never creates it), after the file checks."""
        old = layout.hold_umask(0o077)
        try:
            _create_db_file(self._path)
        finally:
            layout.release_umask(old)
        uri = f"{self._path.absolute().as_uri()}?mode=rw"
        return sqlite3.connect(uri, uri=True, timeout=self._timeout, isolation_level=None)

    def _init_db(self) -> None:
        try:
            con = self._connect()
            try:
                con.execute("PRAGMA journal_mode=WAL").fetchone()  # persistent, cannot run in a tx
                con.execute(_SCHEMA)
                con.execute(_RUNS_SCHEMA)
                con.execute(_RUNS_INDEX)
            finally:
                con.close()
            _check_sidecars(self._path)
        except sqlite3.Error as exc:
            raise _unwritable(self._path, exc.__class__.__name__) from exc

    @contextlib.contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        con: sqlite3.Connection | None = None
        try:
            con = self._connect()
            con.execute("BEGIN IMMEDIATE")
            _check_sidecars(self._path)
            try:
                yield con
            except BaseException:
                con.execute("ROLLBACK")
                raise
            con.execute("COMMIT")
        except sqlite3.Error as exc:
            raise _unwritable(self._path, exc.__class__.__name__) from exc
        finally:
            if con is not None:
                con.close()

    def _decode(self, text: str) -> AgentEntry:
        return _decode_entry(self._path, text)

    @staticmethod
    def _store(con: sqlite3.Connection, entry: AgentEntry) -> None:
        con.execute(
            "INSERT OR REPLACE INTO agents (agent_id, doc) VALUES (?, ?)",
            (entry.agent_id, entry.model_dump_json()),
        )

    def _require(self, con: sqlite3.Connection, agent_id: str) -> AgentEntry:
        row = con.execute("SELECT doc FROM agents WHERE agent_id = ?", (agent_id,)).fetchone()
        if row is None:
            raise _invalid(f"No agent named {agent_id!r} is registered")
        return self._decode(row[0])

    def get_or_create(self, agent_id: str, *, harness: str, now: datetime | None = None) -> AgentEntry:
        """The only creation path. Creates a probation entry or moves ``last_seen`` forward."""
        if not _AGENT_ID.fullmatch(agent_id):
            raise _invalid("The agent id is not a valid identifier")
        try:
            HarnessName(harness)  # unknown harness names fail here, before anything is written
        except ValueError:
            raise AgentgovernError(
                "unknown_harness",
                what=f"The harness {harness!r} is not known",
                now="Nothing was changed",
                next_step="Use one of: " + ", ".join(h.value for h in HarnessName),
            ) from None
        if now is not None and (now.tzinfo is None or now.utcoffset() is None):
            raise ValueError("naive datetime rejected: an aware datetime is required")
        seen = (now if now is not None else self._clock.now()).astimezone(UTC)
        with self._tx() as con:
            fresh = AgentEntry(agent_id=agent_id, first_seen=seen, last_seen=seen)
            cur = con.execute(
                "INSERT OR IGNORE INTO agents (agent_id, doc) VALUES (?, ?)",
                (agent_id, fresh.model_dump_json()),
            )
            if cur.rowcount == 1:
                return fresh
            current = self._require(con, agent_id)
            if seen <= current.last_seen:  # last_seen never moves backward
                return current
            updated = current.model_copy(update={"last_seen": seen})
            self._store(con, updated)
            return updated

    def get(self, agent_id: str) -> AgentEntry | None:
        with self._tx() as con:
            row = con.execute("SELECT doc FROM agents WHERE agent_id = ?", (agent_id,)).fetchone()
        return None if row is None else self._decode(row[0])

    def list(self) -> list[AgentEntry]:
        with self._tx() as con:
            rows = con.execute("SELECT doc FROM agents ORDER BY agent_id").fetchall()
        return [self._decode(r[0]) for r in rows]

    def save_run(self, run_id: str, session_id: str, doc: str, *, is_open: bool) -> None:
        """Insert or update one run record (an opaque JSON document owned by ``intake.sessions``)."""
        with self._tx() as con:
            con.execute(
                "INSERT INTO runs (run_id, session_id, open, doc) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(run_id) DO UPDATE SET open = excluded.open, doc = excluded.doc",
                (run_id, session_id, int(is_open), doc),
            )

    def load_run(self, run_id: str) -> str | None:
        with self._tx() as con:
            row = con.execute("SELECT doc FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        return None if row is None else str(row[0])

    def load_session_runs(self, session_id: str) -> Sequence[str]:
        """Every run document of one session, oldest first."""
        with self._tx() as con:
            rows = con.execute("SELECT doc FROM runs WHERE session_id = ? ORDER BY seq", (session_id,))
            return [str(r[0]) for r in rows.fetchall()]

    def load_open_runs(self) -> Sequence[str]:
        with self._tx() as con:
            rows = con.execute("SELECT doc FROM runs WHERE open = 1 ORDER BY seq").fetchall()
        return [str(r[0]) for r in rows]

    def set_class(self, agent_id: str, agent_class: str) -> AgentEntry:
        """A human sets the class; a probation agent becomes ``classified``."""
        if not _CLASS.fullmatch(agent_class):
            raise _invalid("The agent class is not a valid identifier")
        with self._tx() as con:
            current = self._require(con, agent_id)
            status = current.status if current.status == "retired" else "classified"
            updated = current.model_copy(update={"agent_class": agent_class, "status": status})
            self._store(con, updated)
        return updated

    def retire(self, agent_id: str) -> AgentEntry:
        with self._tx() as con:
            updated = self._require(con, agent_id).model_copy(update={"status": "retired"})
            self._store(con, updated)
        return updated


def new_run_context(  # noqa: PLR0913 - one keyword per RunContext input
    *,
    agent_id: str,
    harness: str,
    project: str,
    harness_version: str | None = None,
    session_id: str | None = None,
    parent_run_id: str | None = None,
    labels: dict[str, str] | None = None,
    traceparent: str | None = None,
    now_ms: int | None = None,
    rng: RandomSource | None = None,
) -> RunContext:
    """Build the one session record. ``run_id`` is a new ULID (D-37).

    ``session_id`` is the harness's own id when given (never rewritten), else a generated ULID.
    ``parent_run_id`` links a subagent run to its parent. ``now_ms`` and ``rng`` make ids
    reproducible; by default the system clock and the OS CSPRNG are used.
    """
    if now_ms is None:
        now_ms = int(SystemClock().now().timestamp() * 1000)
    run_id = new_ulid(now_ms, rng)
    return RunContext(
        run_id=run_id,
        session_id=session_id if session_id is not None else new_ulid(now_ms, rng),
        agent_id=agent_id,
        parent_run_id=parent_run_id,
        harness=Harness(name=HarnessName(harness), version=harness_version),
        project=project,
        labels=labels if labels is not None else {},
        traceparent=traceparent,
    )
