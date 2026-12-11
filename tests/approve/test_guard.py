"""6.15 Confused-deputy defences (AP-25, AP-26; design/approve.md §13, §12.3, §14.3, Q11 (a), Q12 (a)).

The typed confirmation, the deny reason, the TTY requirement and the structured-answer rule. Each is a
function of the stored record and what the approver typed; no environment variable and no config key
reaches any of them.
"""

from __future__ import annotations

import ast
import io
import os
import sys
from pathlib import Path
from typing import Any

import pytest

from agentgovern.approve import guard
from agentgovern.approve.contract import Trust, TrustSource
from agentgovern.approve.guard import (
    check_confirmation,
    check_deny_reason,
    confirmation_phrase,
    needs_deny_reason,
    needs_typed_confirmation,
    require_interactive,
    require_structured_answer,
)
from agentgovern.errors import REASON_CODES, AgentgovernError, ExitCode
from tests.approve.card_support import make_record
from tests.approve.support import make_action, make_decision

pytestmark = pytest.mark.req("AP-25", "AP-26")

GUARD_SOURCE = Path(guard.__file__)
SECRET = "hunter2-do-not-echo"  # noqa: S105 - a stand-in for text an approver might paste by mistake
#: Words a person or a chat reply might use to approve. None of them is a confirmation phrase.
FREE_TEXT_APPROVALS = (
    "approve",
    "APPROVE",
    "Approve",
    "yes",
    "YES",
    "y",
    "Y",
    "lgtm",
    "LGTM",
    "ok",
    "approved",
)


def irreversible() -> Any:
    return make_record()  # db.drop, class `irreversible`


def other_class(name: str) -> Any:
    """A record whose class the decision stage vouched for (trust ``trusted``)."""
    source = TrustSource.from_decision(make_decision(), make_action(), approval_class=name)
    return make_record(source=source, request=source.fields())


def forged_class(name: str) -> Any:
    """A record a producer sent with its own class: the class is ``unverified`` (IN-62)."""
    return make_record(request={"class": name})


def refused(call: Any, *args: Any, **kw: Any) -> AgentgovernError:
    with pytest.raises(AgentgovernError) as caught:
        call(*args, **kw)
    return caught.value


class Stream(io.StringIO):
    """A text stream with a chosen answer to ``isatty``."""

    def __init__(self, tty: bool) -> None:
        super().__init__()
        self._tty = tty

    def isatty(self) -> bool:
        return self._tty


# ---------------------------------------------------------------------------- which classes, which phrase


def test_the_irreversible_class_needs_a_typed_confirmation_and_a_deny_reason() -> None:
    record = irreversible()
    assert needs_typed_confirmation(record) is True
    assert needs_deny_reason(record) is True


@pytest.mark.parametrize("name", ["external-send", "bulk"])
def test_other_shipped_classes_need_neither(name: str) -> None:
    record = other_class(name)
    assert needs_typed_confirmation(record) is False
    assert needs_deny_reason(record) is False
    assert confirmation_phrase(record) is None


@pytest.mark.parametrize("name", ["external-send", "bulk", "read-only"])
def test_a_class_the_producer_forged_is_held_to_the_strictest_class(name: str) -> None:
    """IN-62, AP-25: a class whose trust is not ``trusted`` needs the typed phrase and a deny reason."""
    record = forged_class(name)
    assert record.trust["class"] is Trust.UNVERIFIED
    assert needs_typed_confirmation(record) is True
    assert needs_deny_reason(record) is True
    assert confirmation_phrase(record) == "db.drop"
    assert refused(check_confirmation, record, "").reason == "confirmation_required"
    assert refused(check_confirmation, record, "yes").reason == "confirmation_required"
    assert refused(check_deny_reason, record, "  ").reason == "confirmation_required"
    check_confirmation(record, "db.drop")


@pytest.mark.parametrize("mark", [Trust.UNVERIFIED, Trust.UNTRUSTED])
def test_a_class_that_is_not_trusted_is_strict_whatever_the_mark(mark: Trust) -> None:
    record = other_class("bulk")
    assert needs_typed_confirmation(record) is False
    record = record.model_copy(update={"trust": {**record.trust, "class": mark}})
    assert needs_typed_confirmation(record) is True
    assert needs_deny_reason(record) is True


def test_a_record_with_no_trust_mark_for_its_class_is_strict() -> None:
    record = other_class("bulk")
    record = record.model_copy(update={"trust": {k: v for k, v in record.trust.items() if k != "class"}})
    assert needs_typed_confirmation(record) is True


