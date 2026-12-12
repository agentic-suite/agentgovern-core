"""The rejects store and its CLI handlers (design/ledger.md §9, RE-9, WBS 1.8).

Undecodable input is kept as raw bytes in ``rejects/<id>.bin`` with metadata in ``rejects/<id>.json``
(both ``0600`` in a ``0700`` directory), bounded in bytes and entries, and never exported. The ledger
holds only the evidence that a reject exists: a ``hook-error`` record ``{reject_id, size, digest,
reason}``. Reading the raw bytes, evicting, requeueing and clearing are chained ``store-access``
records, so nothing happens to a reject without a record.

The ledger is passed in by the caller (the one writer, design §5.1); this module never opens one except
in the CLI handlers, which take the writer lock and so fail fast with ``ledger_locked`` while the daemon
holds it (design §5.1, Q18).
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from agentgovern import layout
from agentgovern.canonical import digest as canonical_digest
from agentgovern.canonical import sorted_json
from agentgovern.clock import TimeGuard
from agentgovern.context import ULID_PATTERN, new_ulid
from agentgovern.errors import AgentgovernError, ExitCode
from agentgovern.record.ledger.envelope import ts_text
from agentgovern.redact import DEFAULT

if TYPE_CHECKING:
    from agentgovern.record.ledger.writer import Ledger

REJECTS_DIR = "rejects"
SCHEMA = "agentgovern.rejects.v1"
HOOK_ERROR = "agentgovern.hook-error.v1"
STORE_ACCESS = "agentgovern.store-access.v1"

#: Defaults (design §9, Proposed). Config keys are not added in M1; callers may pass their own.
DEFAULT_MAX_BYTES = 64 * 1024 * 1024
DEFAULT_MAX_ENTRIES = 1000
DEFAULT_MAX_STUBS = 1000
PREVIEW_CHARS = 2048
#: A clear of more entries is split, so one record stays well under the ledger's record size.
CLEAR_DIGESTS_PER_RECORD = 500

_ULID = re.compile(ULID_PATTERN)
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
#: The redactor's placeholder shape (``agentgovern.redact``), so a preview never ends inside one.
_PLACEHOLDER = re.compile(r"(?:secret|pii):[a-z0-9-]+\[redacted(?: x\d+)?\]")


def _clip(redacted: str) -> str:
    """Clip already-redacted text to ``PREVIEW_CHARS``; the cut moves back to before a placeholder."""
    if len(redacted) <= PREVIEW_CHARS:
        return redacted
    cut = PREVIEW_CHARS
    for found in _PLACEHOLDER.finditer(redacted):
        if found.start() >= cut:
            break
        if found.end() > cut:
            cut = found.start()
    return f"{redacted[:cut]}\n[{len(redacted) - cut} more characters not shown]"


@dataclass(frozen=True)
class Entry:
    """One reject's metadata. ``dropped`` means the bytes are gone and only this stub remains."""

    id: str
    received_at: str
    source: str
    size: int
    digest: str
    reason: str
    dropped: bool = False
    requeued_seq: int | None = None

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "received_at": self.received_at,
            "source": self.source,
            "size": self.size,
            "digest": self.digest,
            "reason": self.reason,
        }
        if self.dropped:
            out["dropped"] = True
        if self.requeued_seq is not None:
            out["status"] = "requeued"
            out["requeued_seq"] = self.requeued_seq
        return out


@dataclass(frozen=True)
class Requeued:
    """The result of a requeue: the record's ``seq`` and whether an earlier requeue had already made it."""

    seq: int
    already: bool


