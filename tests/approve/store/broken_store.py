"""A deliberately broken store driver: the store conformance suite must fail it (AP-1, design §8.6).

Every defect is one the suite exists to catch:

* it declares ``multi_writer`` but its compare-and-set reads, waits and then writes without a guard, so
  several callers win (the case 7 driver: declared flag, failed CAS);
* ``create_or_get_by_identity`` has no dedup, so two identical asks make two requests;
* ``consume_claim`` never marks the claim used, so one claim answers many times.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from agentgovern.approve.contract import ApprovalRecord, Quorum, Request, Trust
from agentgovern.approve.store import Admit, ClaimResult, Created, StoreDriver
from agentgovern.approve.store.sqlite import SqliteApprovalStore
from agentgovern.clock import TimeGuard
from agentgovern.record.ledger.writer import Ledger


class BrokenStore(SqliteApprovalStore):
    capabilities = frozenset({"single_writer", "multi_writer"})

    @classmethod
    def open(cls, store_root: Path, ledger: Ledger, guard: TimeGuard) -> BrokenStore:
        return cls(store_root, ledger, guard)

    def create(  # noqa: PLR0913 - the signature of the store it stands in for
        self,
        req: Request,
        *,
        trust: Mapping[str, Trust] | None = None,
        quorum: Quorum | None = None,
        warn_at: str | None = None,
        escalate_at: str | None = None,
        admit: Admit | None = None,
    ) -> Created:
        distinct = req.ctx.model_copy(update={"session_id": f"{req.ctx.session_id}#{uuid.uuid4().hex}"})
        return super().create(
            req.model_copy(update={"ctx": distinct}),
            trust=trust,
            quorum=quorum,
            warn_at=warn_at,
            escalate_at=escalate_at,
            admit=admit,
        )

    def cas_status(self, request_id: str, expect: str, new: str, **_kw: Any) -> bool:
        record: ApprovalRecord | None = self.read(request_id)
        if record is None or record.state.value != expect:
            return False
        time.sleep(0.02)  # the window one transaction closes
        con = self._connect()
        try:
            con.execute("UPDATE requests SET state = ? WHERE request_id = ?", (new, request_id))
        finally:
            con.close()
        return True

    def consume_claim(self, claim_id: str, secret: bytes) -> ClaimResult:
        return self.check_claim(claim_id, secret)


BROKEN = StoreDriver("broken", BrokenStore.open, ref="tests.approve.store.broken_store:BROKEN")
