"""Key rotation records (1.14, PRD 20 K4; design ledger §11.5).

A rotation record is a ledger event ``agentgovern.key.rotated.v1`` (``ctx: null``)::

    {purpose, old_key_id, new_key_id, new_public_key, alg, rotated_at, sig_old, sig_new}

Both signatures cover ``canonical_bytes({purpose, old_key_id, new_key_id, new_public_key, alg,
rotated_at})`` under the domain ``agentgovern.sign.rotation.v1``, one made by the old key and one by the
new key, so the new key is introduced by the old one and has itself accepted the role. Verification needs
**both** to be valid. Rotation is a library call (Q22): there is no ``key`` command in 0.1.0.

What rotation does and does not do
----------------------------------
* It creates the new key (never overwriting a key file), publishes both public keys to
  ``keys/published/`` (K8) and appends the record. Nothing is deleted.
* After it, ``ledger_checkpoint_signer`` picks the new key (the newest ``ledger`` key); the caller
  reopens the ledger, or builds a ``LedgerCheckpointSigner`` from ``Rotation.new_signer``.
* It does not edit a trust file: ``trust.toml`` is the owner's file. To make the new key ``keyed``, list
  it there. ``SupersededTrust`` makes the old key stop being accepted for artifacts at or after
  ``rotated_at`` whatever its window says.
* The new key carries a ``.pending`` marker until its record is appended. A pending key neither signs nor
  counts as the key to retire, so after a failed append the old key goes on signing and a rerun retires the
  old key into that same pending key. Key files are never removed by this code.
* A crash between the append and the removal of the marker makes the rerun append the same link again;
  ``verify_rotation_chain`` accepts an exact repeat of the last link. Until the rerun the old key signs.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from agentgovern.canonical import canonical_bytes
from agentgovern.clock import Clock
from agentgovern.layout import is_safe_identifier
from agentgovern.record.sign.checkpoints import SignatureResult, TrustCheck
from agentgovern.record.sign.keys import (
    ALG,
    PURPOSES,
    PurposeError,
    b64u_decode,
    b64u_encode,
    check_purpose,
    clear_pending,
    generate_key,
    is_pending,
    key_id_of,
    key_missing,
    scan_keys,
)
from agentgovern.record.sign.signer import ROTATION_DOMAIN, Ed25519Signer, open_signer
from agentgovern.record.sign.trust import parse_time, publish_key

if TYPE_CHECKING:
    from agentgovern.record.ledger.envelope import Envelope
    from agentgovern.record.ledger.writer import Ledger

__all__ = [
    "EVENT_TYPE",
    "ROTATION_DOMAIN",
    "Rotation",
    "RotationChain",
    "SupersededTrust",
    "build_rotation_payload",
    "rotate_key",
    "rotation_signing_input",
    "superseded_at",
    "verify_rotation",
    "verify_rotation_chain",
]

EVENT_TYPE: Final = "agentgovern.key.rotated.v1"
_SUBJECT_FIELDS: Final = ("purpose", "old_key_id", "new_key_id", "new_public_key", "alg", "rotated_at")
_TS_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"


def rotation_signing_input(subject: Mapping[str, Any]) -> bytes:
    """``agentgovern.sign.rotation.v1 || 0x0A || canonical_bytes(subject)`` (design §11.5)."""
    return ROTATION_DOMAIN.encode("ascii") + b"\n" + canonical_bytes(subject)


# --------------------------------------------------------------------------------------- making one


@dataclass(frozen=True)
class Rotation:
    """What ``rotate_key`` did: the payload as appended, the stored record and the new key's signer."""

    payload: Mapping[str, Any]
    event: Envelope
    new_signer: Ed25519Signer

    def __repr__(self) -> str:
        return f"Rotation(old={self.payload['old_key_id']!r}, new={self.payload['new_key_id']!r})"


def build_rotation_payload(old: Ed25519Signer, new: Ed25519Signer, rotated_at: str) -> dict[str, str]:
    """The rotation record both keys sign: ``old`` retires itself in favour of ``new`` at ``rotated_at``.

    Pure signing, no file or ledger: used by ``rotate_key`` and by the conformance-vector generator.
    """
    if old.purpose != new.purpose:
        raise PurposeError(f"a {old.purpose} key cannot be rotated into a {new.purpose} key")
    subject = {
        "purpose": old.purpose,
        "old_key_id": old.key_id,
        "new_key_id": new.key_id,
        "new_public_key": new.record.public_key,
        "alg": ALG,
        "rotated_at": rotated_at,
    }
    data = rotation_signing_input(subject)
    return {**subject, "sig_old": b64u_encode(old.sign(data)), "sig_new": b64u_encode(new.sign(data))}


