"""Ledger-own events: genesis, tombstone, purge, recording gap, hook error, store access, key rotation.

Payload shapes follow design/ledger.md §3.6, §3.7, §7.1, §9 and §11.5. All of them are system
events: ``ctx`` may be ``null`` (Q4). ``chain.verify_chain`` reads ``seq`` and ``seqs`` from the
tombstone and purge payloads, so those names are fixed here.
"""

from __future__ import annotations

from typing import Any

from pydantic import ConfigDict, Field, StrictBool, StrictInt, model_validator

from agentgovern._model import Model
from agentgovern.record.events.registry import EventPayload


class LedgerGenesis(EventPayload):
    """Record 0: the store format version. The payload is exactly ``{"format": N}``."""

    model_config = ConfigDict(json_schema_extra={"additionalProperties": False})
    SCHEMA_ID = "agentgovern.ledger.genesis.v1"
    CTX_NULLABLE = True

    format: int = Field(strict=True, ge=1)

    @model_validator(mode="before")
    @classmethod
    def _exactly_format(cls, data: Any) -> Any:  # noqa: ANN401
        # The chain refuses a genesis with any other field, so the model does too, read or write.
        if isinstance(data, dict) and set(data) - {"format"}:
            raise ValueError(f"unknown field(s): {', '.join(sorted(map(str, set(data) - {'format'})))}")
        return data


class LedgerTombstoned(EventPayload):
    """A payload was nulled. Names the tombstoned record by ``seq`` (verify checks it)."""

    SCHEMA_ID = "agentgovern.ledger.tombstoned.v1"
    CTX_NULLABLE = True

    seq: int = Field(strict=True, ge=0)
    reason: str
    hold_checked: StrictBool


class SessionPurged(EventPayload):
    """A session's records were purged. Names every tombstoned record in ``seqs``."""

    SCHEMA_ID = "agentgovern.session.purged.v1"
    CTX_NULLABLE = True

    seqs: list[StrictInt]
    reason: str
    session_id: str | None = None


class TornTail(Model):
    bytes: int = Field(strict=True, ge=0)
    digest: str


class RecordingGap(EventPayload):
    """A span in which nothing was recorded (an unclean stop). One per outage."""

    SCHEMA_ID = "agentgovern.recording-gap.v1"
    CTX_NULLABLE = True

    from_: str = Field(alias="from")
    to: str
    last_seq: int = Field(strict=True, ge=0)
    cause: str
    torn_tail: TornTail | None = None
    previous_pid: StrictInt | None = None


class HookError(EventPayload):
    """Undecodable input was saved to the rejects store; the bytes are not in the ledger."""

    SCHEMA_ID = "agentgovern.hook-error.v1"
    CTX_NULLABLE = True

    reject_id: str
    size: int = Field(strict=True, ge=0)
    digest: str
    reason: str


class StoreAccess(EventPayload):
    """Someone read protected store content (for example ``rejects inspect --raw``)."""

    SCHEMA_ID = "agentgovern.store-access.v1"
    CTX_NULLABLE = True

    reject_id: str | None = None
    action: str | None = None


class KeyRotated(EventPayload):
    """A signing key was replaced. Signed by both keys (design §11.5)."""

    SCHEMA_ID = "agentgovern.key.rotated.v1"
    CTX_NULLABLE = True

    purpose: str
    old_key_id: str
    new_key_id: str
    new_public_key: str
    alg: str
    rotated_at: str
    sig_old: str
    sig_new: str


EVENTS: tuple[type[EventPayload], ...] = (
    LedgerGenesis,
    LedgerTombstoned,
    SessionPurged,
    RecordingGap,
    HookError,
    StoreAccess,
    KeyRotated,
)
