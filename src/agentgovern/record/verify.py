"""``agentgovern verify``: offline recompute of the ledger chain and the ``agentgovern.verify.v1`` report.

Design/ledger.md §13 (WBS 1.9). Verification never trusts the writer: it takes no lock, writes nothing and
recomputes every hash from the stored bytes, so it works with the daemon stopped, killed or compromised.
Pure chain work is ``record/ledger/chain.py``; the checkpoint and seal cross-check (§13.2 steps 8 and 9) is
``record/ledger/checkpoint.py::audit``; signature labels are ``record/sign/checkpoints.py`` and
``record/sign/rotation.py``. This module reads the store (either sink, read-only), joins those pieces, builds
the report and maps the verdict to one exit code.

Two things are decided here and nowhere else:

* **The headline** (``signature_result``) is the weakest result of every checkpoint, segment seal and key
  rotation record, never the strongest (§11.6); a chain or checkpoint that does not verify is ``invalid``.
  A self-attested signature is always "integrity only (self-attested)": it never reads as attribution and
  never consults the trust store.
* **The exit code** is the worst of every outcome by PRD 19 §2 (``errors.resolve``): a break, an invalid
  signature or an untrusted key is 6; a gap, a torn tail, a ``key unavailable`` or a coverage window that
  was never closed is 7; an unreadable store or an unknown format is 4.
"""

from __future__ import annotations

import sqlite3
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, BinaryIO

from agentgovern.canonical import canonical_bytes, sorted_json
from agentgovern.errors import AgentgovernError, ExitCode, reason, resolve
from agentgovern.record.ledger import chain as chain_rules
from agentgovern.record.ledger.chain import (
    BREAK_REASONS,
    Break,
    ChainResult,
    OversizeLine,
    RawRecord,
    TypeCheck,
    parse_line,
)
from agentgovern.record.ledger.checkpoint import (
    Checkpoint,
    Segment,
    Sidecars,
    audit,
    is_mixed_store,
    parse_sidecars,
    read_sidecars,
)
from agentgovern.record.ledger.checkpoint import _sqlite_ro as open_sqlite_readonly
from agentgovern.record.ledger.sink import Sink
from agentgovern.record.ledger.sqlite import DB_NAME
from agentgovern.record.ledger.state import CHANGE_KINDS, WINDOW_KINDS, type_of
from agentgovern.record.sign.checkpoints import (
    PURPOSE,
    SignatureResult,
    store_has_ledger_key,
    verify_checkpoint_signature,
    verify_segment_signature,
    weakest,
)
from agentgovern.record.sign.keys import b64u_decode
from agentgovern.record.sign.rotation import EVENT_TYPE, SupersededTrust, superseded_at, verify_rotation
from agentgovern.record.sign.trust import TrustStore, resolve_public_key

REPORT_SCHEMA = "agentgovern.verify.v1"

#: ``<ledger dir>/seg-<id>.jsonl``, read in name order (design §4.3; ids are zero-padded).
SEGMENT_GLOB = "seg-*.jsonl"

NOT_COVERED = "an action that bypasses every hook, the proxy and the credential layer is not recorded"

#: ``leak_free`` is ``verify-privacy`` (0.1.1, RE-43): reported as not checked, never left silent.
NOT_CHECKED = "not_checked"

#: Recorder-state event types (design §7.2) mapped to the short kind the report prints.
_STATE_KINDS = {type_of(kind): kind for kind in (*CHANGE_KINDS, *WINDOW_KINDS)}
_WINDOW_OPEN = "coverage-window-open"

#: Reason code behind a break kind the chain verifier does not know (checkpoint and segment breaks).
_SIDECAR_REASONS = {"store_unreadable": "store_unreadable"}
#: Reason code behind each signature label that fails (PRD 19 §2 record row, design §11.6).
_SIGNATURE_REASONS = {
    "bad_signature": "chain_broken",
    "untrusted_key": "trust_untrusted_key",
    "key_unavailable": "verify_incomplete",
}
_CHECKPOINT_BREAKS = ("checkpoint_", "chain_shorter_than_checkpoint")
_SEAL_BREAKS = ("segment_", "chain_shorter_than_seal")


def _exit_of(code: str) -> ExitCode:
    return reason(code).exit or ExitCode.INTEGRITY


def forensic_statement(*, checkpoints: int, seals: int, anchored_to: int | None = None) -> str:
    """What the chain proves and does not (design §13.6, PRD 22 §5), and what this run checked with."""
    base = (
        "This chain proves append-order integrity relative to what the verifier holds. It does not prove "
        "that an attacker with disk access did not rewrite the chain before a checkpoint was anchored "
        "outside their reach, nor that an unrecorded action did not happen."
    )
    if checkpoints == 0 and seals == 0:
        return (
            base + " This run found no checkpoint and no segment seal, so nothing anchors the chain: "
            "a rewrite with recomputed hashes would not be detected."
        )
    tail = (
        ""
        if anchored_to is None
        else f" Records after seq {anchored_to}, the last one a checkpoint or seal covers, can be removed "
        "without this run detecting it."
    )
    return (
        base + f" This run checked {checkpoints} checkpoint(s) and {seals} segment seal(s) against the "
        "chain. A self-attested signature proves the file was not changed since it was signed by whoever "
        "held the key, nothing more. A checkpoint file that was deleted is not detected by this run." + tail
    )