def _unused_key(store: Path, purpose: str, clock: Clock) -> Ed25519Signer:
    """The pending key an earlier, unfinished rotation left, else a new pending one."""
    left = [r for r in scan_keys(store).records if r.purpose == purpose and is_pending(store, r.key_id)]
    record = left[-1] if left else generate_key(store, purpose, clock, pending=True)
    return open_signer(store, purpose, record.key_id)


def rotate_key(
    store: Path,
    ledger: Ledger,
    clock: Clock,
    *,
    purpose: str = "ledger",
    old_key_id: str | None = None,
) -> Rotation:
    """Replace the ``purpose`` key: make a new one, publish both, append the signed rotation record.

    ``old_key_id`` names the key being retired (default: the newest key of ``purpose`` that is not pending).
    With no such key this fails closed (``signing_key_missing``) before anything is created.
    """
    checked = check_purpose(purpose)
    old = open_signer(store, checked, old_key_id)
    if is_pending(store, old.key_id):
        raise key_missing(
            f"Key {old.key_id} is still pending a rotation, so it cannot be the key retired",
            now="Nothing was signed",
            next_step="Rotate without naming a key, which finishes the pending rotation",
        )
    new = _unused_key(store, checked, clock)
    publish_key(store, old.record)
    publish_key(store, new.record)
    payload = build_rotation_payload(old, new, clock.now().strftime(_TS_FORMAT))
    event = ledger.append(EVENT_TYPE, payload, ctx=None)
    clear_pending(store, new.key_id)
    return Rotation(payload, event, new)


# ------------------------------------------------------------------------------------- verifying one


def _bad(reason: str, key_id: str | None = None) -> SignatureResult:
    return SignatureResult("bad_signature", reason, key_id)


def _check(public: bytes, data: bytes, signature: object) -> bool:
    if not isinstance(signature, str):
        return False
    try:
        Ed25519PublicKey.from_public_bytes(public).verify(b64u_decode(signature), data)
    except (InvalidSignature, ValueError, TypeError):
        return False
    return True


def _shape_problem(payload: Mapping[str, Any]) -> str | None:  # noqa: PLR0911 - one return per fault
    """What is wrong with the record's own fields, or ``None``. No key and no signature is looked at."""
    for name in (*_SUBJECT_FIELDS, "sig_old", "sig_new"):
        if not isinstance(payload.get(name), str):
            return f"the rotation record has no usable {name}"
    if payload["alg"] != ALG:
        return f"the algorithm {payload['alg']!r} is not supported"
    if payload["purpose"] not in PURPOSES:
        return "the rotation record names an unknown purpose"
    if parse_time(payload["rotated_at"]) is None:
        return "rotated_at is not a UTC time"
    old_id, new_id = payload["old_key_id"], payload["new_key_id"]
    if not (is_safe_identifier(old_id) and is_safe_identifier(new_id)) or old_id == new_id:
        return "old_key_id and new_key_id must be two different key ids"
    try:
        raw = b64u_decode(payload["new_public_key"])
    except ValueError:
        return "new_public_key is not unpadded base64url"
    if len(raw) != 32 or key_id_of(raw) != new_id:
        return "new_public_key is not the key named by new_key_id"
    return None


def verify_rotation(  # noqa: PLR0911 - one return per result label
    payload: Mapping[str, Any], old_public_key: bytes | None, trust: TrustCheck | None = None
) -> SignatureResult:
    """Label one rotation record. Pure: no file, clock or trust-store access; never raises on bad input.

    ``old_public_key`` is the raw key for ``old_key_id`` (``None``: not available). Both signatures must
    verify, or the result is ``bad_signature``. With ``trust`` the old key must be accepted for the
    record's purpose at ``rotated_at`` (design §11.5), else ``untrusted_key``; without it a valid record
    is ``self`` (integrity only), the label of a chain nobody vouches for.
    """
    problem = _shape_problem(payload)
    if problem is not None:
        return _bad(problem)
    old_id = str(payload["old_key_id"])
    if old_public_key is None:
        return SignatureResult("key_unavailable", "the old key's public key is not present", old_id)
    if len(old_public_key) != 32 or key_id_of(old_public_key) != old_id:
        return _bad("the old public key is not the key named by old_key_id", old_id)
    data = rotation_signing_input({name: payload[name] for name in _SUBJECT_FIELDS})
    if not _check(old_public_key, data, payload["sig_old"]):
        return _bad("the old key's signature does not match the rotation", old_id)
    if not _check(b64u_decode(payload["new_public_key"]), data, payload["sig_new"]):
        return _bad("the new key's signature does not match the rotation", old_id)
    if trust is None:
        return SignatureResult(
            "self", "both signatures are valid; no trust store vouches for the old key", old_id
        )
    if not trust.accepts(old_id, str(payload["purpose"]), str(payload["rotated_at"])):
        return SignatureResult(
            "untrusted_key", "the old key is not accepted for this purpose at rotated_at", old_id
        )
    return SignatureResult(
        "keyed", "both signatures are valid; the old key is accepted at rotated_at", old_id
    )


