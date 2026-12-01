"""The ledger envelope ``agentgovern.event.v1`` and its hash rule (design/ledger.md §3, PRD 14 §8).

Hashed bytes come only from ``canonical`` (invariant I10). The hash covers
``{seq, ts, type, ctx, payload_digest, prev_hash}`` and never ``payload`` or ``tombstone`` (D-11), so
nulling a payload leaves every ``hash`` valid.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from agentgovern import canonical
from agentgovern.errors import AgentgovernError

SCHEMA = "agentgovern.event.v1"

#: Genesis ``prev_hash`` (Q1): same shape as every digest, all zeros. Tier 0.
GENESIS_PREV = "sha256:" + "0" * 64

#: Event types the chain itself understands (Q3).
GENESIS_TYPE = "agentgovern.ledger.genesis.v1"
TOMBSTONED_TYPE = "agentgovern.ledger.tombstoned.v1"
PURGED_TYPE = "agentgovern.session.purged.v1"
GAP_TYPE = "agentgovern.recording-gap.v1"

#: Store format versions this build reads (design §3.7).
STORE_FORMAT = 1
SUPPORTED_FORMATS: frozenset[int] = frozenset({1})

#: Hash coverage, defined in this one place.
HASHED_FIELDS: tuple[str, ...] = ("seq", "ts", "type", "ctx", "payload_digest", "prev_hash")
REQUIRED_FIELDS: tuple[str, ...] = (*HASHED_FIELDS, "payload", "hash", "tombstone")
#: A tombstone is exactly these (design §3.6).
TOMBSTONE_FIELDS: tuple[str, ...] = ("reason", "at", "hold_checked")

#: The ledger refuses a canonical record above this multiple of ``max_record_bytes`` (Q17).
RECORD_CEILING_FACTOR = 4

DIGEST_RE = re.compile(r"\Asha256:[0-9a-f]{64}\Z")
TS_RE = re.compile(r"\A\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z\Z")


def ts_text(moment: datetime) -> str:
    """Hashed text of a timestamp (Q2): ``YYYY-MM-DDTHH:MM:SS.ffffffZ``, always UTC."""
    if moment.tzinfo is None:
        raise ValueError("a ledger timestamp must be timezone-aware")
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def payload_digest(payload: Mapping[str, Any]) -> str:
    """Digest of the (already redacted) payload object."""
    return canonical.digest(payload)


def hash_of(  # noqa: PLR0913 - the six hash-covered fields
    *,
    seq: int,
    ts: str,
    type: str,
    ctx: Mapping[str, Any] | None,
    digest: str,
    prev_hash: str,
) -> str:
    """The record hash: digest of exactly the six covered fields (``digest`` is ``payload_digest``)."""
    return canonical.digest(
        {
            "seq": seq,
            "ts": ts,
            "type": type,
            "ctx": ctx,
            "payload_digest": digest,
            "prev_hash": prev_hash,
        }
    )


def hash_of_record(record: Mapping[str, Any]) -> str:
    """Recompute the hash of a raw record dict from its covered fields (never from ``hash``)."""
    return canonical.digest({name: record[name] for name in HASHED_FIELDS})


@dataclass(frozen=True)
class Envelope:
    """One ledger record. ``payload`` is ``None`` only after tombstoning."""

    seq: int
    ts: str
    type: str
    ctx: Mapping[str, Any] | None
    payload: Mapping[str, Any] | None
    payload_digest: str
    prev_hash: str
    hash: str
    tombstone: Mapping[str, Any] | None = None

    @classmethod
    def build(  # noqa: PLR0913 - one argument per envelope input
        cls,
        *,
        seq: int,
        ts: str | datetime,
        type: str,
        payload: Mapping[str, Any],
        prev_hash: str,
        ctx: Mapping[str, Any] | None = None,
    ) -> Envelope:
        """Seal a live record: compute ``payload_digest`` then ``hash``. Redaction is the caller's step."""
        text = ts_text(ts) if isinstance(ts, datetime) else ts
        digest = payload_digest(payload)
        return cls(
            seq=seq,
            ts=text,
            type=type,
            ctx=ctx,
            payload=payload,
            payload_digest=digest,
            prev_hash=prev_hash,
            hash=hash_of(seq=seq, ts=text, type=type, ctx=ctx, digest=digest, prev_hash=prev_hash),
        )

    def to_dict(self) -> dict[str, Any]:
        """Plain dict of all nine fields."""
        return {
            "seq": self.seq,
            "ts": self.ts,
            "type": self.type,
            "ctx": self.ctx,
            "payload": self.payload,
            "payload_digest": self.payload_digest,
            "prev_hash": self.prev_hash,
            "hash": self.hash,
            "tombstone": self.tombstone,
        }

    def to_line(self) -> bytes:
        """The line a sink stores: canonical bytes plus a newline."""
        return canonical.canonical_bytes(self.to_dict()) + b"\n"


def check_size(line: bytes, max_record_bytes: int) -> None:
    """Refuse a record above the hard ceiling (Q17, fail closed)."""
    ceiling = RECORD_CEILING_FACTOR * max_record_bytes
    if len(line) > ceiling:
        raise AgentgovernError(
            "record_too_large",
            what=f"A ledger record is {len(line)} bytes, above the {ceiling} byte ceiling.",
            now="Nothing was written.",
            next_step="Truncate the payload at intake or raise [capture] max_record_bytes.",
        )
