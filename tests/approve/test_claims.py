"""6.12 Claims: wire form, constant-time check, lockout, one outward error, no secret (AP-22; §12.1).

The store keeps the hash and does the comparison (``tests/approve/store/test_claims_storage.py``); this
file tests what stands in front of it: :mod:`agentgovern.approve.claims`.
"""

from __future__ import annotations

import hmac
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from agentgovern.approve.claims import (
    MAX_ATTEMPTS,
    UNIFORM_WHAT,
    Attempts,
    ClaimChecker,
    ParsedClaim,
    parse_wire,
    reissue,
    uniform_refusal,
)
from agentgovern.errors import AgentgovernError
from tests.approve.claims_support import ClaimRig, open_claim_rig

pytestmark = pytest.mark.req("AP-22", "AP-21")

GOOD_ID = "cl_0123456789ab"
GOOD_SECRET = bytes(range(16)).hex()  # a fixed test value, built so it is not a literal


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[ClaimRig]:
    r = open_claim_rig(tmp_path)
    yield r
    r.env.close()


# ---------------------------------------------------------------- the wire form


def test_the_wire_form_is_claim_id_dot_32_hex() -> None:
    parsed = parse_wire(f"{GOOD_ID}.{GOOD_SECRET}")
    assert parsed is not None
    assert parsed.claim_id == GOOD_ID
    assert parsed.secret == bytes.fromhex(GOOD_SECRET)
    assert len(parsed.secret) == 16  # 128 bits


@pytest.mark.parametrize(
    "wire",
    [
        "",
        GOOD_ID,
        f"{GOOD_ID}.",
        f"{GOOD_ID}.{GOOD_SECRET[:-1]}",  # one nibble short
        f"{GOOD_ID}.{GOOD_SECRET}0",  # one nibble long
        f"{GOOD_ID}.{GOOD_SECRET.upper()}",  # upper case is not the wire form
        f"{GOOD_ID}.{GOOD_SECRET}\n",  # no trailing newline
        f"{GOOD_ID} {GOOD_SECRET}",
        f"{GOOD_ID}:{GOOD_SECRET}",
        f"cl_0123456789a.{GOOD_SECRET}0",  # an id of 11 hex
        f"CL_0123456789ab.{GOOD_SECRET}",
        "cl_0123456789ab." + "\u0660" * 32,  # Arabic-Indic digits are not hex
        f"cl_0123456789zz.{GOOD_SECRET}",
        "x" * 100_000,
        None,
        42,
        b"cl_0123456789ab." + GOOD_SECRET.encode(),
        ["cl_0123456789ab", GOOD_SECRET],
    ],
)
def test_anything_else_is_not_a_claim(wire: object) -> None:
    assert parse_wire(wire) is None


def test_a_parsed_claim_never_shows_its_secret() -> None:
    parsed = ParsedClaim(GOOD_ID, bytes.fromhex(GOOD_SECRET))
    for text in (repr(parsed), str(parsed), f"{parsed}", f"{parsed!r}"):
        assert GOOD_SECRET not in text
        assert bytes.fromhex(GOOD_SECRET).hex() not in text
        assert GOOD_ID in text


# ---------------------------------------------------------------- the check (step 2)


def test_a_valid_claim_passes_with_its_scope(rig: ClaimRig) -> None:
    record = rig.request()
    claim = rig.claim(record)
    got = rig.claims.check(claim.wire())
    assert got.ok
    assert got.cause is None
    assert got.scope is not None
    assert (got.scope.request_id, got.scope.channel, got.scope.tier) == (record.request_id, "terminal", 1)
    assert got.claim_id == claim.claim_id


