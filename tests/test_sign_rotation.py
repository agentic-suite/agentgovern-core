"""1.14 Key rotation records (RE-22, PRD 20 K4; design ledger §11.5)."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from agentgovern.clock import FakeClock
from agentgovern.errors import AgentgovernError
from agentgovern.layout import ensure_dir, ensure_store
from agentgovern.record.events import registry
from agentgovern.record.ledger.envelope import GENESIS_TYPE
from agentgovern.record.ledger.writer import Ledger
from agentgovern.record.sign import PurposeError, create_signer, sign_subject
from agentgovern.record.sign.checkpoints import ledger_checkpoint_signer
from agentgovern.record.sign.keys import b64u_decode, b64u_encode, key_id_of, list_keys
from agentgovern.record.sign.rotation import (
    ROTATION_DOMAIN,
    SupersededTrust,
    rotate_key,
    rotation_signing_input,
    superseded_at,
    verify_rotation,
    verify_rotation_chain,
)
from agentgovern.record.sign.trust import TrustStore, parse_trust, resolve_public_key
from tests.checkpoint_support import open_ledger

pytestmark = pytest.mark.req("RE-22")

START = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)
EVENT = "agentgovern.key.rotated.v1"
NOT_BEFORE = "2026-01-01T00:00:00.000000Z"


@pytest.fixture
def store(tmp_path: Path) -> Path:
    path = tmp_path / "store"
    ensure_store(path)
    return path


def ledger_of(store: Path) -> Ledger:
    return open_ledger(ensure_dir(store, "ledger"), "jsonl", every=50)


def stamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _entry(key_id: str, **fields: str) -> str:
    base = {"key_id": key_id, "purpose": "ledger", "signer": "bot", "not_before": NOT_BEFORE}
    return "[[key]]\n" + "\n".join(f'{k} = "{v}"' for k, v in {**base, **fields}.items()) + "\n"


def trust_for(*key_ids: str, extra: str = "") -> TrustStore:
    return TrustStore(parse_trust("".join(_entry(k) for k in key_ids) + extra, "repo"))


def rotate_n(store: Path, times: int) -> tuple[Any, list[dict[str, Any]], FakeClock]:
    """A first key rotated ``times`` times on a real ledger; returns that key and the payloads."""
    clock = FakeClock(START)
    first = create_signer(store, "ledger", clock)
    payloads: list[dict[str, Any]] = []
    with ledger_of(store) as ledger:
        ledger.append(GENESIS_TYPE, {"format": 1})
        for _ in range(times):
            clock.advance(60)
            payloads.append(dict(rotate_key(store, ledger, clock).payload))
    return first, payloads, clock


def rotated(store: Path) -> tuple[dict[str, Any], str, str]:
    """One rotation: the ledger payload, the old key id and the new key id."""
    first, payloads, _ = rotate_n(store, 1)
    return payloads[0], first.key_id, payloads[0]["new_key_id"]


def old_public(store: Path, payload: dict[str, Any]) -> bytes:
    pub = resolve_public_key(store, payload["old_key_id"])
    assert pub is not None
    return pub


# ---------------------------------------------------------------------------------- making one


def test_rotation_appends_one_key_rotated_record_with_the_design_fields(store: Path) -> None:
    clock = FakeClock(START)
    old = create_signer(store, "ledger", clock)
    clock.advance(60)
    with ledger_of(store) as ledger:
        ledger.append(GENESIS_TYPE, {"format": 1})
        rot = rotate_key(store, ledger, clock)
        assert ledger.tip is not None
        assert ledger.tip.seq == 1
    assert rot.event.type == EVENT
    assert rot.event.ctx is None
    assert dict(rot.event.payload or {}) == rot.payload
    p = rot.payload
    assert set(p) == {
        "purpose", "old_key_id", "new_key_id", "new_public_key", "alg", "rotated_at", "sig_old", "sig_new",
    }  # fmt: skip
    assert (p["purpose"], p["alg"], p["old_key_id"]) == ("ledger", "ed25519", old.key_id)
    assert p["rotated_at"] == stamp(START + timedelta(seconds=60))
    assert key_id_of(b64u_decode(p["new_public_key"])) == p["new_key_id"] != p["old_key_id"]


def test_the_payload_is_valid_against_the_registered_schema(store: Path) -> None:
    payload, _, _ = rotated(store)
    registry.default_registry().validate_payload(EVENT, payload)


def test_both_keys_are_published_and_nothing_old_is_deleted(store: Path) -> None:
    clock = FakeClock(START)
    old = create_signer(store, "ledger", clock)
    pem = store / "secrets" / f"key-{old.key_id}.pem"
    before = pem.read_bytes()
    clock.advance(60)
    with ledger_of(store) as ledger:
        ledger.append(GENESIS_TYPE, {"format": 1})
        rot = rotate_key(store, ledger, clock)
    assert pem.read_bytes() == before
    assert {r.key_id for r in list_keys(store, "ledger")} == {old.key_id, rot.new_signer.key_id}
    assert (store / "keys" / "published" / f"{old.key_id}.pub").exists()
    assert (store / "keys" / "published" / f"{rot.new_signer.key_id}.pub").exists()
    assert resolve_public_key(store, old.key_id) == old.record.public_raw()


def test_after_rotation_checkpoints_are_signed_by_the_new_key(store: Path) -> None:
    _, old_id, new_id = rotated(store)
    signer = ledger_checkpoint_signer(store)
    assert signer is not None
    assert signer.signer.key_id == new_id != old_id


def test_the_old_key_is_named_explicitly_when_there_are_several(store: Path) -> None:
    clock = FakeClock(START)
    first = create_signer(store, "ledger", clock)
    clock.advance(1)
    create_signer(store, "ledger", clock)
    clock.advance(1)
    with ledger_of(store) as ledger:
        ledger.append(GENESIS_TYPE, {"format": 1})
        rot = rotate_key(store, ledger, clock, old_key_id=first.key_id)
    assert rot.payload["old_key_id"] == first.key_id


def test_rotation_with_no_key_to_rotate_fails_closed(store: Path) -> None:
    with ledger_of(store) as ledger:
        ledger.append(GENESIS_TYPE, {"format": 1})
        with pytest.raises(AgentgovernError) as err:
            rotate_key(store, ledger, FakeClock(START))
        assert err.value.reason == "signing_key_missing"
        assert ledger.tip is not None
        assert ledger.tip.seq == 0  # nothing was appended
    assert list_keys(store) == []  # and no stray key was made


def test_a_key_of_another_purpose_cannot_be_rotated_as_a_ledger_key(store: Path) -> None:
    other = create_signer(store, "release", FakeClock(START))
    with (
        ledger_of(store) as ledger,
        pytest.raises(PurposeError),
    ):
        rotate_key(store, ledger, FakeClock(START), old_key_id=other.key_id)
    assert [r.key_id for r in list_keys(store)] == [other.key_id]


# ------------------------------------------------------------------------------- verifying one


def test_a_rotation_verifies_only_with_both_signatures(store: Path) -> None:
    payload, old_id, _ = rotated(store)
    pub = old_public(store, payload)
    ok = verify_rotation(payload, pub, trust_for(old_id))
    assert (ok.label, ok.display) == ("keyed", "verified (keyed)")
    for field in ("sig_old", "sig_new"):
        broken = {**payload, field: b64u_encode(b"\x00" * 64)}
        result = verify_rotation(broken, pub, trust_for(old_id))
        assert result.label == "bad_signature", field
        assert result.failing
        stripped = {k: v for k, v in payload.items() if k != field}
        assert verify_rotation(stripped, pub, trust_for(old_id)).label == "bad_signature"


def test_each_signature_is_checked_with_the_right_key(store: Path) -> None:
    payload, old_id, _ = rotated(store)
    pub = old_public(store, payload)
    swapped = {**payload, "sig_old": payload["sig_new"], "sig_new": payload["sig_old"]}
    assert verify_rotation(swapped, pub, trust_for(old_id)).label == "bad_signature"
    same = {**payload, "sig_new": payload["sig_old"]}
    assert verify_rotation(same, pub, trust_for(old_id)).label == "bad_signature"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("purpose", "release"),
        ("rotated_at", "2030-01-01T00:00:00.000000Z"),
        ("old_key_id", "e" * 64),
    ],
)
def test_changing_any_signed_field_breaks_the_rotation(store: Path, field: str, value: str) -> None:
    payload, _, _ = rotated(store)
    result = verify_rotation({**payload, field: value}, old_public(store, payload), None)
    assert result.label == "bad_signature"


def test_a_substituted_new_key_is_invalid(store: Path) -> None:
    payload, old_id, _ = rotated(store)
    pub = old_public(store, payload)
    thief = create_signer(store, "ledger", FakeClock(START.replace(year=2027)))
    forged = {**payload, "new_public_key": thief.record.public_key, "new_key_id": thief.key_id}
    assert verify_rotation(forged, pub, trust_for(old_id)).label == "bad_signature"
    mismatch = {**payload, "new_key_id": thief.key_id}  # the id does not match the key
    assert verify_rotation(mismatch, pub, trust_for(old_id)).label == "bad_signature"


def test_a_signature_made_for_checkpoints_is_not_a_rotation_signature(store: Path) -> None:
    """Domain separation: the ledger domain cannot stand in for the rotation domain."""
    old = create_signer(store, "ledger", FakeClock(START))
    new = create_signer(store, "ledger", FakeClock(START.replace(hour=13)))
    subject = {
        "purpose": "ledger", "old_key_id": old.key_id, "new_key_id": new.key_id,
        "new_public_key": new.record.public_key, "alg": "ed25519", "rotated_at": stamp(START),
    }  # fmt: skip
    payload = {
        **subject,
        "sig_old": sign_subject(old, "ledger", subject),
        "sig_new": sign_subject(new, "ledger", subject),
    }
    assert verify_rotation(payload, old.record.public_raw(), None).label == "bad_signature"
    assert ROTATION_DOMAIN == "agentgovern.sign.rotation.v1"
    assert rotation_signing_input(subject).startswith(b"agentgovern.sign.rotation.v1\n")


def test_without_the_old_public_key_the_result_is_key_unavailable(store: Path) -> None:
    payload, old_id, _ = rotated(store)
    result = verify_rotation(payload, None, trust_for(old_id))
    assert (result.label, result.display) == ("key_unavailable", "key unavailable")


def test_the_old_key_must_be_trusted_at_rotated_at(store: Path) -> None:
    payload, old_id, _ = rotated(store)
    pub = old_public(store, payload)
    assert verify_rotation(payload, pub, TrustStore()).label == "untrusted_key"
    late = TrustStore(parse_trust(_entry(old_id, not_before="2027-01-01T00:00:00.000000Z"), "repo"))
    assert verify_rotation(payload, pub, late).label == "untrusted_key"
    revoked = TrustStore(parse_trust(_entry(old_id, revoked_at="2026-11-30T00:00:00.000000Z"), "repo"))
    assert verify_rotation(payload, pub, revoked).label == "untrusted_key"


def test_with_no_trust_store_a_valid_rotation_is_integrity_only(store: Path) -> None:
    payload, _, _ = rotated(store)
    result = verify_rotation(payload, old_public(store, payload), None)
    assert (result.label, result.display) == ("self", "integrity only (self-attested)")
    assert not result.failing


@pytest.mark.parametrize(
    "mutate",
    [
        lambda p: {**p, "alg": "rsa"},
        lambda p: {**p, "new_public_key": "!!!"},
        lambda p: {**p, "new_public_key": b64u_encode(b"short")},
        lambda p: {**p, "new_key_id": p["old_key_id"]},
        lambda p: {**p, "purpose": "nonsense"},
        lambda p: {**p, "rotated_at": "yesterday"},
        lambda p: {**p, "sig_old": 7},
        lambda p: {**p, "sig_new": "***"},
        lambda p: {k: v for k, v in p.items() if k != "rotated_at"},
        lambda p: {k: v for k, v in p.items() if k != "new_public_key"},
    ],
)
def test_a_malformed_rotation_is_invalid_and_never_raises(
    store: Path, mutate: Callable[[dict[str, Any]], dict[str, Any]]
) -> None:
    payload, old_id, _ = rotated(store)
    result = verify_rotation(mutate(payload), old_public(store, payload), trust_for(old_id))
    assert result.label == "bad_signature"


def test_the_old_public_key_must_be_the_key_the_record_names(store: Path) -> None:
    payload, _, _ = rotated(store)
    stranger = create_signer(store, "ledger", FakeClock(START.replace(year=2028)))
    assert verify_rotation(payload, stranger.record.public_raw(), None).label == "bad_signature"
    assert verify_rotation(payload, b"short", None).label == "bad_signature"


# ------------------------------------------------------------------- epochs and the rotation chain


def test_the_old_key_is_accepted_only_for_checkpoints_before_rotated_at(store: Path) -> None:
    payload, old_id, new_id = rotated(store)
    at = payload["rotated_at"]
    assert superseded_at([payload]) == {old_id: at}
    trust = SupersededTrust(trust_for(old_id, new_id), superseded_at([payload]))
    assert trust.accepts(old_id, "ledger", "2026-11-30T12:00:00.000000Z")
    assert not trust.accepts(old_id, "ledger", at)
    assert not trust.accepts(old_id, "ledger", "2027-01-01T00:00:00.000000Z")
    assert trust.accepts(new_id, "ledger", "2027-01-01T00:00:00.000000Z")
    assert not trust.accepts(old_id, "ledger", "garbage")


def test_superseded_at_ignores_a_record_it_cannot_read() -> None:
    assert superseded_at([{"old_key_id": 3}, {"rotated_at": "x"}, {}]) == {}


def test_a_verifier_with_only_the_first_key_walks_the_rotation_records(store: Path) -> None:
    first, payloads, _ = rotate_n(store, 2)
    chain = verify_rotation_chain(payloads, first.key_id, first.record.public_raw())
    assert chain.ok
    assert chain.current_key_id == payloads[-1]["new_key_id"]
    assert set(chain.keys) == {first.key_id, payloads[0]["new_key_id"], payloads[1]["new_key_id"]}
    assert chain.keys[payloads[1]["new_key_id"]] == b64u_decode(payloads[1]["new_public_key"])


def test_a_rotation_chain_with_a_hole_or_a_forged_link_is_not_ok(store: Path) -> None:
    first, payloads, _ = rotate_n(store, 2)
    root = first.record.public_raw()
    assert not verify_rotation_chain(payloads[1:], first.key_id, root).ok  # the first link is missing
    forged = [{**payloads[0], "sig_new": b64u_encode(b"\x00" * 64)}, payloads[1]]
    assert not verify_rotation_chain(forged, first.key_id, root).ok
    empty = verify_rotation_chain([], first.key_id, root)
    assert empty.ok  # nothing rotated: only the root
    assert empty.current_key_id == first.key_id


def test_a_rotation_chain_with_the_wrong_root_key_is_not_ok(store: Path) -> None:
    first, payloads, _ = rotate_n(store, 1)
    assert not verify_rotation_chain(payloads, first.key_id, b"\x00" * 32).ok


def test_the_event_is_plain_json_on_the_ledger_and_holds_no_private_key(store: Path) -> None:
    payload, _, _ = rotated(store)
    line = next(
        ln for p in (store / "ledger").glob("seg-*.jsonl") for ln in p.read_text().splitlines() if EVENT in ln
    )
    assert json.loads(line)["payload"] == payload
    assert "PRIVATE" not in line
