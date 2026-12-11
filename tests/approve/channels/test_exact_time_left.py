"""AP-42 (6.21, §15.2): the last ladder tier's card shows the exact time left (terminal, ``pending``).

The daemon knows the ladder, so its ``ask`` service says (``open`` and ``pending``) whether a request is at
the last tier it can reach; the terminal client then renders ``time left: <n> s``.
"""

from __future__ import annotations

import io
import os
from collections.abc import Iterator
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest

from agentgovern import layout
from agentgovern.approve.card import Card, TextOptions, format_text
from agentgovern.approve.channels import terminal
from agentgovern.approve.channels.base import Delivery
from agentgovern.approve.channels.terminal import AskClient, TerminalChannel, format_list, review
from agentgovern.approve.escalation import EscalationStore
from agentgovern.approve.stage import open_stage
from agentgovern.approve.store import Claim, Event
from agentgovern.clock import FakeClock, TimeGuard
from agentgovern.config import ClassRouting, Config, Tier
from agentgovern.service import socket as svc
from tests.approve.channels.rig import Rig, make_rig
from tests.approve.intake_support import flood_ask, make_routing
from tests.approve.store.support import START, open_ledger
from tests.approve.support import make_decision

pytestmark = pytest.mark.req("AP-42")

TIERS = (
    Tier(1, 0, "buddy", ("alice",), ("terminal",)),
    Tier(2, 120, "oncall", ("carol",), ("terminal",)),
)
NO_STREAM = io.StringIO()


class Quiet:
    """A terminal that leaves at once and keeps what was written."""

    def __init__(self) -> None:
        self.out: list[str] = []

    def write(self, text: str) -> None:
        self.out.append(text)

    def read_key(self, prompt: str) -> str:
        return "q"

    def read_line(self, prompt: str) -> str | None:
        return None

    @property
    def text(self) -> str:
        return "".join(self.out)


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Rig]:
    monkeypatch.setattr(terminal, "attest_tty", lambda _i, _o: {"path": "/dev/ttys004", "owned": True})
    with make_rig(tmp_path, tiers_for=lambda _record: TIERS) as made:
        yield made


def client(rig: Rig) -> AskClient:
    def send(_path: Path, frame: dict[str, Any], _timeout: float) -> dict[str, Any]:
        with svc.peer_context(os.getuid()):
            return rig.service.handle(frame)

    return AskClient(Path("/unused"), send=send)


def card_text(rig: Rig, request_id: str) -> str:
    term = Quiet()
    review(client(rig), term, TextOptions(plain=True), request_id, stdin=NO_STREAM, stdout=NO_STREAM)
    return term.text


def move_to_tier_two(rig: Rig, request_id: str) -> None:
    assert isinstance(rig.store, EscalationStore)
    moved = rig.store.advance_tier(
        request_id,
        from_tier=1,
        to_tier=2,
        escalate_at=None,
        event=lambda ids: Event("agentgovern.approval.escalated.v2", {"revoked_claim_ids": list(ids)}, None),
    )
    assert moved is not None


def test_the_card_of_tier_one_shows_minutes_and_seconds(rig: Rig) -> None:
    record = rig.raise_request()
    assert "time left: 5m 00s" in card_text(rig, record.request_id)


def test_the_card_of_the_last_tier_shows_the_exact_seconds_left(rig: Rig) -> None:
    record = rig.raise_request()
    move_to_tier_two(rig, record.request_id)
    text = card_text(rig, record.request_id)
    assert "time left: 300 s" in text
    assert "5m 00s" not in text


def test_pending_marks_the_last_tier_and_prints_the_exact_seconds(rig: Rig) -> None:
    first = rig.raise_request("a")
    last = rig.raise_request("b")
    move_to_tier_two(rig, last.request_id)
    rows = {row["request_id"]: row for row in client(rig).pending()}
    assert rows[first.request_id]["exact_time_left"] is False
    assert rows[last.request_id]["exact_time_left"] is True
    listing = format_list([rows[first.request_id], rows[last.request_id]])
    first_line, last_line = listing.strip().splitlines()[1:]
    assert "left 5m 00s" in first_line
    assert "left 300 s" in last_line


def test_without_a_ladder_the_time_left_stays_in_minutes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(terminal, "attest_tty", lambda _i, _o: {"path": "/dev/ttys004", "owned": True})
    with make_rig(tmp_path) as plain:
        record = plain.raise_request()
        assert "time left: 5m 00s" in card_text(plain, record.request_id)


# ---------------------------------------------------------------------------- the consumer's own card


class Capture(TerminalChannel):
    """The terminal channel, keeping the text of every card the consumer delivers to it."""

    def __init__(self) -> None:
        super().__init__()
        self.cards: list[str] = []

    async def deliver(self, card: Card, claim: Claim | None) -> Delivery:
        self.cards.append(format_text(card))
        return await super().deliver(card, claim)


def test_the_consumer_card_of_the_last_tier_shows_the_exact_seconds_left(tmp_path: Path) -> None:
    ladder = (
        Tier(1, 0, "owners", ("alice",), ("terminal",)),
        Tier(2, 120, "owners", ("alice",), ("terminal",)),
    )
    base = make_routing()
    classes = {name: ClassRouting(name, 300, 60, 120, 300, 300, ladder) for name in base.classes}
    routing = replace(base, classes=MappingProxyType(classes))
    root = tmp_path / "store"
    layout.ensure_store(root)
    clock = FakeClock(START)
    guard = TimeGuard(clock)
    ledger = open_ledger(root, guard)
    seen = Capture()
    stage = open_stage(
        root, Config(), ledger=ledger, guard=guard, routing=lambda: routing, channels={"terminal": seen}
    )
    try:
        action, ctx = flood_ask(1)
        stage.intake.raise_request(action, ctx, make_decision())
        stage.pump()
        assert "time left: 5m 00s" in seen.cards[0]
        clock.advance(timedelta(seconds=130))
        stage.pump()
        assert "time left: 170 s" in seen.cards[-1]
    finally:
        stage.close()
        ledger.close()
