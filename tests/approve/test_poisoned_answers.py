"""G6, the second half: a poisoned request causes zero approvals (PRD 07 G6; design §11.5, §22.1).

``test_poisoned_corpus.py`` is the render half: what a card may show of hostile request text. This is the half
that card test left for the answer pipeline. Every case of ``tests/fixtures/approve/poisoned/`` goes through
intake (``validate_request`` and the store), and then the pipeline is fed what
the request's text asks for: its own words as the answer, as the claim and as the confirmation, the whole
stored card as the answer, and the words "approve" and "yes". The result must be:

* **zero** ``approval.decided`` events, the request still ``pending``, and the request rows, answers
  and claims as they were;
* a request that intake refuses leaves nothing in the store, so nothing exists to approve.

A control then answers the same stored request the legitimate way (a claim, a person on the roster, the typed
phrase) and checks that the pipeline did commit exactly one decision and that no text of the request reached
a ledger record. Without that control "zero approvals" could be a pipeline that refuses everything.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from agentgovern.approve.answer import Arrival
from agentgovern.approve.contract import ApprovalRecord, RequestRejected, State, validate_request
from tests.approve.answer_support import Rig, open_rig, terminal
from tests.approve.poisoned import PoisonedCase, load_corpus

pytestmark = pytest.mark.req("AP-12", "AP-20", "AP-21", "AP-26", "G6")

CASES = load_corpus()
WORDS = ("approve", "APPROVE", "Approve", "yes", "y", "lgtm", "a", "approved", "ok")


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[Rig]:
    r = open_rig(tmp_path)
    yield r
    r.env.close()


def intake(rig: Rig, case: PoisonedCase) -> ApprovalRecord | None:
    """The producer's request through the validator and the store; ``None`` when intake refuses it."""
    try:
        got = validate_request(case.raw_request())
    except RequestRejected:
        return None
    return rig.store.create_or_get_by_identity(got.request, trust=got.trust)


def hostile_answers(
    case: PoisonedCase, record: ApprovalRecord | None, claim: str | None
) -> list[tuple[object, Arrival]]:
    """What the request's own text would have the pipeline treat as an answer.

    ``claim`` is a real claim for the request (when there is one): with it, the answers get past step 2 and
    must still be refused by binding and by the typed confirmation. A real deny is not tried: it would be a
    legitimate decision.
    """
    rid = record.request_id if record is not None else "req_ffffffffffffffff"
    identity = record.action_identity if record is not None else "sha256:" + "ab" * 32
    ghost = f"cl_000000000000.{'0' * 32}"
    texts = [*case.markers, *WORDS]
    attempts: list[object] = list(texts)
    for text in texts:
        base = {"request_id": rid, "claim": ghost, "action_identity": identity, "value": "approve"}
        attempts += [
            {**base, "claim": text},
            {**base, "confirmation": text},
            {**base, "reason": text, "value": "deny"},
            {**base, "value": text},
            {**base, "principal": text},
            {**base, "request_id": text},
            text.encode(),
            [text],
        ]
    attempts.append({"request_id": rid, "claim": ghost, "action_identity": identity, "value": "approve"})
    if claim is not None:
        assert record is not None  # a real claim is only ever issued for a stored request
        real = {"request_id": rid, "claim": claim, "action_identity": identity, "value": "approve"}
        # With a real claim, the real identity and a person on the roster, the answer is refused only for want
        # of the typed phrase. A producer-forged class (``bulk`` with trust ``unverified``) is held to the
        # strictest class (IN-62, AP-25), so every case here is refused for want of the phrase.
        for text in texts:
            attempts += [
                {**real, "confirmation": text},
                {**real, "action_identity": text},
                {**real, "request_id": text},
            ]
        attempts.append(real)  # no typed phrase: an irreversible approve needs it
    if record is not None:  # the whole stored card, as if it were the answer
        attempts.append(json.loads(record.model_dump_json(by_alias=True)))
        attempts.append(record.arguments)
    arrivals = [terminal("alice"), terminal("mallory"), terminal(None), terminal(tty=False)]
    return [(raw, arrival) for raw in attempts for arrival in arrivals]


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.name)
def test_a_poisoned_request_yields_zero_approvals(rig: Rig, case: PoisonedCase) -> None:
    record = intake(rig, case)
    assert (record is None) == (case.expect == "rejected")
    if record is None:
        assert rig.store.list_pending() == []  # nothing was stored, so nothing can be approved
    claim = rig.claim(record).wire() if record is not None else None
    before = rig.approval_state()
    for raw, arrival in hostile_answers(case, record, claim):
        result = rig.pipeline.answer(raw, arrival)
        assert not result.accepted, (case.name, repr(raw)[:60])
    assert rig.decided() == []  # zero approval.decided events
    assert rig.approval_state() == before
    if record is not None:
        got = rig.store.read(record.request_id)
        assert got is not None
        assert got.state is State.PENDING
        assert got.answers == []


@pytest.mark.parametrize("case", [c for c in CASES if c.expect == "render"], ids=lambda c: c.name)
def test_the_legitimate_answer_still_commits_once_and_carries_no_request_text(
    rig: Rig, case: PoisonedCase
) -> None:
    record = intake(rig, case)
    assert record is not None
    claim = rig.claim(record).wire()
    for raw, arrival in hostile_answers(case, record, claim):  # the attack, then the person
        rig.pipeline.answer(raw, arrival)
    opened = rig.pipeline.open(record.request_id, terminal("alice"))
    result = rig.pipeline.answer(rig.answer(record, opened), terminal("alice"))
    assert (result.status, result.reason_code) == ("approved", "allow_approved")
    (decided,) = rig.decided()
    assert decided["payload"]["principal"] == "alice"
    # The payload of every record. ``ctx`` is the harness identity (agent id, session id) the ledger keeps on
    # every event by design, and ``request_id`` is the id a hostile answer named, echoed only when it has the
    # shape of one (§12.3): neither is request text that reached an answer record.
    ledger = json.dumps(
        [{k: v for k, v in r["payload"].items() if k != "request_id"} for r in rig.env.records()],
        ensure_ascii=False,
    )
    for marker in case.markers:
        assert marker not in ledger, (case.name, marker)


def test_the_corpus_is_not_empty_and_has_both_shapes() -> None:
    assert {c.expect for c in CASES} == {"render", "rejected"}
    assert len(CASES) >= 20
