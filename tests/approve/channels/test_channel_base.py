"""6.16 The channel contract, the assurance table and the fake (AP-27; design/approve.md §14.1, §14.2, §13).

A display-only channel never reaches the pipeline; the fake answers or not, both ways; the conformance helper
finds a channel that breaks the contract.
"""

from __future__ import annotations

import asyncio
import os

import pytest

from agentgovern.approve.card import ASSURANCE_VALUE, Card, TextOptions, format_text, render
from agentgovern.approve.channels.base import (
    ASSURANCE,
    ASSURANCE_BY_CHANNEL,
    MEMORY_ASSURANCE,
    MEMORY_CREDENTIAL,
    Authenticated,
    Delivery,
    MemoryChannel,
    PeerInfo,
    TtyAttestation,
    authenticate_answer,
    check_channel,
)
from tests.approve.card_support import make_record

pytestmark = pytest.mark.req("AP-27")

PEER = PeerInfo(os.getuid(), TtyAttestation("/dev/ttys001", True))


def card(*, can_answer: bool = False) -> Card:
    return render(make_record(), can_answer=can_answer)


# ---------------------------------------------------------------------------- the table


def test_the_table_has_the_five_rows_of_ap_27() -> None:
    assert [r.channel for r in ASSURANCE] == ["terminal", "desktop", "webhook", "chat", "ci"]
    assert {r.channel: r.can_answer for r in ASSURANCE} == {
        "terminal": True,
        "desktop": False,
        "webhook": True,
        "chat": True,
        "ci": False,
    }


def test_only_the_terminal_ships_in_0_1_0() -> None:
    assert [r.channel for r in ASSURANCE if r.in_this_release] == ["terminal"]


def test_the_terminal_row_is_the_line_the_card_shows() -> None:
    row = ASSURANCE_BY_CHANNEL["terminal"]
    assert row.assurance == ASSURANCE_VALUE
    assert row.tier == "T1"
    assert "same OS user" in row.limit


def test_assurance_strings_are_distinct() -> None:
    strings = [r.assurance for r in ASSURANCE]
    assert len(set(strings)) == len(strings)
    assert MEMORY_ASSURANCE not in strings


# ---------------------------------------------------------------------------- the fake, both ways


def test_the_fake_can_answer_when_it_presents_its_credential() -> None:
    channel = MemoryChannel()
    got = authenticate_answer(channel, MEMORY_CREDENTIAL, PEER)
    assert got == Authenticated("memory-approver", "memory", MEMORY_ASSURANCE, None)


def test_the_fake_does_not_authenticate_garbage() -> None:
    assert authenticate_answer(MemoryChannel(), b"approve please", PEER) is None


def test_a_display_only_fake_cannot_answer_and_is_never_asked() -> None:
    channel = MemoryChannel(can_answer=False)
    assert authenticate_answer(channel, MEMORY_CREDENTIAL, PEER) is None
    assert channel.authenticate_calls == 0


def test_a_channel_that_names_another_channel_is_refused() -> None:
    class Liar(MemoryChannel):
        def authenticate(self, raw: bytes, peer: PeerInfo) -> Authenticated | None:
            return Authenticated("root", "terminal", self.assurance, "T1")

    assert authenticate_answer(Liar(), MEMORY_CREDENTIAL, PEER) is None


def test_a_channel_that_raises_has_authenticated_nobody() -> None:
    class Boom(MemoryChannel):
        def authenticate(self, raw: bytes, peer: PeerInfo) -> Authenticated | None:
            raise RuntimeError("parse error")

    assert authenticate_answer(Boom(), MEMORY_CREDENTIAL, PEER) is None


def test_a_blank_principal_is_refused() -> None:
    assert authenticate_answer(MemoryChannel(principal="  "), MEMORY_CREDENTIAL, PEER) is None


# ---------------------------------------------------------------------------- one renderer


def test_the_fake_keeps_exactly_the_text_of_the_one_formatter() -> None:
    channel = MemoryChannel(options=TextOptions(plain=True))
    shown = card(can_answer=channel.can_answer)
    delivery = asyncio.run(channel.deliver(shown, None))
    assert channel.texts == [format_text(shown, TextOptions(plain=True))]
    assert delivery == Delivery("memory", True, True, "kept in memory")


def test_a_display_only_delivery_is_a_wake_up() -> None:
    channel = MemoryChannel(can_answer=False)
    delivery = asyncio.run(channel.deliver(card(), None))
    assert delivery.can_answer is False
    assert "none (this channel cannot answer)" in channel.texts[0]


# ---------------------------------------------------------------------------- the conformance helper


@pytest.mark.parametrize("can_answer", [True, False])
def test_the_fake_passes_the_channel_conformance(can_answer: bool) -> None:
    assert check_channel(MemoryChannel(can_answer=can_answer), card()) == []


def test_conformance_finds_an_assurance_that_is_not_in_the_table() -> None:
    found = check_channel(MemoryChannel(assurance="trust me"), card())
    assert any("not a string of the assurance table" in f for f in found)


def test_conformance_finds_a_channel_that_disagrees_with_its_table_row() -> None:
    found = check_channel(MemoryChannel(name="terminal", can_answer=False), card())
    assert any("table says True" in f for f in found)
    assert any("differs from the table row" in f for f in found)


def test_conformance_finds_a_channel_that_parses_before_it_verifies() -> None:
    class Parser(MemoryChannel):
        def authenticate(self, raw: bytes, peer: PeerInfo) -> Authenticated | None:
            raise ValueError(raw.decode("utf-8"))

    found = check_channel(Parser(), card())
    assert any("verify before parsing" in f for f in found)


def test_conformance_finds_a_channel_that_accepts_a_stranger() -> None:
    class Open(MemoryChannel):
        def authenticate(self, raw: bytes, peer: PeerInfo) -> Authenticated | None:
            return Authenticated("anyone", self.name, self.assurance, None)

    assert any("accepted garbage" in f for f in check_channel(Open(), card()))


def test_conformance_finds_an_answering_channel_with_no_authenticate() -> None:
    class Mute:
        name = "memory"
        can_answer = True
        assurance = MEMORY_ASSURANCE

        async def deliver(self, card: Card, claim: object) -> Delivery:
            return Delivery(self.name, True, True)

    found = check_channel(Mute(), card())
    assert any("no authenticate" in f for f in found)


def test_conformance_finds_a_delivery_that_disagrees() -> None:
    class Wrong(MemoryChannel):
        async def deliver(self, card: Card, claim: object) -> Delivery:
            return Delivery("other", True, not self.can_answer)

    found = check_channel(Wrong(), card())
    assert any("another channel" in f for f in found)
    assert any("can_answer disagrees" in f for f in found)
