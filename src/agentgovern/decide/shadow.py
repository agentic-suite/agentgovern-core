"""Shadow mode (0.1.0-M4, 4.3, DE-52; design/decision-controls.md §4).

A policy marked ``shadow = true`` is decided and recorded as usual, but a call it would deny or ask about
runs anyway. Three things live here:

* :func:`lets_through`, the one test every enforcement layer reads (§4.2, owner decision C3). The engine
  sets ``Decision.shadow`` only for an owner rule or the manifest default, so a gate rule, an unknown
  action and every failure still enforce.
* The would-have-blocked report, ``agentgovern audit query --shadow`` (§4.5, C6). It reads the ledger
  directly, read-only and without a lock, and it does not verify the chain.
* The calibration report, ``audit query --calibration`` (§4.6, C7): an ``agentgovern.results.v1``
  document. False-block and miss rates need labels the owner supplies; with none they are left out,
  never reported as 0.

A label file is JSON Lines. Each line is ``{"record": <seq>, "label": "ok" | "should_block"}``, where
``seq`` is the ledger sequence number that ``audit query`` prints for the record.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from agentgovern._version import __version__
from agentgovern.canonical import sorted_json
from agentgovern.clock import SystemClock
from agentgovern.decision import Decision, Outcome
from agentgovern.errors import AgentgovernError, ExitCode
from agentgovern.results import Metric, Results, to_text

__all__ = [
    "Filters",
    "Row",
    "Scan",
    "calibrate",
    "cmd_query",
    "lets_through",
    "parse_time",
    "read_labels",
    "scan",
    "wilson",
]

QUERY_SCHEMA = "agentgovern.audit-query.v1"
EXPERIMENT = "shadow-calibration"
CI_METHOD = "wilson-95"
NOT_VERIFIED = "not verified; run `agentgovern verify`"

#: The outcomes a shadow policy lets through (C3): a deny or an ask. Every other outcome keeps enforcing.
_LET_THROUGH = frozenset({Outcome.DENY, Outcome.ASK})
_LET_VALUES = frozenset(o.value for o in _LET_THROUGH)
#: The record types that carry a ``decision`` (``intake/pipeline.py``: ``T_DECISION`` and ``T_DENIED``).
_DECISION_TYPES = frozenset({"agentgovern.decision.evaluated.v1", "agentgovern.denied.v1"})
_LABELS = frozenset({"ok", "should_block"})
_NO_RULE = "(none)"
_Z = Decimal("1.96")
_PLACES = Decimal("0.0001")


def lets_through(decision: Decision) -> bool:
    """True when the call must run although the outcome is not allow: a shadow deny or ask.

    False for an allow (nothing to override), for a redact, rate-limit or stop, and for every decision the
    engine did not mark shadow (a gate rule, an unknown action, a failure).
    """
    return decision.shadow and decision.outcome in _LET_THROUGH


# ---- reading the ledger -----------------------------------------------------------------------------


@dataclass(frozen=True)
class Row:
    """One shadow decision found in the ledger. It holds no argument text."""

    seq: int
    ts: str
    session_id: str | None
    project: str | None
    action: str
    outcome: str
    reason_code: str
    matched_rule: str | None
    policy_version: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "time": self.ts,
            "session_id": self.session_id,
            "action": self.action,
            "outcome": self.outcome,
            "reason_code": self.reason_code,
            "matched_rule": self.matched_rule,
            "policy_version": self.policy_version,
        }


@dataclass(frozen=True)
class Filters:
    """Which records count. ``since`` and ``until`` are ledger time text; ``since`` is inclusive."""

    since: str | None = None
    until: str | None = None
    project: str | None = None
    session_id: str | None = None

    def admits(self, row: Row) -> bool:
        return (
            (self.since is None or row.ts >= self.since)
            and (self.until is None or row.ts < self.until)
            and (self.project is None or row.project == self.project)
            and (self.session_id is None or row.session_id == self.session_id)
        )


@dataclass(frozen=True)
class Scan:
    """``scanned`` lines were read; ``rows`` are the shadow decisions among them that pass the filters."""

    scanned: int
    rows: list[Row] = field(default_factory=list)


def _text(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _action_name(payload: Mapping[str, Any]) -> str:
    action = payload.get("action")
    pair = action.get("action") if isinstance(action, Mapping) else None
    if (
        isinstance(pair, Mapping)
        and isinstance(pair.get("domain"), str)
        and isinstance(pair.get("verb"), str)
    ):
        return f"{pair['domain']}.{pair['verb']}"
    return "unknown"


def _row(rec: Mapping[str, Any]) -> Row | None:
    """The shadow decision in a ledger record, or ``None`` when it holds none."""
    payload = rec.get("payload")
    seq, ts = rec.get("seq"), rec.get("ts")
    if rec.get("type") not in _DECISION_TYPES or not isinstance(payload, Mapping):
        return None
    decided = payload.get("decision")
    if not isinstance(decided, Mapping) or decided.get("shadow") is not True:
        return None
    outcome = _text(decided.get("outcome"))
    if outcome is None or not isinstance(seq, int) or not isinstance(ts, str):
        return None
    ctx = rec.get("ctx")
    policy = decided.get("policy")
    return Row(
        seq=seq,
        ts=ts,
        session_id=_text(ctx.get("session_id")) if isinstance(ctx, Mapping) else None,
        project=_text(ctx.get("project")) if isinstance(ctx, Mapping) else None,
        action=_action_name(payload),
        outcome=outcome,
        reason_code=_text(decided.get("reason_code")) or "unknown",
        matched_rule=_text(decided.get("matched_rule")),
        policy_version=_text(policy.get("version")) if isinstance(policy, Mapping) else None,
    )


def _unreadable(what: str) -> AgentgovernError:
    return AgentgovernError(
        "store_unreadable",
        what=what,
        now="No list was produced, because a partial list must not be shown as a whole one",
        next_step="Run agentgovern verify to see what is wrong with the ledger",
    )


def scan(lines: Iterable[bytes], flt: Filters) -> Scan:
    """Read ``lines`` and collect the shadow decisions that pass ``flt``.

    A line that cannot be read stops the scan with ``store_unreadable``: a partial list is never shown as
    complete.
    """
    from agentgovern.record.ledger.chain import parse_line  # noqa: PLC0415 - lazy: the pipeline imports this module

    scanned = 0
    rows: list[Row] = []
    for raw in lines:
        scanned += 1
        rec = parse_line(raw)
        if rec is None:
            raise _unreadable(f"Ledger line {scanned} could not be read")
        row = _row(rec)
        if row is not None and flt.admits(row):
            rows.append(row)
    return Scan(scanned, rows)


def read_ledger(ledger_dir: Path) -> Iterable[bytes]:
    """The stored lines of ``ledger_dir``, on either sink, read-only and without the writer's lock."""
    from agentgovern.record import verify  # noqa: PLC0415 - lazy, as above
    from agentgovern.record.ledger.sqlite import DB_NAME  # noqa: PLC0415

    db = ledger_dir / DB_NAME
    return verify.SqliteLines(db) if db.is_file() else verify.SegmentLines(ledger_dir)


