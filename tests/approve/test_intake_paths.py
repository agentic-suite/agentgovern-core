"""6.2 The approval intake's other doors and refusals (IN-63, IN-65, AP-43, AP-44; approve.md §5.6, §16).

``test_intake.py`` covers ``raise_request`` for the first ask, the retry and the pipeline. Here: the library
``ask`` and the producer ``submit`` under a flood and under repeat, a retry whose approval cannot be used, a
tail the ledger cannot give, and the escalation time of a ladder.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest

from agentgovern.approve.bus import Job
from agentgovern.approve.bus.inproc import InProcBus
from agentgovern.approve.contract import State
from agentgovern.approve.flood import FloodControl
from agentgovern.approve.intake import REQUESTED_TYPE, ApprovalIntake
from agentgovern.approve.store import Created
from agentgovern.config import ApprovalRouting, Flood, Tier
from agentgovern.decision import Outcome
from agentgovern.errors import AgentgovernError
from agentgovern.record import tail as tail_module
from tests.approve.intake_support import approve, deny, flood_ask, make_intake, make_routing
from tests.approve.store.support import START, Env, make_request, open_env
from tests.approve.support import good_request, make_action, make_ctx, make_decision

pytestmark = pytest.mark.req("IN-63", "IN-65", "AP-43", "AP-44")

BURST = 2
FLOOD = Flood(burst=BURST, per_minute=10, window_s=30)


@pytest.fixture
def env(tmp_path: Path) -> Iterator[Env]:
    e = open_env(tmp_path)
    yield e
    e.close()


def lost(kind: str, request_id: str, cause: str) -> None:
    raise AssertionError(f"a job was lost: {kind} {request_id} {cause}")


def flooded_intake(env: Env, bus: InProcBus) -> ApprovalIntake:
    flood = FloodControl(FLOOD, uid_of=lambda: 1000)
    return make_intake(env, bus=bus, flood=flood)


def jobs_of(bus: InProcBus, kind: str) -> list[Job]:
    return [j for j in bus.consume() if j.kind == kind]


def requested(env: Env) -> list[dict[str, Any]]:
    return [r["payload"] for r in env.records() if r["type"] == REQUESTED_TYPE]


def producer_body(n: int, **over: Any) -> dict[str, Any]:
    """A producer's own request: a different ``n`` is a different action. It carries no ``action_identity``:
    the daemon computes it from the keyed digest of the arguments (§9.1, AP-2)."""
    body = good_request(arguments={"sql": f"drop table t{n}"}, **over)
    del body["action_identity"]
    return body


# ---------------------------------------------------------------- the library ask under a flood (AP-43)


def test_an_ask_past_the_burst_comes_back_flood_denied_with_no_event_and_no_delivery(env: Env) -> None:
    bus = InProcBus(env.clock, lost)
    intake = flooded_intake(env, bus)
    records = []
    for n in range(BURST + 3):
        action, ctx = flood_ask(n)
        records.append(intake.ask(action, ctx, make_decision()))
    assert [r.state for r in records] == [State.PENDING] * BURST + [State.FLOOD_DENIED] * 3
    assert len(requested(env)) == BURST  # a denied ask is never announced
    assert len(jobs_of(bus, "deliver")) == BURST
    assert all(r.resolution is not None and r.resolution.status == "flood_denied" for r in records[BURST:])


def test_the_ask_that_opens_the_trip_makes_the_one_digest_job(env: Env) -> None:
    bus = InProcBus(env.clock, lost)
    intake = flooded_intake(env, bus)
    for n in range(BURST + 4):
        action, ctx = flood_ask(n)
        intake.ask(action, ctx, make_decision())
    assert jobs_of(bus, "digest") == []  # it is due when the window ends, not before
    env.advance(FLOOD.window_s + 1)
    (digest,) = jobs_of(bus, "digest")
    assert digest.kind == "digest"
    trips = [r for r in env.records() if r["type"].endswith("approval.flood.v2")]
    assert len(trips) == 1  # the trip's one event was sent by the ask itself


def test_an_ask_repeated_is_the_same_request_with_no_second_event_or_job(env: Env) -> None:
    bus = InProcBus(env.clock, lost)
    intake = make_intake(env, bus=bus)
    action, ctx = flood_ask(1)
    first = intake.ask(action, ctx, make_decision())
    again = intake.ask(action, ctx, make_decision())
    assert again.request_id == first.request_id
    assert len(requested(env)) == 1
    assert len(jobs_of(bus, "deliver")) == 1


def test_an_ask_with_a_producer_deadline_is_clamped_and_the_clamp_is_recorded(env: Env) -> None:
    intake = make_intake(env)
    action, ctx = flood_ask(1)
    record = intake.ask(action, ctx, make_decision(), expires_in=5)  # the class floor is 120 s
    assert record.expires_at == (START + timedelta(seconds=120)).isoformat()
    (event,) = requested(env)
    assert event["clamp"]["bound"] == "floor"
    assert (event["clamp"]["requested_s"], event["clamp"]["applied_s"]) == (5, 120)


# ---------------------------------------------------------------- a producer's own document (IN-63, IN-64)


def test_a_submit_past_the_burst_is_stored_flood_denied_and_not_announced(env: Env) -> None:
    bus = InProcBus(env.clock, lost)
    intake = flooded_intake(env, bus)
    records = [intake.submit(producer_body(n)) for n in range(BURST + 2)]
    assert [r.state for r in records] == [State.PENDING] * BURST + [State.FLOOD_DENIED] * 2
    assert len(requested(env)) == BURST
    assert len(jobs_of(bus, "deliver")) == BURST
    env.advance(FLOOD.window_s + 1)
    assert len(jobs_of(bus, "digest")) == 1  # one trip, one digest, whoever opened it


def test_the_same_document_submitted_twice_is_one_request_one_event_one_job(env: Env) -> None:
    """IN-63: only the call that created the request announces it."""
    bus = InProcBus(env.clock, lost)
    intake = make_intake(env, bus=bus)
    first = intake.submit(producer_body(1))
    again = intake.submit(producer_body(1))
    assert again.request_id == first.request_id
    assert len(requested(env)) == 1
    assert len(jobs_of(bus, "deliver")) == 1


def test_a_submit_for_a_class_nobody_can_answer_is_refused_and_nothing_is_stored(env: Env) -> None:
    """IN-65: no enabled channel that can answer is ``channel_not_configured``, before anything is stored."""
    intake = make_intake(env, make_routing(terminal=False))
    with pytest.raises(AgentgovernError) as err:
        intake.submit(producer_body(1))
    assert err.value.reason == "channel_not_configured"
    assert env.store.list_pending() == []
    assert requested(env) == []


# ---------------------------------------------------------------- a retry whose approval cannot be used


def test_a_retry_that_loses_the_race_to_use_the_approval_is_denied_spent(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """§9.2: single use is one atomic update; of two concurrent retries the loser is denied, never allowed."""
    intake = make_intake(env)
    first = intake.raise_request(make_action(), make_ctx(), make_decision())
    approve(env.store, first.request_id)
    monkeypatch.setattr(env.store, "consume", lambda *_a: False)  # the other retry won
    again = intake.raise_request(make_action(), make_ctx(), make_decision())
    assert again.kind == "spent"
    assert again.request_id == first.request_id
    assert (again.decision.outcome, again.decision.reason_code) == (Outcome.DENY, "request_not_decisionable")
    assert "already used or has run out" in again.decision.explanation
    assert again.decision.ask_id == first.request_id


def test_a_retry_that_wins_the_use_is_allowed_and_a_third_is_a_new_request(env: Env) -> None:
    intake = make_intake(env)
    first = intake.raise_request(make_action(), make_ctx(), make_decision())
    approve(env.store, first.request_id)
    used = intake.raise_request(make_action(), make_ctx(), make_decision())
    assert (used.kind, used.decision.outcome, used.decision.reason_code) == (
        "consumed",
        Outcome.ALLOW,
        "allow_approved",
    )
    third = intake.raise_request(make_action(), make_ctx(), make_decision())
    assert (third.kind, third.decision.outcome) == ("raised", Outcome.DENY)
    assert third.request_id != first.request_id


def test_a_terminal_request_that_lost_its_resolution_is_never_one_to_decide_on(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    intake = make_intake(env)
    first = intake.raise_request(make_action(), make_ctx(), make_decision())
    deny(env.store, first.request_id)
    stored = env.store.read(first.request_id)
    assert stored is not None
    headless = stored.model_copy(update={"resolution": None})
    monkeypatch.setattr(env.store, "create", lambda *_a, **_k: Created(headless, False))
    again = intake.raise_request(make_action(), make_ctx(), make_decision())
    assert again.kind == "spent"
    assert (again.decision.outcome, again.decision.reason_code) == (Outcome.DENY, "request_not_decisionable")


# ---------------------------------------------------------------- a tail the ledger cannot give (I3)


@pytest.mark.parametrize(
    "error",
    [
        OSError("the ledger file is gone"),
        ValueError("a line did not parse"),
        AgentgovernError("audit_sink_error", what="Down.", now="Nothing.", next_step="Fix it."),
    ],
    ids=["os-error", "value-error", "agentgovern-error"],
)
def test_a_tail_that_cannot_be_read_is_an_empty_list_and_the_ask_still_raises(
    env: Env, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    def broken(*_a: Any, **_k: Any) -> Any:
        raise error

    monkeypatch.setattr(tail_module, "recent_decisions", broken)
    raised = make_intake(env).raise_request(make_action(), make_ctx(), make_decision())
    assert raised.kind == "raised"
    assert raised.record.session_tail == []  # the card shows [unknown], never a guess


# ---------------------------------------------------------------- the ladder's second tier (§15.2)


def ladder(delay_s: int) -> ApprovalRouting:
    base = make_routing()
    second = Tier(2, delay_s, "owners", ("alice",), ("terminal",))
    classes = {n: replace(k, tiers=(*k.tiers, second)) for n, k in base.classes.items()}
    return replace(base, classes=MappingProxyType(classes))


def test_a_two_tier_class_sets_the_time_tier_two_starts(env: Env) -> None:
    raised = make_intake(env, ladder(120)).raise_request(make_action(), make_ctx(), make_decision())
    assert raised.record.escalate_at == (START + timedelta(seconds=120)).isoformat()
    assert raised.record.tier == 1


def test_a_one_tier_class_has_no_escalation_time(env: Env) -> None:
    raised = make_intake(env).raise_request(make_action(), make_ctx(), make_decision())
    assert raised.record.escalate_at is None


def test_a_ladder_whose_second_tier_starts_after_the_deadline_is_refused_before_anything_is_stored(
    env: Env,
) -> None:
    """IN-65: the last tier must start before the class deadline, or nobody could ever be asked."""
    with pytest.raises(AgentgovernError) as err:
        make_intake(env, ladder(300)).raise_request(make_action(), make_ctx(), make_decision())
    assert err.value.reason == "config_invalid"
    assert env.store.list_pending() == []


# ---- fail-closed guards (7.14 part 3: reached, not removed) -----------------------------------


def test_a_tier_with_no_channel_sends_no_delivery_and_the_ask_still_stands(env: Env) -> None:
    """Validated routing never has one (``channel_not_configured``); a route without it makes no job."""
    bus = InProcBus(env.clock, lost)
    intake = make_intake(env, bus=bus)
    record = env.store.create_or_get_by_identity(make_request())
    route = make_routing().classes[record.class_]
    bare = replace(route, tiers=(replace(route.tiers[0], channels=()),))
    intake._publish_delivery(record, bare)
    assert jobs_of(bus, "deliver") == []
    assert env.store.read(record.request_id).state is State.PENDING  # type: ignore[union-attr]


def test_a_resolved_row_with_no_resolution_is_a_deny_never_an_allow(env: Env) -> None:
    """A store row flipped by hand (same OS user, channels.md) can lack its resolution: the ask denies."""
    record = env.store.create_or_get_by_identity(make_request())
    tampered = record.model_copy(update={"state": State.CANCELLED, "resolution": None})
    seen = ApprovalIntake._seen(tampered, make_decision())
    assert (seen.outcome, seen.reason_code) == (Outcome.DENY, "request_not_decisionable")
