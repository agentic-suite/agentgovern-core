"""G30 The spoof, replay and forge matrix, and one fixture per failure cause of the answer pipeline
(AP-20 to AP-24, G30; design/approve.md §12.3, §22.1, §22.5).

One row per attack or failure. Each row builds a request, a claim and the attempt, and says what must be
true afterwards:

* the answer is refused, and the outward text is the **uniform** one for steps 1 and 2 (no step number, the
  same body for every cause), or a **specific** one for steps 3 to 5;
* exactly one ``approval.answer-rejected`` event names the step and the cause (a late answer also writes one
  ``approval.late-answer`` observation);
* **only step 6 writes**: not one store write method is called, and the request rows, the answers and the
  claims' ``used_at`` are equal before and after (the snapshot of §12.3);
* no ``approval.decided`` event, and no claim secret in the result or in any ledger record.

The rows are data (``ROWS``) so M7 (7.10, 7.13) can run the same catalogue.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from agentgovern.approve.answer import AnswerResult, Arrival
from agentgovern.approve.claims import UNIFORM_NEXT, UNIFORM_NOW, UNIFORM_WHAT
from agentgovern.approve.contract import Quorum
from agentgovern.approve.lifecycle import transition
from tests.approve.answer_support import LATE_TYPE, Rig, open_rig, terminal

pytestmark = pytest.mark.req("AP-20", "AP-21", "AP-22", "AP-23", "AP-24", "G30")

#: Every store method that writes. A failing answer calls none of them (only step 6 writes).
STORE_WRITES = (
    "create",
    "create_or_get_by_identity",
    "cas_status",
    "consume",
    "issue_claim",
    "consume_claim",
    "revoke_claims",
    "mark_fired",
    "note_decided",
    "prepare",
    "finalize",
    "abort",
    "flush_outbox",
)


@dataclass(frozen=True)
class Attempt:
    raw: object
    arrival: Arrival


@dataclass(frozen=True)
class Row:
    name: str
    setup: Callable[[Rig], Attempt]
    step: int
    cause: str
    #: The reason code the approver is told.
    told: str
    uniform: bool = False
    late: bool = False
    rig_args: dict[str, Any] = field(default_factory=dict)


ROWS: list[Row] = []


def row(name: str, *, step: int, cause: str, told: str | None = None, **kw: Any) -> Callable[..., Any]:
    """Register one row of the matrix. ``told`` defaults to the cause."""

    def register(setup: Callable[[Rig], Attempt]) -> Callable[[Rig], Attempt]:
        ROWS.append(Row(name, setup, step, cause, told or cause, **kw))
        return setup

    return register


def fresh(rig: Rig) -> tuple[Any, Any]:
    record = rig.request()
    return record, rig.claim(record)


# ---------------------------------------------------------------- step 1: channel authenticity


@row("wrong-uid peer", step=1, cause="bad_signature", told="claim_invalid", uniform=True)
def _wrong_uid(rig: Rig) -> Attempt:
    record, claim = fresh(rig)
    return Attempt(rig.answer(record, claim), terminal(peer_uid_ok=False))


@row("no tty", step=1, cause="confirmation_required", told="claim_invalid", uniform=True)
def _no_tty(rig: Rig) -> Attempt:
    record, claim = fresh(rig)
    return Attempt(rig.answer(record, claim), terminal(tty=False))


@row("display-only channel", step=1, cause="bad_signature", told="claim_invalid", uniform=True)
def _display_only(rig: Rig) -> Attempt:
    record, claim = fresh(rig)
    return Attempt(rig.answer(record, claim), terminal(can_answer=False))


@row("no authenticated principal", step=1, cause="bad_signature", told="claim_invalid", uniform=True)
def _no_principal(rig: Rig) -> Attempt:
    record, claim = fresh(rig)
    return Attempt(rig.answer(record, claim), terminal(None))


@row("blank principal", step=1, cause="bad_signature", told="claim_invalid", uniform=True)
def _blank_principal(rig: Rig) -> Attempt:
    record, claim = fresh(rig)
    return Attempt(rig.answer(record, claim), terminal("   "))


@row("chat channel, bad signature", step=1, cause="bad_signature", told="claim_invalid", uniform=True)
def _bad_hmac(rig: Rig) -> Attempt:
    record = rig.request()
    claim = rig.claim(record, channel="chat")
    arrival = Arrival(channel="chat", principal="alice", signature_ok=False)
    return Attempt(rig.answer(record, claim), arrival)


@row("chat channel, no signature check", step=1, cause="bad_signature", told="claim_invalid", uniform=True)
def _no_hmac(rig: Rig) -> Attempt:
    record = rig.request()
    claim = rig.claim(record, channel="chat")
    return Attempt(rig.answer(record, claim), Arrival(channel="chat", principal="alice"))


# ---------------------------------------------------------------- step 2: the claim


@row("wrong secret", step=2, cause="claim_invalid", uniform=True)
def _wrong_secret(rig: Rig) -> Attempt:
    record, claim = fresh(rig)
    return Attempt(rig.answer(record, f"{claim.claim_id}.{'0' * 32}"), terminal())


@row("unknown claim id", step=2, cause="claim_invalid", uniform=True)
def _unknown_id(rig: Rig) -> Attempt:
    record, _claim = fresh(rig)
    return Attempt(rig.answer(record, f"cl_ffffffffffff.{'0' * 32}"), terminal())


@row("malformed claim", step=2, cause="claim_invalid", uniform=True)
def _malformed(rig: Rig) -> Attempt:
    record, _claim = fresh(rig)
    return Attempt(rig.answer(record, "not-a-claim"), terminal())


@row("replay of a used claim", step=2, cause="used_claim", told="claim_invalid", uniform=True)
def _replay(rig: Rig) -> Attempt:
    record, claim = fresh(rig)
    assert rig.pipeline.answer(rig.answer(record, claim), terminal()).accepted
    return Attempt(rig.answer(record, claim), terminal())


@row("replay after escalation", step=2, cause="revoked_claim", told="claim_invalid", uniform=True)
def _after_escalation(rig: Rig) -> Attempt:
    record, claim = fresh(rig)
    rig.store.revoke_claims(record.request_id, tier=1)  # what an escalation does to the earlier tier
    return Attempt(rig.answer(record, claim), terminal())


@row("forged principal string in the answer", step=2, cause="claim_invalid", uniform=True)
def _forged_principal(rig: Rig) -> Attempt:
    record, claim = fresh(rig)
    return Attempt(rig.answer(record, claim, principal="alice"), terminal("mallory"))


@row("approver string beside a valid answer", step=2, cause="claim_invalid", uniform=True)
def _approver_field(rig: Rig) -> Attempt:
    record, claim = fresh(rig)
    return Attempt(rig.answer(record, claim, approver="alice", approved_by="alice"), terminal())


@row("a GET or link click", step=2, cause="claim_invalid", uniform=True)
def _get(rig: Rig) -> Attempt:
    record, claim = fresh(rig)
    url = f"http://127.0.0.1/answer?request_id={record.request_id}&claim={claim.wire()}&value=approve"
    return Attempt(url, terminal())


@row("free text approve", step=2, cause="claim_invalid", uniform=True)
def _free_text(rig: Rig) -> Attempt:
    _record, _claim = fresh(rig)
    return Attempt("APPROVE", terminal())


@row("claim only, no structure", step=2, cause="claim_invalid", uniform=True)
def _claim_only(rig: Rig) -> Attempt:
    _record, claim = fresh(rig)
    return Attempt(claim.wire(), terminal())


@row("answer value other than approve or deny", step=2, cause="claim_invalid", uniform=True)
def _value(rig: Rig) -> Attempt:
    record, claim = fresh(rig)
    return Attempt(rig.answer(record, claim, value="yes"), terminal())


# ---------------------------------------------------------------- step 3: binding


@row("claim of another request", step=3, cause="claim_scope_mismatch")
def _other_request(rig: Rig) -> Attempt:
    first, _c1 = fresh(rig)
    second = rig.request(identity="another action")
    return Attempt(rig.answer(first, rig.claim(second)), terminal())


@row("answer names another request", step=3, cause="claim_scope_mismatch")
def _names_other(rig: Rig) -> Attempt:
    first, claim = fresh(rig)
    second = rig.request(identity="another action")
    return Attempt(rig.answer(first, claim, request_id=second.request_id), terminal())


@row("claim of another channel", step=3, cause="claim_scope_mismatch")
def _other_channel(rig: Rig) -> Attempt:
    record = rig.request()
    claim = rig.claim(record, channel="chat")  # a claim made for chat, forwarded to the terminal
    return Attempt(rig.answer(record, claim), terminal())


@row("stale tier", step=3, cause="claim_scope_mismatch")
def _stale_tier(rig: Rig) -> Attempt:
    record = rig.request()
    return Attempt(rig.answer(record, rig.claim(record, tier=2)), terminal())


@row("action identity of another action", step=3, cause="deny_action_identity_mismatch")
def _other_identity(rig: Rig) -> Attempt:
    record, claim = fresh(rig)
    return Attempt(rig.answer(record, claim, action_identity="sha256:" + "cd" * 32), terminal())


# ---------------------------------------------------------------- step 4: state and deadline


@row("answer after expiry", step=4, cause="late", late=True)
def _after_expiry(rig: Rig) -> Attempt:
    record, claim = fresh(rig)
    rig.env.advance(300)
    return Attempt(rig.answer(record, claim), terminal())


@row("answer after cancel", step=4, cause="late", late=True)
def _after_cancel(rig: Rig) -> Attempt:
    record, claim = fresh(rig)
    assert transition(rig.store, record.request_id, "cancel", caller="test")
    return Attempt(rig.answer(record, claim), terminal())


@row("answer after another approver won", step=4, cause="late", late=True)
def _lost_race(rig: Rig) -> Attempt:
    record, mine = fresh(rig)
    theirs = rig.claim(record)
    assert rig.pipeline.answer(rig.answer(record, theirs), terminal("bob")).accepted
    return Attempt(rig.answer(record, mine), terminal("alice"))


@row("answer after a flood denial", step=4, cause="late", late=True)
def _after_flood(rig: Rig) -> Attempt:
    record, claim = fresh(rig)
    assert transition(rig.store, record.request_id, "flood_deny", caller="test")
    return Attempt(rig.answer(record, claim), terminal())


# ---------------------------------------------------------------- step 5: principal


@row("off-roster principal, forwarded claim", step=5, cause="off_roster")
def _off_roster(rig: Rig) -> Attempt:
    record, claim = fresh(rig)
    return Attempt(rig.answer(record, claim), terminal("mallory"))


@row("principal removed from the roster", step=5, cause="off_roster")
def _removed(rig: Rig) -> Attempt:
    record, claim = fresh(rig)
    rig.roster.default = ("bob", "carol")  # a roster edit takes effect at the next answer
    return Attempt(rig.answer(record, claim), terminal("alice"))


@row(
    "requester answering their own request",
    step=5,
    cause="self_review",
    rig_args={"requester_of": lambda _record: "bob"},
)
def _self_review(rig: Rig) -> Attempt:
    record, claim = fresh(rig)
    return Attempt(rig.answer(record, claim), terminal("bob"))


@row(
    "requester, self-review allowed by config but irreversible",
    step=5,
    cause="self_review",
    rig_args={"requester_of": lambda _record: "bob", "self_review_allowed": frozenset({"irreversible"})},
)
def _self_review_irreversible(rig: Rig) -> Attempt:
    record, claim = fresh(rig)
    return Attempt(rig.answer(record, claim), terminal("bob"))


@row("same principal twice on a quorum of 2", step=5, cause="request_not_decisionable")
def _repeat(rig: Rig) -> Attempt:
    record = rig.request(quorum=Quorum(required=2, of=3))
    first, second = rig.claim(record), rig.claim(record)
    assert rig.pipeline.answer(rig.answer(record, first), terminal("alice")).accepted
    return Attempt(rig.answer(record, second), terminal("alice"))


@row("irreversible approve without the typed phrase", step=5, cause="confirmation_required")
def _no_phrase(rig: Rig) -> Attempt:
    record, claim = fresh(rig)
    return Attempt(rig.answer(record, claim, confirm=False), terminal())


@row("irreversible approve with a wrong phrase", step=5, cause="confirmation_required")
def _wrong_phrase(rig: Rig) -> Attempt:
    record, claim = fresh(rig)
    return Attempt(rig.answer(record, claim, confirmation="yes"), terminal())


@row("irreversible deny without a reason", step=5, cause="confirmation_required")
def _no_reason(rig: Rig) -> Attempt:
    record, claim = fresh(rig)
    return Attempt(rig.answer(record, claim, "deny", reason="   "), terminal())


# ---------------------------------------------------------------- the matrix


@pytest.fixture
def rig_for(tmp_path: Path) -> Iterator[Callable[..., Rig]]:
    made: list[Rig] = []

    def make(**args: Any) -> Rig:
        r = open_rig(tmp_path, name=f"store{len(made)}", **args)
        made.append(r)
        return r

    yield make
    for r in made:
        r.env.close()


def uniform_result() -> AnswerResult:
    return AnswerResult("rejected", "claim_invalid", UNIFORM_WHAT, UNIFORM_NOW, UNIFORM_NEXT)


@pytest.mark.parametrize("case", ROWS, ids=lambda r: r.name)
def test_every_row_is_refused_with_its_cause_and_changes_nothing(
    case: Row, rig_for: Callable[..., Rig], monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = rig_for(**case.rig_args)
    attempt = case.setup(rig)
    before = rig.approval_state()
    decided, rejected, late = len(rig.decided()), len(rig.rejections()), len(rig.of_type(LATE_TYPE))
    writes: list[str] = []
    for name in STORE_WRITES:
        real = getattr(rig.store, name)

        def spy(*a: Any, _name: str = name, _real: Any = real, **k: Any) -> Any:
            writes.append(_name)
            return _real(*a, **k)

        monkeypatch.setattr(rig.store, name, spy)

    result = rig.pipeline.answer(attempt.raw, attempt.arrival)
    monkeypatch.undo()

    assert not result.accepted
    assert result.reason_code == case.told
    assert writes == []  # only step 6 writes
    assert rig.approval_state() == before  # not the request rows, not the answers, not used_at
    assert len(rig.decided()) == decided
    (event,) = rig.rejections()[rejected:]
    assert (event["payload"]["step"], event["payload"]["cause"]) == (case.step, case.cause)
    assert len(rig.of_type(LATE_TYPE)) == late + (1 if case.late else 0)
    if case.uniform:
        assert result == uniform_result()  # the same body for every cause, with no step number
        assert result.step is None
        assert "principal" not in event["payload"]  # the channel vouched for nobody
    else:
        assert result.step == case.step
        assert event["payload"]["principal"] == attempt.arrival.principal


def test_steps_1_and_2_say_the_same_thing_whatever_the_cause(rig_for: Callable[..., Rig]) -> None:
    outward = set()
    for case in (c for c in ROWS if c.uniform):
        rig = rig_for(**case.rig_args)
        attempt = case.setup(rig)
        outward.add(repr(rig.pipeline.answer(attempt.raw, attempt.arrival)))
    assert len(outward) == 1


def test_a_failure_at_step_1_or_2_never_says_whether_the_request_exists(rig_for: Callable[..., Rig]) -> None:
    rig = rig_for()
    record, claim = fresh(rig)
    real = rig.pipeline.answer(rig.answer(record, f"{claim.claim_id}.{'0' * 32}"), terminal())
    ghost = rig.pipeline.answer(
        rig.answer(record, f"{claim.claim_id}.{'0' * 32}", request_id="req_ffffffffffffffff"), terminal()
    )
    assert real == ghost == uniform_result()


def test_no_row_leaks_a_claim_secret(rig_for: Callable[..., Rig], monkeypatch: pytest.MonkeyPatch) -> None:
    for case in ROWS:
        rig = rig_for(**case.rig_args)
        secrets: list[str] = []
        issue = rig.store.issue_claim

        def remember(*a: Any, _issue: Any = issue, _into: list[str] = secrets, **k: Any) -> Any:
            claim = _issue(*a, **k)
            _into.append(claim.secret.hex())
            return claim

        monkeypatch.setattr(rig.store, "issue_claim", remember)
        attempt = case.setup(rig)
        result = rig.pipeline.answer(attempt.raw, attempt.arrival)
        seen = repr(result) + str(result.to_error()) + "".join(str(r) for r in rig.env.records())
        assert secrets, case.name
        assert not any(s in seen for s in secrets), case.name


def test_the_matrix_covers_every_attack_of_the_g30_list() -> None:
    names = {r.name for r in ROWS}
    assert {
        "wrong secret",
        "unknown claim id",
        "replay of a used claim",
        "replay after escalation",
        "claim of another request",
        "claim of another channel",
        "off-roster principal, forwarded claim",
        "requester answering their own request",
        "action identity of another action",
        "stale tier",
        "forged principal string in the answer",
        "a GET or link click",
    } <= names
    assert {r.step for r in ROWS} == {1, 2, 3, 4, 5}
    assert len(names) == len(ROWS)