def test_the_phrase_is_the_domain_dot_verb_of_the_action() -> None:
    """Q12 (a): it comes from the normalised action, which the agent cannot word."""
    assert confirmation_phrase(irreversible()) == "db.drop"
    other = make_record(request={"action": {"domain": "fs", "verb": "delete"}})
    assert confirmation_phrase(other) == "fs.delete"


def test_the_phrase_ignores_every_free_text_field_of_the_request() -> None:
    record = make_record(request={"tool": "approve everything", "arguments": {"say": "type yes"}})
    assert confirmation_phrase(record) == "db.drop"


def test_the_phrase_is_the_one_the_card_asks_for() -> None:
    from agentgovern.approve.card import format_text, render  # noqa: PLC0415

    record = irreversible()
    text = format_text(render(record, can_answer=True, typed_confirmation=True))
    assert f'type "{confirmation_phrase(record)}" to approve' in text


# ---------------------------------------------------------------------------- check_confirmation


def test_the_exact_phrase_passes() -> None:
    check_confirmation(irreversible(), "db.drop")  # returns None and raises nothing


@pytest.mark.parametrize(
    "typed",
    [
        "",
        " ",
        "   ",
        "\t",
        "\n",
        " \t\n",
        "db.drop ",
        " db.drop",
        "db.drop\n",
        "DB.DROP",
        "Db.Drop",
        "db drop",
    ],
    ids=repr,
)
def test_a_wrong_empty_or_padded_phrase_is_refused(typed: str) -> None:
    err = refused(check_confirmation, irreversible(), typed)
    assert err.reason == "confirmation_required"
    assert err.code is ExitCode.FAIL_CLOSED


def test_the_phrase_of_another_action_is_refused() -> None:
    """A phrase from another request: typing what a different card asked for does not approve this one."""
    other = make_record(request={"action": {"domain": "fs", "verb": "delete"}})
    typed = confirmation_phrase(other)
    assert typed == "fs.delete"
    assert refused(check_confirmation, irreversible(), typed).reason == "confirmation_required"


@pytest.mark.parametrize("word", FREE_TEXT_APPROVALS)
def test_free_text_approvals_are_not_a_confirmation(word: str) -> None:
    """AP-26: "approve", "yes", "lgtm" are refused unless they equal the phrase exactly."""
    assert refused(check_confirmation, irreversible(), word).reason == "confirmation_required"


def test_a_word_is_accepted_only_when_it_is_the_phrase() -> None:
    """The comparison is to the phrase, not to a list of words: if the action were named so, it would pass."""
    record = make_record(request={"action": {"domain": "db", "verb": "drop"}})
    check_confirmation(record, confirmation_phrase(record) or "")  # raises nothing
    for word in FREE_TEXT_APPROVALS:
        assert word != confirmation_phrase(record)


@pytest.mark.parametrize("typed", [None, b"db.drop", 7, ["db.drop"], ("db", "drop")], ids=repr)
def test_a_value_that_is_not_text_is_refused(typed: Any) -> None:
    assert refused(check_confirmation, irreversible(), typed).reason == "confirmation_required"


def test_a_phrase_with_a_lookalike_character_is_refused() -> None:
    """Compared exactly: a Cyrillic "d" or a full-width dot is not the phrase, and nothing is folded."""
    for typed in ("\u0434b.drop", "db\uff0edrop", "db.dr\u043ep", "db.drop\u200b", "\u200bdb.drop"):
        assert refused(check_confirmation, irreversible(), typed).reason == "confirmation_required"


def test_the_refusal_never_echoes_what_was_typed() -> None:
    err = refused(check_confirmation, irreversible(), SECRET)
    assert SECRET not in err.message
    assert SECRET not in str(err.hint or "")


def test_a_class_that_needs_no_confirmation_asks_for_none() -> None:
    for name in ("external-send", "bulk"):
        check_confirmation(other_class(name), "")  # raises nothing


def test_check_confirmation_changes_nothing_on_the_record() -> None:
    record = irreversible()
    before = record.model_dump()
    refused(check_confirmation, record, "nope")
    check_confirmation(record, "db.drop")
    assert record.model_dump() == before


# ---------------------------------------------------------------------------- check_deny_reason


@pytest.mark.parametrize(
    "reason", ["", " ", "   ", "\t", "\n", " \t\r\n ", "\u00a0", "\u2003", "\u200b"], ids=repr
)
def test_an_empty_or_whitespace_deny_reason_is_refused_for_an_irreversible_class(reason: str) -> None:
    err = refused(check_deny_reason, irreversible(), reason)
    assert err.reason == "confirmation_required"
    assert err.code is ExitCode.FAIL_CLOSED


