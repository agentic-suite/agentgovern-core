"""The SQLite approval store (6.5, AP-1, AP-8; design/approve.md §8.2 to §8.4).

One file, ``<store>/approvals/approvals.db``, created ``0600`` in a ``0700`` directory, WAL,
``synchronous=FULL``, sidecars checked, never through a link (the checks of ``registry.py`` and the ledger
sink). Every call opens its own connection and every write is one ``BEGIN IMMEDIATE`` transaction, so a
method returns only after its change is durable (durable commit before ack) and the driver is safe from
many threads of one process. Store internals are not a published format (PRD 16 §3).

Tables: ``requests`` (one row per request: the ``agentgovern.approval.v1`` document and indexed columns
for lookup and for the timers, whose absolute instants are persisted and recomputed from on start),
``claims``, ``answers`` (the prepared answers of the ledger transaction), ``outbox`` (events a deny-direction
change queued for the ledger), ``buckets`` and ``flood_trips`` (flood control state, §16.2, persisted as
absolute instants so a restart gives a flooder no fresh burst) and ``meta``. Rows hold redacted content
and hashes only: a claim secret is never a column, and ``secret_hash = HMAC-SHA256(claims.key, secret)``
(Q21).

``append_event`` writes to the ledger and returns its seq: there is no event table here (Q17). The ledger
allows one open transaction and one writer thread, so every use of it goes under :attr:`commit_lock`.
"""

from __future__ import annotations

import contextlib
import hmac
import json
import os
import secrets
import sqlite3
import stat
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from agentgovern import layout
from agentgovern.approve import lifecycle
from agentgovern.approve.contract import (
    Answer,
    ApprovalRecord,
    Quorum,
    Request,
    Resolution,
    State,
    Trust,
    compute_trust,
    resolution_for,
)
from agentgovern.approve.store import (
    Admit,
    Bucket,
    Claim,
    ClaimResult,
    Created,
    Due,
    Event,
    PrepareRefusedError,
    StoreDriver,
    Trip,
)
from agentgovern.canonical import canonical_bytes
from agentgovern.errors import AgentgovernError
from agentgovern.record.ledger import recovery

if TYPE_CHECKING:
    from agentgovern.clock import TimeGuard
    from agentgovern.record.ledger.transaction import Key
    from agentgovern.record.ledger.writer import Ledger

__all__ = ["CLAIMS_KEY_NAME", "DB_NAME", "SQLITE", "SqliteApprovalStore"]

DB_NAME = "approvals.db"
#: The store-local HMAC key for claim secrets, in ``secrets/`` (PRD 14 §10a), ``0600``, made on first use.
CLAIMS_KEY_NAME = "claims.key"
_KEY_BYTES = 32
_SECRET_BYTES = 16
_SCHEMA_VERSION = "1"
_SIDECARS = ("-wal", "-shm")
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
#: Compared against when a claim id does not exist, so timing does not tell whether it does (§12.1).
_DUMMY_HASH: Final = b"\x00" * 32

_SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
    request_id TEXT PRIMARY KEY,
    action_identity TEXT NOT NULL,
    session_id TEXT NOT NULL,
    state TEXT NOT NULL,
    class TEXT NOT NULL,
    tier INTEGER NOT NULL,
    created_us INTEGER NOT NULL,
    expires_us INTEGER NOT NULL,
    warn_us INTEGER,
    escalate_us INTEGER,
    warn_fired_us INTEGER,
    escalate_fired_us INTEGER,
    consumed_us INTEGER,
    tx_pending TEXT,
    decided_seq INTEGER,
    doc TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS requests_identity ON requests(action_identity, session_id);