def is_exportable(store: Path, path: Path) -> bool:
    """False for anything under ``rejects/``. Every export and evidence path asks this first (RE-9).

    Both sides are resolved (symbolic links, ``..``, relative paths). Names alone do not settle it: on a
    case-insensitive disk two spellings are one directory, and a hard link has another name altogether,
    so what exists is also compared by identity.
    """
    root = Path(os.path.realpath(store / REJECTS_DIR))
    target = Path(os.path.realpath(path))
    chain = (target, *target.parents)
    if root in chain:
        return False
    if not root.is_dir():
        return True
    if any(p.exists() and os.path.samefile(p, root) for p in chain):
        return False
    return not (target.is_file() and any(os.path.samefile(target, held) for held in root.iterdir()))


def _bytes_digest(data: bytes) -> str:
    """Digest of raw bytes through the one hasher: the canonical digest of their base64 text."""
    return canonical_digest(base64.b64encode(data).decode("ascii"))


def _not_found(what: str) -> AgentgovernError:
    return AgentgovernError(
        "reject_not_found",
        what=what,
        now="Nothing was changed.",
        next_step="Run `agentgovern rejects list` to see the ids that exist.",
    )


def _unreadable(path: Path, why: str) -> AgentgovernError:
    return AgentgovernError(
        "store_unreadable",
        what=f"The rejects entry {path.name} cannot be read ({why}).",
        now="Nothing was changed.",
        next_step="Inspect the file by hand; agentgovern does not repair the rejects store.",
    )


class _BadEntryError(Exception):
    """Why one metadata file cannot be used."""


def _count(value: object) -> int:
    """A non-negative integer, and nothing that merely converts to one (``1e999``, ``true``, ``"3"``)."""
    if type(value) is not int or value < 0:
        raise _BadEntryError("a number is out of range or not an integer")
    return value


def _load(path: Path) -> Entry:
    """The entry in ``path``. The id is the filename's; the body must say the same or it is refused.

    No path is ever built from what the body says.
    """
    try:
        if path.is_symlink() or not path.is_file():
            raise _BadEntryError("not a regular file")
        raw = json.loads(path.read_text(encoding="utf-8"))
        if raw["id"] != path.stem:
            raise _BadEntryError("its id does not match its filename")
        if not _DIGEST.fullmatch(str(raw["digest"])):  # it is copied into the ledger by clear
            raise _BadEntryError("its digest is not a digest")
        return Entry(
            id=path.stem,
            received_at=str(raw["received_at"]),
            source=str(raw["source"]),
            size=_count(raw["size"]),
            digest=str(raw["digest"]),
            reason=str(raw["reason"]),
            dropped=bool(raw.get("dropped", False)),
            requeued_seq=None if raw.get("requeued_seq") is None else _count(raw["requeued_seq"]),
        )
    except _BadEntryError:
        raise
    except (OSError, ValueError, KeyError, TypeError, ArithmeticError, RecursionError) as exc:
        raise _BadEntryError(type(exc).__name__) from exc


def _metadata(entry: Entry) -> bytes:
    return sorted_json(entry.as_dict() | {"requeued_seq": entry.requeued_seq}).encode("utf-8")


@dataclass(frozen=True)
class Problem:
    """A metadata file that cannot be used. It is reported and left where it is."""

    name: str
    why: str


@dataclass(frozen=True)
class Scan:
    """What one pass over the directory found: usable entries (oldest first), problems and orphans.

    An orphan is a ``.bin`` that no entry holds: no metadata beside it, or metadata that says dropped.
    """

    entries: tuple[Entry, ...] = ()
    problems: tuple[Problem, ...] = ()
    orphans: tuple[Path, ...] = ()