# --- the report --------------------------------------------------------------------------------


@dataclass
class Report:
    """One verification: the chain, its sidecar cross-check, signature results and the run join."""

    chain: ChainResult
    breaks: list[Break] = field(default_factory=list)
    ledger_id: str | None = None
    format: int | None = None
    tail_bytes: int = 0
    run: dict[str, Any] | None = None
    checkpoints: list[dict[str, Any]] = field(default_factory=list)
    segments: list[dict[str, Any]] = field(default_factory=list)
    rotations: list[dict[str, Any]] = field(default_factory=list)
    results: list[SignatureResult] = field(default_factory=list)
    windows: dict[tuple[int, str], dict[str, int | None]] = field(default_factory=dict)
    warnings: list[Break] = field(default_factory=list)
    recorder_state: list[dict[str, Any]] = field(default_factory=list)
    coverage_problems: list[Break] = field(default_factory=list)
    saw_window: bool = False

    @property
    def intact(self) -> bool:
        return not self.breaks

    @property
    def first_bad_seq(self) -> int | None:
        """Lowest ``seq`` that fails; a sidecar problem has no position (seq -1) and is not a candidate."""
        return min((b.seq for b in self.breaks if b.seq >= 0), default=None)

    @property
    def truncated_tail(self) -> dict[str, int | None] | None:
        if not self.tail_bytes:
            return None
        return {"bytes": self.tail_bytes, "after_seq": self.chain.last_seq}

    @property
    def incomplete(self) -> bool:
        """A gap, a torn tail or a coverage window that was never closed: something is missing."""
        return bool(self.chain.gaps or self.tail_bytes or self.coverage_problems)

    @property
    def complete(self) -> str:
        """``no`` when something is missing; ``yes`` only on continuous recorded coverage; else ``unknown``.

        ``yes`` needs an intact chain, at least one coverage window, windows that open and close in turn
        and no gap or torn tail (design §13.3). With no windows there is no ground truth: ``unknown``,
        never 100% (PRD 22 §3).
        """
        if self.incomplete:
            return "no"
        return "yes" if self.intact and self.saw_window else "unknown"

    @property
    def signature(self) -> SignatureResult:
        """The headline: ``invalid`` when anything fails to verify, else the weakest result (§11.6)."""
        if not self.breaks:
            return weakest(self.results)
        if any(self._break_exit(b) == ExitCode.INTEGRITY for b in self.breaks):
            return SignatureResult(
                "bad_signature", "the chain, a checkpoint or a segment seal does not verify"
            )
        # unreadable or unsupported (exit 4): keep a failing result, never claim a positive one
        found = weakest(self.results)
        return found if found.failing else SignatureResult("unsigned", "nothing could be verified")

    @staticmethod
    def _break_exit(item: Break) -> ExitCode:
        return _exit_of(BREAK_REASONS.get(item.kind) or _SIDECAR_REASONS.get(item.kind, "chain_broken"))

    @property
    def exit_code(self) -> ExitCode:
        """Worst applicable exit through ``errors.resolve``: INTEGRITY > FAIL_CLOSED > INCOMPLETE > OK."""
        codes = [self._break_exit(b) for b in self.breaks]
        codes += [_exit_of(_SIGNATURE_REASONS[r.label]) for r in self.results if r.failing]
        if self.incomplete:
            codes.append(_exit_of("verify_incomplete"))
        return resolve(codes)

    def _break_dicts(self) -> list[dict[str, Any]]:
        return [
            {
                "seq": b.seq if b.seq >= 0 else None,
                "kind": b.kind,
                "detail": b.detail,
                "window": self.windows.get((b.seq, b.kind)),
            }
            for b in self.breaks
        ]

    def _checkpoint_verdict(self) -> str:
        if not self.checkpoints and not self.segments:
            return "none"
        bad = any(not item["matches_chain"] for item in (*self.checkpoints, *self.segments))
        if bad or any(b.seq < 0 for b in self.breaks):
            return "no"
        return "yes" if self.checkpoints else "none"

    def _anchored_to(self) -> int | None:
        """The highest seq any checkpoint or seal names."""
        seqs = [item["seq"] for item in self.checkpoints] + [item["last_seq"] for item in self.segments]
        return max(seqs, default=None)

    def to_dict(self) -> dict[str, Any]:
        res = self.chain
        head = self.signature
        return {
            "schema": REPORT_SCHEMA,
            "ledger_id": self.ledger_id,
            "format": self.format,
            "records": res.records,
            "range": {"first_seq": res.first_seq, "last_seq": res.last_seq},
            "head_hash": res.head_hash,
            "verdicts": {
                "intact": "yes" if self.intact else "no",
                "complete": self.complete,
                "leak_free": NOT_CHECKED,
                "checkpoints": self._checkpoint_verdict(),
            },
            "signature_result": head.display,
            "first_bad_seq": self.first_bad_seq,
            "breaks": self._break_dicts(),
            "checkpoints": self.checkpoints,
            "segments": self.segments,
            "rotations": self.rotations,
            "gaps": list(res.gaps),
            "tombstones": list(res.tombstones),
            "purges": list(res.purges),
            "recorder_state": self.recorder_state,
            "truncated_tail": self.truncated_tail,
            "warnings": [
                {"seq": w.seq, "kind": w.kind, "detail": w.detail}
                for w in sorted([*res.warnings, *self.warnings, *self.coverage_problems], key=lambda w: w.seq)
            ],
            "run": self.run,
            "not_covered": [NOT_COVERED],
            "forensic_statement": forensic_statement(
                checkpoints=len(self.checkpoints), seals=len(self.segments), anchored_to=self._anchored_to()
            ),
            "exit": int(self.exit_code),
        }

    def to_json(self) -> str:
        return sorted_json(self.to_dict())


