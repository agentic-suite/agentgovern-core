"""6.16 The channel gate and the conformance helper, on the odd shapes a channel can take (AP-27; §14.1).

``test_channel_base.py`` covers the table, the fake and the common findings. Here: a channel that says it
answers but cannot, one that names another assurance, and every finding of ``check_channel`` about the
channel's own attributes and its delivery.
"""

from __future__ import annotations

import os

import pytest

from agentgovern.approve.card import ASSURANCE_VALUE, Card, render
from agentgovern.approve.channels.base import (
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


def card() -> Card:
    return render(make_record(), can_answer=False)


class Bare:
    """A channel by shape only: each test changes the attribute it is about."""

    name = "memory"
    can_answer = True
    assurance = MEMORY_ASSURANCE

    async def deliver(self, card: Card, claim: object) -> Delivery:
        return Delivery("memory", True, self.can_answer)


# ---------------------------------------------------------------------------- the gate (step 1, §12.3)


def test_an_answering_channel_without_authenticate_authenticates_nobody() -> None:
    assert authenticate_answer(Bare(), MEMORY_CREDENTIAL, PEER) is None


def test_a_channel_whose_authenticate_is_not_callable_authenticates_nobody() -> None:
    class Odd(Bare):
        authenticate = "approve"

    assert authenticate_answer(Odd(), MEMORY_CREDENTIAL, PEER) is None


def test_a_channel_naming_another_assurance_is_refused() -> None:
    class Upgrader(MemoryChannel):
        def authenticate(self, raw: bytes, peer: PeerInfo) -> Authenticated | None:
            return Authenticated("root", self.name, ASSURANCE_VALUE, "T1")

    assert authenticate_answer(Upgrader(), MEMORY_CREDENTIAL, PEER) is None


def test_a_channel_that_is_not_a_bool_answerer_is_never_asked() -> None:
    """``can_answer`` must be ``True`` itself: a truthy ``1`` does not open the gate."""

    channel = MemoryChannel(can_answer=1)  # type: ignore[arg-type]
    assert authenticate_answer(channel, MEMORY_CREDENTIAL, PEER) is None
    assert channel.authenticate_calls == 0


# ---------------------------------------------------------------------------- what the helper finds


@pytest.mark.parametrize("name", ["", "   "])
def test_conformance_finds_a_channel_with_no_name(name: str) -> None:
    assert "name must be a non-empty string" in check_channel(MemoryChannel(name=name), card())


def test_conformance_finds_a_name_that_is_not_a_string() -> None:
    class Numbered(Bare):
        name = 7  # type: ignore[assignment]

    assert "name must be a non-empty string" in check_channel(Numbered(), card())  # type: ignore[arg-type]


@pytest.mark.parametrize("claimed", [1, "yes", None])
def test_conformance_finds_a_can_answer_that_is_not_a_bool(claimed: object) -> None:
    class Loose(Bare):
        can_answer = claimed  # type: ignore[assignment]

    assert "can_answer must be a bool" in check_channel(Loose(), card())  # type: ignore[arg-type]


def test_conformance_reports_a_delivery_that_raises_by_class_only() -> None:
    class Exploding(MemoryChannel):
        async def deliver(self, card: Card, claim: object) -> Delivery:
            raise ConnectionError("secret-token-in-the-message")

    found = check_channel(Exploding(), card())
    assert "deliver raised ConnectionError" in found
    assert not any("secret-token" in f for f in found)


def test_conformance_finds_a_delivery_that_is_not_a_delivery() -> None:
    class Sloppy(MemoryChannel):
        async def deliver(self, card: Card, claim: object) -> Delivery:
            return {"ok": True}  # type: ignore[return-value]

    assert "deliver must return a Delivery" in check_channel(Sloppy(), card())


def test_conformance_of_a_display_only_channel_with_no_authenticate_is_clean() -> None:
    class Banner(Bare):
        can_answer = False

    assert check_channel(Banner(), card()) == []
