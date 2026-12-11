"""6.5 Claim storage: 128-bit secret, HMAC hash, single use, deadline and channel scope (AP-22; §12.1, Q21).

The wire format, lockout and uniform errors are 6.12; only what the store keeps is tested here.
"""

from __future__ import annotations

import hashlib
import hmac
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from agentgovern.approve.store.sqlite import CLAIMS_KEY_NAME, DB_NAME
from agentgovern.errors import AgentgovernError
from tests.approve.store.support import CHANNEL, Env, make_request, open_env
from tests.approve.store.test_sqlite_store import race

pytestmark = pytest.mark.req("AP-22", "AP-1")


@pytest.fixture
def env(tmp_path: Path) -> Iterator[Env]:
    e = open_env(tmp_path)
    yield e
    e.close()


def request_id(env: Env, **over: str) -> str:
    return env.store.create_or_get_by_identity(make_request(**over)).request_id


def rows(env: Env) -> list[tuple[Any, ...]]:
    con = sqlite3.connect(env.root / "approvals" / DB_NAME)
    try:
        return con.execute("SELECT * FROM claims").fetchall()
    finally:
        con.close()


def test_a_claim_is_128_random_bits_in_memory_with_a_wire_form(env: Env) -> None:
    rid = request_id(env)
    claim = env.store.issue_claim(rid, CHANNEL, 1)
    assert claim.claim_id.startswith("cl_")
    assert len(claim.claim_id) == len("cl_") + 12
    assert len(claim.secret) == 16
    assert claim.wire() == f"{claim.claim_id}.{claim.secret.hex()}"
    assert (claim.request_id, claim.channel, claim.tier) == (rid, CHANNEL, 1)
    record = env.store.read(rid)
    assert record is not None
    assert claim.expires_at == record.expires_at  # deadline-bound: the request's own


def test_two_claims_never_share_an_id_or_a_secret(env: Env) -> None:
    rid = request_id(env)
    claims = [env.store.issue_claim(rid, CHANNEL, 1) for _ in range(20)]
    assert len({c.claim_id for c in claims}) == 20
    assert len({c.secret for c in claims}) == 20


def test_the_secret_is_never_stored_logged_or_in_the_repr(env: Env) -> None:
    rid = request_id(env)
    claim = env.store.issue_claim(rid, CHANNEL, 1)
    secret_hex = claim.secret.hex()
    assert secret_hex not in repr(claim)
    assert secret_hex not in str(claim)
    assert claim.secret not in b"".join(p.read_bytes() for p in env.root.rglob("*") if p.is_file())
    assert secret_hex.encode() not in b"".join(p.read_bytes() for p in env.root.rglob("*") if p.is_file())


def test_the_hash_is_hmac_sha256_under_the_claims_key_q21(env: Env) -> None:
    rid = request_id(env)
    claim = env.store.issue_claim(rid, CHANNEL, 1)
    key = (env.root / "secrets" / CLAIMS_KEY_NAME).read_bytes()
    (row,) = rows(env)
    assert bytes(row[1]) == hmac.new(key, claim.secret, "sha256").digest()
    assert bytes(row[1]) != hashlib.sha256(claim.secret).digest()  # not an unkeyed hash


def test_a_wrong_key_does_not_verify(tmp_path: Path) -> None:
    e = open_env(tmp_path)
    claim = e.store.issue_claim(request_id(e), CHANNEL, 1)
    e.close()
    (e.root / "secrets" / CLAIMS_KEY_NAME).write_bytes(b"x" * 32)  # a replaced key
    e2 = open_env(tmp_path)
    assert e2.store.check_claim(claim.claim_id, claim.secret).status == "mismatch"
    e2.close()


def test_check_claim_is_read_only(env: Env) -> None:
    rid = request_id(env)
    claim = env.store.issue_claim(rid, CHANNEL, 2)
    before = rows(env)
    for _ in range(3):
        got = env.store.check_claim(claim.claim_id, claim.secret)
        assert got.ok
        assert (got.request_id, got.channel, got.tier) == (rid, CHANNEL, 2)
    assert rows(env) == before


def test_check_names_what_is_wrong_with_a_claim(env: Env) -> None:
    claim = env.store.issue_claim(request_id(env), CHANNEL, 1)
    assert env.store.check_claim("cl_000000000000", claim.secret).status == "unknown"
    assert env.store.check_claim(claim.claim_id, b"\x00" * 16).status == "mismatch"
    assert env.store.check_claim(claim.claim_id, b"").status == "mismatch"
    assert env.store.check_claim(claim.claim_id, "text").status == "mismatch"  # type: ignore[arg-type]
    wrong = env.store.check_claim(claim.claim_id, b"\x00" * 16)
    assert (wrong.request_id, wrong.channel, wrong.tier) == (None, None, None)  # no scope for a bad secret


