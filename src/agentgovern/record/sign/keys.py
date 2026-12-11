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
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal, cast, get_args

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from agentgovern.canonical import sorted_json
from agentgovern.clock import Clock
from agentgovern.errors import AgentgovernError
from agentgovern.layout import (
    DIR_MODE,
    FILE_MODE,
    create_file,
    ensure_dir,
    is_safe_identifier,
    safe_identifier,
)

Purpose = Literal["ledger", "executor", "layer", "webhook", "pack", "attestation", "release", "policy"]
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
        raw = base64.b64decode(padded.replace("-", "+").replace("_", "/"), validate=True)
    except ValueError as exc:
        raise ValueError("not unpadded base64url") from exc
    if b64u_encode(raw) != text:  # one text form per value: no stray trailing bits
        raise ValueError("not canonical unpadded base64url")
    return raw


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
    purpose_sig: str = ""  # the key's own signature over its purpose; sidecar only

    def to_dict(self) -> dict[str, str]:
        return {
            "key_id": self.key_id,
            "alg": self.alg,
            "purpose": self.purpose,
            "created_at": self.created_at,
            "public_key": self.public_key,
        }

    def sidecar_dict(self) -> dict[str, str]:
        """The sidecar file's content: the public record plus the purpose binding."""
        return {**self.to_dict(), "purpose_sig": self.purpose_sig}

    def public_raw(self) -> bytes:
        return b64u_decode(self.public_key)


#: Purpose binding. The sidecar is plain text, so when a key is made it signs
#: ``domain, key_id, purpose, created_at`` (newline separated) and ``read_record`` checks that signature
#: against the public key. An edited purpose or creation time then makes the record unreadable. The
#: ``key_id`` derivation is unchanged (Q20). ``Ed25519Signer.sign`` refuses this domain, so a signer
#: cannot be asked to produce a new binding.
PURPOSE_DOMAIN: Final = "agentgovern.key.purpose.v1"


def _purpose_input(key_id: str, purpose: str, created_at: str) -> bytes:
    return "\n".join((PURPOSE_DOMAIN, key_id, purpose, created_at)).encode("utf-8")


def key_missing(what: str, *, now: str, next_step: str) -> AgentgovernError:
    """The ``signing_key_missing`` error (design §13.5)."""
    return AgentgovernError("signing_key_missing", what=what, now=now, next_step=next_step)


def _paths(store: Path, key_id: str) -> tuple[Path, Path]:
    name = f"key-{safe_identifier(key_id)}"
    base = store / SECRETS_DIR
    return base / f"{name}.pem", base / f"{name}.json"


def _pending_path(store: Path, key_id: str) -> Path:
    return store / SECRETS_DIR / f"key-{safe_identifier(key_id)}.pending"


def generate_key(store: Path, purpose: str, clock: Clock, *, pending: bool = False) -> KeyRecord:
    """Create and store a new key for ``purpose``. Never overwrites an existing file.

    ``pending`` writes a ``.pending`` marker before the key: such a key is neither the signing key nor the
    key to retire until :func:`clear_pending` runs. If the sidecar cannot be written, the PEM made a
    moment earlier is removed, so no private key is left without a record.
    """
    checked = check_purpose(purpose)
    private = Ed25519PrivateKey.generate()
    public_raw = public_raw_of(private)
    key_id = key_id_of(public_raw)
    created_at = clock.now().strftime(_TS_FORMAT)
    record = KeyRecord(
        key_id=key_id,
        alg=ALG,
        purpose=checked,
        created_at=created_at,
        public_key=b64u_encode(public_raw),
        purpose_sig=b64u_encode(private.sign(_purpose_input(key_id, checked, created_at))),
    )
    ensure_dir(store, SECRETS_DIR)
    pem_path, meta_path = _paths(store, key_id)
    pem = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    if pending:
        create_file(_pending_path(store, key_id), b"pending\n")
    create_file(pem_path, pem)
    try:
        create_file(meta_path, (sorted_json(record.sidecar_dict()) + "\n").encode("utf-8"))
    except BaseException:
        pem_path.unlink(missing_ok=True)  # made just above by this call, never an older key
        raise
    return record


def is_pending(store: Path, key_id: str) -> bool:
    """True for a key made by a rotation whose record is not known to be in the ledger."""
    return _pending_path(store, key_id).exists()


def clear_pending(store: Path, key_id: str) -> None:
    """Remove the marker once the rotation record is in the ledger."""
    _pending_path(store, key_id).unlink(missing_ok=True)


