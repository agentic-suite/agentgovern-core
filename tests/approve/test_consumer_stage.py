"""6.23 The bus consumer of the approval stage, driven as a whole (AP-95, AP-44, AP-43; approve.md §17).

``bus/test_consumer.py`` tests ``consume_once`` with injected callables. Here the real :class:`Consumer` runs
over a real store, ledger and in-process bus, with scripted channels, and each test asserts what ends up in
the ledger and on the bus: the delivery events, their payloads, the retry and failover jobs, and that a
delivery already on record is not sent twice.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import timedelta
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest

from agentgovern.approve.bus import ConsumeResult, Job, new_job
from agentgovern.approve.bus.delivery import RetryPolicy
from agentgovern.approve.bus.inproc import InProcBus
from agentgovern.approve.card import Card
from agentgovern.approve.channels.base import MEMORY_ASSURANCE, Delivery
from agentgovern.approve.channels.terminal import TerminalChannel
from agentgovern.approve.consumer import DELIVERY_FAILED_TYPE, Consumer, default_channels
from agentgovern.approve.flood import DELIVERED_TYPE, FloodControl
from agentgovern.approve.store import Event
from agentgovern.config import ApprovalRouting, Flood, Tier
from tests.approve.intake_support import flood_ask, make_intake, make_routing
from tests.approve.store.support import Env, open_env
from tests.approve.support import make_decision

pytestmark = pytest.mark.req("AP-95", "AP-44", "AP-43")

WINDOW = 30
OUTCOME = bool | Exception


class ScriptedChannel:
    """A channel that does what the test scripted, one step per ``deliver``, then succeeds."""

    assurance = MEMORY_ASSURANCE

    def __init__(self, name: str = "terminal", *script: OUTCOME, can_answer: bool = False) -> None:
        self.name = name
        self.can_answer = can_answer
        self.script = list(script)
        self.cards: list[Card] = []
        self.claims: list[object] = []

    async def deliver(self, card: Card, claim: object) -> Delivery:
        self.cards.append(card)
        self.claims.append(claim)
        step = self.script.pop(0) if self.script else True
        if isinstance(step, Exception):
            raise step
        return Delivery(self.name, step, self.can_answer)


@dataclass
class Rig:
    env: Env
    bus: InProcBus
    routing: ApprovalRouting
    lost: list[tuple[str, str, str]]

    def consumer(self, *channels: ScriptedChannel, **kw: Any) -> Consumer:
        kw.setdefault("window_s", WINDOW)
        return Consumer(
            self.env.store,
            self.bus,
            kw.pop("routing", self.routing),
            self.env.clock,
            on_loss=lambda *a: self.lost.append(a),
            channels={c.name: c for c in channels},
            **kw,
        )

    def ask(self, n: int = 1, **kw: Any) -> str:
        """One request through the real intake: its ``deliver`` job lands on the bus."""
        action, ctx = flood_ask(n, **kw)
        return (
            make_intake(self.env, self.routing, self.bus)
            .raise_request(action, ctx, make_decision())
            .request_id
        )

    def job(self, kind: Any, request_id: str, *, channel: str = "terminal", tier: int = 1) -> Job:
        job = new_job(self.env.clock, kind=kind, request_id=request_id, tier=tier, channel=channel)
        self.bus.publish(job)
        return job

    def events(self, type_: str) -> list[dict[str, Any]]:
        return [r["payload"] for r in self.env.records() if r["type"] == type_]

    def state(self, request_id: str) -> str:
        record = self.env.store.read(request_id)
        assert record is not None
        return record.state.value

    def waiting(self) -> list[Job]:
        return list(self.bus.consume())


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[Rig]:
    env = open_env(tmp_path)
    lost: list[tuple[str, str, str]] = []
    yield Rig(env, InProcBus(env.clock, lambda *a: lost.append(a)), make_routing(), lost)
    env.close()


def two_channels(base: ApprovalRouting) -> ApprovalRouting:
    """Tier 1 of every class lists the terminal, then a second channel; both enabled."""
    tier = Tier(1, 0, "owners", ("alice",), ("terminal", "memory"))
    classes = {name: replace(klass, tiers=(tier,)) for name, klass in base.classes.items()}
    return replace(base, classes=classes, channels=MappingProxyType({"terminal": True, "memory": True}))


def statuses(results: Sequence[ConsumeResult]) -> list[str]:
    return [r.status for r in results]


# ---------------------------------------------------------------- the default channels


def test_the_channels_the_consumer_ships_are_the_terminal_alone() -> None:
    channels = default_channels()
    assert list(channels) == ["terminal"]
    assert isinstance(channels["terminal"], TerminalChannel)


# ---------------------------------------------------------------- deliver (§17.4)


def test_a_delivery_hands_the_channel_a_card_and_no_claim(rig: Rig) -> None:
    rid = rig.ask()
    channel = ScriptedChannel()
    assert statuses(rig.consumer(channel).drain()) == ["handled"]
    assert channel.claims == [None]  # a pull channel: no claim secret passes through the consumer
    (card,) = channel.cards
    assert any(rid in line.value for line in card.all_lines())
    assert rig.waiting() == []


@pytest.mark.parametrize(("can_answer", "wake_up"), [(False, True), (True, False)])
def test_a_channel_that_cannot_answer_is_recorded_as_a_wake_up(
    rig: Rig, can_answer: bool, wake_up: bool
) -> None:
    rid = rig.ask()
    rig.consumer(ScriptedChannel(can_answer=can_answer)).drain()
    (event,) = rig.events(DELIVERED_TYPE)
    assert event == {
        "request_id": rid,
        "kind": "deliver",
        "channel": "terminal",
        "tier": 1,
        "attempt": 1,
        "wake_up": wake_up,
    }


def test_a_failed_attempt_is_retried_after_its_backoff_and_each_attempt_is_an_event(rig: Rig) -> None:
    """AP-44, §17.4: bounded retry, the wait after attempt n being ``backoff_s[n - 1]``."""
    rid = rig.ask()
    consumer = rig.consumer(ScriptedChannel("terminal", False, False))
    assert statuses(consumer.drain()) == ["handled"]
    assert consumer.drain() == []  # the retry is not due yet
    rig.env.advance(1)
    assert statuses(consumer.drain()) == ["handled"]
    assert consumer.drain() == []
    rig.env.advance(5)
    assert statuses(consumer.drain()) == ["handled"]
    failed = rig.events(DELIVERY_FAILED_TYPE)
    assert [(e["attempt"], e["cause"]) for e in failed] == [(1, "channel_failed"), (2, "channel_failed")]
    assert all(e["request_id"] == rid and e["kind"] == "deliver" and "wake_up" not in e for e in failed)
    (done,) = rig.events(DELIVERED_TYPE)
    assert done["attempt"] == 3
    assert rig.waiting() == []
    assert rig.state(rid) == "pending"


def test_a_channel_that_raises_is_a_failed_attempt_named_by_class_only(rig: Rig) -> None:
    rig.ask()
    rig.consumer(ScriptedChannel("terminal", ConnectionError("token=abc123"))).drain()
    (event,) = rig.events(DELIVERY_FAILED_TYPE)
    assert event["cause"] == "ConnectionError"
    assert "abc123" not in str(rig.env.records())


def test_a_delivery_fails_over_to_the_next_channel_of_the_tier(rig: Rig) -> None:
    routing = two_channels(rig.routing)
    rig.routing = routing
    rid = rig.ask()
    first, second = ScriptedChannel("terminal", False), ScriptedChannel("memory")
    consumer = rig.consumer(first, second, policy=RetryPolicy(1, (0,)))
    consumer.drain()  # terminal fails and the one attempt is spent: the failover job is due now
    consumer.drain()
    (failed,) = rig.events(DELIVERY_FAILED_TYPE)
    (done,) = rig.events(DELIVERED_TYPE)
    assert (failed["channel"], failed["attempt"]) == ("terminal", 1)
    assert (done["channel"], done["attempt"], done["request_id"]) == ("memory", 1, rid)
    assert len(first.cards) == len(second.cards) == 1
    assert rig.waiting() == []


def test_when_every_channel_fails_the_request_stays_pending_for_its_deadline(rig: Rig) -> None:
    """AP-44, IN-65: a delivery that gives up leaves the request alone; it still expires at its deadline."""
    rig.routing = two_channels(rig.routing)
    rid = rig.ask()
    consumer = rig.consumer(
        ScriptedChannel("terminal", False), ScriptedChannel("memory", False), policy=RetryPolicy(1, (0,))
    )
    consumer.drain()
    results = consumer.drain()
    assert statuses(results) == ["handled"]  # a gave-up delivery is handled: it is not retried again
    assert [e["channel"] for e in rig.events(DELIVERY_FAILED_TYPE)] == ["terminal", "memory"]
    assert rig.events(DELIVERED_TYPE) == []
    assert rig.waiting() == []
    assert rig.state(rid) == "pending"


def test_a_channel_the_consumer_does_not_have_is_a_failure_not_a_crash(rig: Rig) -> None:
    rig.ask()
    consumer = rig.consumer(policy=RetryPolicy(1, (0,)))  # the routing names the terminal; none is configured
    assert statuses(consumer.drain()) == ["handled"]
    (event,) = rig.events(DELIVERY_FAILED_TYPE)
    assert event["cause"] == "channel_not_configured"
    assert rig.waiting() == []


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(lambda r: replace(r, classes=MappingProxyType({})), id="class-not-routed"),
        pytest.param(
            lambda r: replace(
                r,
                classes=MappingProxyType(
                    {n: replace(k, tiers=(replace(k.tiers[0], number=2),)) for n, k in r.classes.items()}
                ),
            ),
            id="tier-not-routed",
        ),
        pytest.param(lambda r: replace(r, channels=MappingProxyType({"terminal": False})), id="channel-off"),
    ],
)
def test_a_request_whose_tier_no_longer_routes_to_an_enabled_channel_is_reported(
    rig: Rig, mutate: Any
) -> None:
    rid = rig.ask()
    channel = ScriptedChannel()
    consumer = rig.consumer(channel, routing=mutate(rig.routing))
    assert statuses(consumer.drain()) == ["handled"]
    (event,) = rig.events(DELIVERY_FAILED_TYPE)
    assert (event["request_id"], event["cause"]) == (rid, "channel_not_configured")
    assert channel.cards == []  # nothing was sent to a channel the routing does not name
    assert rig.waiting() == []
    assert rig.state(rid) == "pending"


def test_a_job_whose_request_vanishes_between_two_reads_is_left_for_the_next_pass(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """At-least-once (AP-95): the consumer cannot deliver what it cannot read, and does not ack it."""
    rid = rig.ask()
    record = rig.env.store.read(rid)
    consumer = rig.consumer(ScriptedChannel())
    real_read = rig.env.store.read
    monkeypatch.setattr(rig.env.store, "get", lambda _id: record)
    monkeypatch.setattr(rig.env.store, "read", lambda _id: None)
    (result,) = consumer.drain()
    assert (result.status, result.cause) == ("failed", "LookupError")
    assert len(rig.waiting()) == 1
    assert rig.events(DELIVERED_TYPE) == []
    monkeypatch.setattr(rig.env.store, "read", real_read)
    assert statuses(consumer.drain()) == ["handled"]
    assert len(rig.events(DELIVERED_TYPE)) == 1


# ---------------------------------------------------------------- warn: one attempt, never retried


@pytest.mark.parametrize(("can_answer", "wake_up"), [(False, True), (True, False)])
def test_a_warning_is_one_attempt_recorded_with_kind_warn(rig: Rig, can_answer: bool, wake_up: bool) -> None:
    rid = rig.ask()
    channel = ScriptedChannel(can_answer=can_answer)
    consumer = rig.consumer(channel)
    consumer.drain()  # the delivery first
    rig.job("warn", rid)
    assert statuses(consumer.drain()) == ["handled"]
    warn = next(e for e in rig.events(DELIVERED_TYPE) if e["kind"] == "warn")
    assert warn == {
        "request_id": rid,
        "kind": "warn",
        "channel": "terminal",
        "tier": 1,
        "attempt": 1,
        "wake_up": wake_up,
    }
    assert len(channel.cards) == 2
    assert channel.claims == [None, None]


def test_a_failed_warning_is_an_event_and_is_not_retried(rig: Rig) -> None:
    rid = rig.ask()
    consumer = rig.consumer(ScriptedChannel())
    consumer.drain()
    rig.job("warn", rid)
    failing = rig.consumer(ScriptedChannel("terminal", False))
    assert statuses(failing.drain()) == ["handled"]
    (event,) = rig.events(DELIVERY_FAILED_TYPE)
    assert (event["kind"], event["cause"], event["attempt"]) == ("warn", "channel_failed", 1)
    assert rig.waiting() == []  # the deadline matters, not the warning: nothing is queued again


def test_a_warning_on_a_channel_the_consumer_lacks_is_a_failure_event(rig: Rig) -> None:
    rid = rig.ask()
    rig.consumer(ScriptedChannel()).drain()
    rig.job("warn", rid, channel="slack")
    assert statuses(rig.consumer(ScriptedChannel()).drain()) == ["handled"]
    (event,) = rig.events(DELIVERY_FAILED_TYPE)
    assert (event["channel"], event["kind"], event["cause"]) == ("slack", "warn", "channel_not_configured")


# ---------------------------------------------------------------- the kinds that have no handler


@pytest.mark.parametrize("kind", ["escalate", "expire"])
def test_a_job_the_scheduler_acts_on_itself_is_acked_and_writes_nothing(rig: Rig, kind: str) -> None:
    rid = rig.ask()
    consumer = rig.consumer(ScriptedChannel())
    consumer.drain()
    before = len(rig.env.records())
    rig.job(kind, rid)
    assert statuses(consumer.drain()) == ["handled"]
    assert rig.waiting() == []
    assert len(rig.env.records()) == before
    assert rig.state(rid) == "pending"


# ---------------------------------------------------------------- the flood digest (AP-43)


def test_the_flood_digest_is_delivered_once_by_the_consumer_though_its_request_is_terminal(rig: Rig) -> None:
    """AP-43, §16.3: the trip's one notice, handled for a ``flood_denied`` request, never twice."""
    flood = FloodControl(Flood(burst=2, per_minute=10, window_s=WINDOW), uid_of=lambda: 1000)
    intake = make_intake(rig.env, rig.routing, rig.bus, flood=flood)
    for n in range(7):
        action, ctx = flood_ask(n)
        intake.raise_request(action, ctx, make_decision())
    rig.env.advance(WINDOW + 1)
    consumer = rig.consumer(ScriptedChannel())
    consumer.drain()
    consumer.drain()
    events = rig.events(DELIVERED_TYPE)
    assert sorted(e["kind"] for e in events) == ["deliver", "deliver", "digest"]
    (digest,) = [e for e in events if e["kind"] == "digest"]
    assert (digest["denied"], digest["window_s"]) == (5, WINDOW)
    assert rig.waiting() == []


