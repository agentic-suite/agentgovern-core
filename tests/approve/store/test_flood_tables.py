"""The flood tables and the ``admit`` hook of the store (6.22; design/approve.md §16.2, §16.3, §7.1).

The policy lives in ``approve/flood.py``; here only the storage is checked: the hook runs inside the create
transaction, a denial is stored once as ``flood_denied``, and the bucket and trip rows survive a restart.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pytest

from agentgovern.approve.contract import Request, State
from agentgovern.approve.store import Admission, Bucket, BucketTx, Event, Trip
from tests.approve.store.support import Env, make_request, open_env

pytestmark = pytest.mark.req("AP-43")


@pytest.fixture
def env(tmp_path: Path) -> Iterator[Env]:
    e = open_env(tmp_path)
    yield e
    e.close()


def admit_all(tx: BucketTx, req: Request, request_id: str, now: datetime) -> Admission:
    tx.put_bucket(Bucket("agent:a1", 5, 7))
    return Admission(True)


def deny_all(tx: BucketTx, req: Request, request_id: str, now: datetime) -> Admission:
    trip = Trip("trip_1", ("agent:a1",), request_id, 1, 31_000_000)
    tx.put_bucket(Bucket("agent:a1", 0, 31_000_000, "trip_1", 31_000_000))
    tx.open_trip(trip)
    flood = {"key": "agent:a1", "burst": 20, "per_minute": 10, "window_s": 30, "at": now.isoformat()}
    tx.enqueue(Event("agentgovern.approval.flood.v2", flood, req.ctx.model_dump(mode="json")))
    return Admission(False, trip, opened=True)


def test_an_admitted_ask_is_pending_and_the_bucket_row_is_kept(env: Env) -> None:
    made = env.store.create(make_request(), admit=admit_all)
    assert made.created
    assert made.admission is not None
    assert made.admission.admit
    assert made.record.state is State.PENDING
    assert [r.request_id for r in env.store.list_pending()] == [made.record.request_id]


def test_a_denied_ask_is_stored_once_as_flood_denied_with_its_resolution(env: Env) -> None:
    made = env.store.create(make_request(), admit=deny_all)
    assert made.created
    assert made.record.state is State.FLOOD_DENIED
    assert made.record.resolution is not None
    assert made.record.resolution.reason_code == "flood_throttled"
    assert made.record.decided_at is not None
    assert env.store.list_pending() == []
    stored = env.store.get(made.record.request_id)
    assert stored is not None
    assert stored.state is State.FLOOD_DENIED


def test_a_denied_ask_leaves_no_timers(env: Env) -> None:
    env.store.create(make_request(), admit=deny_all)
    env.advance(3600)
    assert env.store.due(env.store.now()) == []


def test_the_trip_is_stored_in_the_same_commit_and_its_event_is_queued(env: Env) -> None:
    made = env.store.create(make_request(), admit=deny_all)
    trip = env.store.flood_trip("trip_1")
    assert trip is not None
    assert (trip.request_id, trip.keys, trip.denied) == (made.record.request_id, ("agent:a1",), 0)
    env.store.flush_outbox()
    assert env.types().count("agentgovern.approval.flood.v2") == 1


def test_an_identity_hit_never_calls_the_hook(env: Env) -> None:
    first = env.store.create(make_request())
    calls: list[str] = []

    def spy(tx: BucketTx, req: Request, request_id: str, now: datetime) -> Admission:
        calls.append(request_id)
        return Admission(False)

    again = env.store.create(make_request(), admit=spy)
    assert again.created is False
    assert again.admission is None
    assert again.record.request_id == first.record.request_id
    assert calls == []


def test_a_hook_that_raises_stores_nothing(env: Env) -> None:
    def boom(tx: BucketTx, req: Request, request_id: str, now: datetime) -> Admission:
        tx.put_bucket(Bucket("agent:a1", 1, 1))
        raise RuntimeError("the hook failed")

    with pytest.raises(RuntimeError):
        env.store.create(make_request(), admit=boom)
    assert env.store.list_pending() == []
    seen: list[dict[str, Bucket]] = []

    def look(tx: BucketTx, req: Request, request_id: str, now: datetime) -> Admission:
        seen.append(tx.buckets(["agent:a1"]))
        return Admission(True)

    env.store.create(make_request(), admit=look)
    assert seen == [{}]


def test_bucket_rows_round_trip_and_survive_a_restart(env: Env) -> None:
    env.store.create(make_request(), admit=admit_all)
    env = env.reopen()
    seen: list[dict[str, Bucket]] = []

    def look(tx: BucketTx, req: Request, request_id: str, now: datetime) -> Admission:
        seen.append(tx.buckets(["agent:a1", "agent:other"]))
        return Admission(True)

    env.store.create(make_request("two"), admit=look)
    assert seen == [{"agent:a1": Bucket("agent:a1", 5, 7)}]
    env.close()


def test_a_trip_survives_a_restart_and_its_digest_is_claimed_once(env: Env) -> None:
    env.store.create(make_request(), admit=deny_all)
    env = env.reopen()
    assert [t.trip_id for t in env.store.digest_pending()] == ["trip_1"]
    assert env.store.claim_digest("trip_1") is True
    assert env.store.claim_digest("trip_1") is False
    assert env.store.digest_pending() == []
    got = env.store.flood_trip("trip_1")
    assert got is not None
    assert got.digest_claimed
    env.close()


def test_denied_asks_are_counted_with_capped_identities_and_pairs(env: Env) -> None:
    env.store.create(make_request(), admit=deny_all)

    def count(tx: BucketTx, req: Request, request_id: str, now: datetime) -> Admission:
        for n in range(5):
            tx.note_denied("trip_1", f"id{n}", f"Bash shell.run{n % 2}", max_identities=3, max_pairs=1)
        return Admission(True)

    env.store.create(make_request("two"), admit=count)
    got = env.store.flood_trip("trip_1")
    assert got is not None
    assert got.denied == 5
    assert got.identities == ("id0", "id1", "id2")
    assert dict(got.pairs) == {"Bash shell.run0": 3}


def test_an_unknown_trip_is_none(env: Env) -> None:
    assert env.store.flood_trip("trip_nope") is None
    assert env.store.digest_pending() == []
    assert env.store.claim_digest("trip_nope") is False


def test_a_denial_noted_against_an_unknown_trip_changes_nothing(env: Env) -> None:
    def note(tx: BucketTx, req: Request, request_id: str, now: datetime) -> Admission:
        tx.note_denied("trip_unknown", "id0", "Bash shell.run", max_identities=3, max_pairs=1)
        return Admission(True)

    env.store.create(make_request(), admit=note)
    assert env.store.flood_trip("trip_unknown") is None
