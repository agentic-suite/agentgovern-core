"""Sampling rule (2.14, IN-35, design/intake.md §22).

The unit is the session: its bucket is ``keyed_digest(key, session_id)`` mod 10,000, so a session is
kept or sampled out as a whole and the same key always gives the same answer (no randomness).
Only a short positive list of ordinary records may ever be sampled out. Anything else, including any
event type this module does not know, is kept: when in doubt, record.

Sampled-out records are counted per step type (``step:<step_type>``; the event type for other
records) and reported once per run end as a
``sampling-summary`` payload (``gap:sampled``). The key is the caller's (``dedup.local_key``).
"""

from __future__ import annotations

from dataclasses import dataclass

from agentgovern.record.ledger.dedup import keyed_digest

#: Sessions are split into this many buckets; ``[capture] sample_per_10000`` is a share of them.
BUCKETS = 10_000

_DIGEST_PREFIX = "hmac-sha256:"


@dataclass(frozen=True)
class Candidate:
    """The facts about one record that decide whether it may be sampled out."""

    event_type: str
    outcome: str | None = None  # decision outcome, for decision records
    ok: bool | None = None  # tool.result
    step_type: str | None = None  # step
    status: str | None = None  # step
    redaction_hits: int = 0
    secret_detected: bool = False
    error: bool = False


def is_sampleable(cand: Candidate) -> bool:
    """True only for an ordinary record: an allow decision, an ok result or step, or usage.

    Any redaction hit, secret detection or error, and any approval step, makes it unsampleable.
    """
    if cand.redaction_hits or cand.secret_detected or cand.error:
        return False
    if cand.event_type == "decision.evaluated":
        return cand.outcome == "allow"
    if cand.event_type == "tool.result":
        return cand.ok is True
    if cand.event_type == "step":
        return cand.status == "ok" and cand.step_type is not None and cand.step_type != "approval"
    return cand.event_type == "usage"


class Sampler:
    """Deterministic per-session sampler that counts what it drops."""

    def __init__(self, key: bytes, sample_per_10000: int) -> None:
        if sample_per_10000 < 1:
            raise ValueError("sample_per_10000 must be at least 1")
        self._key = key
        self._share = sample_per_10000
        self._counts: dict[str, dict[str, int]] = {}

    def session_kept(self, session_id: str) -> bool:
        """Whether the session is in the sampled share (all of its records are kept)."""
        if self._share >= BUCKETS:
            return True
        digest = keyed_digest(self._key, session_id)
        return int(digest[len(_DIGEST_PREFIX) :], 16) % BUCKETS < self._share

    def admit(self, session_id: str, cand: Candidate) -> bool:
        """True to record the record; False to drop it (and count it for the run's summary)."""
        if not is_sampleable(cand) or self.session_kept(session_id):
            return True
        counts = self._counts.setdefault(session_id, {})
        key = f"step:{cand.step_type}" if cand.event_type == "step" else cand.event_type
        counts[key] = counts.get(key, 0) + 1
        return False

    def take_summary(self, session_id: str) -> dict[str, dict[str, int]] | None:
        """The ``sampling-summary`` payload for the session, once; None if nothing was dropped."""
        counts = self._counts.pop(session_id, None)
        return {"counts": counts} if counts else None