# ---------------------------------------------------------------- idempotency (§17.3, AP-95)


def test_a_job_redelivered_after_a_success_is_not_delivered_again(rig: Rig) -> None:
    rid = rig.ask()
    channel = ScriptedChannel()
    consumer = rig.consumer(channel)
    (first,) = rig.waiting()
    consumer.drain()
    rig.bus.publish(replace(first, job_id="01JREDELIVEREDJOB0000000000"))  # the same key, a new queue entry
    (result,) = consumer.drain()
    assert (result.status, result.cause) == ("noop", "already_delivered")
    assert len(channel.cards) == 1
    assert len(rig.events(DELIVERED_TYPE)) == 1
    assert rig.state(rid) == "pending"


def test_a_restarted_consumer_reads_the_ledger_and_does_not_deliver_again(rig: Rig) -> None:
    rig.ask()
    (first,) = rig.waiting()
    rig.consumer(ScriptedChannel()).drain()
    channel = ScriptedChannel()
    restarted = rig.consumer(channel)  # no memory of what the first one sent
    rig.bus.publish(replace(first, job_id="01JREDELIVEREDJOB0000000000"))
    (result,) = restarted.drain()
    assert (result.status, result.cause) == ("noop", "already_delivered")
    assert channel.cards == []
    assert len(rig.events(DELIVERED_TYPE)) == 1


