"""6.22 The flood digest is delivered once though its request is terminal (design §16.3, §17.3).

The ask that trips the flood control is stored ``flood_denied``, so the digest job it makes always names a
terminal request. The consumer must still handle it: one ``approval.delivered`` with ``kind = digest`` and the
counts, no claim, and nothing about what an agent wrote.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from agentgovern.approve.bus import TERMINAL_OK_KINDS, Job, consume_once
from agentgovern.approve.bus.inproc import InProcBus
from agentgovern.approve.flood import (
    DELIVERED_TYPE,
    MAX_PAIR_CHARS,
    FloodControl,
    deliver_digest,
    republish_digests,
    trip_of,
)
from agentgovern.approve.intake import ApprovalIntake
from agentgovern.config import Flood
from tests.approve.intake_support import flood_ask, make_routing
from tests.approve.store.support import Env, open_env
from tests.approve.support import make_decision

pytestmark = pytest.mark.req("AP-43", "AP-95")

BURST = 2
WINDOW = 30
FLOOD = Flood(burst=BURST, per_minute=10, window_s=WINDOW)


@pytest.fixture
def env(tmp_path: Path) -> Iterator[Env]:
    e = open_env(tmp_path)
    yield e
    e.close()


def lost(kind: str, request_id: str, cause: str) -> None:
    raise AssertionError(f"a job was lost: {kind} {request_id} {cause}")


def tripped(env: Env, asks: int = 7) -> InProcBus:
    bus = InProcBus(env.clock, lost)
    stage = ApprovalIntake(
        env.store, make_routing(), bus=bus, clock=env.clock, flood=FloodControl(FLOOD, uid_of=lambda: 1000)
    )
    for n in range(asks):
        action, ctx = flood_ask(n)
        stage.raise_request(action, ctx, make_decision())
    env.advance(WINDOW + 1)  # the digest is due when the window ends
    return bus


def drain(env: Env, bus: InProcBus, handler: Any = None, **kw: Any) -> list[Any]:
    def digest_only(job: Job) -> None:
        if job.kind == "digest":
            deliver_digest(env.store, job, window_s=WINDOW)

    state = lambda rid: r.state.value if (r := env.store.read(rid)) is not None else None  # noqa: E731
    return consume_once(
        bus,
        handler or digest_only,
        state_of=state,
        already_delivered=lambda _key: False,
        on_loss=lost,
        **kw,
    )


def delivered(env: Env) -> list[dict[str, Any]]:
    return [r for r in env.records() if r["type"] == DELIVERED_TYPE]


def test_the_digest_job_names_a_request_that_is_flood_denied(env: Env) -> None:
    bus = tripped(env)
    jobs = [j for j in bus.consume() if j.kind == "digest"]
    assert len(jobs) == 1
    stored = env.store.read(jobs[0].request_id)
    assert stored is not None
    assert stored.state.value == "flood_denied"


def test_consume_once_hands_a_digest_to_the_handler_though_its_request_is_terminal(env: Env) -> None:
    bus = tripped(env)
    results = [r for r in drain(env, bus) if r.job.kind == "digest"]
    assert [r.status for r in results] == ["handled"]
    assert len(delivered(env)) == 1


def test_every_other_kind_is_still_a_no_op_for_a_terminal_request(env: Env) -> None:
    assert frozenset({"digest"}) == TERMINAL_OK_KINDS
    bus = tripped(env)
    (digest,) = [j for j in bus.consume() if j.kind == "digest"]
    from agentgovern.approve.bus import new_job  # noqa: PLC0415 - next to its only use

    kinds: tuple[Any, ...] = ("deliver", "warn", "escalate", "expire")
    for kind in kinds:
        bus.publish(new_job(env.clock, kind=kind, request_id=digest.request_id, tier=1, channel="terminal"))
    seen: list[tuple[str, str]] = []
    results = drain(env, bus, lambda job: seen.append((job.kind, job.request_id)))
    by_kind = {r.job.kind: r.status for r in results if r.job.request_id == digest.request_id}
    assert [by_kind[k] for k in kinds] == ["noop"] * 4
    assert by_kind["digest"] == "handled"
    assert [k for k, rid in seen if rid == digest.request_id] == ["digest"]


def test_the_digest_event_has_kind_digest_the_counts_and_no_claim(env: Env) -> None:
    drain(env, tripped(env))
    (event,) = delivered(env)
    payload = event["payload"]
    assert payload["kind"] == "digest"
    assert (payload["denied"], payload["distinct"], payload["window_s"]) == (5, 5, WINDOW)
    assert payload["top"] == [{"pair": "psql db.drop", "count": 5}]
    assert payload["keys"][0] == "agent:agent-a"
    assert payload["trip_id"] == f"trip_{payload['request_id']}"
    assert "claim" not in json.dumps(payload)
    assert "drop table" not in json.dumps(event)  # counts, never what an agent wrote


def test_one_digest_whatever_the_redelivery(env: Env) -> None:
    bus = tripped(env)
    (job,) = [j for j in bus.consume() if j.kind == "digest"]
    assert trip_of(job) == f"trip_{job.request_id}"
    assert deliver_digest(env.store, job, window_s=WINDOW) is True
    assert deliver_digest(env.store, job, window_s=WINDOW) is False
    drain(env, bus)  # the bus still holds the unacked job: it comes back and writes nothing
    assert len(delivered(env)) == 1


def test_a_ledger_that_fails_leaves_the_digest_redeliverable(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M6-CR-REV-6 (AP-43, AP-95): the claim comes after the event, so a failed append loses nothing."""
    bus = tripped(env)
    (job,) = [j for j in bus.consume() if j.kind == "digest"]
    real = env.store.append_event

    def down(_event: Any) -> int:
        raise OSError("ledger down")

    monkeypatch.setattr(env.store, "append_event", down)
    with pytest.raises(OSError, match="ledger down"):
        deliver_digest(env.store, job, window_s=WINDOW)
    assert len(env.store.digest_pending()) == 1  # still unclaimed
    monkeypatch.setattr(env.store, "append_event", real)
    assert deliver_digest(env.store, job, window_s=WINDOW) is True  # the redelivery writes it
    assert deliver_digest(env.store, job, window_s=WINDOW) is False
    assert len(delivered(env)) == 1
    assert env.store.digest_pending() == []