# ---- time and labels --------------------------------------------------------------------------------


def parse_time(text: str) -> str:
    """Ledger time text for ``text``: ``YYYY-MM-DD`` (midnight UTC) or an ISO time that names its zone."""
    try:
        moment = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(
            f"{text!r} is not a date (YYYY-MM-DD) or an ISO time such as 2026-12-03T12:00:00Z"
        ) from exc
    if moment.tzinfo is None:
        if len(text) != len("YYYY-MM-DD"):
            raise ValueError(f"{text!r} has no time zone; add Z or an offset such as +02:00")
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def read_labels(path: Path) -> dict[int, str]:
    """Labels from a JSON Lines file: ``{"record": seq, "label": "ok" | "should_block"}`` per line."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"The labels file {path} could not be read ({type(exc).__name__})") from exc
    labels: dict[int, str] = {}
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        where = f"Line {number} of the labels file {path}"
        try:
            item = json.loads(line)
        except ValueError as exc:
            raise ValueError(f"{where} is not JSON") from exc
        if not isinstance(item, dict) or set(item) != {"record", "label"}:
            raise ValueError(f'{where} must be an object with exactly "record" and "label"')
        record, label = item["record"], item["label"]
        if type(record) is not int or record < 0:
            raise ValueError(f'{where} has a "record" that is not a ledger sequence number')
        if label not in _LABELS:
            raise ValueError(f'{where} has a "label" that is not ok or should_block')
        if labels.setdefault(record, label) != label:
            raise ValueError(f"{where} gives record {record} a second, different label")
    return labels


# ---- the would-have-blocked report ------------------------------------------------------------------


def would_have_blocked(rows: Sequence[Row]) -> list[Row]:
    """The shadow rows a policy that enforced would have denied or asked about."""
    return [r for r in rows if r.outcome in _LET_VALUES]


def _counted(values: Iterable[str]) -> dict[str, int]:
    return dict(sorted(Counter(values).items()))


def query_document(
    found: Scan, *, listed: Sequence[Row], flt: Filters, view: str, limit: int | None
) -> dict[str, Any]:
    """The ``agentgovern.audit-query.v1`` document (no schema file, like ``agentgovern.check.v1``)."""
    shown = list(listed if limit is None else listed[:limit])
    return {
        "schema": QUERY_SCHEMA,
        "verified": False,
        "note": NOT_VERIFIED,
        "view": view,
        "filters": {
            "since": flt.since,
            "until": flt.until,
            "project": flt.project,
            "session_id": flt.session_id,
        },
        "records_scanned": found.scanned,
        "summary": {
            "matched": len(listed),
            "by_outcome": _counted(r.outcome for r in listed),
            "by_rule": _counted(r.matched_rule or _NO_RULE for r in listed),
            "by_reason_code": _counted(r.reason_code for r in listed),
        },
        "shown": len(shown),
        "truncated": len(shown) < len(listed),
        "rows": [r.to_dict() for r in shown],
    }


def _safe(text: str) -> str:
    """``text`` with every character a terminal could act on written out as an escape (M4-CR-DEC-3).

    A session id comes from the harness, so a newline, a tab or an ESC in it must not forge a row or drive
    the terminal. ``--json`` already escapes them.
    """
    return "".join(c if c.isprintable() else c.encode("unicode_escape").decode("ascii") for c in text)


def _pairs(counts: Mapping[str, int]) -> str:
    return ", ".join(f"{_safe(name)} {n}" for name, n in counts.items())


def render_query(doc: Mapping[str, Any]) -> str:
    """The text form of :func:`query_document`."""
    summary = doc["summary"]
    blocked = doc["view"] == "would-have-blocked"
    lines: list[str] = []
    if summary["matched"] == 0:
        lines.append(f"No shadow record matched ({doc['records_scanned']} ledger records scanned).")
    else:
        what = "would have been blocked" if blocked else "shadow records"
        lines.append(f"{summary['matched']} {what}, from {doc['records_scanned']} ledger records scanned.")
        lines.append(f"  by outcome: {_pairs(summary['by_outcome'])}")
        lines.append(f"  by rule: {_pairs(summary['by_rule'])}")
        lines.append(f"  by reason code: {_pairs(summary['by_reason_code'])}")
        lines.append("")
        lines.append("seq\ttime\tsession\taction\toutcome\treason code\trule\tpolicy")
        lines += [
            "\t".join(
                _safe(text)
                for text in (
                    str(r["seq"]),
                    r["time"],
                    r["session_id"] or "-",
                    r["action"],
                    r["outcome"],
                    r["reason_code"],
                    r["matched_rule"] or _NO_RULE,
                    r["policy_version"] or "-",
                )
            )
            for r in doc["rows"]
        ]
        if doc["truncated"]:
            lines.append(f"(showing {doc['shown']} of {summary['matched']}; raise --limit to see more)")
    lines.append("")
    lines.append(f"Records are {NOT_VERIFIED} to check the chain they came from.")
    return "\n".join(lines) + "\n"


# ---- the calibration report -------------------------------------------------------------------------


def wilson(hits: int, total: int) -> tuple[Decimal, Decimal]:
    """The 95% Wilson score interval for ``hits`` out of ``total``, to four places. ``total`` is positive."""
    n = Decimal(total)
    p = Decimal(hits) / n
    z2 = _Z * _Z
    denom = 1 + z2 / n
    centre = (p + z2 / (2 * n)) / denom
    margin = _Z * (p * (1 - p) / n + z2 / (4 * n * n)).sqrt() / denom
    low, high = max(Decimal(0), centre - margin), min(Decimal(1), centre + margin)
    return low.quantize(_PLACES), high.quantize(_PLACES)


def _rate(name: str, hits: int, total: int) -> Metric:
    low, high = wilson(hits, total)
    return Metric(
        name=name,
        value=(Decimal(hits) / Decimal(total)).quantize(_PLACES),
        unit="ratio",
        ci_low=low,
        ci_high=high,
        ci_method=CI_METHOD,
        n=total,
    )


def _does_not_prove(omitted: Sequence[str]) -> list[str]:
    lines = [
        "The rates cover only the calls that carry a label; a call with no label is not in them.",
        "Labels are the owner's own judgement and are read as given; this report does not check them.",
        "A low false-block rate in shadow does not prove the same policy will be quiet after agents adapt "
        "to being blocked.",
        "Only owner-rule and default decisions are shadowed; gate asks, unknown actions and failures were "
        "enforced and are not in this report.",
        "The ledger was read without verifying its chain; run `agentgovern verify` to check it.",
    ]
    lines += [
        f"{name} is not reported because no call it is computed from carries a label." for name in omitted
    ]
    return lines


def calibrate(rows: Sequence[Row], labels: Mapping[int, str] | None, *, generated_at: str) -> Results:
    """The calibration report (``agentgovern.results.v1``, experiment ``shadow-calibration``).

    ``rows`` are every shadow decision in range, allows included. ``false_block_rate`` is the share of
    labelled would-block calls labelled ``ok``; ``miss_rate`` is the share of labelled would-allow calls
    labelled ``should_block``. A rate with no labelled call behind it is left out, never 0.
    """
    given = labels or {}
    blocked = would_have_blocked(rows)
    allowed = [r for r in rows if r.outcome == Outcome.ALLOW.value]
    tagged_block = [given[r.seq] for r in blocked if r.seq in given]
    tagged_allow = [given[r.seq] for r in allowed if r.seq in given]
    total = len(rows)

    def count(name: str, value: int, n: int = total) -> Metric:
        return Metric(name=name, value=Decimal(value), unit="records", n=n)

    metrics = [
        count("would_block", len(blocked)),
        count("would_allow", len(allowed)),
        count("labelled_would_block", len(tagged_block)),
        count("labelled_would_allow", len(tagged_allow)),
    ]
    omitted: list[str] = []
    if tagged_block:
        metrics.append(_rate("false_block_rate", tagged_block.count("ok"), len(tagged_block)))
    else:
        omitted.append("false_block_rate")
    if tagged_allow:
        metrics.append(_rate("miss_rate", tagged_allow.count("should_block"), len(tagged_allow)))
    else:
        omitted.append("miss_rate")
    if labels is not None:
        known = {r.seq for r in rows}
        metrics.append(count("unmatched_labels", sum(1 for seq in given if seq not in known), len(given)))
    return Results(
        experiment=EXPERIMENT,
        version=__version__,
        generated_at=generated_at,
        code_rev=__version__,  # an installed package has no commit; the version names the code
        n=total,
        metrics=metrics,
        does_not_prove=_does_not_prove(omitted),
    )


# ---- the command ------------------------------------------------------------------------------------


class _UsageError(Exception):
    """Bad flags or a bad input file: exit 2, nothing read."""


@dataclass(frozen=True)
class _Plan:
    filters: Filters
    calibration: bool
    every: bool
    limit: int | None
    labels: dict[int, str] | None
    out: Path | None


def _time_flag(args: argparse.Namespace, name: str) -> str | None:
    value = getattr(args, name, None)
    if value is None:
        return None
    try:
        return parse_time(value)
    except ValueError as exc:
        raise _UsageError(f"--{name} {exc}") from exc


def _plan(args: argparse.Namespace) -> _Plan:
    calibration = bool(getattr(args, "calibration", False))
    shadowed, every = bool(getattr(args, "shadow", False)), bool(getattr(args, "all", False))
    labels_flag, out_flag = getattr(args, "labels", None), getattr(args, "out", None)
    if not shadowed and not calibration:
        raise _UsageError("Pass --shadow to list what shadow mode would have blocked, or --calibration")
    if every and not shadowed:
        raise _UsageError("--all goes with --shadow")
    if (labels_flag or out_flag) and not calibration:
        raise _UsageError("--labels and --out go with --calibration")
    raw_limit = getattr(args, "limit", None)
    limit: int | None = None
    if raw_limit is not None:
        text = str(raw_limit)
        if not (text.isascii() and text.isdigit()) or int(text) < 1:  # "²" is a digit that int() refuses
            raise _UsageError(f"--limit must be a whole number of at least 1, not {raw_limit!r}")
        limit = int(text)
        if calibration:
            raise _UsageError(
                "--limit does not go with --calibration, which counts every shadow record in range"
            )
    filters = Filters(
        since=_time_flag(args, "since"),
        until=_time_flag(args, "until"),
        project=getattr(args, "project", None),
        session_id=getattr(args, "session_id", None),
    )
    try:
        labels = read_labels(Path(labels_flag)) if labels_flag else None
    except ValueError as exc:
        raise _UsageError(str(exc)) from exc
    return _Plan(filters, calibration, every, limit, labels, Path(out_flag) if out_flag else None)


def _usage_error(message: str) -> int:
    print(
        f"{message.rstrip('.')}. Nothing was read and nothing changed. See agentgovern audit query --help.",
        file=sys.stderr,
    )
    return int(ExitCode.USAGE)


def _store_path(args: argparse.Namespace) -> Path:
    from agentgovern import layout  # noqa: PLC0415 - lazy: the CLI stays light

    flag = Path(args.home) if getattr(args, "home", None) else None
    path = layout.resolve_store(flag=flag, env=dict(os.environ), cwd=Path.cwd(), home=Path.home()).path
    layout.check_store_owner(path)  # AP-79: nothing in another user's store is read
    return path


def cmd_query(args: argparse.Namespace) -> int:
    """``agentgovern audit query (--shadow [--all] | --calibration [--labels FILE] [--out FILE])``.

    ``--shadow`` lists the shadow decisions that would have been denied or asked about (``--all`` adds the
    allows). ``--calibration`` prints the calibration report instead, over every shadow record in range.
    Exit 0 with results or none, 2 for a bad flag, time or labels file, 4 when the ledger cannot be read.
    """
    try:
        plan = _plan(args)
    except _UsageError as bad:
        return _usage_error(str(bad))
    ledger = _store_path(args) / "ledger"
    found = scan(read_ledger(ledger), plan.filters)
    if plan.calibration:
        stamp = SystemClock().now().strftime("%Y-%m-%dT%H:%M:%SZ")
        text = to_text(calibrate(found.rows, plan.labels, generated_at=stamp))
        if plan.out is None:
            sys.stdout.write(text)
            return int(ExitCode.OK)
        try:
            plan.out.write_text(text, encoding="utf-8")
        except OSError as exc:
            return _usage_error(f"The report {plan.out} could not be written ({type(exc).__name__})")
        print(f"Wrote the calibration report to {plan.out}")
        return int(ExitCode.OK)
    listed = found.rows if plan.every else would_have_blocked(found.rows)
    view = "shadow-all" if plan.every else "would-have-blocked"
    doc = query_document(found, listed=listed, flt=plan.filters, view=view, limit=plan.limit)
    sys.stdout.write(sorted_json(doc) + "\n" if getattr(args, "json", False) else render_query(doc))
    return int(ExitCode.OK)