def _unreadable(path: Path, why: str) -> AgentgovernError:
    return key_missing(
        f"The signing key file {path.name} cannot be used ({why})",
        now="Nothing was signed",
        next_step="Restore the key from a backup, or move its files out of secrets/ and make a new key",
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
            purpose_sig=str(data["purpose_sig"]),
        )
        raw = b64u_decode(record.public_key)
        binding = b64u_decode(record.purpose_sig)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise _unreadable(meta_path, "missing or malformed record") from exc
    if len(raw) != 32 or key_id_of(raw) != record.key_id or record.key_id != key_id:
        raise _unreadable(meta_path, "its key_id does not match its public key")
    try:
        Ed25519PublicKey.from_public_bytes(raw).verify(
            binding, _purpose_input(record.key_id, record.purpose, record.created_at)
        )
    except (InvalidSignature, ValueError) as exc:
        raise _unreadable(meta_path, "its purpose or creation time is not what the key signed") from exc
    return record


def _owned(info: os.stat_result) -> bool:
    return not hasattr(os, "geteuid") or info.st_uid == os.geteuid()


def _check_secrets_dir(pem_path: Path) -> None:
    try:
        info = pem_path.parent.lstat()
    except OSError as exc:
        raise _unreadable(pem_path, "the secrets directory is missing") from exc
    if not stat.S_ISDIR(info.st_mode) or stat.S_IMODE(info.st_mode) != DIR_MODE:
        raise _unreadable(pem_path, f"the secrets directory mode is not {DIR_MODE:o} or it is a link")
    if not _owned(info):
        raise _unreadable(pem_path, "the secrets directory is not owned by the current user")


def _read_private_file(pem_path: Path) -> bytes:
    """Open without following a link, then check and read that one descriptor."""
    try:
        fd = os.open(pem_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        raise _unreadable(pem_path, "missing or a link") from exc
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != FILE_MODE:
            raise _unreadable(pem_path, f"its mode is not {FILE_MODE:o} or it is not a plain file")
        if not _owned(info):
            raise _unreadable(pem_path, "it is not owned by the current user")
        try:
            return handle.read()
        except OSError as exc:
            raise _unreadable(pem_path, "cannot be read") from exc


def load_private(store: Path, key_id: str) -> Ed25519PrivateKey:
    """Load the private key; refuses a loose directory or file, a link, another owner, or a file whose
    key does not match its id."""
    pem_path, _ = _paths(store, key_id)
    _check_secrets_dir(pem_path)
    data = _read_private_file(pem_path)
    try:
        loaded = serialization.load_pem_private_key(data, password=None)
    except (ValueError, TypeError) as exc:
        raise _unreadable(pem_path, "not a private key") from exc
    if not isinstance(loaded, Ed25519PrivateKey):
        raise _unreadable(pem_path, "it is not an Ed25519 key")
    if key_id_of(public_raw_of(loaded)) != key_id:
        raise _unreadable(pem_path, "its key_id does not match its key")
    return loaded


@dataclass(frozen=True)
class KeyScan:
    """Everything in ``secrets/``: the readable records and the ids that could not be read."""

    records: tuple[KeyRecord, ...]
    unreadable: tuple[str, ...]


def scan_keys(store: Path) -> KeyScan:
    """Look at every key in ``secrets/`` and skip none.

    A key is *unreadable* when its record is missing (a PEM alone, purpose unknown), malformed,
    mismatched or fails the purpose binding. Whoever signs must stop on an unreadable key rather than
    treat it as no key. Pending keys are included in ``records``. A ``secrets/`` that cannot be listed
    raises ``signing_key_missing``.
    """
    base = store / SECRETS_DIR
    try:
        names = os.listdir(base)
    except FileNotFoundError:
        return KeyScan((), ())
    except OSError as exc:
        raise _unreadable(base, "the directory cannot be listed") from exc
    found = (Path(name) for name in names if name.startswith("key-"))
    stems = {p.stem.removeprefix("key-") for p in found if p.suffix in {".pem", ".json"}}
    ids = sorted(filter(is_safe_identifier, stems))  # any other name is a stray file, not a key
    records: list[KeyRecord] = []
    unreadable: list[str] = []
    for key_id in ids:
        try:
            records.append(read_record(store, key_id))
        except AgentgovernError:
            unreadable.append(key_id)
    return KeyScan(tuple(sorted(records, key=lambda r: (r.created_at, r.key_id))), tuple(unreadable))


def list_keys(store: Path, purpose: str | None = None) -> list[KeyRecord]:
    """The key records for ``purpose``, oldest first, without keys still pending a rotation.

    Raises ``signing_key_missing`` if any key in ``secrets/`` is unreadable: none is skipped. Use
    :func:`scan_keys` to see all of them.
    """
    found = scan_keys(store)
    if found.unreadable:
        name = f"key-{found.unreadable[0]}.json"
        raise _unreadable(store / SECRETS_DIR / name, "its record is missing or cannot be read")
    return [
        r
        for r in found.records
        if (purpose is None or r.purpose == purpose) and not is_pending(store, r.key_id)
    ]
