"""Checkpoints, segments and continuous verification (design/ledger.md §8, WBS 1.6, RE-7).

What is written, and where
--------------------------
A **checkpoint** ``{seq, head_hash, count, at, attestation, sig?, key_id?, alg?}`` is written every
``checkpoint_every`` records, at the record where ``seq + 1`` is a multiple of it. It is a sidecar, not a
chain record (Q16): a file ``ledger/checkpoints/cp-<seq, 12 digits>.json`` on the JSON Lines sink, a row
of the ``checkpoints`` table ``(seq, body)`` on SQLite. A **segment seal** ``{id, first_seq, last_seq,
head_hash, anchor_prev, sealed_at, attestation, sig?, key_id?, alg?}`` closes a segment: a file
``ledger/seg-<id, 8 digits>.seal.json`` next to ``seg-<id>.jsonl``, or a row of the ``segments`` table
``(id, body)``. A body is ``canonical_bytes`` of the model with absent optional fields left out. Both
kinds are write-once. 1.13 signs them through the ``CheckpointSigner`` hook before the write.

Reading them (1.9b, 1.13, doctor)
---------------------------------
``read_sidecars(ledger_dir) -> Sidecars`` reads a store directory without the writer or its lock, on
either sink, and never raises on a damaged file: it lists the problem. ``audit(...)`` is the pure
cross-check of design §13.2 steps 8 and 9 without signatures: every checkpoint and seal against the
chain. 1.9b adds signature results on top of those two.

Continuous verification (§8.3, Q12-Q14)
---------------------------------------
``Monitor`` is what the writer calls: ``start`` (full verify and catch-up), ``before_append`` (the
tripwire, §8.4), ``after_append`` (record check, span check and checkpoint at a boundary, rotation, the
periodic full verify). It returns a ``Finding`` for the writer to turn into health: a chain, checkpoint,
seal or tip failure is ``stopped``; a change that still verifies, or a sidecar that could not be written,
is ``degraded``.
"""

from __future__ import annotations

import errno
import json
import os
import re
import sqlite3
import stat
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, Literal, Protocol, runtime_checkable

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError

from agentgovern import canonical
from agentgovern.clock import TimeGuard
from agentgovern.errors import AgentgovernError
from agentgovern.record.ledger.chain import BREAK_REASONS, Break, ChainResult, parse_line, verify_chain
from agentgovern.record.ledger.envelope import (
    DIGEST_RE,
    GENESIS_PREV,
    TS_RE,
    Envelope,
    hash_of_record,
    ts_text,
)
from agentgovern.record.ledger.sink import Sink

#: Sidecar names on the JSON Lines sink (design §8.1, §8.2).
CHECKPOINT_DIR = "checkpoints"
_CHECKPOINT_FILE = re.compile(r"cp-(\d{12})\.json")
_SEAL_FILE = re.compile(r"seg-(\d{8})\.seal\.json")
_SEGMENT_FILE = re.compile(r"seg-(\d{8})\.jsonl")
DB_NAME = "ledger.db"

#: Q6: seal and rotate once the open segment is this big, or holds ``segment_checkpoints`` checkpoints.
SEGMENT_MAX_BYTES = 64 * 1024 * 1024
#: Q13: a full verify at start, then every hour (``full_verify_every`` records is the other trigger).
FULL_VERIFY_SECONDS = 3600
_NS = 1_000_000_000

#: A checkpoint or seal body is a few hundred bytes; anything bigger is not one.
MAX_SIDECAR_BYTES = 64 * 1024
#: What a SQLite value that is not a BLOB reads as: not JSON, so every reader reports it as damage.
BAD_BLOB = b"\xff"

Attestation = Literal["keyed", "self"]


def _digest(value: str) -> str:
    if not DIGEST_RE.match(value):
        raise ValueError("not sha256:<64 hex>")
    return value


def _ts(value: str) -> str:
    if not TS_RE.match(value):
        raise ValueError("not YYYY-MM-DDTHH:MM:SS.ffffffZ")
    return value


Digest = Annotated[str, AfterValidator(_digest)]
Stamp = Annotated[str, AfterValidator(_ts)]


def checkpoint_name(seq: int) -> str:
    return f"cp-{seq:012d}.json"


def seal_name(segment_id: str) -> str:
    return f"seg-{segment_id}.seal.json"


def segment_id(number: int) -> str:
    return f"{number:08d}"


# ------------------------------------------------------------------------------------------ models


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    def to_body(self) -> bytes:
        """The stored bytes: canonical JSON, absent optional fields left out."""
        return canonical.canonical_bytes(self.model_dump(exclude_none=True))


