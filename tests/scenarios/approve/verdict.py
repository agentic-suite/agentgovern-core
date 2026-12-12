"""The verdict model, normalization and the exact comparison (design/approve-ops.md §4.5).

A verdict says what the requirement and the design require. :func:`parse_verdict` reads the ``[verdict]``
table
of a scenario file and refuses a key it does not know. :class:`Observed` is what the run produced.
:func:`compare` sets the two side by side, field by field and exactly: a list is the same list in the same
order, and nothing is a subset or a "contains" check unless its field says so (``card_lacks``).

A mismatch prints the expected and the actual value next to each other, so the lead can tell a code bug from a
scenario error.

:class:`Normalizer` replaces request ids, claim ids, action identities and digests with the names the scenario
gave them (``$r1``, ``$identity(r1)``, ``$claim(c1)``), so a verdict can be written before any id exists.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

__all__ = [
    "EventFields",
    "Mismatch",
    "Normalizer",
    "Observed",
    "ReceiptItem",
    "RequestExpect",
    "ResolutionExpect",
    "ScenarioError",
    "Verdict",
    "compare",
    "parse_verdict",
    "render_mismatches",
]

VERDICT_KEYS: Final = frozenset(
    {
        "events",
        "event_fields",
        "reason_codes",
        "requests",
        "resolutions",
        "receipts",
        "store_writes",
        "card",
        "card_lacks",
    }
)
REQUEST_KEYS: Final = frozenset({"ref", "state", "consumed", "tier", "answered_by", "class", "trust"})
RESOLUTION_KEYS: Final = frozenset(
    {"ref", "status", "reason_code", "retryable", "answered_by", "rescope_hint"}
)
RECEIPT_KEYS: Final = frozenset({"ref", "path", "class", "count", "rule_id"})
EVENT_FIELD_KEYS: Final = frozenset({"index", "fields"})
TRUST_VALUES: Final = frozenset({"trusted", "unverified", "untrusted"})

#: How many trailing hex characters of an identity the card shows (``approve.card.FINGERPRINT_HEX``).
FINGERPRINT_HEX: Final = 8
_REQUEST_ID = re.compile(r"req_[0-9a-f]{16}")
_CLAIM_ID = re.compile(r"cl_[0-9a-f]{12}")
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}|hmac-sha256:[0-9a-f]{64}")


class ScenarioError(ValueError):
    """A scenario file or a step the runner refuses. The message names the file, the key and the fix."""


# ---------------------------------------------------------------------------- the expected side


@dataclass(frozen=True)
class EventFields:
    """``[[verdict.event_fields]]``: the named payload fields of the event at ``index`` equal ``fields``."""

    index: int
    fields: Mapping[str, Any]


@dataclass(frozen=True)
class RequestExpect:
    """One ``[[verdict.requests]]``. A field left out is not checked."""

    ref: str
    state: str
    consumed: bool | None = None
    tier: int | None = None
    answered_by: str | None = None
    class_: str | None = None
    trust: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ResolutionExpect:
    """One ``[[verdict.resolutions]]``: the ``resolution/1.0`` fields. A field left out is not checked."""

    ref: str
    status: str | None = None
    reason_code: str | None = None
    retryable: bool | None = None
    answered_by: str | None = None
    rescope_hint: bool | None = None


@dataclass(frozen=True)
class ReceiptItem:
    """One redaction receipt: where, which class, how many. ``rule_id`` is checked only when given."""

    path: str
    class_: str
    count: int
    rule_id: str | None = None


@dataclass(frozen=True)
class Verdict:
    """The ``[verdict]`` table. ``events`` is required; every other field is checked only when present."""

    events: tuple[str, ...]
    event_fields: tuple[EventFields, ...] = ()
    reason_codes: tuple[str, ...] | None = None
    requests: tuple[RequestExpect, ...] = ()
    resolutions: tuple[ResolutionExpect, ...] = ()
    receipts: Mapping[str, tuple[ReceiptItem, ...]] = field(default_factory=dict)
    store_writes: int | None = None
    #: One snapshot for every render, or one per render in order.
    card: tuple[str, ...] = ()
    card_lacks: tuple[str, ...] = ()


def _table(value: object, where: str) -> dict[str, Any]:
    if not isinstance(value, dict) or not all(type(k) is str for k in value):
        raise ScenarioError(f"{where} must be a table")
    return value


def _unknown(table: Mapping[str, Any], allowed: frozenset[str], where: str) -> None:
    extra = sorted(set(table) - allowed)
    if extra:
        raise ScenarioError(
            f"{where} has the unknown key(s) {', '.join(repr(k) for k in extra)}; "
            f"the keys are {', '.join(sorted(allowed))}"
        )


def _strings(value: object, where: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(type(v) is str for v in value):
        raise ScenarioError(f"{where} must be a list of text")
    return tuple(value)


def _opt_bool(table: Mapping[str, Any], key: str, where: str) -> bool | None:
    if key not in table:
        return None
    if type(table[key]) is not bool:
        raise ScenarioError(f"{where}.{key} must be true or false")
    return bool(table[key])


def _opt_int(table: Mapping[str, Any], key: str, where: str) -> int | None:
    if key not in table:
        return None
    value = table[key]
    if type(value) is not int:
        raise ScenarioError(f"{where}.{key} must be a whole number")
    return value


def _card_names(table: Mapping[str, Any]) -> tuple[str, ...]:
    """``card``: one snapshot name, compared with every render, or a list of names, one per render."""
    if "card" not in table:
        return ()
    value = table["card"]
    if type(value) is str:
        return (value,)
    names = _strings(value, "verdict.card")
    if not names:
        raise ScenarioError("verdict.card must name at least one snapshot")
    return names


def _opt_str(table: Mapping[str, Any], key: str, where: str) -> str | None:
    if key not in table:
        return None
    if type(table[key]) is not str:
        raise ScenarioError(f"{where}.{key} must be text")
    return str(table[key])


def _req_str(table: Mapping[str, Any], key: str, where: str) -> str:
    got = _opt_str(table, key, where)
    if got is None:
        raise ScenarioError(f"{where} needs the key {key!r}")
    return got


def _list_of_tables(value: object, where: str) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise ScenarioError(f"{where} must be an array of tables")
    return [_table(item, f"{where}[{n}]") for n, item in enumerate(value)]


def _parse_requests(raw: object) -> tuple[RequestExpect, ...]:
    out: list[RequestExpect] = []
    for n, item in enumerate(_list_of_tables(raw, "verdict.requests")):
        where = f"verdict.requests[{n}]"
        _unknown(item, REQUEST_KEYS, where)
        trust = _table(item.get("trust", {}), f"{where}.trust")
        for name, value in trust.items():
            if value not in TRUST_VALUES:
                raise ScenarioError(f"{where}.trust.{name} must be 'trusted', 'unverified' or 'untrusted'")
        out.append(
            RequestExpect(
                ref=_req_str(item, "ref", where),
                state=_req_str(item, "state", where),
                consumed=_opt_bool(item, "consumed", where),
                tier=_opt_int(item, "tier", where),
                answered_by=_opt_str(item, "answered_by", where),
                class_=_opt_str(item, "class", where),
                trust={k: str(v) for k, v in trust.items()},
            )
        )
    return tuple(out)


def _parse_resolutions(raw: object) -> tuple[ResolutionExpect, ...]:
    out: list[ResolutionExpect] = []
    for n, item in enumerate(_list_of_tables(raw, "verdict.resolutions")):
        where = f"verdict.resolutions[{n}]"
        _unknown(item, RESOLUTION_KEYS, where)
        out.append(
            ResolutionExpect(
                ref=_req_str(item, "ref", where),
                status=_opt_str(item, "status", where),
                reason_code=_opt_str(item, "reason_code", where),
                retryable=_opt_bool(item, "retryable", where),
                answered_by=_opt_str(item, "answered_by", where),
                rescope_hint=_opt_bool(item, "rescope_hint", where),
            )
        )
    return tuple(out)


def _parse_receipts(raw: object) -> dict[str, tuple[ReceiptItem, ...]]:
    """``[[verdict.receipts]]`` rows are flat: ``ref``, ``path``, ``class``, ``count`` (and ``rule_id``)."""
    out: dict[str, list[ReceiptItem]] = {}
    for n, item in enumerate(_list_of_tables(raw, "verdict.receipts")):
        where = f"verdict.receipts[{n}]"
        _unknown(item, RECEIPT_KEYS, where)
        count = _opt_int(item, "count", where)
        if count is None:
            raise ScenarioError(f"{where} needs the key 'count'")
        out.setdefault(_req_str(item, "ref", where), []).append(
            ReceiptItem(
                _req_str(item, "path", where),
                _req_str(item, "class", where),
                count,
                _opt_str(item, "rule_id", where),
            )
        )
    return {ref: tuple(items) for ref, items in out.items()}


def _parse_event_fields(raw: object) -> tuple[EventFields, ...]:
    out: list[EventFields] = []
    for n, item in enumerate(_list_of_tables(raw, "verdict.event_fields")):
        where = f"verdict.event_fields[{n}]"
        _unknown(item, EVENT_FIELD_KEYS, where)
        index = _opt_int(item, "index", where)
        if index is None or index < 0:
            raise ScenarioError(f"{where} needs 'index', the position of the event in `events`")
        out.append(EventFields(index, _table(item.get("fields"), f"{where}.fields")))
    return tuple(out)


def parse_verdict(raw: object) -> Verdict:
    """Read the ``[verdict]`` table. Refuses a key it does not know and a verdict with no ``events`` list."""
    table = _table(raw, "verdict")
    _unknown(table, VERDICT_KEYS, "verdict")
    if "events" not in table:
        raise ScenarioError("verdict needs `events`: the ledger records the scenario appends, in order")
    store_writes = _opt_int(table, "store_writes", "verdict")
    if store_writes is not None and store_writes < 0:
        raise ScenarioError("verdict.store_writes must be 0 or more")
    reason_codes = None
    if "reason_codes" in table:
        reason_codes = _strings(table["reason_codes"], "verdict.reason_codes")
    return Verdict(
        events=_strings(table["events"], "verdict.events"),
        event_fields=_parse_event_fields(table["event_fields"]) if "event_fields" in table else (),
        reason_codes=reason_codes,
        requests=_parse_requests(table["requests"]) if "requests" in table else (),
        resolutions=_parse_resolutions(table["resolutions"]) if "resolutions" in table else (),
        receipts=_parse_receipts(table["receipts"]) if "receipts" in table else {},
        store_writes=store_writes,
        card=_card_names(table),
        card_lacks=_strings(table["card_lacks"], "verdict.card_lacks") if "card_lacks" in table else (),
    )


# ---------------------------------------------------------------------------- normalization


class Normalizer:
    """Turns real ids into the scenario's names, so verdicts are written with no id in them.

    A request id becomes ``$<ref>`` and its action identity ``$identity(<ref>)``; a claim id becomes
    ``$claim(<name>)``. An id nobody named becomes ``$request?``, ``$claim?`` or ``$digest?``, so a stray id
    is visible in a mismatch and never equal to a name.
    """

    def __init__(self) -> None:
        self._exact: dict[str, str] = {}
        self._suffixes: dict[str, str] = {}

    def request(self, ref: str, request_id: str, identity: str) -> None:
        """Name a request and its identity. The first ref given to an id is the one it keeps."""
        self._exact.setdefault(request_id, f"${ref}")
        self._exact.setdefault(identity, f"$identity({ref})")

    def claim(self, name: str, claim_id: str) -> None:
        self._exact.setdefault(claim_id, f"$claim({name})")

    def suffix(self, ref: str, identity: str) -> None:
        """Name the short form of an identity: the card shows its last 8 hex characters (AP-13)."""
        self._suffixes.setdefault(identity[-FINGERPRINT_HEX:], f"$identity({ref})")

    def card(self, value: str) -> str:
        """Rendered card text: ids named as in :meth:`text`, and the 8-hex identity suffix named too."""
        value = self.text(value)
        for short, name in self._suffixes.items():
            value = value.replace(short, name)
        return value

    def text(self, value: str) -> str:
        """``value`` with every known id named, then every other id marked."""
        for real in sorted(self._exact, key=len, reverse=True):
            value = value.replace(real, self._exact[real])
        value = _REQUEST_ID.sub("$request?", value)
        value = _CLAIM_ID.sub("$claim?", value)
        return _DIGEST.sub("$digest?", value)

    def value(self, value: Any) -> Any:
        """Normalize every text in a JSON-like value (keys stay as they are)."""
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, Mapping):
            return {k: self.value(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.value(v) for v in value]
        return value


# ---------------------------------------------------------------------------- the observed side


@dataclass
class Observed:
    """What a run produced, already normalized. The field names follow :class:`Verdict`."""

    events: list[str] = field(default_factory=list)
    event_payloads: list[dict[str, Any]] = field(default_factory=list)
    reason_codes: list[str] = field(default_factory=list)
    #: ref to the request's facts: ``state``, ``consumed``, ``tier``, ``answered_by``, ``class``, ``trust``.
    requests: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: ref to the ``resolution/1.0`` facts: ``status``, ``outcome``, ``reason_code``, ``retryable``,
    #: ``answered_by``, ``rescope_hint`` (a bool: present and not empty).
    resolutions: dict[str, dict[str, Any]] = field(default_factory=dict)
    receipts: dict[str, list[ReceiptItem]] = field(default_factory=dict)
    store_writes: int = 0
    #: Every text the run rendered as a card, in order.
    cards: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Mismatch:
    """One field where the run and the verdict differ."""

    where: str
    expected: object
    actual: object
    note: str = ""


def _eq_list(name: str, expected: Sequence[object], actual: Sequence[object]) -> list[Mismatch]:
    return [] if list(expected) == list(actual) else [Mismatch(name, list(expected), list(actual))]


def _path(payload: Mapping[str, Any], dotted: str) -> object:
    """``dotted`` (``a.b``) looked up in ``payload``; a missing part is the marker ``<missing>``."""
    if dotted in payload:
        return payload[dotted]
    here: object = payload
    for part in dotted.split("."):
        if isinstance(here, Mapping) and part in here:
            here = here[part]
        else:
            return "<missing>"
    return here


def _compare_event_fields(verdict: Verdict, seen: Observed) -> list[Mismatch]:
    out: list[Mismatch] = []
    for item in verdict.event_fields:
        if item.index >= len(seen.event_payloads):
            out.append(
                Mismatch(
                    f"event_fields[{item.index}]",
                    dict(item.fields),
                    "<no event at that index>",
                    f"the run appended {len(seen.event_payloads)} event(s)",
                )
            )
            continue
        payload = seen.event_payloads[item.index]
        got = {name: _path(payload, name) for name in item.fields}
        if got != dict(item.fields):
            out.append(
                Mismatch(f"event_fields[{item.index}] ({seen.events[item.index]})", dict(item.fields), got)
            )
    return out


def _compare_requests(verdict: Verdict, seen: Observed) -> list[Mismatch]:
    out: list[Mismatch] = []
    for item in verdict.requests:
        got = seen.requests.get(item.ref)
        if got is None:
            out.append(Mismatch(f"requests.{item.ref}", item.state, "<the ref names no request>"))
            continue
        want: dict[str, Any] = {"state": item.state}
        have: dict[str, Any] = {"state": got["state"]}
        for name, value in (
            ("consumed", item.consumed),
            ("tier", item.tier),
            ("answered_by", item.answered_by),
            ("class", item.class_),
        ):
            if value is not None:
                want[name] = value
                have[name] = got.get(name)
        for name, value in item.trust.items():
            want[f"trust.{name}"] = value
            have[f"trust.{name}"] = got.get("trust", {}).get(name, "<missing>")
        if want != have:
            out.append(Mismatch(f"requests.{item.ref}", want, have))
    return out


def _compare_resolutions(verdict: Verdict, seen: Observed) -> list[Mismatch]:
    out: list[Mismatch] = []
    for item in verdict.resolutions:
        got = seen.resolutions.get(item.ref)
        if got is None:
            out.append(Mismatch(f"resolutions.{item.ref}", "<a resolution>", "<the ref names no request>"))
            continue
        want: dict[str, Any] = {}
        have: dict[str, Any] = {}
        for name, value in (
            ("status", item.status),
            ("reason_code", item.reason_code),
            ("retryable", item.retryable),
            ("answered_by", item.answered_by),
            ("rescope_hint", item.rescope_hint),
        ):
            if value is not None:
                want[name] = value
                # `allow` and `deny` name the outcome of the resolution; every other word is its status
                outcome = name == "status" and value in ("allow", "deny")
                have[name] = got.get("outcome" if outcome else name)
        if want != have:
            out.append(Mismatch(f"resolutions.{item.ref}", want, have))
    return out


def _receipt_view(item: ReceiptItem, *, with_rule: bool) -> dict[str, Any]:
    view: dict[str, Any] = {"path": item.path, "class": item.class_, "count": item.count}
    if with_rule:
        view["rule_id"] = item.rule_id
    return view


def _compare_receipts(verdict: Verdict, seen: Observed) -> list[Mismatch]:
    out: list[Mismatch] = []
    for ref, items in verdict.receipts.items():
        got = seen.receipts.get(ref)
        if got is None:
            out.append(Mismatch(f"receipts.{ref}", [_receipt_view(i, with_rule=False) for i in items], None))
            continue
        want_view = [_receipt_view(i, with_rule=i.rule_id is not None) for i in items]
        have_view = [
            _receipt_view(g, with_rule=w.rule_id is not None) for g, w in zip(got, items, strict=False)
        ] + [_receipt_view(g, with_rule=False) for g in got[len(items) :]]
        if want_view != have_view:
            out.append(Mismatch(f"receipts.{ref}", want_view, have_view))
    return out


def compare(
    verdict: Verdict, seen: Observed, *, snapshot: Callable[[str], str] | None = None
) -> list[Mismatch]:
    """Every difference between ``verdict`` and ``seen``. An empty list means the verdict holds exactly.

    ``snapshot(name)`` reads a file under ``snapshots/``; it is needed only when the verdict names a card.
    """
    out = _eq_list("events", verdict.events, seen.events)
    out += _compare_event_fields(verdict, seen)
    if verdict.reason_codes is not None:
        out += _eq_list("reason_codes", verdict.reason_codes, seen.reason_codes)
    out += _compare_requests(verdict, seen)
    out += _compare_resolutions(verdict, seen)
    out += _compare_receipts(verdict, seen)
    if verdict.store_writes is not None and verdict.store_writes != seen.store_writes:
        out.append(Mismatch("store_writes", verdict.store_writes, seen.store_writes))
    if verdict.card:
        if snapshot is None or not seen.cards:
            out.append(Mismatch("card", list(verdict.card), "<no card was rendered>", "add a `render` step"))
        elif len(verdict.card) > 1 and len(verdict.card) != len(seen.cards):
            wanted_n, seen_n = f"{len(verdict.card)} renders", f"{len(seen.cards)} renders"
            out.append(Mismatch("card", wanted_n, seen_n, "card list"))
        else:
            names = verdict.card if len(verdict.card) > 1 else verdict.card * len(seen.cards)
            for n, (name, text) in enumerate(zip(names, seen.cards, strict=True)):
                wanted = snapshot(name)
                if text != wanted:
                    out.append(Mismatch("card", wanted, text, f"snapshot {name}, render {n + 1}"))
                    break
    for text in verdict.card_lacks:
        found = [n for n, card in enumerate(seen.cards) if text in card]
        if found:
            out.append(
                Mismatch("card_lacks", f"no card holds {text!r}", f"card(s) {found} hold it", "rendered text")
            )
    return out


# ---------------------------------------------------------------------------- the report


def _lines(value: object) -> list[str]:
    if isinstance(value, (list, tuple)):
        return [repr(item) for item in value] if value else ["(empty)"]
    if isinstance(value, dict):
        return [f"{k} = {v!r}" for k, v in value.items()] or ["(empty)"]
    if isinstance(value, str) and "\n" in value:
        return value.splitlines()
    return [repr(value)]


def _side_by_side(expected: list[str], actual: list[str]) -> list[str]:
    width = max([len("expected"), *(len(line) for line in expected)])
    rows = [f"    {'expected'.ljust(width)} | actual"]
    for n in range(max(len(expected), len(actual))):
        left = expected[n] if n < len(expected) else ""
        right = actual[n] if n < len(actual) else ""
        mark = " " if left == right else "!"
        rows.append(f"  {mark} {left.ljust(width)} | {right}")
    return rows


def render_mismatches(scenario_id: str, found: Sequence[Mismatch]) -> str:
    """The failure text: each differing field with the expected and the actual value side by side."""
    out = [f"scenario {scenario_id}: {len(found)} field(s) differ from the verdict"]
    for item in found:
        out.append(f"- {item.where}" + (f" ({item.note})" if item.note else ""))
        out += _side_by_side(_lines(item.expected), _lines(item.actual))
    out.append(
        "A verdict is what PRD 05 and the design require. If the actual column is wrong, the code has a bug "
        "(a finding for 7.CR); if the expected column is wrong, the scenario has an error."
    )
    return "\n".join(out)