def test_the_pairs_of_a_trip_are_capped_in_length_whatever_the_agent_called_its_tool(env: Env) -> None:
    """M6-CR-REV-6: the pair key is built from an agent-supplied tool name."""
    bus = InProcBus(env.clock, lost)
    stage = ApprovalIntake(
        env.store, make_routing(), bus=bus, clock=env.clock, flood=FloodControl(FLOOD, uid_of=lambda: 1000)
    )
    for n in range(BURST + 3):
        action, ctx = flood_ask(n)
        long_tool = action.model_copy(
            update={"resource": action.resource.model_copy(update={"tool": "t" * 4000})}
        )
        stage.raise_request(long_tool, ctx, make_decision())
    trip = env.store.digest_pending()[0]
    assert trip.pairs
    assert all(len(pair) <= MAX_PAIR_CHARS for pair in trip.pairs)


def test_a_restart_republishes_an_unclaimed_digest_and_it_is_delivered_once(env: Env) -> None:
    tripped(env)
    env = env.reopen()
    bus = InProcBus(env.clock, lost)
    assert republish_digests(env.store, bus, env.clock) == 1
    env.advance(WINDOW + 1)
    drain(env, bus)
    drain(env, bus)
    assert len(delivered(env)) == 1
    assert republish_digests(env.store, InProcBus(env.clock, lost), env.clock) == 0
    env.close()


def test_a_job_that_is_not_a_digest_has_no_trip() -> None:
    from datetime import UTC, datetime  # noqa: PLC0415 - next to its only use

    job = Job("j1", "deliver", "req_00", 1, "terminal", 1, datetime(2026, 1, 1, tzinfo=UTC))
    with pytest.raises(ValueError, match="digest"):
        trip_of(job)