class Checkpoint(_Body):
    """PRD 14 §8. Unsigned until 1.13 fills ``sig``, ``key_id`` and ``alg``."""

    seq: int = Field(ge=0)
    head_hash: Digest
    count: int = Field(ge=1)
    at: Stamp
    attestation: Attestation = "self"
    sig: str | None = None
    key_id: str | None = None
    alg: str | None = None

    def subject(self) -> dict[str, Any]:
        """The signed subject (design §11.4): everything but ``sig``."""
        return {
            "seq": self.seq,
            "head_hash": self.head_hash,
            "count": self.count,
            "at": self.at,
            "key_id": self.key_id,
            "alg": self.alg,
            "attestation": self.attestation,
        }

    def core(self) -> tuple[int, str, int, str]:
        """What a re-written checkpoint must repeat exactly; a signature may be added later."""
        return self.seq, self.head_hash, self.count, self.at


class Segment(_Body):
    """PRD 14 §8 plus the signature fields of design §11.4."""

    id: str = Field(pattern=r"^[0-9]{8}$")
    first_seq: int = Field(ge=0)
    last_seq: int = Field(ge=0)
    head_hash: Digest
    anchor_prev: Digest
    sealed_at: Stamp
    attestation: Attestation = "self"
    sig: str | None = None
    key_id: str | None = None
    alg: str | None = None

    def subject(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "first_seq": self.first_seq,
            "last_seq": self.last_seq,
            "head_hash": self.head_hash,
            "anchor_prev": self.anchor_prev,
            "sealed_at": self.sealed_at,
            "key_id": self.key_id,
            "alg": self.alg,
            "attestation": self.attestation,
        }

    def core(self) -> tuple[str, int, int, str, str]:
        return self.id, self.first_seq, self.last_seq, self.head_hash, self.anchor_prev


class CheckpointSigner(Protocol):
    """The 1.13 hook: return the model with ``sig``, ``key_id``, ``alg`` and ``attestation`` filled."""

    def sign_checkpoint(self, point: Checkpoint) -> Checkpoint: ...
    def sign_segment(self, seg: Segment) -> Segment: ...


def parse_checkpoint(body: bytes) -> Checkpoint:
    """A stored checkpoint body, or ``ValueError`` naming what is wrong."""
    try:
        return Checkpoint.model_validate(_object(body))
    except (ValueError, ValidationError) as exc:
        raise ValueError(f"checkpoint is not valid: {_why(exc)}") from None


def parse_segment(body: bytes) -> Segment:
    """A stored seal body, or ``ValueError`` naming what is wrong."""
    try:
        return Segment.model_validate(_object(body))
    except (ValueError, ValidationError) as exc:
        raise ValueError(f"segment seal is not valid: {_why(exc)}") from None


def _object(body: bytes) -> dict[str, Any]:
    value = parse_line(body)
    if value is None:
        raise ValueError("not a JSON object")
    return dict(value)


