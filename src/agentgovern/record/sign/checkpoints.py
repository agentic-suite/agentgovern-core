"""Signed checkpoints and segment seals with attestation labels (WBS 1.13, RE-21, design ledger §11.4).

Signing
-------
``LedgerCheckpointSigner`` is the ``CheckpointSigner`` the writer calls (design §8.1, §8.2). It signs with a
``ledger``-purpose key (§11.3: ``domain || 0x0A || canonical_bytes(subject)``) and puts ``key_id``, ``alg``
and ``attestation`` inside the signed subject, so the label cannot be edited afterwards without breaking
the signature.

Keyed or self (§11.4)
---------------------
``attestation: keyed`` means the key is listed in a trust store under an identity, so the signature can be
attributed to a named signer. ``self`` means this installation made the key and no trust store vouches for
it: it proves the chain was not edited since, and nothing about who wrote it. The label is decided at
signing time by whether the signer was *configured as a named signer* (``signer_name``); ``init`` makes an
unnamed key, so what it signs is ``self``. The name is configuration, not evidence: the verifier repeats the
label from the trust store and never trusts the label alone (§11.4, §11.5).

Verifying
---------
``verify_checkpoint_signature`` is pure. It checks the signature, then decides the label:

* ``self`` reads "integrity only (self-attested)", never attribution, and never consults a trust store;
* ``keyed`` is returned only when the trust store (1.14, the ``TrustCheck`` hook) accepts the key for
  ``ledger`` at the signing time; with no trust store, or a refusing one, it is ``untrusted_key`` (I1);
* ``unsigned`` is valid and labelled (Q19) only in a store that has never signed. A store with a ledger key
  or any signed checkpoint must be signed: the caller says so with ``require_signature`` and an unsigned
  item is then ``bad_signature``. So is a partly stripped one, or a ``keyed`` claim with no signature;
* a missing public key is ``key_unavailable`` (K9), a fact the caller supplies, not a guess.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from agentgovern.errors import AgentgovernError
from agentgovern.record.ledger.checkpoint import Checkpoint, Segment
from agentgovern.record.sign.keys import ALG, PurposeError, key_id_of, scan_keys
from agentgovern.record.sign.signer import Signer, open_signer, sign_subject, verify_signature

PURPOSE = "ledger"

Label = Literal["keyed", "self", "unsigned", "bad_signature", "untrusted_key", "key_unavailable"]

#: PRD 20 §4 text for each result (design §11.6); ``unsigned`` is the Q19 extension.
DISPLAY: dict[Label, str] = {
    "keyed": "verified (keyed)",
    "self": "integrity only (self-attested)",
    "unsigned": "unsigned",
    "bad_signature": "invalid",
    "untrusted_key": "untrusted key",
    "key_unavailable": "key unavailable",
}

#: Weakest first (design §11.6): the report headline is the weakest result, never the strongest.
_WEAKEST_FIRST: tuple[Label, ...] = (
    "bad_signature",
    "untrusted_key",
    "key_unavailable",
    "unsigned",
    "self",
    "keyed",
)
_FAILING: frozenset[Label] = frozenset({"bad_signature", "untrusted_key", "key_unavailable"})


class TrustCheck(Protocol):
    """The 1.14 hook (PRD 20 §3): is ``key_id`` accepted for ``purpose`` at the time ``at``?"""

    def accepts(self, key_id: str, purpose: str, at: str) -> bool: ...


@dataclass(frozen=True)
class SignatureResult:
    """One labelled verdict. ``display`` is the exact text every output format uses."""

    label: Label
    reason: str
    key_id: str | None = None

    @property
    def display(self) -> str:
        return DISPLAY[self.label]

    @property
    def failing(self) -> bool:
        """True for ``invalid``, ``untrusted key`` and ``key unavailable``: the results that fail."""
        return self.label in _FAILING


def weakest(results: Iterable[SignatureResult]) -> SignatureResult:
    """The headline of several results (design §11.6); none at all is ``unsigned``."""
    found = list(results)
    if not found:
        return SignatureResult("unsigned", "there is nothing to verify")
    return min(found, key=lambda r: _WEAKEST_FIRST.index(r.label))


# ------------------------------------------------------------------------------------------ signing


class LedgerCheckpointSigner:
    """Signs checkpoints and segment seals with one ``ledger`` key. Holds no private key itself."""

    def __init__(self, signer: Signer, *, signer_name: str | None = None) -> None:
        if signer.purpose != PURPOSE:
            raise PurposeError(f"checkpoints are signed by a {PURPOSE} key, not a {signer.purpose} key")
        self.signer = signer
        self.attestation: Literal["keyed", "self"] = (
            "keyed" if signer_name and signer_name.strip() else "self"
        )

    def sign_checkpoint(self, point: Checkpoint) -> Checkpoint:
        labelled = point.model_copy(
            update={"key_id": self.signer.key_id, "alg": self.signer.alg, "attestation": self.attestation}
        )
        return labelled.model_copy(update={"sig": sign_subject(self.signer, PURPOSE, labelled.subject())})

    def sign_segment(self, seg: Segment) -> Segment:
        labelled = seg.model_copy(
            update={"key_id": self.signer.key_id, "alg": self.signer.alg, "attestation": self.attestation}
        )
        return labelled.model_copy(update={"sig": sign_subject(self.signer, PURPOSE, labelled.subject())})

    def __repr__(self) -> str:
        return f"LedgerCheckpointSigner(key_id={self.signer.key_id!r}, attestation={self.attestation!r})"


def store_has_ledger_key(store: Path) -> bool:
    """True when ``secrets/`` holds a ledger key, or a key that cannot be read (it may be one).

    One of the two reasons a store requires signatures; the other, any signed checkpoint or seal, is for
    the caller that has the ledger.
    """
    try:
        found = scan_keys(store)
    except AgentgovernError:  # secrets/ cannot be listed: assume it holds one
        return True
    return bool(found.unreadable) or any(r.purpose == PURPOSE for r in found.records)


def ledger_checkpoint_signer(store: Path, *, signer_name: str | None = None) -> LedgerCheckpointSigner | None:
    """The signer for the store's newest ``ledger`` key, or ``None`` when the store has none (Q19).

    A key that exists but cannot be used (record missing or corrupt, loose mode, mismatch) raises
    ``signing_key_missing``: the ledger does not fall back to unsigned checkpoints or to an older key (I1).
    """
    if not store_has_ledger_key(store):
        return None
    return LedgerCheckpointSigner(open_signer(store, PURPOSE), signer_name=signer_name)


# ---------------------------------------------------------------------------------------- verifying


def _before_signature(item: Checkpoint | Segment, public_key: bytes | None) -> SignatureResult | None:
    """The results decided without checking the signature itself; ``None`` means go on and check it."""
    key_id = item.key_id
    if item.sig is None or key_id is None or item.alg is None:
        return SignatureResult("bad_signature", "the signature, key_id and alg must all be present", key_id)
    if item.alg != ALG:
        return SignatureResult("bad_signature", f"the algorithm {item.alg!r} is not supported", key_id)
    if public_key is None:
        return SignatureResult("key_unavailable", "the public key for this key_id is not present", key_id)
    if len(public_key) != 32 or key_id_of(public_key) != key_id:
        return SignatureResult("bad_signature", "the public key is not the key named by key_id", key_id)
    return None


def verify_checkpoint_signature(
    item: Checkpoint | Segment,
    public_key: bytes | None,
    trust: TrustCheck | None = None,
    *,
    require_signature: bool = False,
) -> SignatureResult:
    """Label the signature of a checkpoint or segment seal. Pure: no file, clock or trust-store access.

    ``public_key`` is the raw 32-byte key for ``item.key_id`` (``None`` when the caller has none).
    ``trust`` is the 1.14 hook; without it a ``keyed`` claim is ``untrusted_key``.
    ``require_signature`` is true when the store has a ledger key or any signed checkpoint or seal; an
    unsigned item is then ``bad_signature``.
    """
    if item.sig is None and item.key_id is None and item.alg is None:
        if item.attestation == "keyed":
            return SignatureResult("bad_signature", "it claims to be keyed but carries no signature")
        if require_signature:
            return SignatureResult("bad_signature", "this store requires signatures and there is none")
        return SignatureResult("unsigned", "the artifact carries no signature")
    early = _before_signature(item, public_key)
    if early is not None:
        return early
    key_id = item.key_id
    if key_id is None or item.sig is None or public_key is None:  # settled by _before_signature
        raise AssertionError("unreachable")
    if not verify_signature(public_key, PURPOSE, item.subject(), item.sig):
        return SignatureResult("bad_signature", "the signature does not match the signed subject", key_id)
    return _attribution(item, key_id, trust)


def _attribution(item: Checkpoint | Segment, key_id: str, trust: TrustCheck | None) -> SignatureResult:
    """The label of a signature that verifies: self never asks the trust store, keyed always does."""
    if item.attestation == "self":
        return SignatureResult("self", "valid; the key is self-attested, so this is integrity only", key_id)
    at = item.at if isinstance(item, Checkpoint) else item.sealed_at
    if trust is None or not trust.accepts(key_id, PURPOSE, at):
        return SignatureResult("untrusted_key", "the key is not accepted for ledger by a trust store", key_id)
    return SignatureResult("keyed", "valid; the key is accepted for ledger at the signing time", key_id)


def verify_segment_signature(
    seg: Segment,
    public_key: bytes | None,
    trust: TrustCheck | None = None,
    *,
    require_signature: bool = False,
) -> SignatureResult:
    """``verify_checkpoint_signature`` for a segment seal (judged at ``sealed_at``)."""
    return verify_checkpoint_signature(seg, public_key, trust, require_signature=require_signature)
