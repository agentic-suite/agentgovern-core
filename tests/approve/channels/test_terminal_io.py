"""6.C Coverage of the terminal channel's client, its tty I/O and the list loop (AP-25, AP-26, AP-27, AP-40).

``AskClient`` is driven with replies that a real daemon would not send (a malformed list, a bad resolution, a
refusal) to prove it fails closed with a named reason. ``TtyTerminal`` runs on a real pseudo-terminal for the
keys and on a pipe for the line cap. ``run_pending`` and ``review`` run against a scripted terminal.
"""

from __future__ import annotations

import asyncio
import io
import os
import pty
import select
import termios
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from agentgovern.approve.card import TextOptions
from agentgovern.approve.channels import terminal
from agentgovern.approve.channels.terminal import (
    KEY_PROMPT,
    AskClient,
    TerminalChannel,
    TtyTerminal,
    attest_tty,
    review,
    run_pending,
)
from agentgovern.approve.contract import State
from agentgovern.approve.lifecycle import transition
from agentgovern.errors import REASON_CODES, AgentgovernError
from agentgovern.service.socket import ServiceError
from tests.approve.channels.rig import Rig, make_rig
from tests.approve.channels.scripted import Script, client_for

pytestmark = pytest.mark.req("AP-25", "AP-26", "AP-27", "AP-40")

OPTS = TextOptions(plain=True)
NO_STREAM = io.StringIO()
TTY = {"path": "/dev/ttys004", "owned": True}


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Rig]:
    monkeypatch.setattr(terminal, "attest_tty", lambda _i, _o: dict(TTY))
    with make_rig(tmp_path) as made:
        yield made


def state(rig: Rig, request_id: str) -> State:
    record = rig.store.read(request_id)
    assert record is not None
    return record.state


def fixed(reply: dict[str, Any]) -> AskClient:
    return AskClient(Path("/unused"), send=lambda _p, _f, _t: reply)


# ---------------------------------------------------------------------------- the channel


def test_the_channel_pushes_nothing_and_says_where_to_find_the_request() -> None:
    channel = TerminalChannel(daemon_uid=os.getuid())
    delivery = asyncio.run(channel.deliver(None, None))  # type: ignore[arg-type]
    assert delivery.channel == "terminal"
    assert "nothing is pushed" in delivery.detail


# ---------------------------------------------------------------------------- attest_tty (AP-26, 14.2)


def test_attest_tty_of_streams_without_a_descriptor_is_not_owned() -> None:
    assert attest_tty(io.StringIO(), io.StringIO()) == {"path": "", "owned": False}


def test_attest_tty_of_objects_that_are_not_streams_is_not_owned() -> None:
    assert attest_tty(None, None) == {"path": "", "owned": False}  # type: ignore[arg-type]


def test_attest_tty_of_a_pipe_is_not_owned() -> None:
    read_end, write_end = os.pipe()
    with os.fdopen(read_end) as stdin, os.fdopen(write_end, "w") as stdout:
        assert attest_tty(stdin, stdout) == {"path": "", "owned": False}


def test_attest_tty_of_a_terminal_on_both_ends_names_it_and_says_it_is_owned() -> None:
    master, slave = pty.openpty()
    try:
        with os.fdopen(os.dup(slave)) as stdin, os.fdopen(os.dup(slave), "w") as stdout:
            got = attest_tty(stdin, stdout)
        assert got == {"path": os.ttyname(slave), "owned": True}
    finally:
        os.close(master)
        os.close(slave)


def test_attest_tty_needs_a_terminal_on_both_ends() -> None:
    master, slave = pty.openpty()
    read_end, write_end = os.pipe()
    try:
        with os.fdopen(os.dup(slave)) as tty_in, os.fdopen(write_end, "w") as piped_out:
            assert attest_tty(tty_in, piped_out) == {"path": "", "owned": False}
    finally:
        os.close(master)
        os.close(slave)
        os.close(read_end)


# ---------------------------------------------------------------------------- AskClient: no daemon


