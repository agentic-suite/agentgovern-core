"""Builders for the claim tests (6.12): a store with a claim checker, and the snapshot of what a failed
answer must not change (AP-21)."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentgovern.approve.claims import Attempts, ClaimChecker
from agentgovern.approve.contract import ApprovalRecord, Quorum
from agentgovern.approve.store import Claim
from agentgovern.approve.store.sqlite import DB_NAME, SqliteApprovalStore
from tests.approve.store.support import CHANNEL, Env, make_request, open_env, vouched_class

__all__ = ["ClaimRig", "open_claim_rig"]


@dataclass
class ClaimRig:
    env: Env
    claims: ClaimChecker

    @property
    def store(self) -> SqliteApprovalStore:
        return self.env.store

    def request(
        self, quorum: Quorum | None = None, identity: str | None = None, **over: Any
    ) -> ApprovalRecord:
        """A pending request. ``over`` are producer fields; ``**{"class": "bulk"}`` changes the class."""
        return self.env.store.create_or_get_by_identity(make_request(identity, **over), quorum=quorum)

    def request_of_class(self, cls: str, identity: str | None = None) -> ApprovalRecord:
        """A pending request of the class ``cls`` (the producer field is named ``class``)."""
        request = make_request(identity, **{"class": cls})
        return self.env.store.create_or_get_by_identity(request, trust=vouched_class(request))

    def claim(self, record: ApprovalRecord, *, channel: str = CHANNEL, tier: int | None = None) -> Claim:
        use = tier if tier is not None else record.tier
        return self.env.store.issue_claim(record.request_id, channel, use)

    def approval_state(self) -> dict[str, list[tuple[Any, ...]]]:
        """The three things AP-21 says a failed answer must not change: the request rows, the answers and
        the claims' ``used_at`` (and ``revoked_at``, which only escalation or a re-open may set)."""
        con = sqlite3.connect(self.env.root / "approvals" / DB_NAME)
        try:
            return {
                "requests": con.execute("SELECT * FROM requests ORDER BY request_id").fetchall(),
                "answers": con.execute("SELECT * FROM answers ORDER BY tx_id").fetchall(),
                "claims": con.execute(
                    "SELECT claim_id, used_us, revoked_us FROM claims ORDER BY claim_id"
                ).fetchall(),
            }
        finally:
            con.close()


def open_claim_rig(tmp_path: Path, *, attempts: Attempts | None = None) -> ClaimRig:
    env = open_env(tmp_path)
    return ClaimRig(env, ClaimChecker(env.store, attempts))
