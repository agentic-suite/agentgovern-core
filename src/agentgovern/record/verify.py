"""``agentgovern verify``: offline recompute of the ledger chain and the ``agentgovern.verify.v1`` report.

Design/ledger.md §13 (WBS 1.9a, the chain part). Verification never trusts the writer: it takes no lock,
writes nothing and recomputes every hash from the stored bytes, so it works with the daemon stopped,
killed or compromised. Pure chain work is ``record/ledger/chain.py``; this module reads the store, joins
runs, builds the report and maps the verdict to an exit code.

Not built here (1.9b): checkpoint cross-checks (§13.2 step 8), segment seals (step 9), signature results
(§11.6) and the break window of a rewrite with recomputed hashes. The report says ``not_checked`` for
each rather than leaving a silent gap; the marked extension point is in ``_verify``.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agentgovern.canonical import sorted_json
from agentgovern.errors import AgentgovernError, ExitCode, reason, resolve
from agentgovern.record.ledger.chain import ChainResult, RawRecord, TypeCheck, parse_line, verify_chain
from agentgovern.record.ledger.sink import Sink

REPORT_SCHEMA = "agentgovern.verify.v1"

#: ``<ledger dir>/seg-<id>.jsonl``, read in name order (design §4.3; ids are zero-padded).
SEGMENT_GLOB = "seg-*.jsonl"

NOT_COVERED = "an action that bypasses every hook, the proxy and the credential layer is not recorded"

FORENSIC_STATEMENT = (
    "This chain proves append-order integrity relative to what the verifier holds. It does not prove "
    "that an attacker with disk access did not rewrite the chain before a checkpoint was anchored "
    "outside their reach, nor that an unrecorded action did not happen. This run checked the chain "
    "only: checkpoints and signatures were not checked."
)

#: What 1.9b will check (checkpoints, seals, signatures) is reported as this, never as passed.
NOT_CHECKED = "not_checked"


@dataclass
class Report:
    """The result of one verification: a ``ChainResult`` plus store facts and the ``--run`` join."""

    chain: ChainResult
    ledger_id: str | None = None
    format: int | None = None
    tail_bytes: int = 0
    run: dict[str, Any] | None = None
    extra_codes: list[ExitCode] = field(default_factory=list)

    @property
    def truncated_tail(self) -> dict[str, int | None] | None:
        if not self.tail_bytes:
            return None
        return {"bytes": self.tail_bytes, "after_seq": self.chain.last_seq}

    @property
    def complete(self) -> str:
        """``no`` on a gap or torn tail; else ``unknown``: the chain has no ground truth (PRD 22 §3)."""
        return "no" if self.tail_bytes else self.chain.complete

    @property
    def exit_code(self) -> ExitCode:
        """Worst applicable exit through ``errors.resolve``: INTEGRITY > FAIL_CLOSED > INCOMPLETE > OK."""
        codes = [self.chain.exit_code, *self.extra_codes]
        if self.tail_bytes:
            codes.append(reason("verify_incomplete").exit or ExitCode.INCOMPLETE)
        return resolve(codes)

    def to_dict(self) -> dict[str, Any]:
        res = self.chain
        return {
            "schema": REPORT_SCHEMA,
            "ledger_id": self.ledger_id,
            "format": self.format,
            "records": res.records,
            "range": {"first_seq": res.first_seq, "last_seq": res.last_seq},
            "head_hash": res.head_hash,
            "verdicts": {
                "intact": "yes" if res.intact else "no",
                "complete": self.complete,
                "leak_free": NOT_CHECKED,
                "checkpoints": NOT_CHECKED,
            },
            "signature_result": NOT_CHECKED,
            "first_bad_seq": res.first_bad_seq,
            "breaks": [
                {"seq": b.seq, "kind": b.kind, "detail": b.detail, "window": None} for b in res.breaks
            ],
            "checkpoints": [],
            "gaps": list(res.gaps),
            "tombstones": list(res.tombstones),
            "purges": list(res.purges),
            "recorder_state": None,  # collected by 1.10 once the recorder-state event types exist
            "truncated_tail": self.truncated_tail,
            "warnings": [{"seq": w.seq, "kind": w.kind, "detail": w.detail} for w in res.warnings],
            "run": self.run,
            "not_covered": [NOT_COVERED],
            "forensic_statement": FORENSIC_STATEMENT,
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

    Read-only and lock-free. ``tail`` is only meaningful once the iterator is exhausted.
    """

    def __init__(self, ledger_dir: Path) -> None:
        self.tail = b""
        self._files = sorted(ledger_dir.glob(SEGMENT_GLOB))  # a missing directory lists nothing
        if not self._files:
            raise _unreadable(f"No ledger segment was found in {ledger_dir}")

    def __iter__(self) -> Iterator[bytes]:
        for index, path in enumerate(self._files):
            is_last = index == len(self._files) - 1
            try:
                with path.open("rb") as handle:
                    for line in handle:
                        if line.endswith(b"\n"):
                            yield line[:-1]
                        elif is_last:
                            self.tail = line  # a partial final line: ignored, reported (§5.4)
                        else:
                            yield line  # a sealed segment must end in a newline; the chain judges it
            except OSError as exc:
                raise _unreadable(
                    f"The ledger segment {path.name} could not be read", cause=type(exc).__name__
                ) from exc


# --- one pass over the lines -------------------------------------------------------------------