CREATE INDEX IF NOT EXISTS requests_state ON requests(state, expires_us);
CREATE TRIGGER IF NOT EXISTS requests_expiry_immutable BEFORE UPDATE OF expires_us ON requests
WHEN NEW.expires_us IS NOT OLD.expires_us
BEGIN SELECT RAISE(ABORT, 'expires_at is immutable after creation'); END;
CREATE TABLE IF NOT EXISTS claims (
    claim_id TEXT PRIMARY KEY,
    secret_hash BLOB NOT NULL,
    request_id TEXT NOT NULL,
    channel TEXT NOT NULL,
    tier INTEGER NOT NULL,
    issued_us INTEGER NOT NULL,
    expires_us INTEGER NOT NULL,
    used_us INTEGER,
    revoked_us INTEGER
);
CREATE INDEX IF NOT EXISTS claims_request ON claims(request_id);
CREATE TABLE IF NOT EXISTS answers (
    tx_id TEXT PRIMARY KEY,
    request_id TEXT NOT NULL,
    key_type TEXT NOT NULL,
    key_id TEXT NOT NULL,
    answer TEXT NOT NULL,
    status TEXT NOT NULL,
    prepared_us INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS answers_status ON answers(status);
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id TEXT,
    event TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS buckets (
    key TEXT PRIMARY KEY,
    tokens_u INTEGER NOT NULL,
    updated_us INTEGER NOT NULL,
    trip_id TEXT,
    held_until_us INTEGER
);
CREATE TABLE IF NOT EXISTS flood_trips (
    trip_id TEXT PRIMARY KEY,
    request_id TEXT NOT NULL,
    started_us INTEGER NOT NULL,
    ends_us INTEGER NOT NULL,
    keys TEXT NOT NULL,
    denied INTEGER NOT NULL,
    identities TEXT NOT NULL,
    pairs TEXT NOT NULL,
    digest_claimed_us INTEGER
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

#: Q22 (a): the request's own life is the dedup window.
_DEDUP = (
    "SELECT doc FROM requests WHERE action_identity = ? AND session_id = ? AND expires_us > ? "
    "AND NOT (state = 'approved' AND consumed_us IS NOT NULL) "
    "ORDER BY created_us DESC, rowid DESC LIMIT 1"
)
_TIMERS = (
    "SELECT request_id, 'expire', expires_us FROM requests WHERE state = 'pending' AND expires_us <= :now "
    "UNION ALL SELECT request_id, 'warn', warn_us FROM requests WHERE state = 'pending' "
    "AND warn_us IS NOT NULL AND warn_fired_us IS NULL AND warn_us <= :now "
    "UNION ALL SELECT request_id, 'escalate', escalate_us FROM requests WHERE state = 'pending' "
    "AND escalate_us IS NOT NULL AND escalate_fired_us IS NULL AND escalate_us <= :now "
    "ORDER BY 3, 1, 2"
)
_NEXT_TIMER = (
    "SELECT MIN(at) FROM (SELECT expires_us AS at FROM requests WHERE state = 'pending' "
    "UNION ALL SELECT warn_us FROM requests WHERE state = 'pending' AND warn_fired_us IS NULL "
    "UNION ALL SELECT escalate_us FROM requests WHERE state = 'pending' AND escalate_fired_us IS NULL)"
)


def _us(moment: datetime) -> int:
    """Integer microseconds since the epoch: what every timer column holds."""
    return (moment.astimezone(UTC) - _EPOCH) // timedelta(microseconds=1)


def _from_us(value: int) -> datetime:
    return _EPOCH + timedelta(microseconds=value)


def _opt_us(text: str | None) -> int | None:
    return None if text is None else _us(datetime.fromisoformat(text))


def _unavailable(
    what: str, next_step: str = "Run `agentgovern doctor` to check the store"
) -> AgentgovernError:
    return AgentgovernError(
        "approval_store_unavailable",
        what=what,
        now="Nothing was changed, so every ask is denied until the store opens",
        next_step=next_step,
    )


def _loose(path: Path, mode: int) -> AgentgovernError:
    return AgentgovernError(
        "store_mode_loose",
        what=f"{path} has mode {mode:o}, not {layout.FILE_MODE:o}.",
        now="The approval store was not opened and nothing was changed.",
        next_step=f"Run chmod {layout.FILE_MODE:o} on it and try again.",
    )


def _create_db_file(path: Path) -> None:
    """Create the database ``0600`` if missing, never through a link; refuse any other mode."""
    old = layout.hold_umask(0o077)
    try:
        fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, layout.FILE_MODE)
    except OSError as exc:
        raise _unavailable(
            f"The approval database {path} cannot be used ({exc.strerror or 'open failed'})."
        ) from exc
    finally:
        layout.release_umask(old)
    try:
        info = os.fstat(fd)
    finally:
        os.close(fd)
    if not stat.S_ISREG(info.st_mode):
        raise _unavailable(f"The approval database {path} is not a regular file.")
    if stat.S_IMODE(info.st_mode) != layout.FILE_MODE:
        raise _loose(path, stat.S_IMODE(info.st_mode))


def _check_sidecars(path: Path) -> None:
    """The ``-wal`` and ``-shm`` files hold request data too: same mode rule, never a link."""
    for suffix in _SIDECARS:
        side = path.with_name(path.name + suffix)
        try:
            info = side.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode):
            raise _unavailable(f"{side} is a link or not a regular file.")
        if stat.S_IMODE(info.st_mode) != layout.FILE_MODE:
            raise _loose(side, stat.S_IMODE(info.st_mode))


def _load_claims_key(store: Path) -> bytes:
    """The claims HMAC key: 32 random bytes in ``secrets/claims.key``, ``0600``, made on first use.

    Like the local digest key, a missing key is created and a damaged one is replaced (the claims it
    protected can no longer verify, which is a deny). A key with a loose mode is refused.
    """
    path = layout.ensure_dir(store, "secrets") / CLAIMS_KEY_NAME
    for _ in range(3):
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        except FileNotFoundError:
            with contextlib.suppress(FileExistsError):  # another opener made it first: read theirs
                layout.create_file_atomic(path, secrets.token_bytes(_KEY_BYTES))
            continue
        except OSError as exc:
            raise _unavailable(
                f"The claims key {path} cannot be used ({exc.strerror or 'open failed'})."
            ) from exc
        with os.fdopen(fd, "rb") as handle:
            mode = stat.S_IMODE(os.fstat(handle.fileno()).st_mode)
            key = handle.read()
        if mode != layout.FILE_MODE:
            raise _loose(path, mode)
        if len(key) == _KEY_BYTES:
            return key
        layout.write_file_atomic(path, secrets.token_bytes(_KEY_BYTES))
    raise _unavailable(f"The claims key {path} could not be created.")