# --- reading the store -------------------------------------------------------------------------


def _unreadable(what: str, *, cause: str | None = None) -> AgentgovernError:
    return AgentgovernError(
        "store_unreadable",
        what=what + (f" ({cause})" if cause else ""),
        now="Nothing was verified and nothing changed",
        next_step="Check the store path and permissions, or pass --home to name the store",
    )


class SegmentLines:
    """Complete lines of ``seg-*.jsonl`` files in order. Bytes after the last ``\\n`` are the torn tail.

    Read-only and lock-free, and never holds more than ``chain.MAX_LINE_BYTES`` of one line.
    ``tail_bytes`` is only meaningful once the iterator is exhausted.
    """

    def __init__(self, ledger_dir: Path) -> None:
        self.tail_bytes = 0
        self._files = sorted(ledger_dir.glob(SEGMENT_GLOB))  # a missing directory lists nothing
        if not self._files:
            raise _unreadable(f"No ledger segment was found in {ledger_dir}")

    @property
    def files(self) -> list[tuple[str, int]]:
        """``[(segment id, complete lines)]``: where each seal's range must land (design §13.2 step 9)."""
        out: list[tuple[str, int]] = []
        for path in self._files:
            try:
                count = 0
                with path.open("rb") as handle:
                    while chunk := handle.read(1 << 16):
                        count += chunk.count(b"\n")
            except OSError as exc:
                raise _unreadable(
                    f"The ledger segment {path.name} could not be read", cause=type(exc).__name__
                ) from exc
            out.append((path.name[len("seg-") : -len(".jsonl")], count))
        return out

    def __iter__(self) -> Iterator[bytes]:
        for index, path in enumerate(self._files):
            try:
                with path.open("rb") as handle:
                    yield from self._lines(handle, is_last=index == len(self._files) - 1)
            except OSError as exc:
                raise _unreadable(
                    f"The ledger segment {path.name} could not be read", cause=type(exc).__name__
                ) from exc

    def _lines(self, handle: BinaryIO, *, is_last: bool) -> Iterator[bytes]:
        limit = chain_rules.MAX_LINE_BYTES
        while line := handle.readline(limit + 2):  # the line, its newline, and one byte to see an excess
            ended = line.endswith(b"\n")
            size = len(line) - ended
            if size > limit and not ended:  # skip the rest without keeping it
                while chunk := handle.readline(1 << 16):
                    ended = chunk.endswith(b"\n")
                    size += len(chunk) - ended
                    if ended:
                        break
            if not ended and is_last:
                self.tail_bytes = size  # a partial final line: ignored, reported (§5.4)
            elif size > limit:
                yield OversizeLine()
            else:
                yield line[:-1] if ended else line  # unterminated in a sealed segment: the chain judges it


def _open_db(path: Path) -> sqlite3.Connection:
    return open_sqlite_readonly(path)


class SqliteLines:
    """Stored lines of ``ledger.db`` in ``seq`` order, read-only and without the writer or its lock.

    The writer stores each line as a BLOB. A row of another type is handed on in a form the chain
    refuses. A SQLite ledger has no torn tail: a transaction is whole or absent (design §5.4).
    """

    tail_bytes = 0
    files: list[tuple[str, int]] = []  # noqa: RUF012 - segments are logical ranges, seals say where

    #: Type, then the bytes only when they are within the bound (never loaded otherwise).
    _QUERY = (
        "SELECT typeof(line), CASE WHEN length(CAST(line AS BLOB)) <= ? THEN CAST(line AS BLOB) END "
        "FROM records ORDER BY seq"
    )

    def __init__(self, path: Path) -> None:
        self._path = path

    def __iter__(self) -> Iterator[bytes]:
        try:
            con = _open_db(self._path)
            try:
                for kind, line in con.execute(self._QUERY, (chain_rules.MAX_LINE_BYTES,)):
                    if kind == "null":
                        yield b""
                    elif line is None:
                        yield OversizeLine()
                    elif kind == "blob":
                        yield line + b"\n"  # the chain drops one newline: a stored one is then seen
                    else:
                        yield line + b" "  # not a BLOB: never the canonical bytes
            finally:
                con.close()
        except sqlite3.Error as exc:
            raise _unreadable(
                f"The ledger database {self._path.name} could not be read", cause=type(exc).__name__
            ) from exc


