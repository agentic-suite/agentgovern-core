"""Ledger envelope, hash rule and ts text (design/ledger.md §3; WBS 1.1)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest

from agentgovern import canonical
from agentgovern.errors import AgentgovernError
from agentgovern.record.ledger import envelope as env

pytestmark = pytest.mark.req("RE-1")

NOW = datetime(2026, 1, 2, 3, 4, 5, 6, tzinfo=UTC)


def _build(**over: Any) -> env.Envelope:
    args: dict[str, Any] = {
        "seq": 3,
        "ts": NOW,
        "type": "agentgovern.decision.v1",
        "payload": {"a": 1},
        "prev_hash": env.GENESIS_PREV,
        "ctx": {"run_id": "r"},
    }
    args.update(over)
    return env.Envelope.build(**args)


def test_genesis_prev_is_sha256_plus_64_zeros() -> None:
    assert env.GENESIS_PREV == "sha256:" + "0" * 64
    assert env.DIGEST_RE.match(env.GENESIS_PREV)


def test_ts_text_is_fixed_six_digit_utc() -> None:
    assert env.ts_text(NOW) == "2026-01-02T03:04:05.000006Z"
    assert env.ts_text(NOW.replace(microsecond=0)) == "2026-01-02T03:04:05.000000Z"
    assert env.TS_RE.match(env.ts_text(NOW))


def test_ts_text_converts_other_zones_to_utc() -> None:
    zone = timezone(timedelta(hours=2))
    assert env.ts_text(datetime(2026, 1, 2, 5, 4, 5, tzinfo=zone)) == "2026-01-02T03:04:05.000000Z"


def test_ts_text_refuses_naive() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        env.ts_text(datetime(2026, 1, 1))


def test_payload_digest_is_canonical_digest() -> None:
    assert env.payload_digest({"b": 1, "a": 2}) == canonical.digest({"a": 2, "b": 1})


def test_hash_covers_exactly_six_fields() -> None:
    rec = _build()
    expected = canonical.digest(
        {
            "seq": 3,
            "ts": rec.ts,
            "type": rec.type,
            "ctx": {"run_id": "r"},
            "payload_digest": rec.payload_digest,
            "prev_hash": rec.prev_hash,
        }
    )
    assert rec.hash == expected
    assert env.hash_of_record(rec.to_dict()) == expected


def test_hash_ignores_payload_and_tombstone() -> None:
    rec = _build().to_dict()
    rec["payload"] = None
    rec["tombstone"] = {"reason": "x", "at": "t", "hold_checked": True}
    assert env.hash_of_record(rec) == _build().hash


@pytest.mark.parametrize("field", ["seq", "ts", "type", "ctx", "payload_digest", "prev_hash"])
def test_changing_a_covered_field_changes_the_hash(field: str) -> None:
    rec = _build().to_dict()
    other = dict(rec)
    other[field] = {"seq": 4, "ts": "x", "type": "y", "ctx": None}.get(field, "sha256:" + "1" * 64)
    assert env.hash_of_record(other) != rec["hash"]


def test_build_accepts_ts_text_and_null_ctx() -> None:
    rec = _build(ts="2026-01-01T00:00:00.000000Z", ctx=None)
    assert rec.ts == "2026-01-01T00:00:00.000000Z"
    assert rec.ctx is None
    assert rec.tombstone is None


def test_line_is_canonical_bytes_plus_newline() -> None:
    rec = _build()
    line = rec.to_line()
    assert line.endswith(b"\n")
    assert line[:-1] == canonical.canonical_bytes(rec.to_dict())
    assert set(rec.to_dict()) == set(env.REQUIRED_FIELDS)


def test_floats_in_payload_are_refused() -> None:
    with pytest.raises(canonical.FloatNotAllowedError):
        _build(payload={"x": 1.5})


def test_record_ceiling() -> None:
    env.check_size(b"x" * 400, 100)
    with pytest.raises(AgentgovernError) as err:
        env.check_size(b"x" * 401, 100)
    assert err.value.reason == "record_too_large"
    assert int(err.value.code) == 4
