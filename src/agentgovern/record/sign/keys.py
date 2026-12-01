"""Signing keys (1.12, PRD 20 K1, K6; design ledger §11.2).

An Ed25519 key has a ``key_id`` (lowercase hex ``sha256`` of the raw 32-byte public key, Q20), a
creation time and one purpose. The private half lives in ``secrets/key-<key_id>.pem`` at ``0600``
(created with ``layout.create_file``, never overwritten). A sidecar ``secrets/key-<key_id>.json``
holds the public record ``{key_id, alg, purpose, created_at, public_key}``. The private key is
never written to the ledger, config, telemetry or a log, and no object here prints it.

The OS keychain is not built in 0.1.0 (Q21): it will sit behind the ``Signer`` protocol.
"""

from __future__ import annotations

import base64
import hashlib
import json
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal, cast, get_args

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from agentgovern.canonical import sorted_json
from agentgovern.clock import Clock
from agentgovern.errors import AgentgovernError, reason
from agentgovern.layout import FILE_MODE, create_file, ensure_dir, is_safe_identifier, safe_identifier

Purpose = Literal["ledger", "executor", "layer", "webhook", "pack", "attestation", "release"]
Alg = Literal["ed25519"]

PURPOSES: Final[tuple[str, ...]] = get_args(Purpose)
ALG: Final[Alg] = "ed25519"
SECRETS_DIR = "secrets"
_B64U_ALPHABET = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")
_TS_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"


class PurposeError(ValueError):
    """A key was used for, or created with, a purpose it does not hold. A caller bug, never user input."""


def b64u_encode(data: bytes) -> str:
    """Unpadded base64url (Q20)."""
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def b64u_decode(text: str) -> bytes:
    """Decode unpadded base64url; raises ``ValueError`` on anything else."""
    if not text.isascii() or not set(text) <= _B64U_ALPHABET:
        raise ValueError("not unpadded base64url")
    padded = text + "=" * (-len(text) % 4)
    try:
        return base64.b64decode(padded.replace("-", "+").replace("_", "/"), validate=True)
    except ValueError as exc:
        raise ValueError("not unpadded base64url") from exc


def key_id_of(public_raw: bytes) -> str:
    """The ``key_id``: lowercase hex ``sha256`` of the raw public key (Q20, tier 0)."""
    return hashlib.sha256(public_raw).hexdigest()


def public_raw_of(private: Ed25519PrivateKey) -> bytes:
    return private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def check_purpose(purpose: str) -> Purpose:
    if purpose not in PURPOSES:
        raise PurposeError(f"unknown key purpose {purpose!r}")
    return cast(Purpose, purpose)


@dataclass(frozen=True)
class KeyRecord:
    """The public half of a key: safe to store, publish and print."""

    key_id: str
    alg: Alg
    purpose: Purpose
    created_at: str
    public_key: str  # unpadded base64url of the raw 32 bytes

    def to_dict(self) -> dict[str, str]:
        return {
            "key_id": self.key_id,
            "alg": self.alg,
            "purpose": self.purpose,
            "created_at": self.created_at,
            "public_key": self.public_key,
        }

    def public_raw(self) -> bytes:
        return b64u_decode(self.public_key)


def key_missing(what: str, *, now: str, next_step: str) -> AgentgovernError:
    """The ``signing_key_missing`` error (design §13.5, registered by 1.1).

    TODO(1.1): drop the fallback once ``signing_key_missing`` is registered in ``errors.py``; until
    then the existing FAIL_CLOSED ``backend_unavailable`` carries the same exit code.
    """
    code = "signing_key_missing"
    try:
        reason(code)
    except KeyError:
        code = "backend_unavailable"
    return AgentgovernError(code, what=what, now=now, next_step=next_step)


def _paths(store: Path, key_id: str) -> tuple[Path, Path]:
    name = f"key-{safe_identifier(key_id)}"
    base = store / SECRETS_DIR
    return base / f"{name}.pem", base / f"{name}.json"


def generate_key(store: Path, purpose: str, clock: Clock) -> KeyRecord:
    """Create and store a new key for ``purpose``. Never overwrites an existing file."""
    checked = check_purpose(purpose)
    private = Ed25519PrivateKey.generate()
    public_raw = public_raw_of(private)
    record = KeyRecord(
        key_id=key_id_of(public_raw),
        alg=ALG,
        purpose=checked,
        created_at=clock.now().strftime(_TS_FORMAT),
        public_key=b64u_encode(public_raw),
    )
    ensure_dir(store, SECRETS_DIR)
    pem_path, meta_path = _paths(store, record.key_id)
    pem = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    create_file(pem_path, pem)
    create_file(meta_path, (sorted_json(record.to_dict()) + "\n").encode("utf-8"))
    return record


def _unreadable(path: Path, why: str) -> AgentgovernError:
    return key_missing(
        f"The signing key file {path.name} cannot be used ({why})",
        now="Nothing was signed",
        next_step="Restore the key from a backup, or create a new key and rotate to it",
    )


def read_record(store: Path, key_id: str) -> KeyRecord:
    """Read the public record of ``key_id`` (no private material is touched)."""
    _, meta_path = _paths(store, key_id)
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        if data["alg"] != ALG:
            raise ValueError("unsupported alg")
        record = KeyRecord(
            key_id=str(data["key_id"]),
            alg=ALG,
            purpose=check_purpose(str(data["purpose"])),
            created_at=str(data["created_at"]),
            public_key=str(data["public_key"]),
        )
        raw = b64u_decode(record.public_key)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise _unreadable(meta_path, "missing or malformed record") from exc
    if len(raw) != 32 or key_id_of(raw) != record.key_id or record.key_id != key_id:
        raise _unreadable(meta_path, "its key_id does not match its public key")
    return record


def load_private(store: Path, key_id: str) -> Ed25519PrivateKey:
    """Load the private key; refuses a loose mode, a link, or a file whose key does not match its id."""
    pem_path, _ = _paths(store, key_id)
    try:
        info = pem_path.lstat()
    except OSError as exc:
        raise _unreadable(pem_path, "missing") from exc
    if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != FILE_MODE:
        raise _unreadable(pem_path, f"its mode is not {FILE_MODE:o} or it is not a plain file")
    try:
        loaded = serialization.load_pem_private_key(pem_path.read_bytes(), password=None)
    except (OSError, ValueError, TypeError) as exc:
        raise _unreadable(pem_path, "not a private key") from exc
    if not isinstance(loaded, Ed25519PrivateKey):
        raise _unreadable(pem_path, "it is not an Ed25519 key")
    if key_id_of(public_raw_of(loaded)) != key_id:
        raise _unreadable(pem_path, "its key_id does not match its key")
    return loaded


def list_keys(store: Path, purpose: str | None = None) -> list[KeyRecord]:
    """Every readable key record in ``secrets/``, oldest first; one that cannot be read is skipped.

    Use :func:`read_record` to see why one failed.
    """
    base = store / SECRETS_DIR
    if not base.is_dir():
        return []
    out: list[KeyRecord] = []
    for meta in sorted(base.glob("key-*.json")):
        key_id = meta.stem.removeprefix("key-")
        if not is_safe_identifier(key_id):
            continue
        try:
            record = read_record(store, key_id)
        except AgentgovernError:
            continue
        if purpose is None or record.purpose == purpose:
            out.append(record)
    return sorted(out, key=lambda r: (r.created_at, r.key_id))