def test_a_claim_is_single_use(env: Env) -> None:
    claim = env.store.issue_claim(request_id(env), CHANNEL, 1)
    assert env.store.consume_claim(claim.claim_id, claim.secret).ok
    again = env.store.consume_claim(claim.claim_id, claim.secret)
    assert again.status == "used"
    assert env.store.check_claim(claim.claim_id, claim.secret).status == "used"


def test_a_claim_is_consumed_once_among_many_threads(env: Env) -> None:
    claim = env.store.issue_claim(request_id(env), CHANNEL, 1)
    got = race(lambda _i: env.store.consume_claim(claim.claim_id, claim.secret).status)
    assert sorted(got) == ["ok"] + ["used"] * 7


def test_a_wrong_secret_consumes_nothing(env: Env) -> None:
    claim = env.store.issue_claim(request_id(env), CHANNEL, 1)
    assert env.store.consume_claim(claim.claim_id, b"\x01" * 16).status == "mismatch"
    assert env.store.consume_claim(claim.claim_id, claim.secret).ok


def test_revoke_by_tier_revokes_only_that_tier_and_only_unused_claims(env: Env) -> None:
    rid = request_id(env)
    one = env.store.issue_claim(rid, CHANNEL, 1)
    used = env.store.issue_claim(rid, CHANNEL, 1)
    two = env.store.issue_claim(rid, CHANNEL, 2)
    env.store.consume_claim(used.claim_id, used.secret)
    assert env.store.revoke_claims(rid, tier=1) == [one.claim_id]
    assert env.store.check_claim(one.claim_id, one.secret).status == "revoked"
    assert env.store.check_claim(used.claim_id, used.secret).status == "used"
    assert env.store.check_claim(two.claim_id, two.secret).ok
    assert env.store.revoke_claims(rid) == [two.claim_id]
    assert env.store.revoke_claims(rid) == []


def test_a_revoked_claim_cannot_be_consumed(env: Env) -> None:
    rid = request_id(env)
    claim = env.store.issue_claim(rid, CHANNEL, 1)
    env.store.revoke_claims(rid)
    assert env.store.consume_claim(claim.claim_id, claim.secret).status == "revoked"


def test_a_claim_is_bound_to_the_deadline_of_its_request(env: Env) -> None:
    claim = env.store.issue_claim(request_id(env), CHANNEL, 1)
    env.advance(299)
    assert env.store.check_claim(claim.claim_id, claim.secret).ok
    env.advance(1)
    assert env.store.check_claim(claim.claim_id, claim.secret).status == "expired"
    assert env.store.consume_claim(claim.claim_id, claim.secret).status == "expired"


def test_a_claim_keeps_its_channel_and_tier_for_the_binding_step(env: Env) -> None:
    rid = request_id(env)
    claim = env.store.issue_claim(rid, "webhook", 3)
    got = env.store.check_claim(claim.claim_id, claim.secret)
    assert (got.channel, got.tier) == ("webhook", 3)


@pytest.mark.parametrize(
    ("channel", "tier"), [("", 1), ("a/b", 1), (CHANNEL, 0), (CHANNEL, -1), (CHANNEL, True)]
)
def test_a_malformed_claim_request_is_refused(env: Env, channel: str, tier: int) -> None:
    rid = request_id(env)
    with pytest.raises(ValueError, match="channel name and a ladder tier"):
        env.store.issue_claim(rid, channel, tier)
    assert rows(env) == []


def test_no_claim_is_issued_for_a_request_that_is_not_pending(env: Env) -> None:
    rid = request_id(env)
    env.store.cas_status(rid, "pending", "denied")
    with pytest.raises(AgentgovernError) as err:
        env.store.issue_claim(rid, CHANNEL, 1)
    assert err.value.reason == "request_not_decisionable"
    with pytest.raises(AgentgovernError):
        env.store.issue_claim("req_ffffffffffffffff", CHANNEL, 1)
    rid2 = request_id(env, identity="late")
    env.advance(301)
    with pytest.raises(AgentgovernError):
        env.store.issue_claim(rid2, CHANNEL, 1)


def test_the_comparison_runs_for_an_unknown_claim_too(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """§12.1: an unknown id is compared against a dummy hash so timing does not say whether it exists."""
    calls: list[tuple[bytes, bytes]] = []
    real = hmac.compare_digest

    def spy(a: bytes, b: bytes) -> bool:
        calls.append((bytes(a), bytes(b)))
        return real(a, b)

    monkeypatch.setattr("agentgovern.approve.store.sqlite.hmac.compare_digest", spy)
    env.store.check_claim("cl_000000000000", b"\x00" * 16)
    claim = env.store.issue_claim(request_id(env), CHANNEL, 1)
    env.store.check_claim(claim.claim_id, claim.secret)
    assert len(calls) == 2


def test_the_claims_key_is_reused_across_opens(tmp_path: Path) -> None:
    e = open_env(tmp_path)
    claim = e.store.issue_claim(request_id(e), CHANNEL, 1)
    e2 = e.reopen()
    assert e2.store.check_claim(claim.claim_id, claim.secret).ok
    e2.close()