def test_causes_are_logged_with_their_own_code(rig: ClaimRig) -> None:
    record = rig.request()
    used, revoked, fine = (rig.claim(record), rig.claim(record), rig.claim(record))
    rig.store.consume_claim(used.claim_id, used.secret)
    rig.store.revoke_claims(record.request_id, tier=None)  # revokes the unused ones
    again = rig.claim(record)
    wrong = f"{again.claim_id}.{'0' * 32}"
    unknown = f"{GOOD_ID}.{GOOD_SECRET}"
    causes = {
        "used": rig.claims.check(used.wire()).cause,
        "revoked": rig.claims.check(revoked.wire()).cause,
        "revoked 2": rig.claims.check(fine.wire()).cause,
        "wrong secret": rig.claims.check(wrong).cause,
        "unknown id": rig.claims.check(unknown).cause,
        "malformed": rig.claims.check("not a claim").cause,
    }
    assert causes == {
        "used": "used_claim",
        "revoked": "revoked_claim",
        "revoked 2": "revoked_claim",
        "wrong secret": "claim_invalid",
        "unknown id": "claim_invalid",
        "malformed": "claim_invalid",
    }


def test_a_claim_past_its_deadline_still_passes_step_2(rig: ClaimRig) -> None:
    """Step 2 is about the secret: "expired at <time>" is told by step 4 (§12.3)."""
    record = rig.request()
    claim = rig.claim(record)
    rig.env.advance(300)
    assert rig.claims.check(claim.wire()).ok