# ----------------------------------------------------------------------------- epochs and the chain


def superseded_at(payloads: Iterable[Mapping[str, Any]]) -> dict[str, str]:
    """``{old_key_id: rotated_at}`` over the rotation records; a record it cannot read is skipped.

    An unreadable record is not trusted to retire anything; the signature check on it is the verifier's job.
    """
    found: dict[str, tuple[datetime, str]] = {}
    for payload in payloads:
        old_id, at = payload.get("old_key_id"), payload.get("rotated_at")
        when = parse_time(at)
        if not isinstance(old_id, str) or not isinstance(at, str) or when is None:
            continue
        if old_id not in found or when < found[old_id][0]:
            found[old_id] = (when, at)
    return {key: text for key, (_, text) in found.items()}


class SupersededTrust:
    """A ``TrustCheck`` that stops accepting a rotated-out key for anything at or after ``rotated_at``."""

    def __init__(self, inner: TrustCheck, superseded: Mapping[str, str]) -> None:
        self._inner = inner
        self._superseded = dict(superseded)

    def accepts(self, key_id: str, purpose: str, at: str) -> bool:
        when = parse_time(at)
        if when is None:
            return False
        end = parse_time(self._superseded.get(key_id))
        if end is not None and when >= end:
            return False
        return self._inner.accepts(key_id, purpose, at)


@dataclass(frozen=True)
class RotationChain:
    """The keys a verifier can reach from a root key by walking the rotation records in order."""

    ok: bool
    keys: Mapping[str, bytes]
    current_key_id: str
    results: tuple[SignatureResult, ...]
    reason: str = ""


def _link_problem(
    payload: Mapping[str, Any],
    previous: Mapping[str, Any] | None,
    current: str,
    keys: Mapping[str, bytes],
    purpose: str | None,
) -> tuple[str, bool]:
    """What stops ``payload`` being the next link, or ``""``; and whether it repeats the last one."""
    repeat = previous is not None and all(
        payload.get(name) == previous.get(name) for name in ("old_key_id", "new_key_id", "purpose")
    )
    if not repeat and payload.get("old_key_id") != current:
        return "does not retire the current key", repeat
    if purpose is not None and payload.get("purpose") != purpose:
        return "changes the purpose of the key", repeat
    if previous is not None:
        before, now = parse_time(previous.get("rotated_at")), parse_time(payload.get("rotated_at"))
        if before is not None and now is not None and now <= before:
            return "rotated_at is not after the rotation before it", repeat
    if not repeat and str(payload.get("new_key_id")) in keys:
        return "brings back a key already in the chain", repeat
    return "", repeat


def verify_rotation_chain(
    payloads: Sequence[Mapping[str, Any]],
    root_key_id: str,
    root_public_key: bytes,
    *,
    purpose: str | None = None,
) -> RotationChain:
    """Walk rotation records from a root key (design §11.5): each must retire the key the last one made.

    The purpose must stay the same all the way (``purpose``, the root key's, when the caller knows it, else
    the first record's), ``rotated_at`` must increase and no key may come back. An exact repeat of the last
    link, with a later ``rotated_at``, is accepted (a rotation rerun after a crash).

    Returns every public key reached, so a verifier holding only the first key and the ledger can check
    checkpoints signed by later keys. ``ok`` is false at the first hole, wrong order or invalid record;
    ``keys`` then holds what was reached before it. Integrity only: trust is the caller's decision.
    """
    if len(root_public_key) != 32 or key_id_of(root_public_key) != root_key_id:
        return RotationChain(False, {}, root_key_id, (), "the root public key is not the key named")
    keys: dict[str, bytes] = {root_key_id: root_public_key}
    current = root_key_id
    previous: Mapping[str, Any] | None = None
    results: list[SignatureResult] = []
    for number, payload in enumerate(payloads, start=1):
        problem, repeat = _link_problem(payload, previous, current, keys, purpose)
        if not problem:
            signed_by = str(payload["old_key_id"]) if repeat else current
            result = verify_rotation(payload, keys[signed_by], None)
            results.append(result)
            problem = result.reason if result.failing else ""
        if problem:
            return RotationChain(False, keys, current, tuple(results), f"rotation #{number}: {problem}")
        previous, purpose = payload, str(payload["purpose"])
        current = str(payload["new_key_id"])
        keys[current] = b64u_decode(str(payload["new_public_key"]))
    return RotationChain(True, keys, current, tuple(results))
