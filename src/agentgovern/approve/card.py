"""The approval card: one renderer for every channel (design/approve.md §11, AP-10, AP-11, AP-14).

:func:`render` builds one structured :class:`Card` from a stored record: a header and four blocks, **Action**,
**Policy**, **Blast radius** and **Session**, each a list of :class:`Line` (a label, a value, and a flag that
says whether the value is chrome or request text). :func:`format_text` turns a card into plain text. A
channel formats a card; it never builds one from request fields.

Two kinds of line:

* a **trusted** line is chrome: its value is built from typed fields (a state, a criticality, a registered
  reason code, a ``domain.verb``, a count) or is fixed text. No request string is interpolated into it.
* an **untrusted** line holds request text. Its value is already escaped and capped by
  :func:`~agentgovern.approve.untrusted.escape_untrusted`, and the formatter shows it in double quotes under
  the fixed label :data:`UNTRUSTED_PREFIX`.

A field the request does not carry shows :data:`UNKNOWN_MARK`, a text marker that survives ``NO_COLOR`` and a
screen reader; it is never blank and never guessed (AP-11, I3). A field that is trusted only when the decision
stage vouches for it, and was not vouched for, shows the word "unverified" beside it (IN-62).

The card is read from the stored record. The matched rule is the decision stage's own (``matched_rule``) and
shows ``[unknown]`` when the request does not carry one. No freeze exists before 0.1.1, so the freeze flags
are always ``[unknown]``.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from agentgovern.approve.contract import UNVERIFIED_LABEL, ApprovalRecord, State, Trust
from agentgovern.approve.untrusted import CAP_ARGUMENTS, CAP_STRING, escape_untrusted
from agentgovern.canonical import canonical_bytes

__all__ = [
    "ASSURANCE_LINE",
    "BLOCK_NAMES",
    "KEY_LEGEND",
    "SHARED_USER_LIMIT",
    "TAIL_N",
    "UNKNOWN_MARK",
    "UNTRUSTED_PREFIX",
    "Block",
    "Card",
    "Line",
    "TextOptions",
    "format_text",
    "render",
]

#: AP-11: how a missing field shows. Text, so it holds with no colour and in a screen reader.
UNKNOWN_MARK: Final = "[unknown]"
#: §11.4 rule 3: the fixed chrome label before every untrusted value.
UNTRUSTED_PREFIX: Final = "untrusted (from the agent):"
BLOCK_NAMES: Final = ("Action", "Policy", "Blast radius", "Session")
#: Q13(a): how many recent calls of the session the card lists.
TAIL_N: Final = 5
#: §14.2: the assurance of the one 0.1.0 answering channel, as the single line the Policy block shows.
ASSURANCE_LABEL: Final = "answer channel"
ASSURANCE_VALUE: Final = "terminal (OS user + TTY, T1)"
ASSURANCE_LINE: Final = f"{ASSURANCE_LABEL}: {ASSURANCE_VALUE}"
#: §21, Q24(a): the honest limit of that assurance.
SHARED_USER_LIMIT: Final = (
    "the agent and the approver share one OS user; the TTY check does not stop a process running as that user"
)
#: §14.3, AP-40: the four keys of the terminal. Fixed text; it is shown only when the channel can answer.
KEY_LEGEND: Final = "a approve, d deny, ? detail, q leave pending"
#: AP-13: how many trailing hex characters of the action identity the card shows.
FINGERPRINT_HEX: Final = 8
_UNKNOWN_WORD: Final = "unknown"
_SGR_BOLD: Final = "\x1b[1m"
_SGR_YELLOW: Final = "\x1b[33m"
_SGR_RESET: Final = "\x1b[0m"
#: A value built from a typed field stays chrome only if it still has this shape; anything else is request
#: text and is shown as such.
_TYPED: Final = re.compile(r"[A-Za-z0-9_.:+/\-]{1,128}")
_FINGERPRINT: Final = re.compile(r"[0-9a-f]{8}")


# ---------------------------------------------------------------------------- the card


@dataclass(frozen=True, slots=True)
class Line:
    """One fact: a fixed label and a value.

    ``trusted`` is True when the value is chrome (typed fields or fixed text). When it is False the value is
    request text, already escaped and capped, and a formatter must show it in quotes under
    :data:`UNTRUSTED_PREFIX`. ``unknown`` marks a field the request does not carry (the value is then
    :data:`UNKNOWN_MARK`). ``unverified`` asks for the word "unverified" beside the value (IN-62).
    """

    label: str
    value: str
    trusted: bool
    unknown: bool = False
    unverified: bool = False


@dataclass(frozen=True, slots=True)
class Block:
    name: str
    lines: tuple[Line, ...]


@dataclass(frozen=True, slots=True)
class Card:
    """The one structured card.

    ``header`` names the request, ``blocks`` are the four of AP-10, and ``answer`` holds what an approver
    needs beside the keys: the fingerprint, the requester, the key legend and the confirmation prompt (AP-13,
    §11.4 rules 5 and 7).
    """

    header: Block
    blocks: tuple[Block, ...]
    answer: Block

    def sections(self) -> tuple[Block, ...]:
        return (self.header, *self.blocks, self.answer)

    def all_lines(self) -> Iterator[Line]:
        for blk in self.sections():
            yield from blk.lines


def _unknown(label: str) -> Line:
    return Line(label, UNKNOWN_MARK, True, unknown=True)


def _fixed(label: str, value: str) -> Line:
    return Line(label, value, True)


def _is_missing(value: str | None) -> bool:
    return value is None or not value.strip() or value.strip().lower() == _UNKNOWN_WORD


def _untrusted(label: str, *texts: str, sep: str = " ", unverified: bool = False) -> Line:
    """A line of request text: each text escaped and capped alone, then joined."""
    return Line(label, sep.join(escape_untrusted(t) for t in texts), False, unverified=unverified)


def _text_line(label: str, value: str | None, trust: Trust | None) -> Line:
    """A free-text field. Vouched for by the decision stage it is chrome (still escaped); otherwise it is
    request text, with the word "unverified" when IN-62 asks for it."""
    if value is None or _is_missing(value):
        return _unknown(label)
    if trust is Trust.TRUSTED:
        return Line(label, escape_untrusted(value), True)
    return _untrusted(label, value, unverified=trust is Trust.UNVERIFIED)


def _typed_line(label: str, value: str, trust: Trust | None) -> Line:
    """A value from a typed field (an enum, a registered code, a pattern-checked name)."""
    if not _TYPED.fullmatch(value):
        return _text_line(label, value, trust)
    return Line(label, value, True, unverified=trust is Trust.UNVERIFIED)


def _typed_line_or_unknown(label: str, value: str | None, trust: Trust | None) -> Line:
    """:func:`_typed_line` for a field the request may not carry: a missing one is ``[unknown]``."""
    if value is None or _is_missing(value):
        return _unknown(label)
    return _typed_line(label, value, trust)


def _trust(record: ApprovalRecord, name: str) -> Trust | None:
    return record.trust.get(name)


def _instant(text: str) -> datetime | None:
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    return moment.astimezone(UTC) if moment.tzinfo is not None else None


# ---------------------------------------------------------------------------- the blocks


def _time_left(record: ApprovalRecord, now: datetime | None, *, exact: bool = False) -> Line:
    if record.state is not State.PENDING:
        return _fixed("time left", "none (resolved)")
    expires = _instant(record.expires_at)
    if now is None or expires is None:
        return _unknown("time left")
    if now.tzinfo is None:
        raise ValueError("now must be a timezone-aware instant")
    seconds = int((expires - now).total_seconds())
    if seconds <= 0:
        return _fixed("time left", "expired")
    if exact:  # the last ladder tier (§15.2, AP-42): whole seconds, never rounded up into minutes
        return _fixed("time left", f"{seconds} s")
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return _fixed("time left", f"{hours}h {minutes:02d}m" if hours else f"{minutes}m {secs:02d}s")


def _header(record: ApprovalRecord, now: datetime | None, *, exact_time_left: bool = False) -> Block:
    expires = _instant(record.expires_at)
    return Block(
        "Request",
        (
            _typed_line("id", record.request_id, None),
            _typed_line("state", record.state.value, None),
            _typed_line("class", record.class_, _trust(record, "class")),
            _fixed("expires", expires.strftime("%Y-%m-%dT%H:%M:%SZ")) if expires else _unknown("expires"),
            _time_left(record, now, exact=exact_time_left),
        ),
    )


def _argument_text(value: object) -> str:
    """An argument value as text: a string as it is, anything else as its canonical JSON."""
    if isinstance(value, str):
        return value
    try:
        return canonical_bytes(value).decode("utf-8")
    except (TypeError, ValueError):  # a float or a lone surrogate: intake refuses both
        return repr(value)


def _argument_lines(arguments: Mapping[str, object]) -> list[Line]:
    """One line per argument, under the 1,024-character block cap and the 200-character string cap (Q13)."""
    if not arguments:
        return [_fixed("argument", "none")]
    lines: list[Line] = []
    budget = CAP_ARGUMENTS
    skipped = 0
    for key in sorted(arguments, key=str):
        if budget <= 0:
            skipped += 1
            continue
        value = arguments[key]
        entry = f"{key}: {_argument_text(value)}"
        cap = min(CAP_STRING, budget)
        budget -= min(len(entry), cap)
        lines.append(Line("argument", escape_untrusted(entry, cap=cap), False))
    if skipped:
        lines.append(
            _fixed("argument", f"{skipped} more omitted (the arguments block is capped at {CAP_ARGUMENTS})")
        )
    return lines


def _action_block(record: ApprovalRecord) -> Block:
    name = record.action
    return Block(
        "Action",
        (
            _text_line("tool", record.tool, Trust.UNTRUSTED),
            _text_line("server", record.server, Trust.UNTRUSTED),
            _typed_line("action", f"{name.domain}.{name.verb}", None),
            *_argument_lines(record.arguments),
            _text_line("environment", record.environment, _trust(record, "environment")),
            _text_line("data class", record.data_class, _trust(record, "data_class")),
        ),
    )


def _policy_block(record: ApprovalRecord) -> Block:
    ref = record.policy_ref
    ref_trust = _trust(record, "policy_ref")
    return Block(
        "Policy",
        (
            _typed_line_or_unknown("matched rule", record.matched_rule, _trust(record, "matched_rule")),
            _typed_line("reason code", record.reason_code, _trust(record, "reason_code")),
            _text_line("policy version", ref.version if ref else None, ref_trust),
            _text_line("policy hash", ref.hash if ref else None, ref_trust),
            _typed_line("criticality", record.criticality.value, _trust(record, "criticality")),
            _unknown("freeze flags"),
            _fixed(ASSURANCE_LABEL, ASSURANCE_VALUE),
            _fixed("limit", SHARED_USER_LIMIT),
        ),
    )


def _blast_block(record: ApprovalRecord) -> Block:
    radius = record.blast_radius
    trust = _trust(record, "blast_radius")
    stage = trust is Trust.TRUSTED
    reversibility = (
        _unknown("reversibility")
        if radius.reversibility == _UNKNOWN_WORD
        else Line("reversibility", radius.reversibility, True, unverified=not stage)
    )
    affected = (
        _unknown("affected")
        if radius.affected_estimate == _UNKNOWN_WORD
        else Line("affected", str(radius.affected_estimate), True, unverified=not stage)
    )
    return Block(
        "Blast radius",
        (
            _text_line("resource", radius.resource, trust),
            affected,
            reversibility,
            _text_line("credential class", radius.credential_class, trust),
        ),
    )


def _session_block(record: ApprovalRecord) -> Block:
    by = record.requested_by
    lines = [
        _untrusted("agent", record.ctx.agent_id),
        _untrusted("session", record.session_id),
        _untrusted("requested by", by.kind.value, by.name, by.version),
    ]
    tail = record.session_tail[-TAIL_N:]
    if tail:
        lines += [
            _untrusted(f"recent call {n}", item.title, item.outcome, sep=" -> ")
            for n, item in enumerate(tail, start=1)
        ]
    else:
        lines.append(_unknown("recent calls"))
    lines += [_unknown("counters"), _unknown("earlier requests")]
    return Block("Session", tuple(lines))


def _answer_block(record: ApprovalRecord, *, can_answer: bool, typed_confirmation: bool) -> Block:
    """Answer affordances come from ``can_answer`` and the state, never from request text (§11.4 rule 5)."""
    tail = record.action_identity[-FINGERPRINT_HEX:]
    by = record.requested_by
    name = f"{record.action.domain}.{record.action.verb}"
    if record.state is not State.PENDING:
        keys = "none (the request is resolved)"
    elif not can_answer:
        keys = "none (this channel cannot answer)"
    else:
        keys = KEY_LEGEND
    asks = can_answer and typed_confirmation and record.state is State.PENDING
    return Block(
        "Answer",
        (
            _fixed("action identity", f"...{tail}")
            if _FINGERPRINT.fullmatch(tail)
            else _unknown("action identity"),
            _untrusted("requested by", by.kind.value, by.name, by.version),
            _fixed("keys", keys),
            _fixed("confirmation", f'type "{name}" to approve')
            if asks and _TYPED.fullmatch(name)
            else _fixed("confirmation", "none"),
        ),
    )


def render(
    record: ApprovalRecord,
    *,
    now: datetime | None = None,
    can_answer: bool = False,
    typed_confirmation: bool = False,
    exact_time_left: bool = False,
) -> Card:
    """The one card for ``record``.

    ``now`` is an aware instant from the caller's clock; without it the time left is unknown (this module
    reads no clock). ``can_answer`` is True only when the delivering channel may answer and holds a valid
    claim for this request; only then are the keys shown. ``typed_confirmation`` is True when the class asks
    the approver to type the action's short name (AP-25); the card shows the prompt, the guard checks the
    phrase (Q12). ``exact_time_left`` is True for the last ladder tier (AP-42, §15.2): the ``time left`` line
    then reads ``<n> s`` instead of minutes and seconds; ``escalation.shows_exact_time_left`` says when.
    """
    return Card(
        header=_header(record, now, exact_time_left=exact_time_left),
        blocks=(
            _action_block(record),
            _policy_block(record),
            _blast_block(record),
            _session_block(record),
        ),
        answer=_answer_block(record, can_answer=can_answer, typed_confirmation=typed_confirmation),
    )


# ---------------------------------------------------------------------------- the text formatter


@dataclass(frozen=True, slots=True)
class TextOptions:
    """How a card becomes text (§11.3).

    ``plain`` drops headings and indentation and prefixes every line with its block, so each line is one
    self-contained fact; it also turns colour off. ``color`` adds only SGR codes, never cursor movement, and
    only beside a text marker. ``utf8`` lets non-ASCII request text through; otherwise the output is ASCII.
    """

    plain: bool = False
    color: bool = False
    utf8: bool = False

    @classmethod
    def resolve(
        cls,
        *,
        plain: bool = False,
        no_color: bool = False,
        env: Mapping[str, str] | None = None,
        isatty: bool = False,
        encoding: str | None = None,
    ) -> TextOptions:
        """The options for a stream. ``plain`` and ``no_color`` are the CLI's ``--plain`` and ``--no-color``;
        ``NO_COLOR`` set to anything but the empty string also turns colour off (no-color.org)."""
        env = os.environ if env is None else env
        color = isatty and not plain and not no_color and not env.get("NO_COLOR")
        utf8 = encoding is not None and encoding.lower().replace("-", "").replace("_", "") == "utf8"
        return cls(plain=plain, color=color, utf8=utf8)


def _sgr(text: str, code: str, on: bool) -> str:
    return f"{code}{text}{_SGR_RESET}" if on else text


def _fact(line: Line, color: bool) -> str:
    if line.unknown:
        value = _sgr(UNKNOWN_MARK, _SGR_BOLD, color)
    elif line.trusted:
        value = line.value
    else:
        value = f'{UNTRUSTED_PREFIX} "{line.value}"'
    if line.unverified:
        value += " " + _sgr(f"({UNVERIFIED_LABEL})", _SGR_YELLOW, color)
    return f"{line.label}: {value}"


def format_text(card: Card, options: TextOptions | None = None) -> str:
    """``card`` as plain text, one fact per line, ending in a newline. No cursor movement, ever."""
    opts = options or TextOptions()
    color = opts.color and not opts.plain
    out: list[str] = []
    for index, blk in enumerate(card.sections()):
        key = blk.name.lower().replace(" ", "-")
        if not opts.plain:
            if index:
                out.append("")
            out.append(blk.name)
        out += [
            f"{key}.{_fact(line, color)}" if opts.plain else f"  {_fact(line, color)}" for line in blk.lines
        ]
    text = "\n".join(out) + "\n"
    return text if opts.utf8 else text.encode("ascii", "backslashreplace").decode("ascii")