class RejectsStore:
    """The rejects directory of one store, bounded in live bytes, live entries and stubs.

    Eviction, not refusal: when a new input would exceed a live bound, the oldest entries lose their bytes
    (a ``{dropped: true}`` stub stays). An input larger than ``max_bytes`` by itself is recorded as a stub
    only. Past ``max_stubs`` the oldest stubs are removed, so the directory never holds more than
    ``max_entries + max_stubs`` entries. Evictions, prunings and orphan removals are ``store-access``
    records, chained before anything on disk changes.
    """

    def __init__(
        self,
        store: Path,
        guard: TimeGuard,
        *,
        max_bytes: int = DEFAULT_MAX_BYTES,
        max_entries: int = DEFAULT_MAX_ENTRIES,
        max_stubs: int = DEFAULT_MAX_STUBS,
    ) -> None:
        self._store = store
        self._guard = guard
        self._max_bytes = max_bytes
        self._max_entries = max_entries
        self._max_stubs = max_stubs

    @property
    def directory(self) -> Path:
        return self._store / REJECTS_DIR

    # ------------------------------------------------------------------ reading

    def scan(self) -> Scan:
        """Read every entry. One bad file is a :class:`Problem`, never a failure of the whole store."""
        if not self.directory.is_dir():
            return Scan()
        entries: list[Entry] = []
        problems: list[Problem] = []
        for path in sorted(self.directory.glob("*.json")):
            if not _ULID.fullmatch(path.stem):
                continue
            try:
                entries.append(_load(path))
            except _BadEntryError as exc:
                problems.append(Problem(path.name, str(exc)))
        dropped = {e.id for e in entries if e.dropped}
        held = (p for p in sorted(self.directory.glob("*.bin")) if _ULID.fullmatch(p.stem) and not p.is_dir())
        orphans = tuple(p for p in held if p.stem in dropped or not p.with_suffix(".json").exists())
        return Scan(tuple(entries), tuple(problems), orphans)

    def entries(self) -> list[Entry]:
        """Every usable entry, oldest first (ULID order)."""
        return list(self.scan().entries)

    def get(self, reject_id: str) -> Entry:
        if not _ULID.fullmatch(reject_id):
            raise _not_found(f"{reject_id!r} is not a rejects id.")
        path = self.directory / f"{reject_id}.json"
        if not path.exists():
            raise _not_found(f"There is no rejects entry {reject_id}.")
        try:
            return _load(path)
        except _BadEntryError as exc:
            raise _unreadable(path, str(exc)) from exc

    def _bytes(self, entry: Entry) -> bytes:
        if entry.dropped:
            raise _not_found(f"The bytes of rejects entry {entry.id} were dropped to stay within the bounds.")
        try:
            return (self.directory / f"{entry.id}.bin").read_bytes()
        except OSError as exc:
            raise _unreadable(self.directory / f"{entry.id}.bin", type(exc).__name__) from exc

    def preview(self, reject_id: str) -> str:
        """The first ``PREVIEW_CHARS`` characters, decoded leniently and redacted. Never unredacted.

        The whole text is redacted before it is clipped, so a secret across the cut is matched whole.
        """
        data = self._bytes(self.get(reject_id))
        return _clip(DEFAULT.text(data.decode("utf-8", errors="replace")).value)

    # ------------------------------------------------------------------ writing

    def put(self, ledger: Ledger, data: bytes, *, source: str, reason: str) -> Entry:
        """Chain a ``hook-error`` record, then publish the files.

        The record comes first so that no crash can leave a reject the ledger does not know of. A crash or
        a write failure after it leaves a record whose files are missing or partial, which is the safe
        side: the evidence stands, and an orphan ``.bin`` is removed by the next put.
        """
        layout.ensure_dir(self._store, REJECTS_DIR)
        size = len(data)
        keep = size <= self._max_bytes
        self._make_room(ledger, size=size, keep=keep)
        now = self._guard.now()
        entry = Entry(
            id=new_ulid(int(now.timestamp() * 1000)),
            received_at=ts_text(now),
            source=DEFAULT.text(source).value,
            size=size,
            digest=_bytes_digest(data),
            reason=DEFAULT.text(reason).value,
            dropped=not keep,
        )
        ledger.append(
            HOOK_ERROR,
            {"reject_id": entry.id, "size": size, "digest": entry.digest, "reason": entry.reason},
        )
        bin_path = self.directory / f"{entry.id}.bin"
        meta_path = self.directory / f"{entry.id}.json"
        try:
            if keep:
                layout.create_file(bin_path, data)
            # the metadata is published last and atomically: an entry is listed only when it is whole
            layout.write_file_atomic(meta_path, _metadata(entry))
        except BaseException:
            bin_path.unlink(missing_ok=True)
            meta_path.unlink(missing_ok=True)
            raise
        return entry

    def _make_room(self, ledger: Ledger, *, size: int, keep: bool) -> None:
        """Evict, prune and sweep orphans so that the incoming entry fits every bound."""
        from agentgovern.record.ledger.writer import NewRecord  # noqa: PLC0415

        found = self.scan()
        live = [e for e in found.entries if not e.dropped]
        held = sum(e.size for e in live)
        evicted: list[Entry] = []
        while keep and live and (len(live) + 1 > self._max_entries or held + size > self._max_bytes):
            oldest = live.pop(0)
            held -= oldest.size
            evicted.append(oldest)
        stubs = sorted([e for e in found.entries if e.dropped] + evicted, key=lambda e: e.id)
        pruned = stubs[: max(len(stubs) + (not keep) - self._max_stubs, 0)]
        actions = (
            [(e.id, "evicted") for e in evicted]
            + [(e.id, "pruned") for e in pruned]
            + [(path.stem, "orphan-removed") for path in found.orphans]
        )
        if not actions:
            return
        # chained first: a crash after this leaves work the next put redoes, never a silent removal
        ledger.append_batch(
            [NewRecord(STORE_ACCESS, {"reject_id": rid, "action": action}) for rid, action in actions]
        )
        gone = {e.id for e in pruned}
        for e in evicted:
            if e.id not in gone:
                layout.write_file_atomic(self.directory / f"{e.id}.json", _metadata(replace(e, dropped=True)))
                (self.directory / f"{e.id}.bin").unlink(missing_ok=True)
        for e in pruned:
            (self.directory / f"{e.id}.bin").unlink(missing_ok=True)
            (self.directory / f"{e.id}.json").unlink(missing_ok=True)
        for path in found.orphans:
            path.unlink(missing_ok=True)

    def read_raw(self, ledger: Ledger, reject_id: str) -> bytes:
        """The unredacted bytes. The ``store-access`` record is chained before the bytes are returned."""
        entry = self.get(reject_id)
        data = self._bytes(entry)
        ledger.append(STORE_ACCESS, {"reject_id": entry.id, "action": "raw-inspect"})
        return data

    def requeue(
        self, ledger: Ledger, reject_id: str, *, resubmit: Callable[[bytes], int] | None = None
    ) -> Requeued:
        """Re-submit once; a second call returns the first call's ``seq`` and appends nothing.

        ``resubmit`` is the intake path (M2): it takes the bytes and returns the new record's ``seq``.
        Without it (M1, no intake yet) the requeue itself is recorded as a ``store-access`` record
        ``requeue`` and its ``seq`` is the result.
        """
        entry = self.get(reject_id)
        if entry.requeued_seq is not None:
            return Requeued(entry.requeued_seq, already=True)
        data = self._bytes(entry)
        if resubmit is not None:
            seq = resubmit(data)
        else:
            seq = ledger.append(STORE_ACCESS, {"reject_id": entry.id, "action": "requeue"}).seq
        layout.write_file_atomic(
            self.directory / f"{entry.id}.json", _metadata(replace(entry, requeued_seq=seq))
        )
        return Requeued(seq, already=False)

    def clear(self, ledger: Ledger, *, reason: str) -> list[Entry]:
        """Remove every usable entry, chaining one ``store-access`` record first.

        The record is ``{action: "clear", count, digests, reason}``, never bytes. More than
        ``CLEAR_DIGESTS_PER_RECORD`` entries are split over several records, appended as one batch.
        Problem entries are left for a human.
        """
        from agentgovern.record.ledger.writer import NewRecord  # noqa: PLC0415

        found = self.entries()
        if not found:
            return []
        why = DEFAULT.text(reason).value
        step = CLEAR_DIGESTS_PER_RECORD
        chunks = [found[i : i + step] for i in range(0, len(found), step)]
        ledger.append_batch(
            [
                NewRecord(
                    STORE_ACCESS,
                    {"action": "clear", "count": len(c), "digests": [e.digest for e in c], "reason": why},
                )
                for c in chunks
            ]
        )
        for e in found:
            (self.directory / f"{e.id}.bin").unlink(missing_ok=True)
            (self.directory / f"{e.id}.json").unlink(missing_ok=True)
        return found


