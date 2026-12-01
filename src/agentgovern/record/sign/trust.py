"""Trust store, published public keys and key resolution (1.14, PRD 20 K5, K8, K11; design ledger §11.5).

Trust store
-----------
The set of ``{key_id, purpose, signer, not_before, not_after?, revoked_at?}`` a verifier accepts. It is
read from TOML, through ``config.parse_toml`` (the one TOML reader), from two places (D-44, Q14c):

* ``<store>/trust.toml``: the repo file, committed with the store;
* ``<user dir>/trust.toml``: the user overlay, where the user dir is ``$AGENTGOVERN_HOME`` or
  ``~/.agentgovern`` (the same directory the user config layer reads).

Each key is one ``[[key]]`` table. ``not_before`` is required; ``not_after`` and ``revoked_at`` are
optional; times are ``YYYY-MM-DDTHH:MM:SS.ffffffZ`` text (Q2) or a TOML offset date-time::

    [[key]]
    key_id     = "<64 hex>"
    purpose    = "ledger"
    signer     = "release-bot"
    not_before = "2026-01-01T00:00:00.000000Z"
    not_after  = "2027-01-01T00:00:00.000000Z"   # optional, inclusive
    revoked_at = "2026-09-01T00:00:00.000000Z"   # optional

Rules (all fail closed, I1):

* ``accepts(key_id, purpose, at)`` is true only when some entry matches the purpose and ``at`` is inside
  its window, **and** no entry for that ``key_id`` in either file has a ``revoked_at`` at or before ``at``
  (K11: artifacts signed at or after the revocation fail; earlier ones still verify).
* The overlay only **adds** entries. It cannot remove or narrow a repo entry; a revocation in either
  file wins.
* An unknown key, a purpose it is not listed under, or a time that cannot be read is not accepted.
* A pinned file (``agentgovern verify --trust <file>``) is the only file read: the reader chose it, so
  neither the committed repo file nor the overlay is consulted.
* A trust file that cannot be parsed is an error, never an empty store that quietly accepts nothing
  (or, worse, something). A missing repo or overlay file is an empty list.

Published keys (K8) and resolving a key
---------------------------------------
``publish_key`` writes ``keys/published/<key_id>.pub`` (the public record as JSON, ``0600``, never
overwritten, never deleted) so old signatures stay verifiable. ``resolve_public_key`` is what a verifier
calls to turn a ``key_id`` into the raw 32-byte public key: published file, then the installation's own
key sidecar, then any keys the caller carries (for example from rotation records).
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Final

from agentgovern.canonical import sorted_json
from agentgovern.config import parse_toml
from agentgovern.errors import AgentgovernError
from agentgovern.layout import create_file, ensure_dir, is_safe_identifier, make_private_dir
from agentgovern.record.sign.keys import PURPOSES, KeyRecord, b64u_decode, read_record

TRUST_FILE: Final = "trust.toml"
KEYS_DIR: Final = "keys"
PUBLISHED_DIR: Final = "published"
_TS_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"
_FIELDS = frozenset({"key_id", "purpose", "signer", "not_before", "not_after", "revoked_at"})

# ------------------------------------------------------------------------------------------- times


def parse_time(value: object) -> datetime | None:
    """A UTC instant from ``Z`` stamp text or an aware ``datetime``; ``None`` for anything else."""
    if isinstance(value, datetime):
        try:
            return value.astimezone(UTC) if value.tzinfo is not None else None
        except OverflowError:  # an offset that carries year 1 or 9999 out of range
            return None
    if isinstance(value, str):
        try:
            return datetime.strptime(value, _TS_FORMAT).replace(tzinfo=UTC)
        except ValueError:
            return None
    return None


# --------------------------------------------------------------------------------------- the entries


@dataclass(frozen=True)
class TrustEntry:
    """One accepted key. ``source`` names the file that listed it, so a report can say who vouched."""

    key_id: str
    purpose: str
    signer: str
    not_before: datetime
    not_after: datetime | None = None
    revoked_at: datetime | None = None
    source: str = ""

    def covers(self, at: datetime) -> bool:
        """True when ``at`` is inside the window (both ends inclusive) and not at or after ``revoked_at``."""
        if at < self.not_before or (self.not_after is not None and at > self.not_after):
            return False
        return self.revoked_at is None or at < self.revoked_at


def _invalid(source: str, what: str) -> AgentgovernError:
    return AgentgovernError(
        "config_invalid",
        what=f"The trust file {source} {what}",
        now="No key was trusted from it",
        next_step="Fix that file (format: docs/reference/keys-and-trust.md) or pass another with --trust",
    )


def _time_field(
    table: Mapping[str, Any], name: str, source: str, index: int, *, required: bool
) -> datetime | None:
    if name not in table:
        if required:
            raise _invalid(source, f"has key #{index} without {name}")
        return None
    value = table[name]
    when = None if isinstance(value, date) and not isinstance(value, datetime) else parse_time(value)
    if when is None:
        raise _invalid(
            source, f"has key #{index} with {name} that is not a UTC time like 2026-01-01T00:00:00.000000Z"
        )
    return when


def _entry(table: object, source: str, index: int) -> TrustEntry:
    if not isinstance(table, dict):
        raise _invalid(source, f"has key #{index} that is not a table")
    unknown = sorted(set(table) - _FIELDS)
    if unknown:
        raise _invalid(source, f"has key #{index} with the unknown field {unknown[0]}")
    key_id, purpose, signer = table.get("key_id"), table.get("purpose"), table.get("signer")
    if not isinstance(key_id, str) or not is_safe_identifier(key_id):
        raise _invalid(source, f"has key #{index} without a valid key_id")
    if not isinstance(purpose, str) or purpose not in PURPOSES:
        raise _invalid(source, f"has key #{index} with a purpose that is not one of {', '.join(PURPOSES)}")
    if not isinstance(signer, str) or not signer.strip():
        raise _invalid(source, f"has key #{index} without a signer name")
    not_before = _time_field(table, "not_before", source, index, required=True)
    not_after = _time_field(table, "not_after", source, index, required=False)
    revoked_at = _time_field(table, "revoked_at", source, index, required=False)
    if not_before is None or (not_after is not None and not_after < not_before):
        raise _invalid(source, f"has key #{index} whose window ends before it starts")
    return TrustEntry(key_id, purpose, signer.strip(), not_before, not_after, revoked_at, source)


def parse_trust(text: str, source: str) -> list[TrustEntry]:
    """The entries of one trust file's text; ``source`` labels them. Raises ``config_invalid``."""
    try:
        data = parse_toml(text)
    except ValueError as exc:  # tomllib.TOMLDecodeError
        raise _invalid(source, f"is not valid TOML ({exc})") from None
    except RecursionError:
        raise _invalid(source, "is nested too deeply to read") from None
    tables = data.get("key", [])
    if set(data) - {"key"} or not isinstance(tables, list):
        raise _invalid(source, "must hold only [[key]] tables")
    return [_entry(table, source, number) for number, table in enumerate(tables, start=1)]