def _stored_sidecars(db: Path) -> Sidecars:
    """Checkpoints and seals of ``ledger.db``; a body that is not a BLOB within the bound is a problem."""
    limit = chain_rules.MAX_LINE_BYTES
    body = f"CASE WHEN typeof(body) = 'blob' AND length(body) <= {limit} THEN body END"
    try:
        con = _open_db(db)
        try:
            points = con.execute(f"SELECT seq, {body} FROM checkpoints").fetchall()  # noqa: S608
            seals = con.execute(f"SELECT CAST(id AS TEXT), {body} FROM segments").fetchall()  # noqa: S608
        finally:
            con.close()
    except sqlite3.Error as exc:
        return Sidecars(problems=[f"store_unreadable: {type(exc).__name__}"])
    side = parse_sidecars(
        [(seq, data) for seq, data in points if data is not None],
        [(str(ident), data) for ident, data in seals if data is not None],
    )
    side.problems += [
        f"checkpoint_invalid: seq {seq}: the stored body has the wrong type or size"
        for seq, data in points
        if data is None
    ]
    side.problems += [
        f"segment_invalid: {ident}: the stored body has the wrong type or size"
        for ident, data in seals
        if data is None
    ]
    return side


def _printable(text: str) -> str:
    return text.encode("utf-8", "backslashreplace").decode("utf-8")


def _encodable(item: Checkpoint | Segment) -> bool:
    try:
        canonical_bytes(item.model_dump(mode="python"))
    except (ValueError, TypeError, RecursionError):
        return False
    return True


def _load_sidecars(ledger_dir: Path) -> Sidecars:
    """``read_sidecars``, made total: what cannot be signed over or printed becomes a problem."""
    db = ledger_dir / DB_NAME
    try:
        side = _stored_sidecars(db) if db.is_file() else read_sidecars(ledger_dir)
    except OSError as exc:
        raise _unreadable("A checkpoint or segment seal could not be read", cause=type(exc).__name__) from exc
    out = Sidecars(problems=[_printable(problem) for problem in side.problems])
    if db.is_file() and is_mixed_store(ledger_dir):  # only the database is read: the files are unchecked
        out.problems.append(f"store_mixed: {DB_NAME} and seg-*.jsonl are both present")
    for point in side.checkpoints:
        if _encodable(point):
            out.checkpoints.append(point)
        else:
            out.problems.append(f"checkpoint_invalid: seq {point.seq}: a field has no canonical form")
    for seal in side.seals:
        if _encodable(seal):
            out.seals.append(seal)
        else:
            out.problems.append(f"segment_invalid: {_printable(seal.id)}: a field has no canonical form")
    return out


# --- one pass over the lines -------------------------------------------------------------------


def _text(value: object) -> str | None:
    """``value`` when it is a string a report can carry (no lone surrogate), else ``None``."""
    if not isinstance(value, str):
        return None
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return None
    return value


def _signable(payload: Mapping[str, Any]) -> bool:
    try:
        canonical_bytes(payload)
    except (ValueError, TypeError, RecursionError):
        return False
    return True


@dataclass
class _Seen:
    """What the single pass collects besides the chain verdict: genesis facts, run ids, recorder state,
    key rotations and the types the registry does not know."""

    is_registered: TypeCheck | None = None
    ledger_id: str | None = None
    format: int | None = None
    runs: list[tuple[int, str, str | None, str | None]] = field(default_factory=list)  # seq,type,run,parent
    want_runs: bool = False
    rotations: list[tuple[int, Mapping[str, Any]]] = field(default_factory=list)
    states: list[tuple[int, str, str | None, str | None]] = field(default_factory=list)  # seq,kind,key,digest
    unregistered: list[Break] = field(default_factory=list)
    reformatted: list[Break] = field(default_factory=list)
    next_seq: int = 0

    def note_form(self, data: bytes, rec: Mapping[str, Any]) -> None:
        """A stored line must be byte for byte the canonical form of what it parses to (design §3.1).

        Anything else (another encoding, whitespace, a duplicate key) was not written by the writer. One
        with no canonical form at all is the chain's break.
        """
        seq = rec.get("seq")
        where = seq if isinstance(seq, int) and 0 <= seq < 2**63 else self.next_seq
        self.next_seq = where + 1
        try:
            same = data.removesuffix(b"\n") == canonical_bytes(rec)
        except (ValueError, TypeError, RecursionError):
            return
        if not same:
            self.reformatted.append(
                Break(where, "invalid_record", "the stored line is not the canonical form of the record")
            )

    def note(self, rec: Mapping[str, Any]) -> None:
        seq = rec.get("seq")
        kind = _text(rec.get("type"))
        payload = rec.get("payload")
        digest_of_record = _text(rec.get("hash"))
        if seq == 0 and digest_of_record is not None:
            self.ledger_id = digest_of_record.removeprefix("sha256:")[:16]
            fmt = payload.get("format") if isinstance(payload, dict) else None
            self.format = fmt if isinstance(fmt, int) and not isinstance(fmt, bool) else None
        if not isinstance(seq, int) or kind is None:
            return
        if self.is_registered is not None and not self.is_registered(kind):
            self.unregistered.append(
                Break(seq, "unregistered_type", f"event type {kind!r} is not registered")
            )
        if kind == EVENT_TYPE and isinstance(payload, dict) and _signable(payload):
            self.rotations.append((seq, payload))
        elif kind in _STATE_KINDS:
            key = payload.get("key") if isinstance(payload, dict) else None
            digest = payload.get("config_digest") if isinstance(payload, dict) else None
            self.states.append((seq, _STATE_KINDS[kind], _text(key), _text(digest)))
        ctx = rec.get("ctx")
        if self.want_runs and isinstance(ctx, dict) and _text(ctx.get("run_id")) is not None:
            self.runs.append((seq, kind, ctx["run_id"], _text(ctx.get("parent_run_id"))))


