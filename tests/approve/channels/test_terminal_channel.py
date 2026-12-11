"""6.17 The terminal channel and the list rows (AP-27, AP-40, AP-13; design/approve.md §14.2, §14.3).

The channel authenticates before it parses; the list row holds the six facts of 6.17 and shows request text
only as escaped, capped, labelled values.
"""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime

import pytest

from agentgovern.approve.card import render
from agentgovern.approve.channels.base import (
    ASSURANCE,
    Authenticated,
    PeerInfo,
    TtyAttestation,
    authenticate_answer,
    check_channel,
)
from agentgovern.approve.channels.terminal import (
    TerminalChannel,
    format_duration,
    format_list,
    principal_name,
    summarize,
)
from tests.approve.card_support import make_record

pytestmark = pytest.mark.req("AP-27", "AP-40")

UID = os.getuid()
TTY = TtyAttestation("/dev/ttys004", True)
NOW = datetime(2030, 1, 1, 0, 1, 0, tzinfo=UTC)


def channel() -> TerminalChannel:
    return TerminalChannel(daemon_uid=UID, names=lambda uid: f"user{uid}")


# ---------------------------------------------------------------------------- authenticate before parsing


def test_the_owner_with_a_tty_it_owns_is_the_principal() -> None:
    got = channel().authenticate(b"anything, never parsed", PeerInfo(UID, TTY))
    assert got == Authenticated(f"user{UID}", "terminal", ASSURANCE[0].assurance, "T1", "/dev/ttys004")


def test_another_uid_is_not_authenticated() -> None:
    assert channel().authenticate(b"", PeerInfo(UID + 1, TTY)) is None


@pytest.mark.parametrize(
    "tty",
    [None, TtyAttestation("", True), TtyAttestation("/dev/ttys004", False)],
    ids=["none", "no path", "not owned"],
)
def test_a_tty_the_client_does_not_own_is_not_authenticated(tty: TtyAttestation | None) -> None:
    assert channel().authenticate(b"", PeerInfo(UID, tty)) is None


def test_the_gate_takes_the_terminal() -> None:
    assert authenticate_answer(channel(), b"", PeerInfo(UID, TTY)) is not None
    assert authenticate_answer(channel(), b"", PeerInfo(UID, None)) is None


def test_the_terminal_passes_the_channel_conformance() -> None:
    assert check_channel(channel(), render(make_record(), can_answer=True)) == []


def test_delivery_is_pull_nothing_is_pushed() -> None:
    delivery = asyncio.run(channel().deliver(render(make_record()), None))
    assert (delivery.channel, delivery.ok, delivery.can_answer) == ("terminal", True, True)
    assert "nothing is pushed" in delivery.detail


def test_the_principal_is_an_os_user_name() -> None:
    assert principal_name(UID)
    assert principal_name(2**31 - 5).startswith("uid:")


# ---------------------------------------------------------------------------- the row


def test_a_row_has_the_facts_of_the_ticket() -> None:
    row = summarize(make_record(), NOW)
    assert row["request_id"] == "req_00112233445566ff"
    assert row["class"] == "irreversible"
    assert (row["age_s"], row["time_left_s"]) == (60, 240)
    assert row["action"] == "db.drop"
    assert row["tool_untrusted"] == "psql"
    assert row["identity_suffix"] == "abababab"
    assert row["state"] == "pending"


def test_a_row_holds_request_text_only_escaped_and_capped() -> None:
    row = summarize(make_record(request={"tool": "psql\x1b]8;;https://evil/\x07" + "x" * 200}), NOW)
    text = row["tool_untrusted"]
    assert "\x1b" not in text
    assert "\x07" not in text
    assert "https://" not in text
    assert "chars omitted" in text


def test_time_never_goes_negative() -> None:
    late = datetime(2030, 1, 2, tzinfo=UTC)
    row = summarize(make_record(), late)
    assert row["time_left_s"] == 0
    assert summarize(make_record(), datetime(2029, 1, 1, tzinfo=UTC))["age_s"] == 0


@pytest.mark.parametrize(
    ("seconds", "text"),
    [(0, "0s"), (45, "45s"), (62, "1m 02s"), (3600, "1h 00m"), (3900, "1h 05m"), (-5, "0s")],
)
def test_durations(seconds: int, text: str) -> None:
    assert format_duration(seconds) == text


def test_the_list_shows_one_row_per_request_with_a_labelled_tool() -> None:
    rows = [summarize(make_record(), NOW)]
    text = format_list(rows)
    line = text.splitlines()[1]
    for part in (
        "  1  ",
        "req_00112233445566ff",
        "irreversible",
        "age 1m 00s",
        "left 4m 00s",
        "db.drop",
        'tool (untrusted): "psql"',
        "id ...abababab",
    ):
        assert part in line


def test_the_plain_list_is_one_fact_per_line() -> None:
    lines = format_list([summarize(make_record(), NOW)], plain=True).splitlines()
    assert lines[0] == "request.1.id: req_00112233445566ff"
    assert all(line.startswith("request.1.") for line in lines)
    assert 'request.1.tool (untrusted): "psql"' in lines


def test_the_list_offers_no_answer_for_a_row_or_for_all() -> None:
    text = format_list([summarize(make_record(), NOW)] * 3).lower()
    assert "approve all" not in text
    assert "approve" not in text
    assert "deny" not in text