@dataclass
class _Seen:
    """What the single pass collects besides the chain verdict: genesis facts and, for ``--run``, run ids."""

    ledger_id: str | None = None
    format: int | None = None
    runs: list[tuple[int, str, str | None, str | None]] = field(default_factory=list)  # seq,type,run,parent
    want_runs: bool = False

    def note(self, rec: Mapping[str, Any]) -> None:
        seq = rec.get("seq")
        if seq == 0 and isinstance(rec.get("hash"), str):
            self.ledger_id = rec["hash"].removeprefix("sha256:")[:16]
            payload = rec.get("payload")
            fmt = payload.get("format") if isinstance(payload, dict) else None
            self.format = fmt if isinstance(fmt, int) and not isinstance(fmt, bool) else None
        ctx = rec.get("ctx")
        if self.want_runs and isinstance(ctx, dict) and isinstance(ctx.get("run_id"), str):
            parent = ctx.get("parent_run_id")
            kind = rec.get("type")
            self.runs.append(
                (
                    seq if isinstance(seq, int) else -1,
                    kind if isinstance(kind, str) else "",
                    ctx["run_id"],
                    parent if isinstance(parent, str) else None,
                )
            )


def _parsed(lines: Iterable[RawRecord], seen: _Seen) -> Iterator[RawRecord]:
    for raw in lines:
        rec = raw if isinstance(raw, Mapping) else parse_line(raw)
        if rec is None:
            yield raw  # the chain reports it as invalid_record
        else:
            seen.note(rec)
            yield rec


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


def _verify(
    lines: Iterable[RawRecord],
    tail_of: Callable[[], bytes],
    *,
    is_registered: TypeCheck | None,
    run: str | None,
    children: bool,
) -> Report:
    seen = _Seen(want_runs=run is not None)
    result = verify_chain(_parsed(lines, seen), is_registered=is_registered)
    tail = tail_of()
    if result.records == 0:
        raise _unreadable("The ledger holds no complete record" + (" (only a partial line)" if tail else ""))
    report = Report(result, ledger_id=seen.ledger_id, format=seen.format, tail_bytes=len(tail))
    if run is not None:
        report.run = _join_run(seen, run, children=children)
    # Extension point (1.9b): cross-check checkpoint files and segment seals against `result`, add their
    # breaks and the signature result here. Until then the report says `not_checked`.
    return report


def verify_lines(
    lines: Iterable[RawRecord],
    *,
    tail: bytes = b"",
    is_registered: TypeCheck | None = None,
    run: str | None = None,
    children: bool = True,
) -> Report:
    """Verify stored lines in order. ``tail`` is any partial final line that was cut off the end."""
    return _verify(lines, lambda: tail, is_registered=is_registered, run=run, children=children)


def verify_sink(
    sink: Sink,
    *,
    is_registered: TypeCheck | None = None,
    run: str | None = None,
    children: bool = True,
) -> Report:
    """Verify a whole sink through ``Sink.read``. A sink never holds a torn tail after ``recover``."""
    return verify_lines(sink.read(), is_registered=is_registered, run=run, children=children)


def verify_dir(
    ledger_dir: Path,
    *,
    is_registered: TypeCheck | None = None,
    run: str | None = None,
    children: bool = True,
) -> Report:
    """Verify the JSON Lines segments in ``ledger_dir`` read-only, with no lock."""
    source = SegmentLines(ledger_dir)
    return _verify(source, lambda: source.tail, is_registered=is_registered, run=run, children=children)


# --- rendering ---------------------------------------------------------------------------------


def _seqs(values: list[int]) -> str:
    return ", ".join(str(v) for v in values) if values else "none"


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
        "checkpoints: not checked",
        "signature_result: not checked",
        f"records: {doc['records']} (seq {doc['range']['first_seq']} to {doc['range']['last_seq']})",
        f"ledger: {doc['ledger_id']} format {doc['format']}",
    ]
    if doc["first_bad_seq"] is not None:
        lines.append(f"first bad seq: {doc['first_bad_seq']}")
    if doc["breaks"]:
        lines.append("breaks:")
        lines += [f"  seq {b['seq']} {b['kind']}: {b['detail']}" for b in doc["breaks"]]
    lines += [
        f"gaps: {_seqs(doc['gaps'])}",
        f"tombstones: {_seqs(doc['tombstones'])}",
        f"purges: {_seqs(doc['purges'])}",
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
    lines.append(f"forensic statement: {FORENSIC_STATEMENT}")
    return "\n".join(lines) + "\n"


def _render_plain(doc: dict[str, Any]) -> str:
    def joined(values: list[int]) -> str:
        return ",".join(str(v) for v in values)

    facts = [
        f"intact={doc['verdicts']['intact']}",
        f"complete={doc['verdicts']['complete']}",
        f"leak_free={doc['verdicts']['leak_free']}",
        f"signature_result={doc['signature_result']}",
        f"records={doc['records']}",
        f"first_bad_seq={'' if doc['first_bad_seq'] is None else doc['first_bad_seq']}",
        "breaks=" + ",".join(f"{b['seq']}:{b['kind']}" for b in doc["breaks"]),
        f"gaps={joined(doc['gaps'])}",
        f"tombstones={joined(doc['tombstones'])}",
        f"purges={joined(doc['purges'])}",
        "truncated_tail=" + ("" if doc["truncated_tail"] is None else str(doc["truncated_tail"]["bytes"])),
        "warnings=" + ",".join(f"{w['seq']}:{w['kind']}" for w in doc["warnings"]),
        f"exit={doc['exit']}",
    ]
    return "\n".join(facts) + "\n"