# ---------------------------------------------------------------------------- CLI handlers


def _resolve(args: argparse.Namespace) -> tuple[Path, Any]:
    from agentgovern.config import load_default  # noqa: PLC0415

    flag = Path(args.home) if getattr(args, "home", None) else None
    found = layout.resolve_store(flag=flag, env=dict(os.environ), cwd=Path.cwd(), home=Path.home())
    layout.check_store_owner(found.path)  # AP-79: nothing in another user's store is read
    effective = load_default(cwd=Path.cwd(), home=Path.home(), env=dict(os.environ), flags={}, home_flag=flag)
    return found.path, effective.config


def _guard(store: Path) -> TimeGuard:
    from agentgovern.clock import SystemClock  # noqa: PLC0415
    from agentgovern.doctor import HIGH_WATER_FILE  # noqa: PLC0415

    return TimeGuard(SystemClock(), store / HIGH_WATER_FILE)


def _open_ledger(store: Path, config: Any, guard: TimeGuard) -> Ledger:  # noqa: ANN401 - Config
    from agentgovern.record.ledger.writer import open_ledger  # noqa: PLC0415

    return open_ledger(store, config, guard=guard)


def _confirm_or_refuse(question: str, *, yes: bool = False, allow_yes: bool = False) -> None:
    """``yes`` or an answered prompt at a TTY; anything else is ``confirmation_required`` (PRD 19)."""
    from agentgovern import cli  # noqa: PLC0415

    if yes:
        return
    if cli._stdin_is_tty() and cli._confirm(question):
        return
    raise AgentgovernError(
        "confirmation_required",
        what="The confirmation was not given.",
        now="Nothing was written and nothing was shown.",
        next_step=f"Answer y at the prompt in a terminal{', or pass --yes' if allow_yes else ''}.",
    )