def read_trust_file(path: Path, *, required: bool = False) -> list[TrustEntry]:
    """Read one trust file; a missing file is an empty list unless ``required``."""
    try:
        text = path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        if required:
            raise _invalid(str(path), "does not exist") from None
        return []
    except (OSError, UnicodeDecodeError):
        raise _invalid(str(path), "could not be read as UTF-8 text") from None
    return parse_trust(text, str(path))


def user_trust_dir(env: Mapping[str, str], home: Path) -> Path:
    """The user overlay directory: ``$AGENTGOVERN_HOME``, else ``~/.agentgovern`` (as ``config`` does)."""
    configured = env.get("AGENTGOVERN_HOME", "")
    return Path(configured) if configured else home / ".agentgovern"


# ------------------------------------------------------------------------------------- the store


@dataclass(frozen=True)
class TrustStore:
    """The merged entries of the repo file and the overlay. Implements ``checkpoints.TrustCheck``."""

    entries: tuple[TrustEntry, ...] = field(default=())

    def __init__(self, entries: Sequence[TrustEntry] = ()) -> None:
        object.__setattr__(self, "entries", tuple(entries))

    @classmethod
    def load(cls, store: Path | None, user_dir: Path | None, *, pin: Path | None = None) -> TrustStore:
        """Read ``<store>/trust.toml`` then ``<user_dir>/trust.toml``, or only ``pin`` when given."""
        if pin is not None:
            return cls(read_trust_file(pin, required=True))
        files: list[Path] = []
        for directory in (store, user_dir):
            if directory is not None and (directory / TRUST_FILE) not in files:
                files.append(directory / TRUST_FILE)
        return cls([e for path in files for e in read_trust_file(path)])

    def revoked_at(self, key_id: str) -> datetime | None:
        """Earliest ``revoked_at`` of this key, or ``None`` (any file's revocation wins)."""
        times = [e.revoked_at for e in self.entries if e.key_id == key_id and e.revoked_at is not None]
        return min(times, default=None)

    def accepted_by(self, key_id: str, purpose: str, at: str | datetime) -> TrustEntry | None:
        """The entry that vouches for ``key_id`` for ``purpose`` at ``at``, or ``None`` (fail closed)."""
        when = parse_time(at)
        if when is None:
            return None
        revoked = self.revoked_at(key_id)
        if revoked is not None and when >= revoked:
            return None
        for item in self.entries:
            if item.key_id == key_id and item.purpose == purpose and item.covers(when):
                return item
        return None

    def accepts(self, key_id: str, purpose: str, at: str | datetime) -> bool:
        """PRD 20 §3: is ``key_id`` accepted for ``purpose`` at the time ``at``?"""
        return self.accepted_by(key_id, purpose, at) is not None


