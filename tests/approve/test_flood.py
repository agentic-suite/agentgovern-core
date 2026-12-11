"""6.22 Flood control and the flood pack (AP-43; design/approve.md §16, Q15(a)).

The flood pack of §16.4: 200 distinct asks give the burst of pending requests, the rest ``flood_denied``,
one ``approval.flood`` event and one digest job; identical asks are not a flood; requests raised before the
flood stay answerable; another source is unaffected; a restart keeps the trip.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from agentgovern.approve.bus.inproc import InProcBus
from agentgovern.approve.contract import State
from agentgovern.approve.flood import UNITS, FloodControl, claim_digest, republish_digests
from agentgovern.approve.intake import ApprovalIntake, Raised
from agentgovern.approve.store.sqlite import DB_NAME
from agentgovern.config import Flood
from agentgovern.decision import Outcome
from tests.approve.intake_support import approve, count, flood_ask, make_routing
from tests.approve.store.support import Env, open_env
from tests.approve.support import make_action, make_ctx, make_decision

pytestmark = pytest.mark.req("AP-43")

BURST = 20
FLOOD = Flood(burst=BURST, per_minute=10, window_s=30)
UID = 1000


@pytest.fixture
def env(tmp_path: Path) -> Iterator[Env]:
    e = open_env(tmp_path)
    yield e
    e.close()


def lost(kind: str, request_id: str, cause: str) -> None:
    raise AssertionError(f"a job was lost: {kind} {request_id} {cause}")


def make(env: Env, flood: Flood = FLOOD, uid: int = UID, bus: InProcBus | None = None) -> ApprovalIntake:
    return ApprovalIntake(
        env.store,
        make_routing(),
        bus=bus,
        clock=env.clock if bus is not None else None,
        flood=FloodControl(flood, uid_of=lambda: uid),
    )


def ask(stage: ApprovalIntake, n: int, **source: Any) -> Raised:
    action, ctx = flood_ask(n, **source)
    return stage.raise_request(action, ctx, make_decision())


def states(env: Env) -> dict[str, int]:
    con = sqlite3.connect(env.root / "approvals" / DB_NAME)
    try:
        return dict(con.execute("SELECT state, COUNT(*) FROM requests GROUP BY state").fetchall())
    finally:
        con.close()


def digests(bus: InProcBus) -> list[Any]:
    return [j for j in bus.consume() if j.kind == "digest"]


# ---------------------------------------------------------------- 200 distinct asks (§16.4)


def test_two_hundred_distinct_asks_give_the_burst_pending_the_rest_flood_denied(env: Env) -> None:
    bus = InProcBus(env.clock, lost)
    stage = make(env, bus=bus)
    got = [ask(stage, n) for n in range(200)]
    assert states(env) == {"pending": BURST, "flood_denied": 200 - BURST}
    assert [r.kind for r in got] == ["raised"] * BURST + ["flooded"] * (200 - BURST)
    assert count(env, "approval.requested.v1") == BURST
    assert count(env, "approval.flood.v2") == 1
    env.advance(31)  # the digest is due when the window ends
    assert len(digests(bus)) == 1
    assert len([j for j in bus.consume() if j.kind == "deliver"]) == BURST


def test_a_flood_denied_ask_is_denied_flood_throttled_with_its_request_id(env: Env) -> None:
    stage = make(env)
    got = [ask(stage, n) for n in range(BURST + 1)]
    last = got[-1]
    assert last.kind == "flooded"
    assert (last.decision.outcome, last.decision.reason_code) == (Outcome.DENY, "flood_throttled")
    assert last.decision.ask_id == last.request_id
    assert last.record.state is State.FLOOD_DENIED
    assert last.record.resolution is not None
    assert last.record.resolution.reason_code == "flood_throttled"


def test_the_flood_event_names_the_bucket_that_ran_out_and_the_limits(env: Env) -> None:
    stage = make(env)
    for n in range(BURST + 1):
        ask(stage, n)
    event = next(r for r in env.records() if r["type"] == "agentgovern.approval.flood.v2")["payload"]
    assert event["key"] == "agent:agent-a"
    assert event["keys"] == ["agent:agent-a", "session:s1"]  # only the narrow buckets trip (REV-4)
    assert (event["burst"], event["per_minute"], event["window_s"]) == (BURST, 10, 30)


def test_one_trip_one_event_however_many_asks_follow(env: Env) -> None:
    stage = make(env)
    for n in range(BURST + 50):
        ask(stage, n)
    assert count(env, "approval.flood.v2") == 1


def test_a_denied_ask_takes_no_token_and_holds_its_state(env: Env) -> None:
    stage = make(env)
    for n in range(BURST + 5):
        ask(stage, n)
    env.advance(10)  # inside the window: refill is frozen
    assert ask(stage, 1_000).kind == "flooded"
    assert states(env)["pending"] == BURST


# ---------------------------------------------------------------- identical asks are no flood


def test_identical_asks_are_one_request_and_never_a_flood(env: Env) -> None:
    stage = make(env)
    got = [stage.raise_request(make_action(), make_ctx(), make_decision()) for _ in range(200)]
    assert len({r.request_id for r in got}) == 1
    assert states(env) == {"pending": 1}
    assert count(env, "approval.flood.v2") == 0
    assert {r.kind for r in got[1:]} == {"pending"}


# ---------------------------------------------------------------- pending requests stay answerable


def test_a_request_raised_before_the_flood_can_still_be_answered_and_used(env: Env) -> None:
    stage = make(env)
    action, ctx = flood_ask(0)
    first = stage.raise_request(action, ctx, make_decision())
    for n in range(1, BURST + 30):
        ask(stage, n)
    assert count(env, "approval.flood.v2") == 1
    approve(env.store, first.request_id)
    retry = stage.raise_request(action, ctx, make_decision())
    assert retry.kind == "consumed"
    assert (retry.decision.outcome, retry.decision.reason_code) == (Outcome.ALLOW, "allow_approved")


def test_a_flood_denied_ask_found_again_is_the_same_denied_request(env: Env) -> None:
    stage = make(env)
    for n in range(BURST + 1):
        ask(stage, n)
    again = ask(stage, BURST)
    assert again.kind == "resolved"
    assert again.decision.reason_code == "flood_throttled"
    assert states(env)["flood_denied"] == 1


# ---------------------------------------------------------------- another source is unaffected


def test_another_agent_session_environment_and_uid_is_not_throttled(env: Env) -> None:
    stage = make(env)
    for n in range(BURST + 10):
        ask(stage, n)
    other = make(env, uid=2000)
    got = ask(other, 5_000, agent="agent-b", session="s2", environment="staging")
    assert got.kind == "raised"
    assert got.decision.reason_code == "human_approval_required"
    assert states(env)["pending"] == BURST + 1


def test_a_trip_of_the_agent_bucket_alone_leaves_other_agents_free(env: Env) -> None:
    """Only the buckets that ran out are held; an ask that needs none of them goes through."""
    stage = make(env, Flood(burst=BURST, per_minute=10, window_s=30))
    for n in range(BURST + 1):
        ask(stage, n, session=f"s{n}", environment=f"e{n}")  # a different session and env each time
    event = next(r for r in env.records() if r["type"] == "agentgovern.approval.flood.v2")["payload"]
    assert event["keys"] == ["agent:agent-a"]
    assert ask(make(env, uid=2000), 9_000, agent="agent-b", session="sx", environment="ex").kind == "raised"


# ---------------------------------------------------------------- J5: a flood does not block another source


@pytest.mark.req("J5", "G30")
def test_one_agent_flooding_never_blocks_another_agent_in_the_same_environment_and_uid(env: Env) -> None:
    """M6-CR-REV-4: only the agent and session buckets trip. The env and uid buckets cap volume."""
    bus = InProcBus(env.clock, lost)
    stage = make(env, bus=bus)
    got = [ask(stage, n) for n in range(200)]
    assert [r.kind for r in got].count("raised") == BURST
    assert [r.kind for r in got].count("flooded") == 200 - BURST
    assert count(env, "approval.flood.v2") == 1
    bulk = [ask(stage, 10_000 + n, agent="agent-b", session="s2") for n in range(20)]  # same env, same uid
    assert [r.kind for r in bulk] == ["raised"] * 20
    env.advance(31)
    assert len(digests(bus)) == 1
    assert count(env, "approval.flood.v2") == 1


def test_the_env_and_uid_caps_default_to_five_times_the_agent_burst_and_rate() -> None:
    cfg = Flood()
    assert (cfg.env_burst, cfg.env_per_minute, cfg.uid_burst, cfg.uid_per_minute) == (100, 50, 100, 50)


def test_an_ask_over_the_env_cap_is_denied_flood_throttled_with_no_trip_and_no_hold(env: Env) -> None:
    stage = make(env, Flood(burst=5, per_minute=10, window_s=30, env_burst=3, env_per_minute=60))
    got = [ask(stage, n, agent=f"a{n}", session=f"s{n}") for n in range(5)]
    assert [r.kind for r in got] == ["raised"] * 3 + ["flooded"] * 2
    assert got[3].decision.reason_code == "flood_throttled"
    assert count(env, "approval.flood.v2") == 0  # a cap is not a trip
    assert env.store.digest_pending() == []
    env.advance(1)  # 60 a minute: one token back, and nothing was held
    assert ask(stage, 9, agent="a9", session="s9").kind == "raised"


def test_an_ask_the_narrow_buckets_deny_spends_nothing_from_env_or_uid(env: Env) -> None:
    stage = make(env, Flood(burst=2, per_minute=10, window_s=30, env_burst=3, env_per_minute=1))
    for n in range(10):  # two admitted, eight denied by the agent bucket
        ask(stage, n)
    got = ask(stage, 50, agent="agent-b", session="s2")
    assert got.kind == "raised"  # one env token was left: only the two admitted asks spent
    assert ask(stage, 51, agent="agent-c", session="s3").kind == "flooded"


def test_an_ask_over_the_uid_cap_is_denied_without_a_trip(env: Env) -> None:
    stage = make(env, Flood(burst=5, per_minute=10, window_s=30, uid_burst=2, uid_per_minute=60))
    got = [ask(stage, n, agent=f"a{n}", session=f"s{n}", environment=f"e{n}") for n in range(3)]
    assert [r.kind for r in got] == ["raised", "raised", "flooded"]
    assert count(env, "approval.flood.v2") == 0


# ---------------------------------------------------------------- the window, the refill


def test_the_trip_holds_for_the_window_then_refills_from_its_end(env: Env) -> None:
    stage = make(env)
    for n in range(BURST + 1):
        ask(stage, n)
    env.advance(29)
    assert ask(stage, 500).kind == "flooded"
    env.advance(7)  # the window ended 6 s ago, and 10 a minute is one token per 6 s
    assert ask(stage, 502).kind == "raised"
    assert ask(stage, 503).kind == "flooded"


def test_a_second_trip_after_the_window_is_a_second_event_and_a_second_digest(env: Env) -> None:
    bus = InProcBus(env.clock, lost)
    stage = make(env, bus=bus)
    for n in range(BURST + 1):
        ask(stage, n)
    env.advance(30 + 6)
    assert ask(stage, 600).kind == "raised"  # the one refilled token
    assert ask(stage, 601).kind == "flooded"  # empty again: a new trip
    assert count(env, "approval.flood.v2") == 2
    env.advance(31)
    assert len(digests(bus)) == 2


def test_the_buckets_refill_to_the_burst_and_no_further(env: Env) -> None:
    stage = make(env, Flood(burst=3, per_minute=60, window_s=30))
    for n in range(3):
        assert ask(stage, n).kind == "raised"
    env.advance(3600)  # an hour: far more than a burst of refill
    for n in range(10, 13):
        assert ask(stage, n).kind == "raised"
    assert ask(stage, 13).kind == "flooded"


def test_a_token_is_integer_units(env: Env) -> None:
    assert UNITS == 60_000_000


# ---------------------------------------------------------------- restart


def test_a_restart_keeps_the_trip_and_the_buckets(env: Env) -> None:
    stage = make(env)
    for n in range(BURST + 3):
        ask(stage, n)
    env = env.reopen()
    stage = make(env)
    assert ask(stage, 700).kind == "flooded"
    assert count(env, "approval.flood.v2") == 1
    env.close()


def test_a_restart_keeps_the_spent_tokens_so_a_flooder_gets_no_new_burst(env: Env) -> None:
    stage = make(env, Flood(burst=3, per_minute=1, window_s=30))
    for n in range(3):
        ask(stage, n)
    env = env.reopen()
    stage = make(env, Flood(burst=3, per_minute=1, window_s=30))
    assert ask(stage, 3).kind == "flooded"
    env.close()


def test_a_restart_queues_the_digest_again_and_it_is_claimed_once(env: Env) -> None:
    stage = make(env, bus=InProcBus(env.clock, lost))
    for n in range(BURST + 4):
        ask(stage, n)
    env = env.reopen()
    bus = InProcBus(env.clock, lost)
    assert republish_digests(env.store, bus, env.clock) == 1
    assert digests(bus) == []  # not due before the window ends
    env.advance(31)
    (job,) = digests(bus)
    trip = env.store.digest_pending()[0]
    assert job.request_id == trip.request_id
    first = claim_digest(env.store, trip.trip_id, window_s=30)
    assert first is not None
    assert claim_digest(env.store, trip.trip_id, window_s=30) is None
    assert republish_digests(env.store, bus, env.clock) == 0
    env.close()


# ---------------------------------------------------------------- the digest


def test_the_digest_has_counts_distinct_actions_and_the_top_pairs_never_content(env: Env) -> None:
    stage = make(env, Flood(burst=2, per_minute=10, window_s=30))
    for n in range(7):
        ask(stage, n)
    trip = env.store.digest_pending()[0]
    got = claim_digest(env.store, trip.trip_id, window_s=30)
    assert got is not None
    assert got.denied == 5
    assert got.distinct == 5
    assert got.top == (("psql db.drop", 5),)
    assert got.keys[0] == "agent:agent-a"
    text = got.text()
    assert "5 asks denied in 30s" in text
    assert "psql db.drop x5" in text
    assert "drop table" not in text


def test_a_flood_with_no_bus_still_denies_and_records_one_event(env: Env) -> None:
    stage = make(env)
    for n in range(BURST + 5):
        ask(stage, n)
    assert states(env) == {"pending": BURST, "flood_denied": 5}
    assert count(env, "approval.flood.v2") == 1


def test_without_a_flood_control_nothing_is_throttled(env: Env) -> None:
    stage = ApprovalIntake(env.store, make_routing())
    for n in range(BURST + 20):
        assert ask(stage, n).kind == "raised"
    assert count(env, "approval.flood.v2") == 0