def test_a_socket_path_that_cannot_be_built_is_an_unreachable_daemon(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(_name: str) -> Path:
        raise ServiceError("the runtime directory is not safe")

    monkeypatch.setattr(terminal, "socket_path", refuse)
    with pytest.raises(AgentgovernError) as err:
        AskClient().pending()
    assert err.value.reason == "daemon_unreachable"
    assert "the runtime directory is not safe" in err.value.message


@pytest.mark.parametrize("failure", [OSError("gone"), ServiceError("bad frame"), ValueError("not json")])
def test_a_socket_that_fails_is_an_unreachable_daemon_and_nothing_is_decided(failure: Exception) -> None:
    def send(_p: Path, _f: dict[str, Any], _t: float) -> dict[str, Any]:
        raise failure

    with pytest.raises(AgentgovernError) as err:
        AskClient(Path("/unused"), send=send).get("req_0000000000000000")
    assert err.value.reason == "daemon_unreachable"
    assert type(failure).__name__ in err.value.message
    assert "every request is unchanged" in err.value.message


# ---------------------------------------------------------------------------- AskClient: refusals


def test_a_refusal_with_a_known_reason_keeps_the_reason_and_the_daemons_words() -> None:
    reply = {"ok": False, "error": {"reason": "claim_invalid", "message": "the claim is spent"}}
    with pytest.raises(AgentgovernError) as err:
        fixed(reply).pending()
    assert err.value.reason == "claim_invalid"
    assert "the claim is spent" in err.value.message


def test_an_unknown_reason_or_one_without_an_exit_code_becomes_the_store_unavailable_reason() -> None:
    no_exit = next(code for code, row in REASON_CODES.items() if row.exit is None)
    for code in ("not_a_reason_code", no_exit, 7, None):
        with pytest.raises(AgentgovernError) as err:
            fixed({"ok": False, "error": {"reason": code, "message": "x"}}).pending()
        assert err.value.reason == "approval_store_unavailable"


@pytest.mark.parametrize(
    "error", [None, "text", {"reason": "claim_invalid", "message": "  "}, {"message": 5}]
)
def test_a_refusal_without_a_readable_message_says_no_reason_given(error: Any) -> None:
    with pytest.raises(AgentgovernError) as err:
        fixed({"ok": False, "error": error}).pending()
    assert "no reason given" in err.value.message


def test_a_reply_that_is_ok_without_a_payload_is_a_refusal() -> None:
    with pytest.raises(AgentgovernError) as err:
        fixed({"ok": True, "payload": "not a dict"}).pending()
    assert err.value.reason == "approval_store_unavailable"


@pytest.mark.parametrize("requests", [None, "x", {"a": 1}, [1, 2], [{"a": 1}, "b"]])
def test_a_pending_list_that_is_not_a_list_of_rows_is_refused(requests: Any) -> None:
    with pytest.raises(AgentgovernError) as err:
        fixed({"ok": True, "payload": {"requests": requests}}).pending()
    assert "the pending list is not a list" in err.value.message


def test_a_pending_list_of_rows_is_returned_as_it_came() -> None:
    rows = [{"request_id": "a"}, {"request_id": "b"}]
    assert fixed({"ok": True, "payload": {"requests": rows}}).pending() == rows


# ---------------------------------------------------------------------------- AskClient: ops


def test_create_and_cancel_send_their_fields_in_the_ask_phase() -> None:
    seen: list[tuple[str, dict[str, Any], float]] = []

    def send(_p: Path, frame: dict[str, Any], timeout: float) -> dict[str, Any]:
        seen.append((frame["phase"], frame["payload"], timeout))
        return {"ok": True, "payload": {"done": True}}

    client = AskClient(Path("/unused"), send=send, timeout=3.0)
    assert client.create({"action": "x"}) == {"done": True}
    assert client.cancel("req_1", "run_1") == {"done": True}
    assert seen == [
        ("ask", {"op": "create", "request": {"action": "x"}}, 3.0),
        ("ask", {"op": "cancel", "request_id": "req_1", "run_id": "run_1"}, 3.0),
    ]


def test_wait_gives_the_socket_five_seconds_more_than_the_daemon_waits(rig: Rig) -> None:
    record = rig.raise_request()
    timeouts: list[float] = []

    def send(_p: Path, frame: dict[str, Any], timeout: float) -> dict[str, Any]:
        timeouts.append(timeout)
        return rig.call(frame["payload"]["op"], **{k: v for k, v in frame["payload"].items() if k != "op"})

    view = AskClient(Path("/unused"), send=send).wait(record.request_id, 0)
    assert timeouts == [5.0]
    assert view.record is not None
    assert view.record.request_id == record.request_id
    assert view.resolution.status == "pending"


def test_a_view_of_an_unknown_request_has_no_record(rig: Rig) -> None:
    view = client_for(rig).get("req_0000000000000000")
    assert view.record is None


def test_a_view_with_a_resolution_that_is_not_valid_is_refused(rig: Rig) -> None:
    record = rig.raise_request()

    def break_resolution(reply: dict[str, Any]) -> dict[str, Any]:
        reply["payload"]["resolution"] = {"status": "approved-by-magic"}
        return reply

    with pytest.raises(AgentgovernError) as err:
        client_for(rig, break_resolution).get(record.request_id)
    assert "the resolution is not valid" in err.value.message


def test_an_open_that_issues_no_claim_is_refused(rig: Rig) -> None:
    record = rig.raise_request()

    def no_claim(reply: dict[str, Any]) -> dict[str, Any]:
        reply["payload"].pop("claim", None)
        return reply

    with pytest.raises(AgentgovernError) as err:
        client_for(rig, no_claim).open(record.request_id)
    assert "did not issue a claim" in err.value.message
    assert rig.answers.calls == []


def test_an_open_with_a_record_that_is_not_valid_is_refused(rig: Rig) -> None:
    record = rig.raise_request()

    def break_record(reply: dict[str, Any]) -> dict[str, Any]:
        reply["payload"]["record"] = {"request_id": record.request_id}
        return reply

    with pytest.raises(AgentgovernError) as err:
        client_for(rig, break_record).open(record.request_id)
    assert "the record is not valid" in err.value.message


def test_an_answer_whose_resolution_is_not_valid_is_refused() -> None:
    reply = {"ok": True, "payload": {"resolution": {"status": "nonsense"}}}
    with pytest.raises(AgentgovernError) as err:
        fixed(reply).answer({"value": "approve"}, TTY)
    assert "the resolution is not valid" in err.value.message


def test_the_instant_is_the_daemons_and_a_missing_or_naive_one_is_made_aware(rig: Rig) -> None:
    record = rig.raise_request()

    def stamp(value: str) -> Any:
        def mutate(reply: dict[str, Any]) -> dict[str, Any]:
            reply["payload"]["now"] = value
            return reply

        return mutate

    naive = client_for(rig, stamp("2030-01-01T00:00:00")).open(record.request_id)
    assert naive.now == datetime(2030, 1, 1, tzinfo=UTC)
    aware = client_for(rig, stamp("2030-01-01T02:00:00+02:00")).open(record.request_id)
    assert aware.now == datetime(2030, 1, 1, tzinfo=UTC)
    before = datetime.now(UTC)
    missing = client_for(rig, stamp("not an instant")).open(record.request_id)
    assert missing.now.tzinfo is not None
    assert abs((missing.now - before).total_seconds()) < 60


# ---------------------------------------------------------------------------- TtyTerminal: lines on a pipe


@pytest.fixture
def pipe_in() -> Iterator[Any]:
    """Make a terminal whose input is a pipe holding ``data``; the descriptors close with the test."""
    opened: list[io.TextIOWrapper] = []

    def make(data: bytes) -> TtyTerminal:
        read_end, write_end = os.pipe()
        os.write(write_end, data)
        os.close(write_end)
        stdin = os.fdopen(read_end)
        opened.append(stdin)
        return TtyTerminal(stdin, io.StringIO())

    try:
        yield make
    finally:
        for handle in opened:
            handle.close()


def test_write_shows_the_text_and_flushes() -> None:
    class Out(io.StringIO):
        flushed = 0

        def flush(self) -> None:
            self.flushed += 1

    out = Out()
    read_end, write_end = os.pipe()
    with os.fdopen(read_end) as stdin:
        TtyTerminal(stdin, out).write("hello")
    os.close(write_end)
    assert (out.getvalue(), out.flushed) == ("hello", 1)


def test_read_line_returns_the_line_without_its_newline_or_carriage_return(pipe_in: Any) -> None:
    term = pipe_in(b"db.drop\r\nnext\n")
    assert term.read_line("> ") == "db.drop"
    assert term.read_line("> ") == "next"


def test_read_line_at_end_of_input_is_none_and_a_last_line_without_newline_is_kept(pipe_in: Any) -> None:
    assert pipe_in(b"").read_line("> ") is None
    assert pipe_in(b"tail").read_line("> ") == "tail"


def test_read_line_replaces_bytes_that_are_not_utf8(pipe_in: Any) -> None:
    assert pipe_in(b"a\xffb\n").read_line("> ") == "a�b"


def test_read_line_stops_at_the_line_cap_and_leaves_the_rest_unread(pipe_in: Any) -> None:
    term = pipe_in(b"x" * 5000 + b"\nrest\n")
    assert term.read_line("> ") == "x" * 4096
    assert term.read_line("> ") == "x" * 904  # the remainder of the long line is the next read
    assert term.read_line("> ") == "rest"


# ---------------------------------------------------------------------------- TtyTerminal: keys on a pty


class Pty:
    """A pseudo-terminal whose slave side is the terminal under test and whose master side is the typist."""

    def __init__(self) -> None:
        self.master, self.slave = pty.openpty()
        self.stdin = os.fdopen(os.dup(self.slave))
        self.stdout = os.fdopen(os.dup(self.slave), "w")
        self.term = TtyTerminal(self.stdin, self.stdout)
        self.typed: list[threading.Thread] = []

    def type_after(self, prompt: str, data: bytes) -> None:
        """Send ``data`` once ``prompt`` has been shown (cbreak is set first, so the key is not lost)."""

        def run() -> None:
            seen = b""
            end = time.monotonic() + 10
            while prompt.encode() not in seen and time.monotonic() < end:
                if select.select([self.master], [], [], 0.1)[0]:
                    seen += os.read(self.master, 4096)
            os.write(self.master, data)

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        self.typed.append(thread)

    def shown(self) -> str:
        out = b""
        while select.select([self.master], [], [], 0.2)[0]:
            out += os.read(self.master, 4096)
        return out.decode(errors="replace")

    def close(self) -> None:
        for thread in self.typed:
            thread.join(timeout=10)
        for handle in (self.stdin, self.stdout):
            handle.close()
        os.close(self.master)
        os.close(self.slave)


@pytest.fixture
def tty() -> Iterator[Pty]:
    made = Pty()
    try:
        yield made
    finally:
        made.close()


@pytest.mark.parametrize("key", ["a", "d", "?", "q", "7", " ", "~"])
def test_a_printable_key_is_returned_and_echoed_with_a_newline(tty: Pty, key: str) -> None:
    tty.type_after("key > ", key.encode())
    assert tty.term.read_key("key > ") == key
    assert tty.shown().replace("\r\n", "\n").endswith(f"{key}\n")


@pytest.mark.parametrize(
    "typed",
    [b"\x01", b"\x04", b"\x7f", b"\xc3\xa9", b"\x1b", b"\x1b[A", b"\x1ba", b"\x1b[1;5C"],
    ids=["ctrl-a", "ctrl-d", "delete", "utf8", "escape", "arrow-up", "alt-a", "ctrl-right"],
)
def test_a_key_that_is_not_printable_ascii_matches_no_key(tty: Pty, typed: bytes) -> None:
    tty.type_after("key > ", typed)
    assert tty.term.read_key("key > ") == "\x00"


def test_an_escape_sequence_is_read_whole_so_no_part_of_it_is_taken_for_a_key(tty: Pty) -> None:
    tty.type_after("key > ", b"\x1b[A")
    assert tty.term.read_key("key > ") == "\x00"
    # nothing of the sequence is left behind: the next read waits for a new key and gets exactly that one
    tty.type_after("again > ", b"q")
    assert tty.term.read_key("again > ") == "q"


def test_the_terminal_mode_is_restored_after_a_key(tty: Pty) -> None:
    def modes() -> list[Any]:
        attrs = termios.tcgetattr(tty.stdin.fileno())
        attrs[3] &= ~getattr(termios, "PENDIN", 0)  # the kernel sets this itself when the mode changes
        return attrs

    before = modes()
    tty.type_after("key > ", b"a")
    tty.term.read_key("key > ")
    assert modes() == before


def test_end_of_input_at_a_key_is_the_empty_string(tty: Pty, monkeypatch: pytest.MonkeyPatch) -> None:
    fd = tty.stdin.fileno()
    real_read = os.read
    monkeypatch.setattr(os, "read", lambda f, n: b"" if f == fd else real_read(f, n))
    tty.type_after("key > ", b"")  # reads the prompt off the master, so restoring the mode can drain
    assert tty.term.read_key(KEY_PROMPT) == ""


def test_a_line_is_read_in_cooked_mode_after_its_prompt(tty: Pty) -> None:
    os.write(tty.master, b"db.drop\n")
    assert tty.term.read_line("type > ") == "db.drop"
    assert "type > " in tty.shown()


def test_end_of_input_at_a_line_is_none(tty: Pty) -> None:
    os.write(tty.master, b"\x04")  # ctrl-d on an empty line
    assert tty.term.read_line("type > ") is None


# ---------------------------------------------------------------------------- review: end of input


def test_end_of_input_at_the_confirmation_leaves_the_request_pending(rig: Rig) -> None:
    record = rig.raise_request()
    script = Script(keys=["a"], lines=[])
    result = review(client_for(rig), script, OPTS, record.request_id, stdin=NO_STREAM, stdout=NO_STREAM)
    assert result.outcome == "left"
    assert 'type "db.drop" to approve' in script.text
    assert state(rig, record.request_id) is State.PENDING
    assert rig.answers.calls == []


def test_end_of_input_at_the_deny_reason_leaves_the_request_pending(rig: Rig) -> None:
    record = rig.raise_request()
    script = Script(keys=["d"], lines=[])
    result = review(client_for(rig), script, OPTS, record.request_id, stdin=NO_STREAM, stdout=NO_STREAM)
    assert result.outcome == "left"
    assert "reason (required)" in script.text
    assert state(rig, record.request_id) is State.PENDING
    assert rig.answers.calls == []


# ---------------------------------------------------------------------------- run_pending


def run(rig: Rig, script: Script, client: AskClient | None = None) -> int:
    return run_pending(client or client_for(rig), script, OPTS, stdin=NO_STREAM, stdout=NO_STREAM)


@pytest.mark.parametrize("refresh", ["r", "", "  "])
def test_r_and_an_empty_line_draw_the_list_again_and_decide_nothing(rig: Rig, refresh: str) -> None:
    record = rig.raise_request()
    script = Script(lines=[refresh, "q"])
    assert run(rig, script) == 0
    assert script.text.count(record.request_id) == 2
    assert state(rig, record.request_id) is State.PENDING
    assert rig.answers.calls == []


def test_end_of_input_at_the_list_ends_it_with_nothing_decided(rig: Rig) -> None:
    record = rig.raise_request()
    assert run(rig, Script(lines=[])) == 0
    assert state(rig, record.request_id) is State.PENDING


def test_a_request_resolved_since_the_list_was_drawn_is_told_and_the_list_is_drawn_again(rig: Rig) -> None:
    record = rig.raise_request()
    client = client_for(rig)
    real_pending = client.pending
    drawn: list[bool] = []

    def pending_then_cancel() -> list[dict[str, Any]]:
        rows = real_pending()
        if not drawn:
            drawn.append(True)
            assert transition(rig.store, record.request_id, "cancel")  # resolved after the list was read
        return rows

    client.pending = pending_then_cancel  # type: ignore[method-assign]
    script = Script(lines=["1"])
    assert run(rig, script, client) == 0
    assert "nothing is pending" in script.text
    assert state(rig, record.request_id) is State.CANCELLED
    assert rig.answers.calls == []
    assert script.text.index(record.request_id) < script.text.index("nothing is pending")


def test_a_refusal_in_a_review_is_told_and_the_list_is_drawn_again(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(terminal, "attest_tty", lambda _i, _o: {"path": "", "owned": False})
    record = rig.raise_request()
    script = Script(keys=["a"], lines=["1", "db.drop", "q"])
    assert run(rig, script) == 0
    assert script.text.count(record.request_id) >= 3  # the list twice and the card
    assert state(rig, record.request_id) is State.PENDING
    assert rig.answers.calls == []
