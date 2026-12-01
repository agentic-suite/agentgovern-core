"""The ``Signer`` protocol and its Ed25519 implementation (1.12, PRD 20 §3, design ledger §11.3).

Every signature covers ``domain || 0x0A || canonical_bytes(subject)`` with ``domain`` equal to
``agentgovern.sign.<purpose>.v1``. A signer refuses to sign anything that does not start with its
own purpose's domain, so a ``ledger`` key cannot produce a signature that verifies for another
purpose. Signatures are unpadded base64url.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, NoReturn, Protocol

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from agentgovern.canonical import canonical_bytes
from agentgovern.clock import Clock
from agentgovern.record.sign.keys import (
    ALG,
    Alg,
    KeyRecord,
    Purpose,
    PurposeError,
    b64u_decode,
    b64u_encode,
    check_purpose,
    generate_key,
    key_missing,
    list_keys,
    load_private,
    read_record,
)


class Signer(Protocol):
    """One signing identity. Keychain, KMS or hardware signers implement the same protocol (K10)."""

    key_id: str
    purpose: Purpose
    alg: Alg

    def sign(self, data: bytes) -> bytes: ...


#: A key signs its own purpose's domain and, with the new key, the rotation record that replaces it (K4).
ROTATION_DOMAIN = "agentgovern.sign.rotation.v1"


def domain(purpose: str) -> str:
    return f"agentgovern.sign.{check_purpose(purpose)}.v1"


def signing_input(purpose: str, subject: Any) -> bytes:  # noqa: ANN401 - any JSON-like value
    """``domain || 0x0A || canonical_bytes(subject)`` (design §11.3)."""
    return domain(purpose).encode("ascii") + b"\n" + canonical_bytes(subject)


class Ed25519Signer:
    """Holds a private key in memory only; it never prints, copies or pickles it."""

    alg: Alg = ALG

    def __init__(self, record: KeyRecord, private: Ed25519PrivateKey) -> None:
        self.key_id = record.key_id
        self.purpose: Purpose = record.purpose
        self.record = record
        self._private = private
        self._prefixes = (
            domain(record.purpose).encode("ascii") + b"\n",
            ROTATION_DOMAIN.encode("ascii") + b"\n",
        )

    def sign(self, data: bytes) -> bytes:
        if not data.startswith(self._prefixes):
            raise PurposeError(
                f"a {self.purpose} key signs only under {domain(self.purpose)} or the rotation domain"
            )
        return self._private.sign(data)

    def __repr__(self) -> str:
        return f"Ed25519Signer(key_id={self.key_id!r}, purpose={self.purpose!r})"

    def __reduce__(self) -> NoReturn:
        raise TypeError("a signer holds a private key and is never serialized")

    def __copy__(self) -> NoReturn:
        raise TypeError("a signer holds a private key and is never copied")

    def __deepcopy__(self, memo: object) -> NoReturn:
        raise TypeError("a signer holds a private key and is never copied")


def sign_subject(signer: Signer, purpose: str, subject: Any) -> str:  # noqa: ANN401 - JSON-like value
    """Sign ``subject`` for ``purpose``; raises ``PurposeError`` unless it is the signer's own purpose."""
    if check_purpose(purpose) != signer.purpose:
        raise PurposeError(f"a {signer.purpose} key cannot sign for {purpose}")
    return b64u_encode(signer.sign(signing_input(purpose, subject)))


def verify_signature(
    public_key: Ed25519PublicKey | bytes,
    purpose: str,
    subject: Any,  # noqa: ANN401 - any JSON-like value
    signature: str,
) -> bool:
    """True only if ``signature`` is valid for ``purpose`` and ``subject``. Never raises on bad input."""
    try:
        if not isinstance(public_key, Ed25519PublicKey):
            public_key = Ed25519PublicKey.from_public_bytes(public_key)
        public_key.verify(b64u_decode(signature), signing_input(purpose, subject))
    except (InvalidSignature, ValueError, TypeError):
        return False
    return True


def create_signer(store: Path, purpose: str, clock: Clock) -> Ed25519Signer:
    """Generate and store a new key for ``purpose`` and return its signer."""
    record = generate_key(store, purpose, clock)
    return Ed25519Signer(record, load_private(store, record.key_id))


def open_signer(store: Path, purpose: str, key_id: str | None = None) -> Ed25519Signer:
    """Open the signer for ``key_id`` or the newest key of ``purpose``; no key fails closed."""
    checked = check_purpose(purpose)
    if key_id is None:
        found = list_keys(store, checked)
        if not found:
            raise key_missing(
                f"No {checked} signing key exists in the store",
                now="Nothing was signed",
                next_step="Run agentgovern init to create the key, or create one with the library",
            )
        record = found[-1]
    else:
        record = read_record(store, key_id)
        if record.purpose != checked:
            raise PurposeError(f"key {key_id} is a {record.purpose} key, not a {checked} key")
    return Ed25519Signer(record, load_private(store, record.key_id))
