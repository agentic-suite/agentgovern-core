"""6.17 The keys ``a``, ``d``, ``?``, ``q`` and the typed confirmation (AP-25, AP-40; design §14.3).

The flow runs against a scripted terminal and the real ``ask`` service, in process. The pseudo-terminal test
(``test_pty_flow.py``) drives the same flow through a real terminal.
"""

from __future__ import annotations

import io
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from agentgovern.approve.card import TextOptions
from agentgovern.approve.channels import terminal
from agentgovern.approve.channels.terminal import AskClient, review, run_pending
from agentgovern.approve.contract import State
from agentgovern.errors import AgentgovernError
from agentgovern.service import socket as svc
from tests.approve.channels.rig import Rig, make_rig

pytestmark = pytest.mark.req("AP-25", "AP-26", "AP-40")

OPTS = TextOptions(plain=True)
NO_STREAM = io.StringIO()


class Script:
    """A terminal that answers from a script and keeps everything written to it."""

    def __init__(self, keys: list[str] | None = None, lines: list[str | None] | None = None) -> None:
        self.keys = list(keys or [])
        self.lines = list(lines or [])
        self.out: list[str] = []

    def write(self, text: str) -> None:
        self.out.append(text)

    def read_key(self, prompt: str) -> str:
        self.out.append(prompt)
        return self.keys.pop(0) if self.keys else ""

    def read_line(self, prompt: str) -> str | None:
        self.out.append(prompt)
        return self.lines.pop(0) if self.lines else None

    @property
    def text(self) -> str:
        return "".join(self.out)


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Rig]:
    monkeypatch.setattr(terminal, "attest_tty", lambda _i, _o: {"path": "/dev/ttys004", "owned": True})
    with make_rig(tmp_path) as made:
        yield made


def client(rig: Rig) -> AskClient:
    def send(_path: Path, frame: dict[str, Any], _timeout: float) -> dict[str, Any]:
        with svc.peer_context(os.getuid()):
            return rig.service.handle(frame)

    return AskClient(Path("/unused"), send=send)


def drive(rig: Rig, request_id: str, script: Script, **kw: Any) -> terminal.ReviewResult:
    return review(client(rig), script, OPTS, request_id, stdin=NO_STREAM, stdout=NO_STREAM, **kw)


def state(rig: Rig, request_id: str) -> State:
    record = rig.store.read(request_id)
    assert record is not None
    return record.state


# ---------------------------------------------------------------------------- one card


def test_q_leaves_the_request_pending_and_decides_nothing(rig: Rig) -> None:
    record = rig.raise_request()
    script = Script(keys=["q"])
    assert drive(rig, record.request_id, script).outcome == "left"
    assert state(rig, record.request_id) is State.PENDING
    assert rig.answers.calls == []
    assert "left pending" in script.text


def test_question_mark_shows_the_detail_and_changes_nothing(rig: Rig) -> None:
    record = rig.raise_request()
    script = Script(keys=["?", "q"])
    drive(rig, record.request_id, script)
    assert f"action identity (full): {record.action_identity}" in script.text
    assert "trust of each field:" in script.text
    assert state(rig, record.request_id) is State.PENDING
    assert rig.answers.calls == []


def test_the_card_shows_the_keys_and_the_phrase_it_will_ask_for(rig: Rig) -> None:
    record = rig.raise_request()
    script = Script(keys=["q"])
    drive(rig, record.request_id, script)
    assert "a approve, d deny, ? detail, q leave pending" in script.text
    assert 'type "db.drop" to approve' in script.text


def test_a_secret_is_never_printed(rig: Rig) -> None:
    record = rig.raise_request()
    script = Script(keys=["?", "a", "q"], lines=["db.drop"])
    drive(rig, record.request_id, script)
    claim = rig.answers.calls[0][1]  # the secret the daemon issued and the terminal kept
    claim_id, _, secret = claim.partition(".")
    assert len(secret) == 32
    assert claim not in script.text
    assert secret not in script.text
    assert claim_id not in script.text


def test_a_then_the_phrase_commits(rig: Rig) -> None:
    record = rig.raise_request()
    script = Script(keys=["a"], lines=["db.drop"])
    result = drive(rig, record.request_id, script)
    assert result.outcome == "answered"
    assert result.resolution is not None
    assert result.resolution.status == "approved"
    assert state(rig, record.request_id) is State.APPROVED
    (call,) = rig.answers.calls
    assert call[0]["confirmation"] == "db.drop"
    assert call[0]["action_identity"] == record.action_identity
    assert "approved by" in script.text


def test_a_wrong_phrase_is_refused_and_the_keys_stay_open(rig: Rig) -> None:
    record = rig.raise_request()
    script = Script(keys=["a", "a"], lines=["yes", "db.drop"])
    result = drive(rig, record.request_id, script)
    assert result.outcome == "answered"
    assert len(rig.answers.calls) == 1  # the wrong phrase never left the terminal
    assert "does not match" in script.text


