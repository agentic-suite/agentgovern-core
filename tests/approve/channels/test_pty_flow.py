"""6.17 acceptance: the keyboard-only flow in a pseudo-terminal (AP-40, AP-25; design/approve.md §14.3).

``pending`` -> open -> ``?`` -> ``q`` -> open -> ``a`` -> confirmation -> commit, driven by key presses and
typed lines on a real terminal device, with no mouse and no pointer input. The command is a real process of
``python -m agentgovern``; the daemon side is the ``ask`` service on a real socket in this process, with a
stand-in for the answer pipeline.
"""

from __future__ import annotations

import os
import select
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from agentgovern.approve.channels.terminal import KEY_PROMPT, LIST_PROMPT, principal_name
from agentgovern.approve.contract import State
from tests.approve.channels.rig import Rig, make_rig, serve

pty = pytest.importorskip("pty")
pytestmark = pytest.mark.req("AP-25", "AP-40")

TIMEOUT = 40.0


class Terminal:
    """A child process on a pseudo-terminal: send keys, wait for what it prints."""

    def __init__(self, argv: list[str], env: dict[str, str]) -> None:
        self.master, slave = pty.openpty()
        self.proc = subprocess.Popen(
            argv, stdin=slave, stdout=slave, stderr=slave, env=env, start_new_session=True, close_fds=True
        )
        os.close(slave)
        self.seen = ""
        self.at = 0

    def expect(self, text: str, timeout: float = TIMEOUT) -> str:
        """Wait until ``text`` appears after the last match; return what came before it."""
        end = time.monotonic() + timeout
        while True:
            hit = self.seen.find(text, self.at)
            if hit >= 0:
                before = self.seen[self.at : hit]
                self.at = hit + len(text)
                return before
            if time.monotonic() > end:
                raise AssertionError(f"waited for {text!r}; the terminal showed:\n{self.seen[self.at :]}")
            if select.select([self.master], [], [], 0.1)[0]:
                try:
                    chunk = os.read(self.master, 4096)
                except OSError:  # the child closed its side
                    chunk = b""
                if not chunk:
                    if self.seen.find(text, self.at) < 0:
                        raise AssertionError(f"the child ended before {text!r}:\n{self.seen[self.at :]}")
                    continue
                self.seen += chunk.decode("utf-8", "replace")

    def send(self, data: str) -> None:
        os.write(self.master, data.encode())

    def finish(self, timeout: float = TIMEOUT) -> int:
        end = time.monotonic() + timeout
        while self.proc.poll() is None and time.monotonic() < end:
            if select.select([self.master], [], [], 0.1)[0]:
                try:
                    self.seen += os.read(self.master, 4096).decode("utf-8", "replace")
                except OSError:
                    break
        return self.proc.wait(timeout=5)

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=5)
        os.close(self.master)


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[Rig]:
    with make_rig(tmp_path) as made:
        yield made


def start(runtime: Path, *argv: str) -> Terminal:
    env = {**os.environ, "XDG_RUNTIME_DIR": str(runtime), "NO_COLOR": "1", "TERM": "dumb"}
    return Terminal([sys.executable, "-m", "agentgovern", *argv], env)


def test_keyboard_only_pending_open_detail_leave_open_approve_commit(rig: Rig) -> None:
    record = rig.raise_request()
    with serve(rig) as runtime:
        term = start(runtime, "pending", "--no-color")
        try:
            listing = term.expect(LIST_PROMPT)
            assert record.request_id in listing
            assert "1 pending approval request" in listing

            term.send("1\n")  # open
            card = term.expect(KEY_PROMPT)
            assert "a approve, d deny, ? detail, q leave pending" in card
            assert 'type "db.drop" to approve' in card

            term.send("?")  # detail
            detail = term.expect(KEY_PROMPT)
            assert f"action identity (full): {record.action_identity}" in detail
            assert rig.store.read(record.request_id).state is State.PENDING  # type: ignore[union-attr]

            term.send("q")  # leave pending
            assert "left pending" in term.expect(LIST_PROMPT)
            assert rig.answers.calls == []
            assert rig.store.read(record.request_id).state is State.PENDING  # type: ignore[union-attr]

            term.send("1\n")  # open again: a new claim
            term.expect(KEY_PROMPT)
            term.send("a")  # approve
            term.expect('type "db.drop" to approve > ')
            assert rig.answers.calls == []  # nothing is committed before the phrase
            term.send("db.drop\n")  # the typed confirmation
            assert "approved by" in term.expect("nothing is pending")
            assert term.finish() == 0
        finally:
            term.close()

    assert rig.store.read(record.request_id).state is State.APPROVED  # type: ignore[union-attr]
    (call,) = rig.answers.calls
    assert call[0]["value"] == "approve"
    assert call[0]["confirmation"] == "db.drop"
    assert call[2].principal == principal_name(os.getuid())
    assert call[2].tty
    assert call[2].tty.startswith("/dev/")
    secret = call[1].partition(".")[2]
    assert secret not in term.seen  # the claim secret never reached the screen


def test_an_escape_sequence_is_not_an_answer(rig: Rig) -> None:
    record = rig.raise_request("b", **{"class": "external-send"})
    with serve(rig) as runtime:
        term = start(runtime, "approve", record.request_id)
        try:
            term.expect(KEY_PROMPT)
            term.send("\x1ba")  # Alt-a: an escape and an a, in one write
            assert "no such key" in term.expect(KEY_PROMPT)
            term.send("\x1b[A")  # an arrow key
            assert "no such key" in term.expect(KEY_PROMPT)
            term.send("q")
            term.expect("left pending")
            assert term.finish() == 5  # nothing decided: still pending
        finally:
            term.close()
    assert rig.answers.calls == []
    assert rig.store.read(record.request_id).state is State.PENDING  # type: ignore[union-attr]


def test_a_wrong_phrase_on_the_terminal_decides_nothing(rig: Rig) -> None:
    record = rig.raise_request()
    with serve(rig) as runtime:
        term = start(runtime, "approve", record.request_id)
        try:
            term.expect(KEY_PROMPT)
            term.send("a")
            term.expect("to approve > ")
            term.send("yes\n")
            assert "does not match" in term.expect(KEY_PROMPT)
            term.send("q")
            term.expect("left pending")
            assert term.finish() == 5
        finally:
            term.close()
    assert rig.answers.calls == []
    assert rig.store.read(record.request_id).state is State.PENDING  # type: ignore[union-attr]