def _view(entry: Entry) -> dict[str, Any]:
    return entry.as_dict()


def _warn(problems: tuple[Problem, ...]) -> None:
    for problem in problems:
        print(
            f"warning: skipped {problem.name} ({problem.why}); it was left where it is. Inspect it by hand.",
            file=sys.stderr,
        )


def cmd_list(args: argparse.Namespace) -> int:
    store, _ = _resolve(args)
    found = RejectsStore(store, _guard_readonly()).scan()
    entries = found.entries
    if args.json:
        doc: dict[str, Any] = {"schema": SCHEMA, "entries": [_view(e) for e in entries]}
        if found.problems:
            doc["problems"] = [{"file": p.name, "why": p.why} for p in found.problems]
        print(sorted_json(doc))
        return ExitCode.OK
    _warn(found.problems)
    if not entries:
        print("no rejected input")
    elif args.plain:
        for e in entries:
            print(e.id)
    else:
        for e in entries:
            state = "dropped" if e.dropped else ("requeued" if e.requeued_seq is not None else "held")
            print(f"{e.id}  {e.received_at}  {e.size} bytes  {state}  {e.source}  {e.reason}")
    return ExitCode.OK


def _guard_readonly() -> TimeGuard:
    from agentgovern.clock import SystemClock  # noqa: PLC0415

    return TimeGuard(SystemClock())  # reads only: no high-water file is loaded or written