def test_a_second_request_of_a_session_the_ledger_was_already_read_for_is_still_delivered(rig: Rig) -> None:
    """The ledger is read once per session; a different request of that session is not skipped by it."""
    first, second = rig.ask(1), rig.ask(2)
    channel = ScriptedChannel()
    assert statuses(rig.consumer(channel).drain()) == ["handled", "handled"]
    assert sorted(e["request_id"] for e in rig.events(DELIVERED_TYPE)) == sorted([first, second])
    assert len(channel.cards) == 2


def test_a_delivery_that_was_attempted_but_failed_is_not_taken_for_a_delivery(rig: Rig) -> None:
    rig.ask()
    rig.consumer(ScriptedChannel("terminal", False)).drain()
    rig.env.advance(1)
    restarted = rig.consumer(ScriptedChannel())
    assert statuses(restarted.drain()) == ["handled"]
    assert len(rig.events(DELIVERY_FAILED_TYPE)) == 1
    assert [e["attempt"] for e in rig.events(DELIVERED_TYPE)] == [2]


def test_ledger_events_that_are_not_a_delivery_of_this_shape_do_not_count(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rid = rig.ask()
    (job,) = rig.waiting()
    base = {"request_id": rid, "channel": "terminal"}
    events = [
        Event(DELIVERED_TYPE, {**base, "kind": "deliver", "tier": "1", "attempt": 1}),  # tier is text
        Event(
            DELIVERED_TYPE, {**base, "kind": "deliver", "tier": 1, "attempt": True}
        ),  # a bool is not an int
        Event(
            DELIVERED_TYPE, {**base, "kind": "warn", "tier": 1, "attempt": 1}
        ),  # a warning is not a delivery
        Event(DELIVERED_TYPE, {**base, "kind": "digest"}),
        Event(DELIVERY_FAILED_TYPE, {**base, "kind": "deliver", "tier": 1, "attempt": 1}),  # a failure
    ]
    channel = ScriptedChannel()
    consumer = rig.consumer(channel)
    monkeypatch.setattr(rig.env.store, "export_session", lambda _session: iter(events))
    (result,) = consumer.drain()
    assert (result.job, result.status) == (job, "handled")
    assert len(channel.cards) == 1


def test_a_delivery_event_of_the_right_shape_in_the_ledger_counts(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rid = rig.ask()
    event = Event(
        DELIVERED_TYPE, {"request_id": rid, "channel": "terminal", "kind": "deliver", "tier": 1, "attempt": 1}
    )
    channel = ScriptedChannel()
    consumer = rig.consumer(channel)
    monkeypatch.setattr(rig.env.store, "export_session", lambda _session: iter([event]))
    (result,) = consumer.drain()
    assert (result.status, result.cause) == ("noop", "already_delivered")
    assert channel.cards == []


def test_a_job_for_a_request_the_store_never_had_is_a_loss_not_a_delivery(rig: Rig) -> None:
    rig.job("deliver", "req_" + "0" * 16)
    channel = ScriptedChannel()
    assert statuses(rig.consumer(channel).drain()) == ["lost"]
    assert rig.lost == [("deliver", "req_" + "0" * 16, "request_unknown")]
    assert channel.cards == []


def test_the_stale_tier_of_a_deliver_job_is_a_no_op(rig: Rig) -> None:
    rid = rig.ask()
    rig.job("deliver", rid, tier=2)
    channel = ScriptedChannel()
    results = rig.consumer(channel).drain()
    assert sorted((r.status, r.cause) for r in results if r.job.tier == 2) == [("noop", "stale_tier")]
    assert len(channel.cards) == 1  # only the job of the current tier delivered


def test_a_retry_job_is_due_when_the_first_backoff_has_passed(rig: Rig) -> None:
    rig.ask()
    rig.consumer(ScriptedChannel("terminal", False)).drain()
    assert rig.waiting() == []  # queued, but not due: the backoff is on the job
    rig.env.clock.advance(timedelta(seconds=1))
    (retry,) = rig.waiting()
    assert (retry.kind, retry.attempt, retry.channel) == ("deliver", 2, "terminal")