# --------------------------------------------------------------------------- published keys (K8)


def published_path(store: Path, key_id: str) -> Path:
    """``<store>/keys/published/<key_id>.pub``; ``key_id`` must be a safe identifier."""
    if not is_safe_identifier(key_id):
        raise AgentgovernError(
            "identifier_invalid",
            what=f"{key_id!r} is not a valid key id",
            now="No key path was made",
            next_step="Use the key_id printed when the key was created",
        )
    return store / KEYS_DIR / PUBLISHED_DIR / f"{key_id}.pub"


def publish_key(store: Path, record: KeyRecord) -> Path:
    """Write the public record to ``keys/published/``; the same record again is a no-op, a different
    record for an existing key_id is refused. Published keys are never deleted or overwritten (K8)."""
    target = published_path(store, record.key_id)
    body = (sorted_json(record.to_dict()) + "\n").encode("utf-8")
    ensure_dir(store, KEYS_DIR)
    if not target.parent.is_dir():
        make_private_dir(target.parent)
    if target.exists():
        if target.read_bytes() == body:
            return target
        raise AgentgovernError(
            "init_conflict",
            what=f"A different published key file already exists for {record.key_id}",
            now="It was left as it was",
            next_step="Check that file by hand; published keys are never overwritten",
        )
    create_file(target, body)
    return target


def _read_published(store: Path, key_id: str) -> bytes | None:
    """The public key bytes in a published file; ``b""`` when the file is there but unreadable."""
    try:
        text = published_path(store, key_id).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError):
        return b""
    try:
        return b64u_decode(str(json.loads(text)["public_key"]))
    except (ValueError, KeyError, TypeError):
        return b""


def resolve_public_key(store: Path, key_id: str, extra: Mapping[str, bytes] | None = None) -> bytes | None:
    """The raw public key for ``key_id``, or ``None`` (the caller reports ``key unavailable``).

    Looks in ``keys/published/<key_id>.pub``, then the installation's own ``secrets/key-<key_id>.json``
    (public half only), then ``extra`` (keys the caller already holds, e.g. from rotation records). A
    published file that is present but not a usable key resolves to ``b""`` so verification reports the
    signature ``invalid``, not ``key unavailable``. A ``key_id`` that is not a safe identifier resolves to
    ``None`` and is never turned into a path. No private key file is ever opened.
    """
    if not is_safe_identifier(key_id):
        return None
    found = _read_published(store, key_id)
    if found is not None:
        return found
    try:
        return read_record(store, key_id).public_raw()
    except AgentgovernError:
        pass
    return None if extra is None else extra.get(key_id)