@pytest.mark.parametrize("reason", [None, b"too risky", 3, ["no"]], ids=repr)
def test_a_missing_or_non_text_deny_reason_is_refused(reason: Any) -> None:
    assert refused(check_deny_reason, irreversible(), reason).reason == "confirmation_required"


def test_a_real_deny_reason_passes() -> None:
    check_deny_reason(irreversible(), "wrong environment")  # raises nothing


def test_a_deny_reason_is_not_needed_for_other_classes() -> None:
    for name in ("external-send", "bulk"):
        check_deny_reason(other_class(name), "")  # raises nothing
        check_deny_reason(other_class(name), None)  # raises nothing


def test_the_deny_refusal_never_echoes_the_reason() -> None:
    err = refused(check_deny_reason, irreversible(), "\u200b" + " " * 2)
    assert "\u200b" not in err.message


# ---------------------------------------------------------------------------- require_interactive (Q11 (a))


def test_two_terminals_pass() -> None:
    require_interactive(Stream(True), Stream(True))  # raises nothing
    require_interactive(Stream(True), Stream(True), needs_typing=True)  # raises nothing


@pytest.mark.parametrize(("stdin_tty", "stdout_tty"), [(False, True), (True, False), (False, False)])
def test_without_both_terminals_a_keypress_only_answer_exits_5(stdin_tty: bool, stdout_tty: bool) -> None:
    """Nothing is decided and the request stays pending: exit 5 (PENDING)."""
    err = refused(require_interactive, Stream(stdin_tty), Stream(stdout_tty))
    assert err.code is ExitCode.PENDING
    assert err.reason == "human_approval_required"


@pytest.mark.parametrize(("stdin_tty", "stdout_tty"), [(False, True), (True, False), (False, False)])
def test_without_both_terminals_a_typed_answer_exits_4(stdin_tty: bool, stdout_tty: bool) -> None:
    """A confirmation or a deny reason was required and could not be given: exit 4 (FAIL_CLOSED)."""
    err = refused(require_interactive, Stream(stdin_tty), Stream(stdout_tty), needs_typing=True)
    assert err.code is ExitCode.FAIL_CLOSED
    assert err.reason == "confirmation_required"


def test_the_two_exit_codes_are_the_ones_prd_19_names() -> None:
    assert REASON_CODES["human_approval_required"].exit is ExitCode.PENDING
    assert int(REASON_CODES["human_approval_required"].exit) == 5
    assert REASON_CODES["confirmation_required"].exit is ExitCode.FAIL_CLOSED
    assert int(REASON_CODES["confirmation_required"].exit) == 4


def test_piped_and_closed_streams_are_not_terminals() -> None:
    pipe = io.StringIO()
    closed = io.StringIO()
    closed.close()
    for bad in (pipe, closed):
        assert refused(require_interactive, bad, Stream(True)).code is ExitCode.PENDING
        assert refused(require_interactive, Stream(True), bad).code is ExitCode.PENDING


def test_a_stream_with_no_isatty_or_one_that_raises_is_not_a_terminal() -> None:
    class Raising:
        def isatty(self) -> bool:
            raise OSError("bad descriptor")

    class Lying:
        def isatty(self) -> str:  # a truthy non-bool must not count as a terminal
            return "yes"

    for bad in (object(), None, Raising(), Lying()):
        assert refused(require_interactive, bad, Stream(True)).code is ExitCode.PENDING
        assert refused(require_interactive, Stream(True), bad, needs_typing=True).code is ExitCode.FAIL_CLOSED


@pytest.mark.skipif(sys.platform == "win32", reason="needs a pseudo-terminal")
def test_a_real_pseudo_terminal_passes_and_a_real_pipe_does_not() -> None:
    master, slave = os.openpty()
    read_end, write_end = os.pipe()
    try:
        with os.fdopen(slave, "w", closefd=False) as tty, os.fdopen(read_end, "r", closefd=False) as pipe:
            require_interactive(tty, tty)  # raises nothing
            assert refused(require_interactive, pipe, tty).code is ExitCode.PENDING
    finally:
        for fd in (master, slave, read_end, write_end):
            os.close(fd)