def _line_of(record: Mapping[str, Any]) -> bytes:
    """A dict handed in by a caller, as a line; one with no canonical form stays one the chain refuses."""
    try:
        return canonical_bytes(record)
    except (ValueError, TypeError, RecursionError):
        pass
    try:
        return sorted_json(record).encode("utf-8", "surrogatepass")
    except (ValueError, TypeError, RecursionError):
        return b""


def _noted(lines: Iterable[RawRecord], seen: _Seen) -> Iterator[bytes]:
    """Hand every line to ``audit`` as bytes, noting what ``_Seen`` needs on the way."""
    for raw in lines:
        if isinstance(raw, Mapping):
            data = _line_of(raw)
        else:
            data = raw.encode("utf-8", "surrogatepass") if isinstance(raw, str) else raw
        rec = parse_line(data)
        if rec is not None:  # an unparseable line is the chain's invalid_record
            seen.note(rec)
            seen.note_form(data, rec)
        else:
            seen.next_seq += 1
        yield data


def _join_run(seen: _Seen, run: str, *, children: bool) -> dict[str, Any]:
    """Select the records of ``run`` and, unless ``children`` is off, of its descendants (Q26)."""
    parents = {rid: parent for _, _, rid, parent in seen.runs if parent is not None and rid is not None}
    ids = {run}
    while children:
        grown = {rid for rid, parent in parents.items() if parent in ids} - ids
        if not grown:
            break
        ids |= grown
    chosen = [(seq, kind) for seq, kind, rid, _ in seen.runs if rid in ids]
    if not chosen or not any(rid == run for _, _, rid, _ in seen.runs):
        raise AgentgovernError(
            "identifier_invalid",
            what=f"No record in the ledger carries the run id {run!r}",
            now="Nothing was reported",
            next_step="Check the run id; `agentgovern verify` without --run lists the whole chain",
        )
    seqs = [seq for seq, _ in chosen]
    return {
        "id": run,
        "include_children": children,
        "run_ids": sorted(ids),
        "records": len(chosen),
        "first_seq": min(seqs),
        "last_seq": max(seqs),
        "types": dict(sorted(Counter(kind for _, kind in chosen).items())),
    }


# --- checkpoints, seals, rotations ---------------------------------------------------------------


@dataclass(frozen=True)
class Anchors:
    """What a verifier brings besides the chain: sidecars, the trust store and where public keys live."""

    sidecars: Sidecars = field(default_factory=Sidecars)
    trust: TrustStore = field(default_factory=TrustStore)
    keys_dir: Path | None = None  # the store root: ``keys/published/<key_id>.pub`` lives under it
    files: Sequence[tuple[str, int]] = ()


def _public_key(anchors: Anchors, key_id: str | None, known: Mapping[str, bytes]) -> bytes | None:
    if key_id is None:
        return None
    if anchors.keys_dir is None:
        return known.get(key_id)
    try:
        return resolve_public_key(anchors.keys_dir, key_id, known)
    except (ValueError, RecursionError):
        return b""  # a key file that cannot be read: the signature does not verify


#: Rotation labels whose record may retire the old key: both signatures verified and, when trust is
#: consulted, the old key accepted (M1-CR-SIGN-03).
_HONOURED_ROTATIONS = frozenset({"self", "keyed"})


def _rotation_trust(payload: Mapping[str, Any], anchors: Anchors) -> TrustStore | None:
    """The trust store when this rotation is an attribution question, else ``None`` (integrity only).

    It is one when any checkpoint or seal claims ``keyed``, or a trust entry names either key. A
    self-attested store that rotated its key is not ``untrusted_key`` for having no trust file
    (M1-CR-SIGN-04).
    """
    side = anchors.sidecars
    claims = [c.attestation for c in side.checkpoints] + [seal.attestation for seal in side.seals]
    if "keyed" in claims:
        return anchors.trust
    ids = {payload.get("old_key_id"), payload.get("new_key_id")}
    return anchors.trust if any(entry.key_id in ids for entry in anchors.trust.entries) else None


