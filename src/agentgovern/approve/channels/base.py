"""Channels: the contract, the assurance table and the fake (6.16; design/approve.md §14.1, §14.2, PRD 15).

A channel carries a card to an approver and, when it can answer, carries the answer back. The contract is
PRD 15 §3 (``name``, ``can_answer``, ``assurance``, ``deliver``) plus one method for channels that answer,
:meth:`AnsweringChannel.authenticate`, which checks who is talking **before** the bytes are parsed (§14.1,
pipeline step 1 of §12.3).

* :data:`ASSURANCE` is the assurance table of §14.2 as data (AP-27). "The assurance table is the contract
  later channels join": each later channel adds one row and passes :func:`check_channel`.
* :func:`authenticate_answer` is the one door an answer takes into the pipeline. A display-only channel
  (``can_answer`` false) is never asked: it has no principal to give, so its answer is refused here and never
  reaches the pipeline (§13, "Display-only channels cannot answer").
* :class:`MemoryChannel` is the fake that ships with the kit (PRD 15 §4). It can answer or not, both ways.
* :func:`check_channel` is the channel conformance helper: what every channel must do, as findings.

Nothing here reads a clock, an environment variable or a config key.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, Protocol

from agentgovern.approve.card import ASSURANCE_VALUE, TextOptions, format_text

if TYPE_CHECKING:
    from agentgovern.approve.card import Card
    from agentgovern.approve.store import Claim

__all__ = [
    "ASSURANCE",
    "ASSURANCE_BY_CHANNEL",
    "MEMORY_ASSURANCE",
    "MEMORY_CREDENTIAL",
    "MEMORY_ROW",
    "AnsweringChannel",
    "AssuranceRow",
    "Authenticated",
    "Channel",
    "Delivery",
    "MemoryChannel",
    "PeerInfo",
    "TtyAttestation",
    "authenticate_answer",
    "check_channel",
]


# ---------------------------------------------------------------------------- the assurance table (§14.2)


@dataclass(frozen=True)
class AssuranceRow:
    """One row of the assurance table (AP-27, §14.2)."""

    channel: str
    can_answer: bool
    #: Who the principal of an answer is, in words.
    principal: str
    #: The string the card shows and a channel's ``assurance`` attribute holds.
    assurance: str
    #: The assurance tier of PRD 23 §2 (``T1``...), or ``None`` where 0.1.0 defines none.
    tier: str | None
    #: The release that ships the channel.
    release: str
    #: The honest limit (I3), stated in the table and on the card.
    limit: str

    @property
    def in_this_release(self) -> bool:
        return self.release == "0.1.0"


#: AP-27 and §14.2. Only the terminal is built in 0.1.0; the other rows are the contract later channels join.
ASSURANCE: Final[tuple[AssuranceRow, ...]] = (
    AssuranceRow(
        channel="terminal",
        can_answer=True,
        principal="OS user (the peer uid mapped to a user name) with a TTY the client attests it owns",
        assurance=ASSURANCE_VALUE,
        tier="T1",
        release="0.1.0",
        limit=(
            "A process running as the same OS user can open its own pseudo-terminal and drive the CLI. "
            "The TTY check stops non-interactive use and mistakes; it does not stop a same-user adversary. "
            "Only OS-user separation (`run --user`, PRD 06 §2) does."
        ),
    ),
    AssuranceRow(
        channel="desktop",
        can_answer=False,
        principal="none: a wake-up only, the answer is given in the terminal",
        assurance="desktop notification (wake-up only; answer in the terminal, T2)",
        tier="T2",
        release="0.2.0",
        limit="not in 0.1.0",
    ),
    AssuranceRow(
        channel="webhook",
        can_answer=True,
        principal="the identity the signed callback verifies",
        assurance="webhook (HMAC-signed outbound; answered only through the signed callback)",
        tier=None,
        release="0.1.1",
        limit="not in 0.1.0",
    ),
    AssuranceRow(
        channel="chat",
        can_answer=True,
        principal="the platform user id of a signature-verified callback, plus the roster",
        assurance="chat (platform user from a signature-verified callback, plus roster, T3)",
        tier="T3",
        release="after 0.1.0",
        limit="not in 0.1.0",
    ),
    AssuranceRow(
        channel="ci",
        can_answer=False,
        principal="none: waits and never decides",
        assurance="CI (waits, never decides)",
        tier=None,
        release="0.1.1",
        limit="A pipeline approving its own action is self-review.",
    ),
)
ASSURANCE_BY_CHANNEL: Final[Mapping[str, AssuranceRow]] = MappingProxyType({r.channel: r for r in ASSURANCE})

#: The fake's own assurance. It is not a row of the table: no store enables it, and the ``channels`` command
#: never lists it. The conformance helper accepts it so the fake passes the helper it exists to test.
MEMORY_ASSURANCE: Final = "memory (test fake, no real authentication)"
MEMORY_ROW: Final = AssuranceRow(
    channel="memory",
    can_answer=True,
    principal="a fixed test principal",
    assurance=MEMORY_ASSURANCE,
    tier=None,
    release="test only",
    limit="A fake for tests. It proves nothing about a person.",
)
#: What the fake takes as proof of who is talking.
MEMORY_CREDENTIAL: Final = b"memory-credential"


# ---------------------------------------------------------------------------- what crosses the contract


@dataclass(frozen=True)
class TtyAttestation:
    """What the terminal client says about its own TTY. The daemon records it and cannot verify it (§14.2)."""

    path: str
    owned: bool


@dataclass(frozen=True)
class PeerInfo:
    """Who is on the other end of the connection, as the transport learned it (not as the sender wrote it)."""

    uid: int
    tty: TtyAttestation | None = None


@dataclass(frozen=True)
class Authenticated:
    """The result of step 1: a principal and the assurance it carries. Never a field of the answer (AP-20)."""

    principal: str
    channel: str
    #: The channel's assurance string, as on the card.
    assurance: str
    #: The assurance tier (``T1``), or ``None`` where none is defined.
    tier: str | None
    #: ``attested`` for a TTY the client claims and the daemon cannot check (§14.2); ``None`` otherwise.
    tty: str | None = None


@dataclass(frozen=True)
class Delivery:
    """What a channel did with a card. The bus records it as an event (§17); ``can_answer`` false is a
    wake-up and is recorded as one, not as a presentation (§17.4)."""

    channel: str
    ok: bool
    can_answer: bool
    detail: str = ""


class Channel(Protocol):
    """PRD 15 §3. A channel renders from the one renderer and never answers when ``can_answer`` is false."""

    name: str
    can_answer: bool
    assurance: str

    async def deliver(self, card: Card, claim: Claim | None) -> Delivery: ...


class AnsweringChannel(Channel, Protocol):
    """A channel that answers (§14.1, additive per PRD 15 §6). A channel with ``can_answer`` false has no
    ``authenticate``, and the pipeline refuses an answer that arrives through it."""

    def authenticate(self, raw: bytes, peer: PeerInfo) -> Authenticated | None:
        """Verify who is talking **before** parsing ``raw``. ``None`` when authenticity is not proved."""
        ...


def authenticate_answer(channel: Channel, raw: bytes, peer: PeerInfo) -> Authenticated | None:
    """Step 1 of the answer pipeline (§12.3): the principal of an answer, or ``None``.

    A channel that cannot answer is never asked (§13). A channel that fails, raises, or names another
    channel or assurance than its own gives ``None``: an answer is accepted only when step 1 says so.
    """
    if channel.can_answer is not True:
        return None
    check = getattr(channel, "authenticate", None)
    if not callable(check):
        return None
    try:
        got = check(raw, peer)
    except Exception:  # a channel that fails to authenticate has not authenticated anyone
        return None
    if not isinstance(got, Authenticated) or not got.principal.strip():
        return None
    if got.channel != channel.name or got.assurance != channel.assurance:
        return None
    return got


# ---------------------------------------------------------------------------- the fake (PRD 15 §4)


@dataclass
class _Delivered:
    text: str
    claim_id: str | None


@dataclass
class MemoryChannel:
    """The fake channel of the kit. It keeps what it was given, as the text a person would read.

    ``can_answer`` is both ways: ``MemoryChannel()`` answers, ``MemoryChannel(can_answer=False)`` is a
    display-only channel that must never reach the pipeline. An answering fake authenticates a caller that
    presents :data:`MEMORY_CREDENTIAL` as ``raw``, whatever else the bytes hold, and then names ``principal``.
    """

    can_answer: bool = True
    name: str = "memory"
    principal: str = "memory-approver"
    assurance: str = MEMORY_ASSURANCE
    options: TextOptions = field(default_factory=TextOptions)
    delivered: list[_Delivered] = field(default_factory=list)
    #: How many times ``authenticate`` was called: a display-only channel must stay at 0.
    authenticate_calls: int = 0

    async def deliver(self, card: Card, claim: Claim | None) -> Delivery:
        self.delivered.append(_Delivered(format_text(card, self.options), claim.claim_id if claim else None))
        return Delivery(self.name, True, self.can_answer, "kept in memory")

    def authenticate(self, raw: bytes, peer: PeerInfo) -> Authenticated | None:
        self.authenticate_calls += 1
        if not self.can_answer or raw != MEMORY_CREDENTIAL:
            return None
        return Authenticated(self.principal, self.name, self.assurance, None)

    @property
    def texts(self) -> list[str]:
        return [d.text for d in self.delivered]


# ---------------------------------------------------------------------------- the conformance helper


_GARBAGE: Final = b"\xff\xfe{not json, and not signed"
_STRANGER: Final = PeerInfo(uid=-1)


def check_channel(channel: Channel, card: Card) -> list[str]:
    """What a channel must do (§14.1), as findings. An empty list is a pass.

    The channel says what it is (a name, a boolean ``can_answer``, an ``assurance`` string from the table, and
    the table's own ``can_answer`` for a named row); it takes a card, not a request, and answers with a
    delivery that agrees with it; a channel that cannot answer is never given a principal; a channel that can
    answer verifies before it parses, so a stranger holding garbage gets ``None`` and not an exception.
    """
    found: list[str] = []
    name, can_answer, assurance = channel.name, channel.can_answer, channel.assurance
    if not isinstance(name, str) or not name.strip():
        found.append("name must be a non-empty string")
    if type(can_answer) is not bool:
        found.append("can_answer must be a bool")
    known = {row.assurance for row in ASSURANCE} | {MEMORY_ASSURANCE}
    if assurance not in known:
        found.append(f"assurance {assurance!r} is not a string of the assurance table")
    row = ASSURANCE_BY_CHANNEL.get(name) if isinstance(name, str) else None
    if row is not None:
        if row.can_answer != can_answer:
            found.append(f"can_answer is {can_answer} but the table says {row.can_answer} for {name}")
        if row.assurance != assurance:
            found.append(f"assurance differs from the table row of {name}")
    found += _check_delivery(channel, card)
    found += _check_gate(channel)
    return found


def _check_delivery(channel: Channel, card: Card) -> list[str]:
    try:
        got = asyncio.run(channel.deliver(card, None))
    except Exception as exc:
        return [f"deliver raised {type(exc).__name__}"]
    if not isinstance(got, Delivery):
        return ["deliver must return a Delivery"]
    found: list[str] = []
    if got.channel != channel.name:
        found.append("the delivery names another channel")
    if got.can_answer != channel.can_answer:
        found.append("the delivery's can_answer disagrees with the channel's")
    return found


def _check_gate(channel: Channel) -> list[str]:
    stranger = PeerInfo(uid=-1, tty=TtyAttestation("/dev/null", False))
    if channel.can_answer is not True:
        if authenticate_answer(channel, _GARBAGE, stranger) is not None:
            return ["a channel that cannot answer produced a principal"]
        return []
    check = getattr(channel, "authenticate", None)
    if not callable(check):
        return ["a channel that can answer has no authenticate"]
    try:
        got = check(_GARBAGE, _STRANGER)
    except Exception as exc:
        return [f"authenticate raised {type(exc).__name__} on unauthenticated input: verify before parsing"]
    if got is not None:
        return ["authenticate accepted garbage from a stranger"]
    return []
