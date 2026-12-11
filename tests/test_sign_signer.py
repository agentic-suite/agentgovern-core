"""1.12 Signer: domain-separated signing input, purpose enforced (RE-20, design ledger §11.3)."""

from __future__ import annotations

from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from agentgovern.canonical import canonical_bytes
from agentgovern.clock import FakeClock
from agentgovern.layout import ensure_store
from agentgovern.record.sign import (
    PurposeError,
    Signer,
    create_signer,
    open_signer,
    sign_subject,
    signing_input,
    verify_signature,
)
from agentgovern.record.sign.keys import b64u_decode, generate_key
from agentgovern.record.sign.signer import Ed25519Signer, domain

pytestmark = pytest.mark.req("RE-20")

SUBJECT = {"seq": 7, "head_hash": "sha256:abc", "count": 7, "at": "2026-11-30T00:00:00.000000Z"}


@pytest.fixture
def store(tmp_path: Path) -> Path:
    path = tmp_path / "store"
    ensure_store(path)
    return path


def test_signing_input_is_domain_newline_canonical_bytes() -> None:
    assert domain("ledger") == "agentgovern.sign.ledger.v1"
    assert signing_input("ledger", SUBJECT) == b"agentgovern.sign.ledger.v1\n" + canonical_bytes(SUBJECT)


def test_signing_input_rejects_unknown_purpose() -> None:
    with pytest.raises(PurposeError):
        signing_input("root", SUBJECT)


def test_sign_and_verify_round_trip(store: Path) -> None:
    signer = create_signer(store, "ledger", FakeClock())
    sig = sign_subject(signer, "ledger", SUBJECT)
    assert "=" not in sig
    assert len(b64u_decode(sig)) == 64
    assert verify_signature(signer.record.public_raw(), "ledger", SUBJECT, sig)


def test_signature_matches_documented_input(store: Path) -> None:
    signer = create_signer(store, "ledger", FakeClock())
    sig = sign_subject(signer, "ledger", SUBJECT)
    Ed25519PublicKey.from_public_bytes(signer.record.public_raw()).verify(
        b64u_decode(sig), b"agentgovern.sign.ledger.v1\n" + canonical_bytes(SUBJECT)
    )


def test_changed_subject_or_label_fails(store: Path) -> None:
    signer = create_signer(store, "ledger", FakeClock())
    subject = {**SUBJECT, "attestation": "self"}
    sig = sign_subject(signer, "ledger", subject)
    pub = signer.record.public_raw()
    assert verify_signature(pub, "ledger", subject, sig)
    assert not verify_signature(pub, "ledger", {**subject, "attestation": "keyed"}, sig)
    assert not verify_signature(pub, "ledger", {**subject, "count": 8}, sig)


def test_signature_for_one_purpose_never_verifies_as_another(store: Path) -> None:
    signer = create_signer(store, "ledger", FakeClock())
    sig = sign_subject(signer, "ledger", SUBJECT)
    for other in ("executor", "layer", "webhook", "pack", "attestation", "release", "policy"):
        assert not verify_signature(signer.record.public_raw(), other, SUBJECT, sig)


def test_ledger_key_cannot_sign_for_another_purpose(store: Path) -> None:
    signer = create_signer(store, "ledger", FakeClock())
    with pytest.raises(PurposeError):
        sign_subject(signer, "release", SUBJECT)


def test_ledger_key_cannot_sign_raw_or_foreign_domain_bytes(store: Path) -> None:
    signer = create_signer(store, "ledger", FakeClock())
    with pytest.raises(PurposeError):
        signer.sign(b"anything")
    with pytest.raises(PurposeError):
        signer.sign(signing_input("release", SUBJECT))


def test_verify_never_raises_on_bad_input(store: Path) -> None:
    signer = create_signer(store, "ledger", FakeClock())
    sig = sign_subject(signer, "ledger", SUBJECT)
    pub = signer.record.public_raw()
    assert not verify_signature(pub, "ledger", SUBJECT, "")
    assert not verify_signature(pub, "ledger", SUBJECT, "!!!")
    assert not verify_signature(pub, "ledger", SUBJECT, sig + "=")
    assert not verify_signature(b"short", "ledger", SUBJECT, sig)
    assert not verify_signature(pub, "nope", SUBJECT, sig)
    assert not verify_signature(pub, "ledger", {"f": 1.5}, sig)  # floats are not canonical
    other = create_signer(store, "ledger", FakeClock())
    assert not verify_signature(other.record.public_raw(), "ledger", SUBJECT, sig)


def test_verify_accepts_a_public_key_object(store: Path) -> None:
    signer = create_signer(store, "ledger", FakeClock())
    sig = sign_subject(signer, "ledger", SUBJECT)
    key = Ed25519PublicKey.from_public_bytes(signer.record.public_raw())
    assert verify_signature(key, "ledger", SUBJECT, sig)


def test_signer_satisfies_the_protocol_and_repr_is_safe(store: Path) -> None:
    signer: Signer = create_signer(store, "pack", FakeClock())
    assert signer.alg == "ed25519"
    assert signer.purpose == "pack"
    assert repr(signer) == f"Ed25519Signer(key_id={signer.key_id!r}, purpose='pack')"


def test_open_signer_signs_like_the_created_one(store: Path) -> None:
    created = create_signer(store, "ledger", FakeClock())
    opened = open_signer(store, "ledger")
    assert isinstance(opened, Ed25519Signer)
    sig = sign_subject(opened, "ledger", SUBJECT)
    assert verify_signature(created.record.public_raw(), "ledger", SUBJECT, sig)


def test_signature_is_deterministic_for_one_key(store: Path) -> None:
    signer = create_signer(store, "ledger", FakeClock())
    assert sign_subject(signer, "ledger", SUBJECT) == sign_subject(signer, "ledger", SUBJECT)


def test_signer_built_directly_enforces_its_record_purpose(store: Path) -> None:
    rec = generate_key(store, "executor", FakeClock())
    signer = Ed25519Signer(rec, Ed25519PrivateKey.generate())
    assert signer.purpose == "executor"
    with pytest.raises(PurposeError):
        sign_subject(signer, "ledger", SUBJECT)