def _requires_signatures(anchors: Anchors) -> bool:
    """A store with a ledger key, or any signed checkpoint or seal, must be signed (M1-CR-SIGN-01)."""
    side = anchors.sidecars
    if any(c.sig is not None for c in side.checkpoints) or any(s.sig is not None for s in side.seals):
        return True
    return anchors.keys_dir is not None and store_has_ledger_key(anchors.keys_dir)


def _rotation_results(
    seen: _Seen, anchors: Anchors
) -> tuple[list[dict[str, Any]], list[SignatureResult], dict[str, bytes]]:
    """Label each rotation record in ledger order; keys a valid record introduces can verify later ones."""
    entries: list[dict[str, Any]] = []
    results: list[SignatureResult] = []
    known: dict[str, bytes] = {}
    for seq, payload in seen.rotations:
        old, new = payload.get("old_key_id"), payload.get("new_key_id")
        public = _public_key(anchors, old if isinstance(old, str) else None, known)
        result = verify_rotation(payload, public, _rotation_trust(payload, anchors))
        if result.label not in {"bad_signature", "key_unavailable"}:
            known[str(new)] = b64u_decode(str(payload["new_public_key"]))
        results.append(result)
        entries.append(
            {
                "seq": seq,
                "result": result.display,
                "label": result.label,
                "old_key_id": old if isinstance(old, str) else None,
                "new_key_id": new if isinstance(new, str) else None,
                "reason": result.reason,
            }
        )
    return entries, results, known


def _signature_entry(
    result: SignatureResult, item: Checkpoint | Segment, at: str, trust: TrustStore, *, matches: bool
) -> dict[str, Any]:
    """The report fields shared by a checkpoint and a segment seal."""
    vouched = trust.accepted_by(item.key_id, PURPOSE, at) if result.label == "keyed" and item.key_id else None
    return {
        "result": result.display,
        "label": result.label,
        "key_id": item.key_id,
        "alg": item.alg,
        "attestation": item.attestation,
        "trust_file": vouched.source if vouched is not None else None,
        "matches_chain": matches,
        "reason": result.reason,
    }


def _check_sidecars(report: Report, seen: _Seen, anchors: Anchors, breaks: Sequence[Break]) -> None:
    """Signature results for every checkpoint, seal and rotation record (design §13.2 steps 8, 9; §11.6)."""
    report.rotations, report.results, known = _rotation_results(seen, anchors)
    honoured = [
        payload
        for (_, payload), entry in zip(seen.rotations, report.rotations, strict=True)
        if entry["label"] in _HONOURED_ROTATIONS
    ]
    epoch = SupersededTrust(anchors.trust, superseded_at(honoured))
    require = _requires_signatures(anchors)
    cp_bad = {b.seq for b in breaks if b.kind.startswith(_CHECKPOINT_BREAKS)}
    for point in anchors.sidecars.checkpoints:
        public = _public_key(anchors, point.key_id, known)
        result = verify_checkpoint_signature(point, public, epoch, require_signature=require)
        report.results.append(result)
        entry = {
            "seq": point.seq,
            **_signature_entry(result, point, point.at, anchors.trust, matches=point.seq not in cp_bad),
        }
        report.checkpoints.append(entry)
    seal_bad = {b.seq for b in breaks if b.kind.startswith(_SEAL_BREAKS)}
    for seal in anchors.sidecars.seals:
        public = _public_key(anchors, seal.key_id, known)
        result = verify_segment_signature(seal, public, epoch, require_signature=require)
        report.results.append(result)
        matches = seal.last_seq not in seal_bad and seal.first_seq not in seal_bad
        entry = {
            "id": seal.id,
            "first_seq": seal.first_seq,
            "last_seq": seal.last_seq,
            **_signature_entry(result, seal, seal.sealed_at, anchors.trust, matches=matches),
        }
        report.segments.append(entry)


def _rewrite_windows(
    breaks: Sequence[Break], points: Sequence[Any]
) -> dict[tuple[int, str], dict[str, int | None]]:
    """For a checkpoint whose head is not the chain's: the span that cannot be told apart (design §13.2).

    A rewrite with recomputed hashes passes the chain check; a checkpoint taken before it is what notices.
    It cannot name one record: the edit lies after the previous checkpoint that still matches and at or
    before this one. ``after_seq`` is ``None`` when no earlier checkpoint matches (the whole chain so far).
    """
    bad = {b.seq for b in breaks if b.kind.startswith(_CHECKPOINT_BREAKS)}
    good = sorted(p.seq for p in points if p.seq not in bad)
    out: dict[tuple[int, str], dict[str, int | None]] = {}
    for b in breaks:
        if b.kind == "checkpoint_head_mismatch":
            earlier = [seq for seq in good if seq < b.seq]
            out[(b.seq, b.kind)] = {"after_seq": earlier[-1] if earlier else None, "through_seq": b.seq}
    return out