def test_the_store_is_asked_exactly_once_for_every_input(
    rig: ClaimRig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A malformed claim does the same work as a wrong one (uniform timing, PRD 06 §4)."""
    record = rig.request()
    good = rig.claim(record)
    calls: list[str] = []
    real = rig.store.check_claim

    def spy(claim_id: str, secret: bytes) -> Any:
        calls.append(claim_id)
        return real(claim_id, secret)

    monkeypatch.setattr(rig.store, "check_claim", spy)
    inputs: list[object] = [good.wire(), f"{GOOD_ID}.{GOOD_SECRET}", "garbage", "", None, 7, b"x"]
    for item in inputs:
        rig.claims.check(item)
    assert len(calls) == len(inputs)


def test_the_hash_is_compared_in_constant_time_also_for_an_unknown_id(
    rig: ClaimRig, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = rig.request()
    good = rig.claim(record)
    seen: list[tuple[int, int]] = []
    real = hmac.compare_digest

    def spy(a: Any, b: Any) -> bool:
        seen.append((len(a), len(b)))
        return real(a, b)

    monkeypatch.setattr(hmac, "compare_digest", spy)
    rig.claims.check(good.wire())
    assert seen == [(32, 32)]
    seen.clear()
    rig.claims.check(f"{GOOD_ID}.{GOOD_SECRET}")  # an id that does not exist is compared against a dummy
    assert seen == [(32, 32)]
    seen.clear()
    rig.claims.check("malformed")  # probed with an id that cannot exist
    assert seen == [(32, 32)]


def test_a_store_that_cannot_answer_is_a_failed_check(rig: ClaimRig, monkeypatch: pytest.MonkeyPatch) -> None:
    claim = rig.claim(rig.request())

    def broken(*_a: Any, **_k: Any) -> None:
        raise OSError("disk gone")

    monkeypatch.setattr(rig.store, "check_claim", broken)
    got = rig.claims.check(claim.wire())
    assert not got.ok
    assert got.cause == "approval_store_unavailable"


def test_checking_never_writes(rig: ClaimRig) -> None:
    record = rig.request()
    claim = rig.claim(record)
    before = rig.approval_state()
    for wire in (claim.wire(), f"{claim.claim_id}.{'0' * 32}", "junk", f"{GOOD_ID}.{GOOD_SECRET}"):
        rig.claims.check(wire)
    assert rig.approval_state() == before  # not used_at, not the request row, not the answers


# ---------------------------------------------------------------- the uniform outward error


def test_the_outward_error_is_one_fixed_text() -> None:
    first, second = uniform_refusal(), uniform_refusal()
    assert first.reason == "claim_invalid"
    assert first.message == second.message
    assert UNIFORM_WHAT in first.message
    assert first.code == second.code


# ---------------------------------------------------------------- attempts and lockout (Q18 (b))


def test_five_failures_lock_a_claim_even_for_the_right_secret(rig: ClaimRig) -> None:
    record = rig.request()
    claim = rig.claim(record)
    wrong = f"{claim.claim_id}.{'f' * 32}"
    for n in range(1, MAX_ATTEMPTS + 1):
        assert not rig.claims.check(wrong).ok
        assert rig.claims.attempts.count(claim.claim_id) == n
    assert rig.claims.attempts.locked(claim.claim_id)
    locked = rig.claims.check(claim.wire())  # the right secret, but the claim is locked
    assert not locked.ok
    assert locked.cause == "claim_invalid"  # the same cause and the same outward body as a wrong secret


def test_four_failures_do_not_lock(rig: ClaimRig) -> None:
    claim = rig.claim(rig.request())
    for _ in range(MAX_ATTEMPTS - 1):
        rig.claims.check(f"{claim.claim_id}.{'f' * 32}")
    assert rig.claims.check(claim.wire()).ok


def test_a_lockout_is_per_claim_and_a_reopen_gives_a_fresh_claim(rig: ClaimRig) -> None:
    record = rig.request()
    claim = rig.claim(record)
    other = rig.claim(record)
    for _ in range(MAX_ATTEMPTS):
        rig.claims.check(f"{claim.claim_id}.{'f' * 32}")
    assert rig.claims.check(other.wire()).ok
    fresh = reissue(rig.store, record.request_id, "terminal", 1)  # Q10 (a): the owner opens again
    assert rig.claims.check(fresh.wire()).ok
    assert not rig.claims.check(claim.wire()).ok  # revoked by the re-open as well as locked


def test_the_lockout_lives_in_memory_and_writes_nothing(rig: ClaimRig) -> None:
    claim = rig.claim(rig.request())
    before = rig.approval_state()
    for _ in range(MAX_ATTEMPTS + 2):
        rig.claims.check(f"{claim.claim_id}.{'f' * 32}")
    assert rig.approval_state() == before
    fresh = ClaimChecker(rig.store)  # a restart forgets the count (Q18 (b))
    assert fresh.check(claim.wire()).ok


def test_the_counter_is_bounded() -> None:
    attempts = Attempts(limit=2, table_size=3)
    for n in range(10):
        attempts.fail(f"cl_{n:012x}")
    assert sum(attempts.count(f"cl_{n:012x}") for n in range(10)) == 3  # only the newest three are kept
    with pytest.raises(ValueError, match="positive"):
        Attempts(limit=0)


def test_a_success_clears_the_count() -> None:
    attempts = Attempts()
    attempts.fail(GOOD_ID)
    attempts.fail(GOOD_ID)
    attempts.clear(GOOD_ID)
    assert attempts.count(GOOD_ID) == 0
    assert not attempts.locked(GOOD_ID)


# ---------------------------------------------------------------- reissue (Q10 (a))


def test_reissue_revokes_the_earlier_unused_claim(rig: ClaimRig) -> None:
    record = rig.request()
    first = reissue(rig.store, record.request_id, "terminal", 1)
    second = reissue(rig.store, record.request_id, "terminal", 1)
    assert rig.claims.check(first.wire()).cause == "revoked_claim"
    assert rig.claims.check(second.wire()).ok


def test_reissue_refuses_a_request_that_is_not_pending(rig: ClaimRig) -> None:
    record = rig.request()
    rig.env.advance(300)
    with pytest.raises(AgentgovernError) as err:
        reissue(rig.store, record.request_id, "terminal", 1)
    assert err.value.reason == "request_not_decisionable"


# ---------------------------------------------------------------- the secret canary (I5)


def test_the_secret_is_nowhere_after_a_run_of_failures(rig: ClaimRig) -> None:
    record = rig.request()
    claim = rig.claim(record)
    secret_hex = claim.secret.hex()
    wires = [claim.wire(), f"{claim.claim_id}.{'0' * 32}", f"x{claim.wire()}"]
    errors: list[str] = []
    for wire in wires:
        got = rig.claims.check(wire)
        errors += [repr(got), str(got)]
    errors += [uniform_refusal().message, repr(parse_wire(claim.wire())), str(parse_wire(claim.wire()))]
    assert all(secret_hex not in text for text in errors)
    blob = b"".join(p.read_bytes() for p in rig.env.root.rglob("*") if p.is_file())
    assert secret_hex.encode() not in blob
    assert claim.secret not in blob