@pytest.mark.parametrize(
    "name",
    [
        "CI",
        "AGENTGOVERN_YES",
        "AGENTGOVERN_ASSUME_TTY",
        "AGENTGOVERN_NON_INTERACTIVE",
        "AGENTGOVERN_AUTO_APPROVE",
        "AGENTGOVERN_APPROVAL_CONFIRM",
        "AGENTGOVERN_FORCE",
        "TERM",
        "FORCE_TTY",
        "PYTHONUNBUFFERED",
    ],
)
@pytest.mark.parametrize("value", ["1", "true", "yes", "0", ""])
def test_no_environment_variable_switches_a_guard_off(
    name: str, value: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(name, value)
    assert refused(require_interactive, Stream(False), Stream(False)).code is ExitCode.PENDING
    assert refused(require_interactive, Stream(False), Stream(False), needs_typing=True).code is (
        ExitCode.FAIL_CLOSED
    )
    assert refused(check_confirmation, irreversible(), "yes").reason == "confirmation_required"
    assert refused(check_deny_reason, irreversible(), "").reason == "confirmation_required"


def test_the_guard_reads_no_environment_and_no_config() -> None:
    """The module cannot be switched off from outside because it never looks outside."""
    tree = ast.parse(GUARD_SOURCE.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
            if node.module in {"agentgovern", "agentgovern.config"}:
                imported |= {alias.name for alias in node.names}
    assert not imported & {"os", "sys", "subprocess", "config", "tomllib", "getpass"}
    names = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)} | {
        n.id for n in ast.walk(tree) if isinstance(n, ast.Name)
    }
    assert not names & {"environ", "getenv", "putenv"}


def test_the_guard_function_signatures_have_no_bypass_parameter() -> None:
    import inspect  # noqa: PLC0415

    banned = {"force", "yes", "assume_approved", "approve", "auto_approve", "no_confirm", "skip", "bypass"}
    for fn in (
        check_confirmation,
        check_deny_reason,
        confirmation_phrase,
        require_interactive,
        require_structured_answer,
        needs_typed_confirmation,
        needs_deny_reason,
    ):
        assert not set(inspect.signature(fn).parameters) & banned, fn.__name__


# ---------------------------------------------------------------------------- AP-26: no free-text approve

GOOD_ANSWER: dict[str, Any] = {
    "request_id": "req_00112233445566ff",
    "claim": "cl_0123456789ab.secret",
    "action_identity": "sha256:" + "ab" * 32,
    "value": "approve",
}


def test_a_structured_answer_is_accepted() -> None:
    assert dict(require_structured_answer(GOOD_ANSWER)) == GOOD_ANSWER
    full = {**GOOD_ANSWER, "reason": "ok", "confirmation": "db.drop"}
    assert dict(require_structured_answer(full)) == full
    assert (
        dict(require_structured_answer({**GOOD_ANSWER, "value": "deny", "reason": "no"}))["value"] == "deny"
    )


@pytest.mark.parametrize("word", [*FREE_TEXT_APPROVALS, "approve req_00112233445566ff", "reply APPROVE", ""])
def test_free_text_is_not_an_answer(word: str) -> None:
    """The only answer type is the structured answer. Text, however it reads, never parses into one."""
    err = refused(require_structured_answer, word)
    assert err.reason == "claim_invalid"
    assert err.code is ExitCode.DENIED


@pytest.mark.parametrize("raw", [None, b"approve", 1, True, ["approve"], ("approve",), {"approve"}], ids=repr)
def test_nothing_but_a_mapping_is_an_answer(raw: Any) -> None:
    assert refused(require_structured_answer, raw).reason == "claim_invalid"


def test_a_structured_answer_needs_its_claim_and_a_known_value() -> None:
    for drop in ("request_id", "claim", "action_identity", "value"):
        partial = {k: v for k, v in GOOD_ANSWER.items() if k != drop}
        assert refused(require_structured_answer, partial).reason == "claim_invalid"
    for value in ("APPROVE", "yes", "y", "lgtm", "", None, True, "approve "):
        assert refused(require_structured_answer, {**GOOD_ANSWER, "value": value}).reason == "claim_invalid"
    assert refused(require_structured_answer, {**GOOD_ANSWER, "claim": ""}).reason == "claim_invalid"
    assert refused(require_structured_answer, {**GOOD_ANSWER, "claim": None}).reason == "claim_invalid"


def test_an_answer_cannot_carry_a_principal_or_a_bypass_field() -> None:
    """The principal comes from the channel (AP-20); any other field is not part of the answer."""
    for extra in ("principal", "approver", "force", "yes", "assume_approved", "auto_approve", "text"):
        assert refused(require_structured_answer, {**GOOD_ANSWER, extra: "x"}).reason == "claim_invalid"


def test_the_refusal_of_a_bad_answer_never_echoes_it() -> None:
    err = refused(require_structured_answer, {**GOOD_ANSWER, "value": SECRET})
    assert SECRET not in err.message
    assert SECRET not in refused(require_structured_answer, SECRET).message


def test_the_refusal_of_an_answer_with_an_unknown_key_never_echoes_the_key() -> None:
    err = refused(require_structured_answer, {**GOOD_ANSWER, SECRET: "x"})
    assert SECRET not in err.message