_TRIP_COLUMNS = "trip_id, request_id, started_us, ends_us, keys, denied, identities, pairs, digest_claimed_us"


def _trip_of(row: tuple[Any, ...]) -> Trip:
    return Trip(
        trip_id=row[0],
        request_id=row[1],
        started_us=row[2],
        ends_us=row[3],
        keys=tuple(json.loads(row[4])),
        denied=row[5],
        identities=tuple(json.loads(row[6])),
        pairs=json.loads(row[7]),
        digest_claimed=row[8] is not None,
    )


class _Buckets:
    """The bucket tables inside one create transaction (:class:`~agentgovern.approve.store.BucketTx`)."""

    def __init__(self, con: sqlite3.Connection, outbox: Callable[[sqlite3.Connection, Event], None]) -> None:
        self._con = con
        self._outbox = outbox

    def buckets(self, keys: Sequence[str]) -> dict[str, Bucket]:
        found: dict[str, Bucket] = {}
        for key in keys:
            row = self._con.execute(
                "SELECT key, tokens_u, updated_us, trip_id, held_until_us FROM buckets WHERE key = ?",
                (key,),
            ).fetchone()
            if row is not None:
                found[key] = Bucket(*row)
        return found

    def put_bucket(self, bucket: Bucket) -> None:
        self._con.execute(
            "INSERT INTO buckets(key, tokens_u, updated_us, trip_id, held_until_us) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET tokens_u = excluded.tokens_u, updated_us = excluded.updated_us, "
            "trip_id = excluded.trip_id, held_until_us = excluded.held_until_us",
            (bucket.key, bucket.tokens_u, bucket.updated_us, bucket.trip_id, bucket.held_until_us),
        )

    def open_trip(self, trip: Trip) -> None:
        self._con.execute(
            f"INSERT INTO flood_trips({_TRIP_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL)",  # noqa: S608
            (
                trip.trip_id,
                trip.request_id,
                trip.started_us,
                trip.ends_us,
                json.dumps(list(trip.keys)),
                trip.denied,
                json.dumps(list(trip.identities)),
                json.dumps(dict(trip.pairs)),
            ),
        )

    def get_trip(self, trip_id: str) -> Trip | None:
        row = self._con.execute(
            f"SELECT {_TRIP_COLUMNS} FROM flood_trips WHERE trip_id = ?",  # noqa: S608
            (trip_id,),
        ).fetchone()
        return None if row is None else _trip_of(row)

    def note_denied(
        self, trip_id: str, identity: str, pair: str, *, max_identities: int, max_pairs: int
    ) -> None:
        trip = self.get_trip(trip_id)
        if trip is None:
            return
        identities = list(trip.identities)
        if identity not in identities and len(identities) < max_identities:
            identities.append(identity)
        pairs = dict(trip.pairs)
        if pair in pairs or len(pairs) < max_pairs:
            pairs[pair] = pairs.get(pair, 0) + 1
        self._con.execute(
            "UPDATE flood_trips SET denied = ?, identities = ?, pairs = ? WHERE trip_id = ?",
            (trip.denied + 1, json.dumps(identities), json.dumps(pairs), trip_id),
        )

    def enqueue(self, event: Event) -> None:
        self._outbox(self._con, event)