def test_an_empty_phrase_is_refused_and_leaving_ends_it(rig: Rig) -> None:
    record = rig.raise_request()
    script = Script(keys=["a", "q"], lines=[""])
    assert drive(rig, record.request_id, script).outcome == "left"
    assert rig.answers.calls == []


def test_d_asks_for_a_reason_where_it_is_required(rig: Rig) -> None:
    record = rig.raise_request()
    script = Script(keys=["d", "d"], lines=["", "too risky"])
    result = drive(rig, record.request_id, script)
    assert result.outcome == "answered"
    assert state(rig, record.request_id) is State.DENIED
    (call,) = rig.answers.calls
    assert call[0]["reason"] == "too risky"
    assert "reason (required)" in script.text


def test_a_reason_given_on_the_command_line_is_used_without_asking(rig: Rig) -> None:
    record = rig.raise_request()
    script = Script(keys=["d"])
    assert drive(rig, record.request_id, script, reason="not now").outcome == "answered"
    assert rig.answers.calls[0][0]["reason"] == "not now"
    assert "reason (required)" not in script.text


def test_a_blank_reason_on_the_command_line_is_refused(rig: Rig) -> None:
    record = rig.raise_request()
    assert drive(rig, record.request_id, Script(keys=["d", "q"]), reason="  ").outcome == "left"
    assert rig.answers.calls == []


def test_a_class_that_needs_neither_asks_for_neither(rig: Rig) -> None:
    record = rig.raise_request("b", **{"class": "external-send"})
    script = Script(keys=["a"])
    assert drive(rig, record.request_id, script).outcome == "answered"
    assert "confirmation" not in rig.answers.calls[0][0]
    assert "to approve" not in script.text


@pytest.mark.parametrize("key", ["x", "A", "D", "Q", "y", "\x00", "\x1b", " ", "\n", "1"])
def test_no_other_key_answers(rig: Rig, key: str) -> None:
    record = rig.raise_request()
    script = Script(keys=[key, "q"])
    assert drive(rig, record.request_id, script).outcome == "left"
    assert rig.answers.calls == []
    assert "no such key" in script.text


def test_end_of_input_leaves_the_request_pending(rig: Rig) -> None:
    record = rig.raise_request()
    assert drive(rig, record.request_id, Script()).outcome == "left"
    assert state(rig, record.request_id) is State.PENDING


def test_a_refusal_by_the_daemon_ends_the_review_with_its_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(terminal, "attest_tty", lambda _i, _o: {"path": "", "owned": False})
    with make_rig(tmp_path) as made:
        record = made.raise_request()
        script = Script(keys=["a"], lines=["db.drop"])
        result = drive(made, record.request_id, script)
        assert result.outcome == "refused"
        assert result.error is not None
        assert result.error.reason == "claim_invalid"
        assert made.answers.calls == []


def test_a_resolved_request_cannot_be_opened(rig: Rig) -> None:
    record = rig.raise_request()
    assert drive(rig, record.request_id, Script(keys=["a"], lines=["db.drop"])).outcome == "answered"
    with pytest.raises(AgentgovernError) as err:
        drive(rig, record.request_id, Script(keys=["a"]))
    assert err.value.reason == "request_not_decisionable"


# ---------------------------------------------------------------------------- the list


def run(rig: Rig, script: Script) -> int:
    return run_pending(client(rig), script, OPTS, stdin=NO_STREAM, stdout=NO_STREAM)


def test_nothing_pending_ends_at_once(rig: Rig) -> None:
    script = Script()
    assert run(rig, script) == 0
    assert "nothing is pending" in script.text


def test_open_leave_open_again_then_approve(rig: Rig) -> None:
    record = rig.raise_request()
    script = Script(keys=["?", "q", "a"], lines=["1", "1", "db.drop"])
    assert run(rig, script) == 0
    assert state(rig, record.request_id) is State.APPROVED
    assert script.text.count(record.request_id) >= 3  # the list twice, the card twice
    assert "nothing is pending" in script.text


def test_a_number_outside_the_list_opens_nothing(rig: Rig) -> None:
    rig.raise_request()
    script = Script(lines=["0", "7", "x", "q"])
    assert run(rig, script) == 0
    assert script.text.count("there is no row") == 3
    assert rig.answers.calls == []


def test_there_is_no_approve_all_and_no_multi_select(rig: Rig) -> None:
    first = rig.raise_request("a")
    second = rig.raise_request("b")
    script = Script(lines=["all", "a", "1,2", "1 2", "*", "q"])
    assert run(rig, script) == 0
    assert rig.answers.calls == []
    for record in (first, second):
        assert state(rig, record.request_id) is State.PENDING
    assert "approve all" not in script.text.lower()