def _coverage(seen: _Seen, report: Report) -> None:
    """Recorder-state records (§7.2) and whether the coverage windows open and close in turn."""
    is_open = False
    for seq, kind, key, digest in seen.states:
        report.recorder_state.append({"seq": seq, "kind": kind, "key": key, "config_digest": digest})
        if kind not in WINDOW_KINDS:
            continue
        report.saw_window = True
        opening = kind == _WINDOW_OPEN
        if opening and is_open:
            report.coverage_problems.append(
                Break(
                    seq,
                    "coverage_window_unclosed",
                    "a window was opened while the previous one was never closed",
                )
            )
        elif not opening and not is_open:
            report.coverage_problems.append(
                Break(seq, "coverage_window_not_open", "a window was closed that was not open")
            )
        is_open = opening
    if is_open and not report.coverage_problems:  # the recorder may still be running, or it died
        report.warnings = [
            *report.warnings,
            Break(report.chain.last_seq or 0, "coverage_window_open", "the last window is not closed"),
        ]


# --- the verification ----------------------------------------------------------------------------


def _verify(  # noqa: PLR0913 - the stream, the anchors and the three options of a run
    lines: Iterable[RawRecord],
    tail_of: Callable[[], int],
    anchors: Anchors,
    *,
    is_registered: TypeCheck | None,
    run: str | None,
    children: bool,
) -> Report:
    seen = _Seen(is_registered=is_registered, want_runs=run is not None)
    audited = audit(_noted(lines, seen), anchors.sidecars, anchors.files)
    result = audited.result
    tail = tail_of()
    if result.records == 0:
        raise _unreadable("The ledger holds no complete record" + (" (only a partial line)" if tail else ""))
    # a format this build does not know is refused as such: its encoding is not ours to judge
    supported = not any(b.kind == "store_format_unsupported" for b in audited.breaks)
    form = seen.reformatted if supported else []
    breaks = sorted([*audited.breaks, *form], key=lambda b: (b.seq, b.kind))
    report = Report(
        result,
        breaks=breaks,
        ledger_id=seen.ledger_id,
        format=seen.format,
        tail_bytes=tail,
        warnings=seen.unregistered,
    )
    report.windows = _rewrite_windows(audited.breaks, anchors.sidecars.checkpoints)
    _check_sidecars(report, seen, anchors, audited.breaks)
    _coverage(seen, report)
    if run is not None:
        try:
            report.run = _join_run(seen, run, children=children)
        except AgentgovernError:
            if report.exit_code == ExitCode.OK:
                raise
            # a wrong --run never hides a ledger that does not verify (M1-CR-VER-11)
            report.warnings.append(Break(0, "run_not_found", "no record carries the --run id"))
    return report


def verify_lines(  # noqa: PLR0913 - one keyword per thing a caller may bring
    lines: Iterable[RawRecord],
    *,
    tail: bytes = b"",
    is_registered: TypeCheck | None = None,
    run: str | None = None,
    children: bool = True,
    anchors: Anchors | None = None,
) -> Report:
    """Verify stored lines in order. ``tail`` is any partial final line that was cut off the end."""
    return _verify(
        lines,
        lambda: len(tail),
        anchors or Anchors(),
        is_registered=is_registered,
        run=run,
        children=children,
    )


def verify_sink(
    sink: Sink,
    *,
    is_registered: TypeCheck | None = None,
    run: str | None = None,
    children: bool = True,
    anchors: Anchors | None = None,
) -> Report:
    """Verify a whole sink through ``Sink.read``. A sink never holds a torn tail after ``recover``."""
    return verify_lines(sink.read(), is_registered=is_registered, run=run, children=children, anchors=anchors)


def verify_dir(  # noqa: PLR0913 - one keyword per thing a caller may bring
    ledger_dir: Path,
    *,
    is_registered: TypeCheck | None = None,
    run: str | None = None,
    children: bool = True,
    trust: TrustStore | None = None,
    keys_dir: Path | None = None,
) -> Report:
    """Verify a ledger directory read-only with no lock, on either sink (``ledger.db`` wins when present).

    ``trust`` is what vouches for a ``keyed`` signature (none: every ``keyed`` claim is an untrusted key).
    ``keys_dir`` is the store root that holds ``keys/published/``; it defaults to the parent of
    ``ledger_dir``.
    """
    source: SegmentLines | SqliteLines = (
        SqliteLines(ledger_dir / DB_NAME) if (ledger_dir / DB_NAME).is_file() else SegmentLines(ledger_dir)
    )
    anchors = Anchors(
        _load_sidecars(ledger_dir),
        trust if trust is not None else TrustStore(),
        keys_dir if keys_dir is not None else ledger_dir.parent,
        source.files,
    )
    return _verify(
        source, lambda: source.tail_bytes, anchors, is_registered=is_registered, run=run, children=children
    )