def _why(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        first = exc.errors()[0]
        return f"{'.'.join(str(p) for p in first['loc']) or 'body'}: {first['type']}"
    return str(exc)


# ------------------------------------------------------------------------------------------ reading


@dataclass
class Sidecars:
    """Every checkpoint and seal of a store, parsed; what could not be read is in ``problems``."""

    checkpoints: list[Checkpoint] = field(default_factory=list)
    seals: list[Segment] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def parse_sidecars(checkpoints: Iterable[tuple[int, bytes]], seals: Iterable[tuple[str, bytes]]) -> Sidecars:
    """Parse raw ``(key, body)`` pairs; a body whose key disagrees with its content is a problem."""
    out = Sidecars()
    for seq, body in checkpoints:
        try:
            point = parse_checkpoint(body)
        except ValueError as exc:
            out.problems.append(f"checkpoint_invalid: seq {seq}: {exc}")
            continue
        if point.seq != seq:
            out.problems.append(f"checkpoint_invalid: seq {seq}: the body says seq {point.seq}")
            continue
        out.checkpoints.append(point)
    for ident, body in seals:
        try:
            seg = parse_segment(body)
        except ValueError as exc:
            out.problems.append(f"segment_invalid: {ident}: {exc}")
            continue
        if seg.id != ident:
            out.problems.append(f"segment_invalid: {ident}: the body says id {seg.id}")
            continue
        out.seals.append(seg)
    out.checkpoints.sort(key=lambda p: p.seq)
    out.seals.sort(key=lambda s: s.id)
    return out


def as_blob(value: object) -> bytes:
    """A stored SQLite value as bytes; TEXT, NULL or a number (an edit) reads as ``BAD_BLOB``."""
    return value if isinstance(value, bytes) else BAD_BLOB


def lenient_text(raw: bytes) -> str:
    """``text_factory`` for ledger connections: a TEXT value that is not UTF-8 must not raise."""
    return raw.decode("utf-8", "replace")


def read_sidecar_file(path: Path) -> bytes:
    """One sidecar body, without ever blocking or reading without a bound.

    ``ValueError`` says why it is not readable: a link, a directory, a FIFO or device, too big, or an
    operating-system error.
    """
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError("not a regular file")
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                raise ValueError("not a regular file")
            body = handle.read(MAX_SIDECAR_BYTES + 1)
    except OSError as exc:
        raise ValueError(f"cannot be read ({exc.strerror or exc.__class__.__name__})") from None
    if len(body) > MAX_SIDECAR_BYTES:
        raise ValueError(f"larger than {MAX_SIDECAR_BYTES} bytes")
    return body


def _list_dir(folder: Path, kind: str, problems: list[str]) -> list[Path]:
    """The entries of a real directory in name order; ``[]`` when missing; anything else is a problem."""
    try:
        if not stat.S_ISDIR(folder.lstat().st_mode):
            problems.append(f"{kind}: {folder.name} is not a real directory")
            return []
        return sorted(folder.iterdir())
    except FileNotFoundError:
        return []
    except OSError as exc:
        problems.append(f"{kind}: {folder.name}: cannot be read ({exc.strerror})")
        return []


def scan_jsonl(ledger_dir: Path) -> tuple[list[tuple[int, bytes]], list[tuple[str, bytes]], list[str]]:
    """Raw checkpoint and seal bodies of a JSON Lines ledger directory, and what could not be read."""
    checkpoints: list[tuple[int, bytes]] = []
    seals: list[tuple[str, bytes]] = []
    problems: list[str] = []
    for path in _list_dir(ledger_dir / CHECKPOINT_DIR, "checkpoint_invalid", problems):
        if match := _CHECKPOINT_FILE.fullmatch(path.name):
            try:
                checkpoints.append((int(match.group(1)), read_sidecar_file(path)))
            except ValueError as exc:
                problems.append(f"checkpoint_invalid: {path.name}: {exc}")
    # the ledger directory itself may be reached through a link; only what is inside it is checked
    for path in sorted(ledger_dir.iterdir()) if ledger_dir.is_dir() else []:
        if match := _SEAL_FILE.fullmatch(path.name):
            try:
                seals.append((match.group(1), read_sidecar_file(path)))
            except ValueError as exc:
                problems.append(f"segment_invalid: {path.name}: {exc}")
    return checkpoints, seals, problems


def segment_paths(ledger_dir: Path) -> list[Path]:
    """Every entry named like a segment file, in name order (it may not be a regular file)."""
    if not ledger_dir.is_dir():
        return []
    return sorted(p for p in ledger_dir.iterdir() if _SEGMENT_FILE.fullmatch(p.name))


def is_mixed_store(ledger_dir: Path) -> bool:
    """True when a directory holds both a SQLite ledger and JSON Lines segments."""
    return os.path.lexists(ledger_dir / DB_NAME) and bool(segment_paths(ledger_dir))


def _sqlite_ro(path: Path) -> sqlite3.Connection:
    """Open ``ledger.db`` for reading without creating a file.

    A read-only connection to a WAL database makes its ``-wal`` and ``-shm`` files when they are absent.
    With no ``-wal`` there is nothing in it to miss, so the file is opened ``immutable``; with one (a
    writer is running, or died) it is opened ``mode=ro`` so the committed WAL content is read.
    """
    wal = path.with_name(path.name + "-wal")
    orphan_wal = wal.exists() and not path.with_name(path.name + "-shm").exists()
    if orphan_wal:  # no writer is attached: read the WAL with its index in memory, creating nothing
        mode = "mode=ro&vfs=unix-none"
    elif wal.exists():
        mode = "mode=ro"
    else:
        mode = "immutable=1"
    con = sqlite3.connect(f"{path.absolute().as_uri()}?{mode}", uri=True, timeout=5)
    if orphan_wal:
        con.execute("PRAGMA locking_mode=EXCLUSIVE")
    con.text_factory = lenient_text
    return con


def read_sidecars(ledger_dir: Path) -> Sidecars:
    """THE READER for 1.9b and 1.13: checkpoints and seals of a store directory, never the writer's lock.

    Works on a JSON Lines or a SQLite ledger directory, writes nothing, and does not raise or block on a
    missing directory, a damaged or special file or an unreadable database: each is listed in
    ``problems``, as is a store holding both kinds (the database is then the one read). Checkpoints come
    back ordered by ``seq`` and seals by ``id``.
    """
    db = ledger_dir / DB_NAME
    mixed: list[str] = []
    try:
        if is_mixed_store(ledger_dir):
            mixed = [f"store_mixed: {DB_NAME} and seg-*.jsonl are both present; one sink writes a store"]
        if db.is_file():
            con = _sqlite_ro(db)
            try:
                cps = [(int(s), as_blob(b)) for s, b in con.execute("SELECT seq, body FROM checkpoints")]
                segs = [(str(i), as_blob(b)) for i, b in con.execute("SELECT id, body FROM segments")]
            finally:
                con.close()
            unread: list[str] = []
        else:
            cps, segs, unread = scan_jsonl(ledger_dir)
    except (sqlite3.Error, OSError, ValueError, TypeError) as exc:
        return Sidecars(problems=[*mixed, f"store_unreadable: {exc.__class__.__name__}"])
    side = parse_sidecars(cps, segs)
    side.problems += [*unread, *mixed]
    return side


# ------------------------------------------------------------------------------------------ the cross-check


@dataclass
class Audit:
    """What ``audit`` found: the chain, every break, and the hashes the catch-up needs."""

    result: ChainResult
    breaks: list[Break]
    seen: dict[int, tuple[str, str]]  # seq -> (hash, ts) at wanted seqs and at every boundary
    plan: list[PlanItem]


@dataclass(frozen=True)
class PlanItem:
    """One segment file as the chain places it: ids, range and its seal (if any)."""

    id: str
    first_seq: int
    last_seq: int
    seal: Segment | None


def _sidecar_break(problem: str) -> Break:
    kind, _, detail = problem.partition(": ")
    return Break(-1, kind, detail)


def _plan(files: Sequence[tuple[str, int]], side: Sidecars, breaks: list[Break]) -> list[PlanItem]:
    """Place segment files (id, record count) on the seq line and check each seal against its range."""
    by_id = {seal.id: seal for seal in side.seals}
    plan: list[PlanItem] = []
    first = 0
    for ident, count in files:
        seal = by_id.pop(ident, None)
        last = first + count - 1
        if seal is not None and (seal.first_seq, seal.last_seq) != (first, last):
            breaks.append(
                Break(
                    seal.last_seq,
                    "segment_range_mismatch",
                    f"seal {ident} says {seal.first_seq}..{seal.last_seq}, the file holds {first}..{last}",
                )
            )
        plan.append(PlanItem(ident, first, last, seal))
        first = last + 1
    if files:  # a seal that names no file: the segment was removed (rotation makes the file first)
        for ident, seal in sorted(by_id.items()):
            breaks.append(Break(seal.last_seq, "segment_missing", f"no segment file for seal {ident}"))
    return plan


def _seal_chain(seals: Sequence[Segment], breaks: list[Break]) -> None:
    """Seals alone (SQLite has no files): ids and ranges must run on without a gap."""
    expected_id, expected_first = 1, 0
    for seal in seals:
        if int(seal.id) != expected_id or seal.first_seq != expected_first:
            breaks.append(
                Break(seal.last_seq, "segment_range_mismatch", f"seal {seal.id} does not follow the previous")
            )
        expected_id, expected_first = int(seal.id) + 1, seal.last_seq + 1


def audit(  # noqa: PLR0913 - the pieces a verifier brings: stream, sidecars, files, cadence
    lines: Iterable[bytes],
    side: Sidecars,
    files: Sequence[tuple[str, int]] = (),
    *,
    every: int | None = None,
    first_seq: int = 0,
    prev_hash: str = GENESIS_PREV,
) -> Audit:
    """Chain verify plus design §13.2 steps 8 and 9 (without signatures).

    ``files`` is ``[(segment id, record count)]`` for a JSON Lines ledger (empty for SQLite, whose
    segments are logical). ``every`` also records hash and time at every checkpoint boundary so the
    writer can catch up a lost checkpoint. Breaks: the chain's own, ``checkpoint_head_mismatch``,
    ``checkpoint_count_mismatch``, ``chain_shorter_than_checkpoint``, ``segment_head_mismatch``,
    ``segment_anchor_mismatch``, ``segment_range_mismatch``, ``segment_missing``, and one
    ``checkpoint_invalid`` or ``segment_invalid`` (seq -1) for each unreadable sidecar.
    """
    breaks = [_sidecar_break(problem) for problem in side.problems]
    plan = _plan(files, side, breaks)
    if not files:
        _seal_chain(side.seals, breaks)
        plan = [PlanItem(s.id, s.first_seq, s.last_seq, s) for s in side.seals]
    wanted = {point.seq for point in side.checkpoints}
    for item in plan:
        wanted |= {item.last_seq, item.first_seq - 1}
    seen: dict[int, tuple[str, str]] = {}
    result = verify_chain(_tap(lines, wanted, every, seen), first_seq=first_seq, prev_hash=prev_hash)
    breaks += result.breaks
    last = result.last_seq
    for point in side.checkpoints:
        if last is None or point.seq > last:
            breaks.append(Break(point.seq, "chain_shorter_than_checkpoint", "the chain ends before it"))
        elif seen.get(point.seq, ("",))[0] != point.head_hash:
            breaks.append(Break(point.seq, "checkpoint_head_mismatch", "head_hash is not the record's hash"))
        if point.count != point.seq + 1:
            breaks.append(Break(point.seq, "checkpoint_count_mismatch", "count is not seq + 1"))
    for seal in side.seals:
        breaks += _check_seal(seal, seen, last)
    breaks.sort(key=lambda b: (b.seq, b.kind))
    return Audit(result, breaks, seen, plan)


def _check_seal(seal: Segment, seen: Mapping[int, tuple[str, str]], last: int | None) -> list[Break]:
    if last is None or seal.last_seq > last:
        return [Break(seal.last_seq, "chain_shorter_than_seal", f"the chain ends before seal {seal.id}")]
    out: list[Break] = []
    if seen.get(seal.last_seq, ("",))[0] != seal.head_hash:
        out.append(
            Break(seal.last_seq, "segment_head_mismatch", f"seal {seal.id} head_hash is not the record's")
        )
    anchor = GENESIS_PREV if seal.first_seq == 0 else seen.get(seal.first_seq - 1, ("",))[0]
    if anchor != seal.anchor_prev:
        out.append(Break(seal.first_seq, "segment_anchor_mismatch", f"seal {seal.id} anchor_prev is wrong"))
    return out


def _tap(
    lines: Iterable[bytes], wanted: set[int], every: int | None, seen: dict[int, tuple[str, str]]
) -> Iterator[Mapping[str, Any] | bytes]:
    """Parse each line once for ``verify_chain`` and keep (hash, ts) of the records the cross-check needs."""
    for raw in lines:
        rec = parse_line(raw)
        if rec is None:
            yield raw
            continue
        seq, digest, ts = rec.get("seq"), rec.get("hash"), rec.get("ts")
        if (
            isinstance(seq, int)
            and isinstance(digest, str)
            and isinstance(ts, str)
            and (seq in wanted or (every is not None and (seq + 1) % every == 0))
        ):
            seen[seq] = (digest, ts)
        yield rec


def describe(breaks: Sequence[Break]) -> str:
    """One line for health and doctor: the first break and how many more there are. No payload text."""
    first = min(breaks, key=lambda b: (b.seq, b.kind))
    text = f"{first.kind}: {first.detail}" if first.seq < 0 else f"{first.kind} at seq {first.seq}"
    return text + (f" (+{len(breaks) - 1} more)" if len(breaks) > 1 else "")


# ------------------------------------------------------------------------------------------ doctor


@dataclass(frozen=True)
class DirectoryCheck:
    """A read-only look at a ledger directory for ``doctor`` (``ledger.chain``)."""

    kind: Literal["none", "jsonl", "sqlite"]
    records: int = 0
    checkpoints: int = 0
    seals: int = 0
    breaks: tuple[Break, ...] = ()
    unreadable: str = ""


def check_directory(ledger_dir: Path) -> DirectoryCheck:
    """Verify a ledger directory without the writer, its lock, or any write (design §2.2, doctor).

    Never blocks or raises on a special or unreadable entry: it is a break or ``unreadable``.
    """
    db = ledger_dir / DB_NAME
    kind: Literal["jsonl", "sqlite"] = "sqlite" if os.path.isfile(db) else "jsonl"  # never raises
    try:
        side = read_sidecars(ledger_dir)
        if kind == "sqlite":
            con = _sqlite_ro(db)
            try:
                rows = [as_blob(r[0]) for r in con.execute("SELECT line FROM records ORDER BY seq")]
            finally:
                con.close()
            return _summary(kind, audit(rows, side), side)
        paths = segment_paths(ledger_dir)
        special = [p.name for p in paths if not stat.S_ISREG(p.lstat().st_mode)]
        if special:
            return DirectoryCheck(kind, unreadable=f"{special[0]} is not a regular file")
        if not paths:
            if side.problems:
                return DirectoryCheck(kind, breaks=tuple(_sidecar_break(p) for p in side.problems))
            return DirectoryCheck("none")
        files = [(p.name[len("seg-") : -len(".jsonl")], _count_complete(p)) for p in paths]
        return _summary(kind, audit(_jsonl_lines(paths), side, files), side)
    except (sqlite3.Error, OSError) as exc:
        return DirectoryCheck(kind, unreadable=exc.__class__.__name__)


def _summary(kind: Literal["jsonl", "sqlite"], found: Audit, side: Sidecars) -> DirectoryCheck:
    return DirectoryCheck(
        kind, found.result.records, len(side.checkpoints), len(side.seals), tuple(found.breaks)
    )


def _jsonl_lines(paths: Sequence[Path]) -> Iterator[bytes]:
    for path in paths:
        with path.open("rb") as handle:
            for raw in handle:
                if not raw.endswith(b"\n"):
                    break  # a torn tail is not a record (§5.4)
                yield raw[:-1]


def _count_complete(path: Path) -> int:
    total = 0
    with path.open("rb") as handle:
        while chunk := handle.read(64 * 1024):
            total += chunk.count(b"\n")
    return total


# --------------------------------------------------------------------- the store contract


@runtime_checkable
class CheckpointStore(Protocol):
    """What a sink adds to hold checkpoints, seals and rotation. A sink without it is not monitored."""

    def tripwire(self) -> object:
        """A comparable token that changes when anything but this writer touched the ledger (§8.4)."""

    def last_line(self) -> bytes | None:
        """The last complete stored line, without its newline."""

    def put_checkpoint(self, seq: int, body: bytes) -> bytes | None:
        """Write-once. ``None`` when written; the body already there (unchanged) when one exists."""

    def put_seal(self, ident: str, body: bytes) -> bytes | None:
        """Write-once, like ``put_checkpoint``."""

    def discard_torn(self, kind: Literal["checkpoint", "segment"], key: int | str) -> bool:
        """Save a torn sidecar aside and remove it so it can be written again; False when not possible."""

    def checkpoint_bodies(self) -> list[tuple[int, bytes]]: ...
    def seal_bodies(self) -> list[tuple[str, bytes]]: ...

    def segment_files(self) -> list[tuple[str, int]]:
        """``[(id, record count)]`` of the physical segment files; ``[]`` when segments are logical."""

    def active_bytes(self, first_seq: int) -> int:
        """Bytes held by the open segment, which starts at ``first_seq``."""

    def rotate(self, ident: str) -> None:
        """Make segment ``ident`` the one appends go to, creating it if needed. Idempotent."""


# ------------------------------------------------------------------------------------------ the monitor


@dataclass(frozen=True)
class Finding:
    """A health change the writer applies: ``stopped`` (chain, checkpoint, seal, tip) or ``degraded``."""

    state: Literal["degraded", "stopped"]
    reason: str
    detail: str


@dataclass
class _Open:
    """The open segment: where it starts, what it anchors to, how many checkpoints it holds."""

    ident: str
    first_seq: int
    anchor_prev: str
    checkpoints: int = 0


class _Broken(Exception):  # noqa: N818 - carries a Finding, not an error condition of its own
    def __init__(self, finding: Finding) -> None:
        super().__init__(finding.detail)
        self.finding = finding


def _stopped(breaks: Sequence[Break]) -> Finding:
    first = min(breaks, key=lambda b: (b.seq, b.kind))
    return Finding("stopped", BREAK_REASONS.get(first.kind, "chain_broken"), describe(breaks))


class Monitor:
    """Continuous verification for one writer. Built by ``attach``; never raises on a break."""

    def __init__(  # noqa: PLR0913 - built by attach()
        self,
        sink: Sink,
        store: CheckpointStore,
        *,
        guard: TimeGuard,
        every: int,
        segment_checkpoints: int,
        full_verify_every: int,
        signer: CheckpointSigner | None,
    ) -> None:
        self._sink = sink
        self._store = store
        self._guard = guard
        self._every = every
        self._segment_checkpoints = segment_checkpoints
        self._full_every = full_verify_every
        self._signer = signer
        self._last: Checkpoint | None = None
        self._open = _Open(segment_id(1), 0, GENESIS_PREV)
        self._token: object = None
        self._since_full = 0
        self._full_at = guard.clock.monotonic_ns()
        self._due = False
        self._pending: Segment | None = None  # rotated, but its seal is not stored yet: retried

    @classmethod
    def attach(  # noqa: PLR0913 - one keyword per setting
        cls,
        sink: Sink,
        *,
        guard: TimeGuard,
        every: int,
        segment_checkpoints: int,
        full_verify_every: int = 100_000,
        signer: CheckpointSigner | None = None,
    ) -> Monitor | None:
        """A monitor for ``sink``, or ``None`` when the sink cannot hold checkpoints (``MemorySink``)."""
        if not isinstance(sink, CheckpointStore):
            return None
        return cls(
            sink,
            sink,
            guard=guard,
            every=every,
            segment_checkpoints=segment_checkpoints,
            full_verify_every=full_verify_every,
            signer=signer,
        )

    # -- the three hooks the writer calls ----------------------------------------------------

    def start(self) -> Finding | None:
        """Full verify of the whole ledger, then write what a crash left undone (§5.4, §8.2)."""
        found = self._full(catch_up=True)
        self._token = self._store.tripwire()
        return found

    def before_append(self) -> Finding | None:
        """The tripwire (§8.4): has anything but this writer touched the ledger since the last check?"""
        token = self._store.tripwire()
        if token == self._token:
            return None
        found = self._full(catch_up=False)
        self._token = self._store.tripwire()
        if found is not None:
            return found
        return Finding(
            "degraded",
            "ledger_changed",
            "a ledger file changed behind the writer but the chain still verifies",
        )

    def rebaseline(self) -> None:
        """Take the tripwire's baseline again after the writer itself replaced a stored line (§3.6, §8.4).

        A tombstone changes a segment file or a row the monitor did not write through ``append``, and
        the tripwire would read that as an edit behind the writer. The caller has just checked the
        ledger (``before_append`` ran as part of the append that named the tombstone) and replaces only
        unhashed fields, so there is nothing to forgive; an outside edit made later still moves the token.
        """
        self._token = self._store.tripwire()

    def after_append(self, built: Sequence[Envelope], lines: Sequence[bytes]) -> Finding | None:
        """Record check, then checkpoints, rotation and the periodic full verify; one finding at most."""
        found = self._record_check(built[-1], lines[-1])
        if found is None:
            found = self._boundaries(built)
        if found is None or found.state != "stopped":
            self._since_full += len(built)
            elapsed = self._guard.clock.monotonic_ns() - self._full_at
            if self._since_full >= self._full_every or elapsed >= FULL_VERIFY_SECONDS * _NS:
                found = self._full(catch_up=False) or found
        self._token = self._store.tripwire()
        return found

    # -- layers -------------------------------------------------------------------------------

    def _record_check(self, env: Envelope, line: bytes) -> Finding | None:
        """Re-hash the line the sink now holds and compare it with what was written (O(1))."""
        stored = self._store.last_line()
        rec = None if stored is None else parse_line(stored)
        if stored != line.rstrip(b"\n") or rec is None or hash_of_record(rec) != env.hash:
            return Finding("stopped", "chain_broken", f"record_mismatch at seq {env.seq}")
        return None

    def _boundaries(self, built: Sequence[Envelope]) -> Finding | None:
        found: Finding | None = None
        try:
            self._flush_seal()
        except _Broken as exc:
            return exc.finding
        except (OSError, AgentgovernError) as exc:
            found = _not_written(exc)
        try:
            for env in built:
                if (env.seq + 1) % self._every == 0:
                    self._checkpoint(env)
            if self._due and self._pending is None:  # one seal in flight at a time
                self._rotate_at(built[-1].seq, built[-1].hash)
        except _Broken as exc:
            return exc.finding
        except (OSError, AgentgovernError) as exc:
            found = _not_written(exc)
        return found

    def _checkpoint(self, env: Envelope) -> None:
        """Span check since the previous checkpoint, then write this one (write-once)."""
        prev_seq = -1 if self._last is None else self._last.seq
        start = GENESIS_PREV if self._last is None else self._last.head_hash
        span = verify_chain(self._sink.read(prev_seq + 1, env.seq), first_seq=prev_seq + 1, prev_hash=start)
        # a tombstone's naming event may sit beyond the span; the full verify judges that
        breaks = [b for b in span.breaks if b.kind != "tombstone_without_event"]
        if breaks:
            raise _Broken(_stopped(breaks))
        if span.head_hash != env.hash or span.last_seq != env.seq:  # pragma: no cover - record check ran
            raise _Broken(Finding("stopped", "chain_broken", f"record_mismatch at seq {env.seq}"))
        point = Checkpoint(seq=env.seq, head_hash=env.hash, count=env.seq + 1, at=env.ts)
        if self._signer is not None:
            point = self._signer.sign_checkpoint(point)
        existing = self._store.put_checkpoint(point.seq, point.to_body())
        if existing is not None:
            self._same_checkpoint(point, existing)
        self._last = point
        self._open.checkpoints += 1
        if self._open.checkpoints >= self._segment_checkpoints or (
            self._store.active_bytes(self._open.first_seq) >= SEGMENT_MAX_BYTES
        ):
            self._due = True

    @staticmethod
    def _same_checkpoint(point: Checkpoint, existing: bytes) -> None:
        try:
            old = parse_checkpoint(existing)
        except ValueError:
            old = None
        if old is None or old.core() != point.core():
            raise _Broken(Finding("stopped", "chain_broken", f"checkpoint_head_mismatch at seq {point.seq}"))

    def _seal(self, seg: Segment) -> None:
        if self._signer is not None:
            seg = self._signer.sign_segment(seg)
        existing = self._store.put_seal(seg.id, seg.to_body())
        if existing is not None:
            try:
                old = parse_segment(existing)
            except ValueError:
                old = None
            if old is None or old.core() != seg.core():
                raise _Broken(
                    Finding("stopped", "chain_broken", f"segment_head_mismatch at seq {seg.last_seq}")
                )

    def _flush_seal(self) -> None:
        """Store the seal of the segment already rotated away from; kept for a retry when it fails."""
        if self._pending is None:
            return
        try:
            self._seal(self._pending)
        except _Broken:
            self._pending = None
            raise
        self._pending = None

    # -- the full verify ----------------------------------------------------------------------

    def _full(self, *, catch_up: bool) -> Finding | None:
        """Verify the whole ledger against its checkpoints and seals; with ``catch_up``, finish a crash."""
        self._since_full = 0
        self._full_at = self._guard.clock.monotonic_ns()
        try:
            return self._verify_all(catch_up=catch_up)
        except AgentgovernError as exc:  # a segment or sidecar that cannot be read at all
            return Finding("stopped", exc.reason, exc.message)

    def _verify_all(self, *, catch_up: bool) -> Finding | None:
        checkpoints = self._store.checkpoint_bodies()
        seals = self._store.seal_bodies()
        # only a start repairs: a sidecar torn under a running writer is an edit
        torn_points = [seq for seq, body in checkpoints if catch_up and _is_torn(body)]
        torn_seals = [ident for ident, body in seals if catch_up and _is_torn(body)]
        side = parse_sidecars(
            [(s, b) for s, b in checkpoints if s not in torn_points],
            [(i, b) for i, b in seals if i not in torn_seals],
        )
        found = audit(self._sink.read(), side, self._store.segment_files(), every=self._every)
        if found.breaks:
            return _stopped(found.breaks)  # nothing is touched on a ledger that does not verify
        self._last = side.checkpoints[-1] if side.checkpoints else None
        if self._pending is None:  # else the open segment is already past the one awaiting its seal
            self._open = self._open_segment(found)
        if not catch_up:
            self._open.checkpoints = sum(1 for p in side.checkpoints if p.seq >= self._open.first_seq)
            return None
        torn: list[tuple[Literal["checkpoint", "segment"], int | str]] = [
            *(("checkpoint", seq) for seq in torn_points),
            *(("segment", ident) for ident in torn_seals),
        ]
        return self._finish(found, side, torn, frozenset(torn_points))

    def _finish(
        self,
        found: Audit,
        side: Sidecars,
        torn: list[tuple[Literal["checkpoint", "segment"], int | str]],
        dropped: frozenset[int],
    ) -> Finding | None:
        """Remove the torn sidecars of a ledger that verifies, then write what is missing."""
        try:
            for kind, key in torn:
                if not self._store.discard_torn(kind, key):
                    return Finding("stopped", "chain_broken", f"{kind}_invalid: {key}: torn sidecar")
            self._catch_up(found, side, dropped)
        except _Broken as exc:
            return exc.finding
        except (OSError, AgentgovernError) as exc:
            reason = exc.reason if isinstance(exc, AgentgovernError) else _os_reason(exc)
            return Finding("degraded", reason, "a checkpoint or segment seal could not be written at start")
        if torn:
            detail = f"{len(torn)} torn sidecar(s) saved under torn/ and written again"
            return Finding("degraded", "sidecar_recovered", detail)
        return None

    def _open_segment(self, found: Audit) -> _Open:
        """Where the open segment starts, from the plan; a sealed last file means the next one is open."""
        plan = found.plan
        if not plan:
            return _Open(segment_id(1), 0, GENESIS_PREV)
        last = plan[-1]
        if last.seal is not None:
            return _Open(segment_id(int(last.id) + 1), last.last_seq + 1, last.seal.head_hash)
        anchor = GENESIS_PREV if last.first_seq == 0 else found.seen[last.first_seq - 1][0]
        return _Open(last.id, last.first_seq, anchor)

    def _catch_up(self, found: Audit, side: Sidecars, dropped: frozenset[int] = frozenset()) -> None:
        """Write the seals and checkpoints a crash left undone, then the segment file after a seal."""
        for item in found.plan[:-1] if found.plan else []:
            if item.seal is None:
                anchor = GENESIS_PREV if item.first_seq == 0 else found.seen[item.first_seq - 1][0]
                self._seal(
                    Segment(
                        id=item.id,
                        first_seq=item.first_seq,
                        last_seq=item.last_seq,
                        head_hash=found.seen[item.last_seq][0],
                        anchor_prev=anchor,
                        sealed_at=ts_text(self._guard.now()),
                    )
                )
        self._store.rotate(self._open.ident)
        floor = self._last.seq if self._last is not None else -1
        known = list(side.checkpoints)
        missing = (s for s in found.seen if (s > floor and (s + 1) % self._every == 0) or s in dropped)
        for seq in sorted(missing):
            digest, ts = found.seen[seq]
            point = Checkpoint(seq=seq, head_hash=digest, count=seq + 1, at=ts)
            if self._signer is not None:
                point = self._signer.sign_checkpoint(point)
            existing = self._store.put_checkpoint(seq, point.to_body())
            if existing is not None:  # pragma: no cover - it was read as absent a moment ago
                self._same_checkpoint(point, existing)
            if self._last is None or point.seq > self._last.seq:
                self._last = point
            known.append(point)
        self._open.checkpoints = sum(1 for p in known if p.seq >= self._open.first_seq)
        tip, head = found.result.last_seq, found.result.head_hash
        if tip is not None and head is not None and tip >= self._open.first_seq and self._segment_full():
            self._rotate_at(tip, head)

    def _segment_full(self) -> bool:
        return self._open.checkpoints >= self._segment_checkpoints or (
            self._store.active_bytes(self._open.first_seq) >= SEGMENT_MAX_BYTES
        )

    def _rotate_at(self, seq: int, digest: str) -> None:
        """Seal the open segment at record ``seq`` and start the next (new file first, then the seal).

        Restartable: once the new file is open the sealed range is fixed, and a seal that cannot be
        stored is retried with exactly that range (``_flush_seal``). A crash first is finished at start.
        """
        current = self._open
        following = segment_id(int(current.ident) + 1)
        self._store.rotate(following)
        self._pending = Segment(
            id=current.ident,
            first_seq=current.first_seq,
            last_seq=seq,
            head_hash=digest,
            anchor_prev=current.anchor_prev,
            sealed_at=ts_text(self._guard.now()),
        )
        self._open = _Open(following, seq + 1, digest)
        self._due = False
        self._flush_seal()


def _is_torn(body: bytes) -> bool:
    """True for what a crash during a create-then-write leaves: nothing, zeros, or a cut-off object.

    A body that parses, or that ends like a complete object, is not torn: it is damage and stays a break.
    """
    if not body.strip(b"\x00"):
        return True
    if not (body == b"{" or body.startswith(b'{"')) or body.endswith(b"}"):
        return False
    try:
        json.loads(body)
    except (ValueError, RecursionError):
        return True
    return False


def _not_written(exc: OSError | AgentgovernError) -> Finding:
    reason = exc.reason if isinstance(exc, AgentgovernError) else _os_reason(exc)
    return Finding("degraded", reason, "a checkpoint or segment seal could not be written")


def _os_reason(exc: OSError) -> str:
    return "store_full" if exc.errno in (errno.ENOSPC, errno.EDQUOT) else "audit_sink_error"