class SqliteApprovalStore:
    """:class:`~agentgovern.approve.store.ApprovalStore` over one SQLite file. Declares ``single_writer``."""

    capabilities = frozenset({"single_writer"})

    def __init__(self, store_root: Path, ledger: Ledger, guard: TimeGuard) -> None:
        self.ledger = ledger
        self.commit_lock = threading.RLock()
        self._guard = guard
        self._closed = False
        layout.ensure_store(store_root)
        directory = layout.ensure_dir(store_root, "approvals")
        self._path = directory / DB_NAME
        self._key = _load_claims_key(store_root)
        _create_db_file(self._path)
        self._init_db()

    @classmethod
    def open(cls, store_root: Path, ledger: Ledger, guard: TimeGuard) -> SqliteApprovalStore:
        return cls(store_root, ledger, guard)

    # ------------------------------------------------------------------ connections

    def _connect(self) -> sqlite3.Connection:
        if self._closed:
            raise RuntimeError("the approval store is closed")
        _create_db_file(self._path)
        uri = f"{self._path.absolute().as_uri()}?mode=rw"
        con = sqlite3.connect(uri, uri=True, timeout=30, isolation_level=None)
        con.execute("PRAGMA synchronous=FULL")
        return con

    def _init_db(self) -> None:
        try:
            con = self._connect()
            try:
                con.execute("PRAGMA journal_mode=WAL").fetchone()  # persistent, cannot run in a tx
                con.executescript(_SCHEMA)
                con.execute(
                    "INSERT OR IGNORE INTO meta(key, value) "
                    "VALUES ('schema_version', ?), ('graph_version', ?)",
                    (_SCHEMA_VERSION, str(lifecycle.GRAPH_VERSION)),
                )
                versions = dict(con.execute("SELECT key, value FROM meta").fetchall())
            finally:
                con.close()
        except sqlite3.Error as exc:
            raise _unavailable(
                f"The approval database {self._path.name} cannot be opened ({exc.__class__.__name__})."
            ) from exc
        _check_sidecars(self._path)
        if versions.get("schema_version") != _SCHEMA_VERSION or versions.get("graph_version") != str(
            lifecycle.GRAPH_VERSION
        ):
            raise _unavailable(
                f"The approval database {self._path.name} was written by another version "
                f"(schema {versions.get('schema_version')}, graph {versions.get('graph_version')}).",
                "Use the version that wrote it, or start with a new store",
            )

    @contextlib.contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        """One write transaction: commit on success, roll back on any failure."""
        con = self._connect()
        try:
            con.execute("BEGIN IMMEDIATE")
            try:
                _check_sidecars(self._path)
                yield con
            except BaseException:
                if con.in_transaction:
                    con.execute("ROLLBACK")
                raise
            con.execute("COMMIT")
        except sqlite3.Error as exc:
            raise _unavailable(
                f"The approval database {self._path.name} could not be written ({exc.__class__.__name__})."
            ) from exc
        finally:
            con.close()

    @contextlib.contextmanager
    def _read(self) -> Iterator[sqlite3.Connection]:
        con = self._connect()
        try:
            yield con
        except sqlite3.Error as exc:
            raise _unavailable(
                f"The approval database {self._path.name} could not be read ({exc.__class__.__name__})."
            ) from exc
        finally:
            con.close()

    def close(self) -> None:
        self._closed = True

    # ------------------------------------------------------------------ time

    def now(self) -> datetime:
        """Effective now, kept up with the monotonic clock after a backward wall jump (§10.4). A guard that
        cannot persist its mark raises ``OSError``: the caller fails closed."""
        return self._guard.now_elapsed()

    def expiry_now(self) -> datetime:
        """Now for a check that can only expire or deny something: the in-memory mark when the file cannot
        be written (§10.4). Never used for anything that can allow."""
        try:
            return self._guard.now_elapsed()
        except OSError:
            mark = self._guard.high_water
            if mark is None:
                raise
            return mark

    # ------------------------------------------------------------------ records

    @staticmethod
    def _decode(doc: str) -> ApprovalRecord:
        record = ApprovalRecord.model_validate_json(doc)
        assert isinstance(record, ApprovalRecord)  # noqa: S101 - narrows model_validate_json's Any
        return record

    @staticmethod
    def _save(con: sqlite3.Connection, record: ApprovalRecord) -> None:
        """Write the document and the columns that move. ``expires_us`` is never part of an update."""
        con.execute(
            "UPDATE requests SET state = ?, tier = ?, consumed_us = ?, tx_pending = ?, doc = ? "
            "WHERE request_id = ?",
            (
                record.state.value,
                record.tier,
                _opt_us(record.consumed_at),
                record.tx_pending,
                record.model_dump_json(),
                record.request_id,
            ),
        )

    def _load(self, con: sqlite3.Connection, request_id: str) -> ApprovalRecord | None:
        row = con.execute("SELECT doc FROM requests WHERE request_id = ?", (request_id,)).fetchone()
        return None if row is None else self._decode(row[0])

    def read(self, request_id: str) -> ApprovalRecord | None:
        with self._read() as con:
            return self._load(con, request_id)

    def get(self, request_id: str) -> ApprovalRecord | None:
        record = self.read(request_id)
        if record is None or record.state is not State.PENDING:
            return record
        if self.expiry_now() < datetime.fromisoformat(record.expires_at):
            return record
        return lifecycle.expire_overdue(self, record)

    def list_pending(self) -> list[ApprovalRecord]:
        now = _us(self.expiry_now())
        with self._read() as con:
            rows = con.execute(
                "SELECT doc FROM requests WHERE state = 'pending' AND expires_us > ? "
                "ORDER BY created_us, rowid",
                (now,),
            ).fetchall()
        return [self._decode(row[0]) for row in rows]

    # ------------------------------------------------------------------ create

    def create_or_get_by_identity(
        self,
        req: Request,
        *,
        trust: Mapping[str, Trust] | None = None,
        quorum: Quorum | None = None,
        warn_at: str | None = None,
        escalate_at: str | None = None,
    ) -> ApprovalRecord:
        return self.create(req, trust=trust, quorum=quorum, warn_at=warn_at, escalate_at=escalate_at).record

    def create(  # noqa: PLR0913 - one keyword per setting of a new request
        self,
        req: Request,
        *,
        trust: Mapping[str, Trust] | None = None,
        quorum: Quorum | None = None,
        warn_at: str | None = None,
        escalate_at: str | None = None,
        admit: Admit | None = None,
    ) -> Created:
        """Look up and insert in one transaction, so two identical asks make one request (IN-63, Q22).

        ``admit`` (flood control) runs after the lookup missed and before the insert, in the same
        transaction: a denial is stored once as ``flood_denied`` with its resolution, never as ``pending``.
        """
        now = self.now()
        trust_map = dict(trust) if trust is not None else compute_trust(req)
        with self._tx() as con:
            hit = con.execute(_DEDUP, (req.action_identity, req.ctx.session_id, _us(now))).fetchone()
            if hit is not None:
                return Created(self._decode(hit[0]), False)
            fields = req.model_dump(exclude={"schema_"})
            for _ in range(8):  # 64 random bits: a clash is a retry, never an overwrite
                request_id = "req_" + secrets.token_hex(8)
                if (
                    con.execute("SELECT 1 FROM requests WHERE request_id = ?", (request_id,)).fetchone()
                    is None
                ):
                    break
            else:  # pragma: no cover - eight clashes in a row is not a thing that happens
                raise _unavailable("The approval store could not mint a request id.")
            tables = _Buckets(con, lambda c, e: self._enqueue(c, None, e))
            admission = admit(tables, req, request_id, now) if admit is not None else None
            flooded = admission is not None and not admission.admit
            record = ApprovalRecord(
                **fields,
                request_id=request_id,
                state=State.PENDING,
                tier=1,
                trust=trust_map,
                created_at=now.isoformat(),
                session_id=req.ctx.session_id,
                run_id=req.ctx.run_id,
                graph_version=lifecycle.GRAPH_VERSION,
                warn_at=None if flooded else warn_at,
                escalate_at=None if flooded else escalate_at,
                quorum=quorum,
            )
            if flooded:  # created pending and resolved in this one transaction (§7.1)
                stamp = now.isoformat()
                resolution = resolution_for(
                    "flood_denied",
                    request_id=request_id,
                    action_identity=record.action_identity,
                    decided_at=stamp,
                )
                record = self._revalidated(
                    record, {"state": State.FLOOD_DENIED, "resolution": resolution, "decided_at": stamp}
                )
            con.execute(
                "INSERT INTO requests(request_id, action_identity, session_id, state, class, tier, "
                "created_us, expires_us, warn_us, escalate_us, tx_pending, doc) "
                "VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?, ?, NULL, ?)",
                (
                    record.request_id,
                    record.action_identity,
                    record.session_id,
                    record.state.value,
                    record.class_,
                    _us(now),
                    _opt_us(record.expires_at),
                    _opt_us(record.warn_at),
                    _opt_us(record.escalate_at),
                    record.model_dump_json(),
                ),
            )
            return Created(record, True, admission)

    # ------------------------------------------------------------------ status

    def cas_status(  # noqa: PLR0913 - the CAS and what is written with it
        self,
        request_id: str,
        expect: str,
        new: str,
        *,
        resolution: Resolution | None = None,
        decided_at: str | None = None,
        event: Event | None = None,
    ) -> bool:
        wanted, target = State(expect), State(new)
        with self._tx() as con:
            record = self._load(con, request_id)
            if record is None or record.state is not wanted:
                return False
            update: dict[str, Any] = {"state": target}
            if resolution is not None:
                update["resolution"] = resolution
                update["decided_at"] = decided_at or resolution.decided_at
            self._save(con, self._revalidated(record, update))
            if event is not None:
                self._enqueue(con, request_id, event)
            return True

    @staticmethod
    def _revalidated(record: ApprovalRecord, update: dict[str, Any]) -> ApprovalRecord:
        """The record with ``update`` applied, run through the contract's validators again."""
        changed = ApprovalRecord.model_validate(
            {**record.model_dump(), **{k: _plain(v) for k, v in update.items()}}
        )
        assert isinstance(changed, ApprovalRecord)  # noqa: S101 - narrows model_validate's Any
        return changed

    def consume(self, request_id: str, action_identity: str) -> bool:
        now = self.now()  # a guard that cannot persist raises: never allow on time that cannot be trusted
        with self._tx() as con:
            record = self._load(con, request_id)
            if (
                record is None
                or record.state is not State.APPROVED
                or record.consumed_at is not None
                or record.action_identity != action_identity
                or now >= datetime.fromisoformat(record.expires_at)
            ):
                return False
            self._save(con, self._revalidated(record, {"consumed_at": now.isoformat()}))
            return True

    # ------------------------------------------------------------------ claims

    def _hash(self, secret: bytes) -> bytes:
        return hmac.new(self._key, secret, "sha256").digest()

    def issue_claim(self, request_id: str, channel: str, tier: int) -> Claim:
        if (
            not layout.is_safe_identifier(channel)
            or isinstance(tier, bool)
            or not isinstance(tier, int)
            or tier < 1
        ):
            raise ValueError("a claim needs a channel name and a ladder tier of 1 or more")
        now = self.now()
        secret = secrets.token_bytes(_SECRET_BYTES)
        with self._tx() as con:
            row = con.execute(
                "SELECT state, expires_us FROM requests WHERE request_id = ?", (request_id,)
            ).fetchone()
            if row is None or row[0] != "pending" or _us(now) >= row[1]:
                raise AgentgovernError(
                    "request_not_decisionable",
                    what="No claim can be issued for this approval request.",
                    now="No claim was issued.",
                    next_step="Raise a new approval request for the action.",
                )
            for _ in range(8):
                claim_id = "cl_" + secrets.token_hex(6)
                if con.execute("SELECT 1 FROM claims WHERE claim_id = ?", (claim_id,)).fetchone() is None:
                    break
            else:  # pragma: no cover
                raise _unavailable("The approval store could not mint a claim id.")
            con.execute(
                "INSERT INTO claims(claim_id, secret_hash, request_id, channel, tier, issued_us, expires_us) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (claim_id, self._hash(secret), request_id, channel, tier, _us(now), row[1]),
            )
        return Claim(
            claim_id=claim_id,
            request_id=request_id,
            channel=channel,
            tier=tier,
            issued_at=now.isoformat(),
            expires_at=_from_us(row[1]).isoformat(),
            secret=secret,
        )

    def _judge(self, con: sqlite3.Connection, claim_id: str, secret: bytes, now: datetime) -> ClaimResult:
        """Check one claim against its row. The hash is always computed and compared in constant time."""
        row = (
            con.execute(
                "SELECT secret_hash, request_id, channel, tier, expires_us, used_us, revoked_us "
                "FROM claims WHERE claim_id = ?",
                (claim_id,),
            ).fetchone()
            if isinstance(claim_id, str)
            else None
        )
        presented = self._hash(bytes(secret)) if isinstance(secret, bytes | bytearray) else _DUMMY_HASH
        stored = bytes(row[0]) if row is not None else _DUMMY_HASH
        same = hmac.compare_digest(presented, stored)
        if row is None:
            return ClaimResult("unknown")
        if not same:
            return ClaimResult("mismatch")
        scope = {"claim_id": claim_id, "request_id": row[1], "channel": row[2], "tier": row[3]}
        if row[5] is not None:
            return ClaimResult("used", **scope)
        if row[6] is not None:
            return ClaimResult("revoked", **scope)
        if _us(now) >= row[4]:
            return ClaimResult("expired", **scope)
        return ClaimResult("ok", **scope)

    def check_claim(self, claim_id: str, secret: bytes) -> ClaimResult:
        now = self.expiry_now()
        with self._read() as con:
            return self._judge(con, claim_id, secret, now)

    def consume_claim(self, claim_id: str, secret: bytes) -> ClaimResult:
        now = self.now()
        with self._tx() as con:
            result = self._judge(con, claim_id, secret, now)
            if result.ok:
                con.execute("UPDATE claims SET used_us = ? WHERE claim_id = ?", (_us(now), claim_id))
            return result

    def revoke_claims(self, request_id: str, *, tier: int | None = None) -> list[str]:
        now = _us(self.expiry_now())
        every = tier is None
        want = (request_id, every, tier)
        scope = "request_id = ? AND used_us IS NULL AND revoked_us IS NULL AND (? OR tier = ?)"
        with self._tx() as con:
            rows = con.execute(f"SELECT claim_id FROM claims WHERE {scope} ORDER BY claim_id", want)  # noqa: S608 - fixed text
            ids = [r[0] for r in rows]
            con.execute(f"UPDATE claims SET revoked_us = ? WHERE {scope}", (now, *want))  # noqa: S608 - fixed text
        return ids

    def advance_tier(
        self,
        request_id: str,
        *,
        from_tier: int,
        to_tier: int,
        escalate_at: str | None,
        event: Callable[[Sequence[str]], Event],
    ) -> list[str] | None:
        """Move a pending request from ``from_tier`` to ``to_tier`` in one transaction (§15.2, 6.21).

        Revokes ``from_tier``'s unused claims, rewrites the ``escalate`` timer as a fresh one, and queues
        ``event(revoked_claim_ids)``. ``None`` when the request is not pending at ``from_tier``. The state,
        resolution and ``expires_at`` never change (AP-42).
        """
        now = _us(self.expiry_now())
        scope = "request_id = ? AND tier = ? AND used_us IS NULL AND revoked_us IS NULL"
        with self._tx() as con:
            record = self._load(con, request_id)
            if record is None or record.state is not State.PENDING or record.tier != from_tier:
                return None
            ids = [
                row[0]
                for row in con.execute(
                    f"SELECT claim_id FROM claims WHERE {scope} ORDER BY claim_id",  # noqa: S608 - fixed text
                    (request_id, from_tier),
                )
            ]
            con.execute(
                f"UPDATE claims SET revoked_us = ? WHERE {scope}",  # noqa: S608 - fixed text
                (now, request_id, from_tier),
            )
            self._save(con, self._revalidated(record, {"tier": to_tier, "escalate_at": escalate_at}))
            con.execute(
                "UPDATE requests SET escalate_us = ?, escalate_fired_us = NULL WHERE request_id = ?",
                (_opt_us(escalate_at), request_id),
            )
            self._enqueue(con, request_id, event(ids))
            return ids

    # ------------------------------------------------------------------ flood trips

    def flood_trip(self, trip_id: str) -> Trip | None:
        with self._read() as con:
            return _Buckets(con, lambda c, e: None).get_trip(trip_id)

    def digest_pending(self) -> list[Trip]:
        with self._read() as con:
            rows = con.execute(
                f"SELECT {_TRIP_COLUMNS} FROM flood_trips WHERE digest_claimed_us IS NULL "  # noqa: S608
                "ORDER BY ends_us, trip_id"
            ).fetchall()
        return [_trip_of(row) for row in rows]

    def claim_digest(self, trip_id: str) -> bool:
        now = _us(self.expiry_now())
        with self._tx() as con:
            changed = con.execute(
                "UPDATE flood_trips SET digest_claimed_us = ? "
                "WHERE trip_id = ? AND digest_claimed_us IS NULL",
                (now, trip_id),
            ).rowcount
        return changed == 1

    # ------------------------------------------------------------------ timers

    def due(self, now: datetime, kinds: frozenset[str] | None = None) -> list[Due]:
        with self._read() as con:
            rows = con.execute(_TIMERS, {"now": _us(now)}).fetchall()
        return [Due(r[0], r[1], _from_us(r[2])) for r in rows if kinds is None or r[1] in kinds]

    def mark_fired(self, request_id: str, kind: str, *, at: datetime | None = None) -> bool:
        if kind not in ("warn", "escalate"):
            raise ValueError("only a warn or escalate timer is marked fired; expiry is the state change")
        now = _us(self.now())
        same = "" if at is None else f" AND {kind}_us = ?"
        args = (now, request_id) if at is None else (now, request_id, _us(at))
        with self._tx() as con:
            changed = con.execute(
                f"UPDATE requests SET {kind}_fired_us = ? WHERE request_id = ? AND state = 'pending' "  # noqa: S608
                f"AND {kind}_us IS NOT NULL AND {kind}_fired_us IS NULL{same}",
                args,
            ).rowcount
        return changed == 1

    def next_timer(self) -> datetime | None:
        with self._read() as con:
            value = con.execute(_NEXT_TIMER).fetchone()[0]
        return None if value is None else _from_us(value)

    # ------------------------------------------------------------------ events and the outbox

    def append_event(self, event: Event) -> int:
        with self.commit_lock:
            envelope = self.ledger.append(event.type, event.payload, ctx=event.ctx)
        return envelope.seq

    @staticmethod
    def _enqueue(con: sqlite3.Connection, request_id: str | None, event: Event) -> None:
        body = canonical_bytes(
            {"type": event.type, "payload": dict(event.payload), "ctx": event.ctx}
        ).decode()
        con.execute("INSERT INTO outbox(request_id, event) VALUES (?, ?)", (request_id, body))

    def flush_outbox(self) -> int:
        with self.commit_lock:
            while True:
                with self._read() as con:
                    row = con.execute("SELECT id, event FROM outbox ORDER BY id LIMIT 1").fetchone()
                if row is None:
                    return 0
                doc = json.loads(row[1])
                try:
                    self.ledger.append(doc["type"], doc["payload"], ctx=doc["ctx"])
                except (AgentgovernError, OSError):
                    break  # the ledger is down: the event stays queued, the change already holds
                with self._tx() as con:
                    con.execute("DELETE FROM outbox WHERE id = ?", (row[0],))
            with self._read() as con:
                return int(con.execute("SELECT COUNT(*) FROM outbox").fetchone()[0])

    def export_session(self, session_id: str) -> Iterator[Event]:
        with self.commit_lock:
            lines = list(self.ledger.sink.read())
        for line in lines:
            record = recovery.load_record(line)
            ctx = record.get("ctx")
            kind = record.get("type")
            if (
                isinstance(kind, str)
                and kind.startswith(("agentgovern.approval.", "agentgovern.illegal-transition"))
                and isinstance(ctx, dict)
                and ctx.get("session_id") == session_id
            ):
                payload = record.get("payload")
                yield Event(kind, payload if isinstance(payload, dict) else {}, ctx, record["seq"])

    def note_decided(self, request_id: str, seq: int) -> None:
        with self._tx() as con:
            con.execute("UPDATE requests SET decided_seq = ? WHERE request_id = ?", (seq, request_id))

    def decided_seq(self, request_id: str) -> int | None:
        with self._read() as con:
            row = con.execute(
                "SELECT decided_seq FROM requests WHERE request_id = ?", (request_id,)
            ).fetchone()
        return None if row is None else row[0]

    # ------------------------------------------------------------------ the transaction participant

    def prepare(self, tx_id: str, /, request_id: str, answer: Answer, key: Key) -> None:
        """Make the answer durable as pending and reserve the request for it (§8.4).

        Inside one write transaction: the request must still be ``pending`` and inside its deadline, hold
        no other reservation, and not have been answered by this principal. The reservation is the
        ``tx_pending`` column, not a state, so the graph stays at five edges.
        """
        now = self.now()
        with self._tx() as con:
            record = self._load(con, request_id)
            if record is None:
                raise PrepareRefusedError("unknown")
            if record.state is not State.PENDING or now >= datetime.fromisoformat(record.expires_at):
                winner = record.resolution.answered_by if record.resolution is not None else None
                raise PrepareRefusedError(
                    "late", state=record.state.value, winner=winner, decided_at=record.decided_at
                )
            if record.tx_pending is not None:
                raise PrepareRefusedError("reserved", state=record.state.value)
            if any(a.principal == answer.principal for a in record.answers):
                raise PrepareRefusedError("repeat", state=record.state.value)
            con.execute(
                "INSERT INTO answers(tx_id, request_id, key_type, key_id, answer, status, prepared_us) "
                "VALUES (?, ?, ?, ?, ?, 'prepared', ?)",
                (tx_id, request_id, key[0], key[1], answer.model_dump_json(), _us(now)),
            )
            self._save(con, self._revalidated(record, {"tx_pending": tx_id}))

    def finalize(self, tx_id: str) -> None:
        """The ledger holds the commit marker: apply the answer. Idempotent, harmless for an unknown id."""
        with self._tx() as con:
            row = con.execute(
                "SELECT request_id, answer FROM answers WHERE tx_id = ? AND status = 'prepared'", (tx_id,)
            ).fetchone()
            if row is None:
                return
            con.execute("UPDATE answers SET status = 'committed' WHERE tx_id = ?", (tx_id,))
            record = self._load(con, row[0])
            if record is None:
                return
            answer = Answer.model_validate_json(row[1])
            logged = {"answers": [*record.answers, answer], "tx_pending": None}
            edge = lifecycle.edge_after(record, answer) if record.state is State.PENDING else None
            # No deadline check here: ``prepare`` decided this answer under the commit lock before the
            # deadline and the ledger holds it, so the store commits it and agrees (I8). The deadline is
            # enforced where an approval is used: ``consume`` denies once ``now >= expires_at`` (§9.2, G7).
            if edge is None:
                self._save(con, self._revalidated(record, logged))
                return
            self._resolve(con, record, edge, logged, principal=answer.principal)

    def abort(self, tx_id: str) -> None:
        """The answer will not be committed: clear the reservation and deny with ``crash_recovered``.

        One entry for two paths (§8.4): recovery after a crash and a failed append in process look the
        same here, so they end the same way. The approver's lost answer is not replayed.
        """
        with self._tx() as con:
            row = con.execute(
                "SELECT request_id FROM answers WHERE tx_id = ? AND status = 'prepared'", (tx_id,)
            ).fetchone()
            if row is None:
                return
            con.execute("UPDATE answers SET status = 'aborted' WHERE tx_id = ?", (tx_id,))
            record = self._load(con, row[0])
            if record is None:
                return
            if record.state is not State.PENDING:
                self._save(con, self._revalidated(record, {"tx_pending": None}))
                return
            self._resolve(con, record, "deny", {"tx_pending": None}, crash_recovered=True)

    def _resolve(  # noqa: PLR0913 - the one place the participant changes a state
        self,
        con: sqlite3.Connection,
        record: ApprovalRecord,
        edge: str,
        update: dict[str, Any],
        *,
        principal: str | None = None,
        crash_recovered: bool = False,
    ) -> None:
        target = lifecycle.target_of(record.state, edge)
        if target is None:  # pragma: no cover - the callers pick an edge out of ``pending``
            raise ValueError(f"no edge {edge!r} from {record.state.value}")
        stamp = self.expiry_now().isoformat()
        resolution = resolution_for(
            target.value,
            request_id=record.request_id,
            action_identity=record.action_identity,
            decided_at=stamp,
            answered_by=principal if edge in ("approve", "deny") and not crash_recovered else None,
            crash_recovered=crash_recovered,
        )
        self._save(
            con,
            self._revalidated(
                record, {**update, "state": target, "resolution": resolution, "decided_at": stamp}
            ),
        )
        if edge == "expire" or (edge == "deny" and crash_recovered):
            event = lifecycle.event_for(record, edge, at=stamp, crash_recovered=crash_recovered)
            if event is not None:
                self._enqueue(con, record.request_id, event)

    def pending(self) -> Iterator[tuple[str, Key]]:
        with self._read() as con:
            rows = con.execute(
                "SELECT tx_id, key_type, key_id FROM answers WHERE status = 'prepared' "
                "ORDER BY prepared_us, tx_id"
            ).fetchall()
        for tx_id, key_type, key_id in rows:
            yield tx_id, (key_type, key_id)


def _plain(value: Any) -> Any:  # noqa: ANN401 - any record field
    """A field value in the form ``model_validate`` reads back: models and enums as plain data."""
    if hasattr(value, "model_dump"):
        return value.model_dump()
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, State):
        return value.value
    return value


#: The shipped driver; ``agentgovern conformance approvals`` and :func:`~agentgovern.approve.store.load_store`
#: name it.
SQLITE = StoreDriver("sqlite", SqliteApprovalStore.open)