# --- rendering ---------------------------------------------------------------------------------


def _seqs(values: list[int]) -> str:
    return ", ".join(str(v) for v in values) if values else "none"


def _artifact_line(label: str, item: Mapping[str, Any]) -> str:
    detail = [item["result"]]
    if item["key_id"]:
        detail.append(f"key {item['key_id'][:16]}, attestation {item['attestation']}")
    if item.get("trust_file"):
        detail.append(f"vouched for by {item['trust_file']}")
    if not item["matches_chain"]:
        detail.append("DOES NOT MATCH THE CHAIN")
    return f"  {label}: " + "; ".join(detail)


def render(report: Report, *, plain: bool = False) -> str:
    """Human text, or with ``plain`` one ``key=value`` fact per line (PRD 19 §7)."""
    doc = report.to_dict()
    if plain:
        return _render_plain(doc)
    lines = [
        f"agentgovern verify: exit {doc['exit']} ({ExitCode(doc['exit']).name})",
        f"intact: {doc['verdicts']['intact']}",
        f"complete: {doc['verdicts']['complete']}",
        "leak_free: not checked",
        f"checkpoints: {doc['verdicts']['checkpoints']}",
        f"signature_result: {doc['signature_result']}",
        f"records: {doc['records']} (seq {doc['range']['first_seq']} to {doc['range']['last_seq']})",
        f"ledger: {doc['ledger_id']} format {doc['format']}",
    ]
    if doc["first_bad_seq"] is not None:
        lines.append(f"first bad seq: {doc['first_bad_seq']}")
    if doc["breaks"]:
        lines.append("breaks:")
        for b in doc["breaks"]:
            where = "sidecar" if b["seq"] is None else f"seq {b['seq']}"
            window = b["window"]
            span = ""
            if window is not None:
                start = "the start" if window["after_seq"] is None else f"seq {window['after_seq']}"
                span = (
                    f" (the edit lies after {start} and at or before seq {window['through_seq']};"
                    " a single record cannot be named)"
                )
            lines.append(f"  {where} {b['kind']}: {b['detail']}{span}")
    if doc["checkpoints"]:
        lines.append("checkpoints:")
        lines += [_artifact_line(f"seq {i['seq']}", i) for i in doc["checkpoints"]]
    if doc["segments"]:
        lines.append("segment seals:")
        lines += [_artifact_line(f"segment {i['id']}", i) for i in doc["segments"]]
    if doc["rotations"]:
        lines.append("key rotations:")
        lines += [f"  seq {r['seq']}: {r['result']}" for r in doc["rotations"]]
    lines += [
        f"gaps: {_seqs(doc['gaps'])}",
        f"tombstones: {_seqs(doc['tombstones'])}",
        f"purges: {_seqs(doc['purges'])}",
    ]
    if doc["recorder_state"]:
        lines.append("recorder state:")
        lines += [
            f"  seq {s['seq']} {s['kind']}" + (f" {s['key']}" if s["key"] else "")
            for s in doc["recorder_state"]
        ]
    if doc["truncated_tail"] is not None:
        tail = doc["truncated_tail"]
        lines.append(f"truncated tail: {tail['bytes']} bytes after seq {tail['after_seq']}")
    if doc["warnings"]:
        lines.append("warnings:")
        lines += [f"  seq {w['seq']} {w['kind']}: {w['detail']}" for w in doc["warnings"]]
    if doc["run"] is not None:
        run = doc["run"]
        scope = "with child runs" if run["include_children"] else "without child runs"
        lines.append(
            f"run: {run['id']} {scope}: {run['records']} records, seq {run['first_seq']} to {run['last_seq']}"
        )
    lines.append(f"not covered: {NOT_COVERED}")
    lines.append(f"forensic statement: {doc['forensic_statement']}")
    return "\n".join(lines) + "\n"


def _render_plain(doc: dict[str, Any]) -> str:
    def joined(values: list[int]) -> str:
        return ",".join(str(v) for v in values)

    facts = [
        f"intact={doc['verdicts']['intact']}",
        f"complete={doc['verdicts']['complete']}",
        f"leak_free={doc['verdicts']['leak_free']}",
        f"checkpoints={doc['verdicts']['checkpoints']}",
        f"signature_result={doc['signature_result']}",
        f"records={doc['records']}",
        f"first_bad_seq={'' if doc['first_bad_seq'] is None else doc['first_bad_seq']}",
        "breaks=" + ",".join(f"{'' if b['seq'] is None else b['seq']}:{b['kind']}" for b in doc["breaks"]),
        f"gaps={joined(doc['gaps'])}",
        f"tombstones={joined(doc['tombstones'])}",
        f"purges={joined(doc['purges'])}",
        "truncated_tail=" + ("" if doc["truncated_tail"] is None else str(doc["truncated_tail"]["bytes"])),
        "warnings=" + ",".join(f"{w['seq']}:{w['kind']}" for w in doc["warnings"]),
        f"exit={doc['exit']}",
    ]
    return "\n".join(facts) + "\n"
