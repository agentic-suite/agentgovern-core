"""Builds the signature conformance vectors under ``schemas/vectors/signature/`` (design/ledger.md §14).

Run ``uv run python -m tests.signature_vectors`` to regenerate them. Everything is deterministic: the
keys come from fixed seeds (Ed25519 signing is deterministic), the times from a fixed start. The private
seeds are test-only and are never written into a vector; a vector holds only public keys. ``expected.json``
is written from each vector's hand-stated ``Spec``, never from what the verifier returns, so a verifier
bug cannot bless itself. ``evaluate`` below is the reference reading of a vector directory: what a
verifier does with ``ledger.jsonl``, ``checkpoints/``, ``keys/published/`` and ``trust.toml``.

Each vector directory holds (a file is absent when the vector shows its absence):

* ``ledger.jsonl``: a 12-record chain, with a ``agentgovern.key.rotated.v1`` record where the vector rotates;
* ``checkpoints/cp-<seq>.json``: signed (or, for ``unsigned``, unsigned) checkpoints over that chain;
* ``keys/published/<key_id>.pub``: public keys, as ``trust.publish_key`` writes them;
* ``trust.toml``: the trust store a verifier is pinned to (``--trust``);
* ``expected.json``: the headline result, its exit code and every per-artifact result.
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from agentgovern import canonical
from agentgovern.clock import FakeClock
from agentgovern.record.ledger.checkpoint import Checkpoint, checkpoint_name, parse_checkpoint
from agentgovern.record.ledger.envelope import GENESIS_PREV, GENESIS_TYPE, Envelope
from agentgovern.record.sign.checkpoints import (
    DISPLAY,
    Label,
    LedgerCheckpointSigner,
    SignatureResult,
    verify_checkpoint_signature,
    weakest,
)
from agentgovern.record.sign.keys import ALG, KeyRecord, b64u_encode, key_id_of, public_raw_of
from agentgovern.record.sign.rotation import (
    EVENT_TYPE,
    SupersededTrust,
    build_rotation_payload,
    superseded_at,
    verify_rotation,
)
from agentgovern.record.sign.signer import Ed25519Signer
from agentgovern.record.sign.trust import TrustStore, resolve_public_key

ROOT = Path(__file__).resolve().parents[1]
VECTOR_DIR = ROOT / "schemas" / "vectors" / "signature"
START = datetime(2026, 1, 1, tzinfo=UTC)
CREATED = "2025-12-01T00:00:00.000000Z"
NOT_BEFORE = "2025-12-01T00:00:00.000000Z"
COUNT = 12
CTX = {"run_id": "01JVECTORRUN000000000000AA", "agent": "vector-agent"}

#: Exit codes of PRD 19 §2 (record row): a failing signature or untrusted key 6, key unavailable 7.
EXIT: dict[Label, int] = {
    "keyed": 0,
    "self": 0,
    "unsigned": 0,
    "bad_signature": 6,
    "untrusted_key": 6,
    "key_unavailable": 7,
}


def make_signer(label: str) -> Ed25519Signer:
    """A ledger signer from a fixed seed; the same label always gives the same key."""
    private = Ed25519PrivateKey.from_private_bytes(
        hashlib.sha256(f"agentgovern-vector-key-{label}".encode()).digest()
    )
    raw = public_raw_of(private)
    record = KeyRecord(key_id_of(raw), ALG, "ledger", CREATED, b64u_encode(raw))
    return Ed25519Signer(record, private)


def stamp(seq: int) -> str:
    """The ``ts`` of record ``seq``: one second apart, from ``START + 1 s``."""
    return (START + timedelta(seconds=seq + 1)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


Record = dict[str, Any]


def build_chain(rotation: dict[str, str] | None = None, rotation_seq: int = 6) -> list[Record]:
    """Genesis plus 11 events; the rotation record (if any) is the event at ``rotation_seq``."""
    clock = FakeClock(START)
    records: list[Record] = []
    prev = GENESIS_PREV
    for seq in range(COUNT):
        clock.advance(1)
        payload: dict[str, Any]
        if seq == 0:
            kind, payload, ctx = GENESIS_TYPE, {"format": 1}, None
        elif rotation is not None and seq == rotation_seq:
            kind, payload, ctx = EVENT_TYPE, dict(rotation), None
        else:
            kind, payload, ctx = "agentgovern.decision.v1", {"n": seq, "note": f"event {seq}"}, CTX
        env = Envelope.build(seq=seq, ts=clock.now(), type=kind, payload=payload, prev_hash=prev, ctx=ctx)
        records.append(env.to_dict())
        prev = env.hash
    return records


def checkpoint_at(records: list[Record], seq: int) -> Checkpoint:
    """An unsigned checkpoint over ``records[: seq + 1]``."""
    return Checkpoint(seq=seq, head_hash=records[seq]["hash"], count=seq + 1, at=records[seq]["ts"])


def keyed(signer: Ed25519Signer, point: Checkpoint) -> Checkpoint:
    return LedgerCheckpointSigner(signer, signer_name="release-bot").sign_checkpoint(point)


def selfie(signer: Ed25519Signer, point: Checkpoint) -> Checkpoint:
    return LedgerCheckpointSigner(signer).sign_checkpoint(point)


def trust_text(*entries: tuple[Ed25519Signer | str, dict[str, str]]) -> str:
    """A ``trust.toml``: each entry is a signer (or a bare key id) and extra fields (``revoked_at``...)."""
    out = ""
    for who, extra in entries:
        key_id = who if isinstance(who, str) else who.key_id
        fields = {
            "key_id": key_id,
            "purpose": "ledger",
            "signer": "release-bot",
            "not_before": NOT_BEFORE,
            **extra,
        }
        out += "[[key]]\n" + "".join(f'{k} = "{v}"\n' for k, v in fields.items()) + "\n"
    return out


def pub_file(signer: Ed25519Signer) -> tuple[str, bytes]:
    """The published-key path (relative to the vector) and body, as ``trust.publish_key`` writes it."""
    return (
        f"keys/published/{signer.key_id}.pub",
        (canonical.sorted_json(signer.record.to_dict()) + "\n").encode(),
    )


@dataclass(frozen=True)
class Spec:
    """A vector: how to build it and the hand-stated verdict."""

    build: Callable[[], dict[str, bytes]]
    label: Label
    exit: int
    checkpoints: dict[str, Label] = field(default_factory=dict)
    rotations: dict[int, Label] = field(default_factory=dict)
    note: str = ""

    @property
    def display(self) -> str:
        return DISPLAY[self.label]


def _files(
    records: list[Record],
    checkpoints: list[Checkpoint],
    keys: list[Ed25519Signer],
    trust: str | None,
) -> dict[str, bytes]:
    files = {"ledger.jsonl": b"".join(canonical.canonical_bytes(r) + b"\n" for r in records)}
    for point in checkpoints:
        files[f"checkpoints/{checkpoint_name(point.seq)}"] = point.to_body()
    for signer in keys:
        path, body = pub_file(signer)
        files[path] = body
    if trust is not None:
        files["trust.toml"] = trust.encode()
    return files


def _checkpoint() -> dict[str, bytes]:
    k = make_signer("root")
    chain = build_chain()
    return _files(chain, [keyed(k, checkpoint_at(chain, 11))], [k], trust_text((k, {})))


def _self_attested() -> dict[str, bytes]:
    k = make_signer("installation")
    chain = build_chain()
    return _files(chain, [selfie(k, checkpoint_at(chain, 11))], [k], None)


def _untrusted_key() -> dict[str, bytes]:
    k, other = make_signer("stranger"), make_signer("root")
    chain = build_chain()
    return _files(chain, [keyed(k, checkpoint_at(chain, 11))], [k], trust_text((other, {})))


def _key_unavailable() -> dict[str, bytes]:
    k = make_signer("lost")
    chain = build_chain()
    return _files(chain, [keyed(k, checkpoint_at(chain, 11))], [], trust_text((k, {})))


def _bad_signature() -> dict[str, bytes]:
    k = make_signer("root")
    chain = build_chain()
    signed = keyed(k, checkpoint_at(chain, 11))
    forged = signed.model_copy(update={"count": 99})  # the subject changed after signing
    return _files(chain, [forged], [k], trust_text((k, {})))


def _unsigned() -> dict[str, bytes]:
    chain = build_chain()
    return _files(chain, [checkpoint_at(chain, 11)], [], None)


def _rotated_chain() -> tuple[Ed25519Signer, Ed25519Signer, dict[str, str], list[Record]]:
    old, new = make_signer("root"), make_signer("root-2")
    rotation = build_rotation_payload(old, new, stamp(6))
    return old, new, rotation, build_chain(rotation)


def _rotation() -> dict[str, bytes]:
    old, new, _, chain = _rotated_chain()
    points = [keyed(old, checkpoint_at(chain, 4)), keyed(new, checkpoint_at(chain, 11))]
    return _files(chain, points, [old, new], trust_text((old, {}), (new, {})))


def _rotation_superseded() -> dict[str, bytes]:
    old, new, _, chain = _rotated_chain()
    points = [keyed(old, checkpoint_at(chain, 11))]  # the old key signing after it was retired
    return _files(chain, points, [old, new], trust_text((old, {}), (new, {})))


def _rotation_bad_signature() -> dict[str, bytes]:
    old, new = make_signer("root"), make_signer("root-2")
    rotation = build_rotation_payload(old, new, stamp(6))
    rotation["sig_new"] = b64u_encode(b"\x00" * 64)  # the new key never signed
    chain = build_chain(rotation)
    return _files(chain, [keyed(new, checkpoint_at(chain, 11))], [old, new], trust_text((old, {}), (new, {})))


def _revoked() -> dict[str, bytes]:
    k = make_signer("root")
    chain = build_chain()
    points = [keyed(k, checkpoint_at(chain, 4)), keyed(k, checkpoint_at(chain, 11))]
    return _files(chain, points, [k], trust_text((k, {"revoked_at": stamp(8)})))


CP4, CP11 = checkpoint_name(4), checkpoint_name(11)

SPECS: dict[str, Spec] = {
    "checkpoint": Spec(_checkpoint, "keyed", 0, {CP11: "keyed"}, note="signed by a trusted, published key"),
    "self-attested": Spec(
        _self_attested, "self", 0, {CP11: "self"}, note="attestation self; no trust store involved"
    ),
    "untrusted-key": Spec(
        _untrusted_key,
        "untrusted_key",
        6,
        {CP11: "untrusted_key"},
        note="valid signature, key not in trust.toml",
    ),
    "key-unavailable": Spec(
        _key_unavailable,
        "key_unavailable",
        7,
        {CP11: "key_unavailable"},
        note="key_id known, public key absent",
    ),
    "bad-signature": Spec(
        _bad_signature, "bad_signature", 6, {CP11: "bad_signature"}, note="the signed subject was changed"
    ),
    "unsigned": Spec(
        _unsigned, "unsigned", 0, {CP11: "unsigned"}, note="the extension row: no signature (Q19)"
    ),
    "rotation": Spec(
        _rotation,
        "keyed",
        0,
        {CP4: "keyed", CP11: "keyed"},
        {6: "keyed"},
        "rotation signed by both keys; old key before it, new key after it",
    ),
    "rotation-superseded": Spec(
        _rotation_superseded,
        "untrusted_key",
        6,
        {CP11: "untrusted_key"},
        {6: "keyed"},
        "the retired key signed a checkpoint made after rotated_at",
    ),
    "rotation-bad-signature": Spec(
        _rotation_bad_signature,
        "bad_signature",
        6,
        {CP11: "keyed"},
        {6: "bad_signature"},
        "the rotation record lacks a valid signature from the new key",
    ),
    "revoked": Spec(
        _revoked,
        "untrusted_key",
        6,
        {CP4: "keyed", CP11: "untrusted_key"},
        note="revoked_at falls between the checkpoints: before still verifies, after fails",
    ),
}


def expected_json(spec: Spec) -> dict[str, Any]:
    """The ``expected.json`` content for a spec."""
    out: dict[str, Any] = {
        "signature_result": spec.display,
        "label": spec.label,
        "exit": spec.exit,
        "checkpoints": {
            name: {"label": label, "result": DISPLAY[label], "exit": EXIT[label]}
            for name, label in sorted(spec.checkpoints.items())
        },
        "note": spec.note,
    }
    if spec.rotations:
        out["rotations"] = {
            str(seq): {"label": label, "result": DISPLAY[label], "exit": EXIT[label]}
            for seq, label in sorted(spec.rotations.items())
        }
    return out


def vector_files(name: str) -> dict[str, bytes]:
    """Every file of one vector, ``expected.json`` included."""
    spec = SPECS[name]
    files = spec.build()
    files["expected.json"] = (canonical.sorted_json(expected_json(spec), indent=2) + "\n").encode()
    return files


def write_vectors(root: Path = VECTOR_DIR) -> None:
    """Write every vector under ``root``; an existing vector directory is replaced file by file."""
    for name in SPECS:
        for relative, data in vector_files(name).items():
            target = root / name / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)


# ------------------------------------------------------------------------------- the reference reading


@dataclass(frozen=True)
class Evaluation:
    """What a verifier concludes about a vector directory."""

    headline: SignatureResult
    checkpoints: dict[str, SignatureResult]
    rotations: dict[int, SignatureResult]


def evaluate(directory: Path) -> Evaluation:
    """Read ``directory`` the way ``agentgovern verify`` reads a store: pinned trust, published keys."""
    trust_file = directory / "trust.toml"
    trust = TrustStore.load(None, None, pin=trust_file) if trust_file.exists() else TrustStore()
    rotations: dict[int, dict[str, Any]] = {}
    for line in (directory / "ledger.jsonl").read_bytes().splitlines():
        record = json.loads(line)
        if record["type"] == EVENT_TYPE:
            rotations[record["seq"]] = record["payload"]
    epoch_trust = SupersededTrust(trust, superseded_at(rotations.values()))
    points: dict[str, SignatureResult] = {}
    for path in sorted((directory / "checkpoints").glob("cp-*.json")):
        point = parse_checkpoint(path.read_bytes())
        public = resolve_public_key(directory, point.key_id) if point.key_id else None
        points[path.name] = verify_checkpoint_signature(point, public, epoch_trust)
    rotated = {
        seq: verify_rotation(payload, resolve_public_key(directory, str(payload["old_key_id"])), trust)
        for seq, payload in rotations.items()
    }
    return Evaluation(weakest([*points.values(), *rotated.values()]), points, rotated)


if __name__ == "__main__":
    write_vectors()
    sys.stdout.write(f"wrote {len(SPECS)} vectors to {VECTOR_DIR}\n")