def cmd_inspect(args: argparse.Namespace) -> int:
    store, config = _resolve(args)
    if args.raw:
        rs = RejectsStore(store, _guard_readonly())
        entry = rs.get(args.id)
        _confirm_or_refuse(f"Show the unredacted bytes of {entry.id}? This is recorded in the ledger.")
        guard = _guard(store)
        with _open_ledger(store, config, guard) as ledger:
            data = RejectsStore(store, guard).read_raw(ledger, entry.id)
        sys.stdout.flush()
        sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()
        return ExitCode.OK
    rs = RejectsStore(store, _guard_readonly())
    entry = rs.get(args.id)
    shown = rs.preview(entry.id) if not entry.dropped else ""
    if args.json:
        print(sorted_json({"schema": SCHEMA, "entry": _view(entry), "preview": shown}))
    else:
        for key, value in _view(entry).items():
            print(f"{key}: {value}")
        if shown:
            print("preview (redacted):")
            print(shown)
    return ExitCode.OK


def cmd_requeue(args: argparse.Namespace) -> int:
    store, config = _resolve(args)
    rs = RejectsStore(store, _guard_readonly())
    entry = rs.get(args.id)
    if args.dry_run:
        would = entry.requeued_seq is None
        if would:
            rs._bytes(entry)  # refuses a dropped entry exactly as the real run would
        if args.json:
            doc = {"schema": SCHEMA, "id": entry.id, "dry_run": True, "would_requeue": would}
            print(sorted_json(doc | {"seq": entry.requeued_seq}))
        elif would:
            print(f"would requeue it: {entry.id}")
        else:
            print(f"would not change anything, already requeued at seq {entry.requeued_seq}: {entry.id}")
        return ExitCode.OK
    guard = _guard(store)
    with _open_ledger(store, config, guard) as ledger:
        result = RejectsStore(store, guard).requeue(ledger, entry.id)
    if args.json:
        print(sorted_json({"schema": SCHEMA, "id": entry.id, "seq": result.seq, "already": result.already}))
    else:
        verb = "was already requeued" if result.already else "requeued"
        print(f"{entry.id} {verb}; recorded at seq {result.seq}")
        if not result.already:
            print("note: intake does not exist in this release, so the requeue is recorded, not re-processed")
    return ExitCode.OK


def cmd_clear(args: argparse.Namespace) -> int:
    reason = (args.reason or "").strip()
    if not reason:
        raise AgentgovernError(
            "reason_required",
            what="`rejects clear` needs a reason, and none was given.",
            now="Nothing was changed.",
            next_step="Pass --reason TEXT saying why the rejects are cleared.",
        )
    store, config = _resolve(args)
    if args.dry_run:
        found = RejectsStore(store, _guard_readonly()).scan()
        count = len(found.entries)
        if args.json:
            print(sorted_json({"schema": SCHEMA, "dry_run": True, "would_clear": count}))
        else:
            print(f"would clear {count} rejected input(s)")
        _warn(found.problems)
        return ExitCode.OK
    guard = _guard(store)
    # the lock is taken before counting, so what was confirmed is what is cleared
    with _open_ledger(store, config, guard) as ledger:
        rs = RejectsStore(store, guard)
        found = rs.scan()
        _warn(found.problems)
        cleared: list[Entry] = []
        if found.entries:
            question = f"Delete {len(found.entries)} rejected input(s) for good?"
            _confirm_or_refuse(question, yes=args.yes, allow_yes=True)
            cleared = rs.clear(ledger, reason=reason)
    if args.json:
        print(sorted_json({"schema": SCHEMA, "cleared": len(cleared), "ids": [e.id for e in cleared]}))
    elif cleared:
        print(f"cleared {len(cleared)} rejected input(s)")
    else:
        print("nothing to clear")
    return ExitCode.OK
