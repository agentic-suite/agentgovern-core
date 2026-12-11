"""The Job model of the job bus (AP-95, design/approve.md §17.1).

A job is ``{job_id, kind, request_id, tier, channel, attempt, not_before}``. It carries no card text and
no claim secret, so a job file can never leak either.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest

from agentgovern.approve.bus import JOB_KINDS, Job, JobFormatError, new_job
from agentgovern.clock import FakeClock

pytestmark = pytest.mark.req("AP-95")

NB = datetime(2026, 1, 1, tzinfo=UTC)


def _job(**over: Any) -> Job:
    fields: dict[str, Any] = {
        "job_id": "01JABC",
        "kind": "deliver",
        "request_id": "req_01",
        "tier": 0,
        "channel": "terminal",
        "attempt": 1,
        "not_before": NB,
    }
    fields.update(over)
    return Job(**fields)


def test_kinds_are_the_five_of_the_design() -> None:
    assert JOB_KINDS == ("deliver", "warn", "escalate", "digest", "expire")


def test_round_trip_through_bytes() -> None:
    job = _job()
    assert Job.from_bytes(job.to_bytes()) == job


def test_serialised_form_has_exactly_the_seven_fields() -> None:
    raw = json.loads(_job().to_bytes())
    assert sorted(raw) == ["attempt", "channel", "job_id", "kind", "not_before", "request_id", "tier"]


def test_key_is_the_idempotency_key_of_17_3() -> None:
    assert _job(tier=2, attempt=3).key == ("req_01", "deliver", 2, "terminal", 3)


@pytest.mark.parametrize("extra", ["card_text", "claim_secret", "secret", "title"])
def test_a_job_file_with_any_extra_field_is_refused(extra: str) -> None:
    raw = json.loads(_job().to_bytes())
    raw[extra] = "x"
    with pytest.raises(JobFormatError):
        Job.from_bytes(json.dumps(raw).encode())


@pytest.mark.parametrize(
    "over",
    [
        {"kind": "renotify"},
        {"job_id": "a/b"},
        {"job_id": ""},
        {"request_id": "../x"},
        {"request_id": "a.b"},
        {"channel": "a b"},
        {"tier": -1},
        {"tier": True},
        {"attempt": 0},
        {"attempt": 1.5},
        {"not_before": datetime(2026, 1, 1)},
    ],
)
def test_invalid_fields_are_refused(over: dict[str, Any]) -> None:
    with pytest.raises(JobFormatError):
        _job(**over)


def test_a_channel_may_be_empty_for_a_job_that_is_not_channel_specific() -> None:
    assert _job(kind="expire", channel="").channel == ""


@pytest.mark.parametrize("data", [b"", b"not json", b"[]", b"null", b'{"job_id": 1}', b"\xff\xfe"])
def test_garbage_is_refused_with_a_job_format_error(data: bytes) -> None:
    with pytest.raises(JobFormatError):
        Job.from_bytes(data)


def test_not_before_is_stored_in_utc_and_read_back_aware() -> None:
    zone = timezone(timedelta(hours=5))
    job = _job(not_before=datetime(2026, 1, 1, 5, tzinfo=zone))
    back = Job.from_bytes(job.to_bytes())
    assert back.not_before == NB
    assert back.not_before.utcoffset() == timedelta(0)


def test_new_job_takes_its_id_and_default_time_from_the_clock() -> None:
    clock = FakeClock(NB)
    a = new_job(clock, kind="deliver", request_id="req_01", tier=0, channel="terminal")
    b = new_job(clock, kind="deliver", request_id="req_01", tier=0, channel="terminal")
    assert a.job_id != b.job_id
    assert a.attempt == 1
    assert a.not_before == NB
    later = new_job(
        clock,
        kind="warn",
        request_id="req_01",
        tier=0,
        channel="",
        not_before=NB + timedelta(seconds=9),
    )
    assert later.not_before == NB + timedelta(seconds=9)
