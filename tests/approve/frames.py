"""An in-memory stand-in for the approval frame operations (6.24; design/approve.md §5.8, §6, §9).

The SDK and the LangGraph recorder reach the approval stage through four library frame operations that
the pipeline answers (``ask``, ``resolve``, ``consume`` and ``cancel``, next to ``evaluate``). This class
answers the same four, in memory, with the rules of the design: a request is bound to the identity of the
action, an identical ask inside the window is the same request (IN-63), an approval is consumed once (AP-2),
a deadline is a deny (AP-3) and a cancel never leaves a request pending (AP-7). It lets the SDK and the
guard be tested without a ledger, and it pins the frame contract the pipeline must meet:

``ask``       ``{ctx, action, expires_in?}`` (the stage decides the action itself; a ``decision`` is ignored)
              -> ``{request_id, action_identity, expires_at, resolution}``
``resolve``   ``{request_id, read: "status" | "enforcer"}`` -> ``{resolution}``
``consume``   ``{ctx, action, request_id}`` -> ``{outcome, reason_code, resolution}``
              (the stage computes the identity)
``cancel``    ``{request_id, run_id}`` -> ``{resolution}``

``answer`` stands in for the answer pipeline (design §12.3): a person answered.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from agentgovern.action import Action
from agentgovern.approve.contract import Resolution, ResolutionStatus, resolution_for
from agentgovern.approve.lifecycle import action_identity
from agentgovern.clock import FakeClock
from agentgovern.decision import Criticality, Decision, Outcome
from agentgovern.intake.library import LibraryError

DEFAULT_TTL = 300
PRINCIPAL = "approver@example.test"


@dataclass
class Row:
    request_id: str
    identity: str
    session_id: str
    run_id: str
    expires_at: datetime
    state: str = "pending"
    answered_by: str | None = None
    decided_at: datetime | None = None
    consumed: bool = False


def ask_decision(reason_code: str = "human_gate_required") -> Decision:
    return Decision(
        outcome=Outcome.ASK,
        reason_code=reason_code,
        criticality=Criticality.HIGH,
        explanation="A human gate.",
    )


class FakeStage:
    """What the pipeline does with the approval frames, kept in memory. ``calls`` lists every frame."""

    def __init__(self, decision: Decision | None = None, *, clock: FakeClock | None = None) -> None:
        self.clock = clock or FakeClock(datetime(2026, 12, 10, 12, 0, tzinfo=UTC))
        self.decision = decision or ask_decision()
        self.rows: dict[str, Row] = {}
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.failing: set[str] = set()

    # ---- the engine seam (``Library.call``) --------------------------------------------------

    def call(self, op: str, **body: Any) -> dict[str, Any]:
        self.calls.append((op, body))
        if op in self.failing:
            raise LibraryError("audit_sink_error", f"{op} failed")
        handler = getattr(self, f"_op_{op}", None)
        if handler is None:
            raise LibraryError("audit_sink_error", f"unknown library operation {op}")
        result: dict[str, Any] = handler(**body)
        return result

    def count(self, op: str) -> int:
        return sum(1 for name, _ in self.calls if name == op)

    # ---- the frames --------------------------------------------------------------------------

    def _op_evaluate(self, **_body: Any) -> dict[str, Any]:
        return {"decision": self.decision.model_dump(mode="json")}

    def _op_decision(self, **_body: Any) -> dict[str, Any]:
        return {"decision": self.decision.model_dump(mode="json"), "seq": 1}

    def _op_ask(
        self, *, ctx: dict[str, Any], action: dict[str, Any], expires_in: int | None = None, **_x: Any
    ) -> dict[str, Any]:
        built = Action.model_validate(action)
        if self.decision.outcome is Outcome.DENY:  # the stage decides the action itself: a deny is refused
            raise LibraryError(self.decision.reason_code, "A policy deny raises no approval request.")
        identity = action_identity(built)
        found = next(
            (
                r
                for r in self.rows.values()
                if r.identity == identity
                and r.session_id == ctx["session_id"]
                and self.clock.now() < r.expires_at
                and not r.consumed
            ),
            None,
        )
        if found is None:
            found = Row(
                request_id=f"req_{len(self.rows) + 1:016x}",
                identity=identity,
                session_id=ctx["session_id"],
                run_id=ctx["run_id"],
                expires_at=self.clock.now() + timedelta(seconds=min(expires_in or DEFAULT_TTL, DEFAULT_TTL)),
            )
            self.rows[found.request_id] = found
        return {
            "request_id": found.request_id,
            "action_identity": found.identity,
            "expires_at": found.expires_at.isoformat(),
            "resolution": self._document(found, "status"),
        }

    def _op_resolve(self, *, request_id: str, read: str = "enforcer") -> dict[str, Any]:
        row = self.rows.get(request_id)
        if row is None:
            return {
                "resolution": resolution_for("unknown", request_id=None, action_identity=None).model_dump(
                    mode="json"
                )
            }
        return {"resolution": self._document(row, read)}

    def _op_consume(self, *, ctx: dict[str, Any], action: dict[str, Any], request_id: str) -> dict[str, Any]:
        presented = action_identity(Action.model_validate(action))
        row = self.rows.get(request_id)
        if row is None:
            return {"outcome": "deny", "reason_code": "deny_request_unknown", "resolution": None}
        self._expire(row)
        document = self._document(row, "enforcer")
        if row.identity != presented:
            return {"outcome": "deny", "reason_code": "deny_action_identity_mismatch", "resolution": document}
        if row.state != "approved":
            code = document["reason_code"]
            return {"outcome": "deny", "reason_code": code, "resolution": document}
        if row.consumed:
            return {"outcome": "deny", "reason_code": "request_not_decisionable", "resolution": None}
        if self.clock.now() >= row.expires_at:  # §9.2: an approval expires with its request
            return {"outcome": "deny", "reason_code": "human_approval_timeout", "resolution": None}
        row.consumed = True
        return {"outcome": "allow", "reason_code": "allow_approved", "resolution": document}

    def _op_cancel(self, *, request_id: str, run_id: str | None) -> dict[str, Any]:
        row = self.rows.get(request_id)
        if row is None or (run_id is not None and row.run_id != run_id):
            raise LibraryError("deny_request_unknown", "no such request for this run")
        self._expire(row)
        if row.state == "pending":
            row.state, row.decided_at = "cancelled", self.clock.now()
        return {"resolution": self._document(row, "enforcer")}

    # ---- the answer pipeline's stand-in ------------------------------------------------------

    def answer(self, request_id: str, value: str = "approve", principal: str = PRINCIPAL) -> bool:
        """A person answered. True when this answer won (first answer wins, §12.4)."""
        row = self.rows[request_id]
        self._expire(row)
        if row.state != "pending":
            return False
        row.state = "approved" if value == "approve" else "denied"
        row.answered_by, row.decided_at = principal, self.clock.now()
        return True

    def expire(self, request_id: str) -> None:
        """Move the clock past the deadline of ``request_id``."""
        self.clock.advance(self.rows[request_id].expires_at - self.clock.now() + timedelta(seconds=1))

    # ---- helpers -----------------------------------------------------------------------------

    def _expire(self, row: Row) -> None:
        if row.state == "pending" and self.clock.now() >= row.expires_at:
            row.state, row.decided_at = "expired", self.clock.now()

    def _document(self, row: Row, read: str) -> dict[str, Any]:
        self._expire(row)
        status: ResolutionStatus = row.state  # type: ignore[assignment]
        human = status in {"approved", "denied"}
        doc: Resolution = resolution_for(
            status,
            request_id=row.request_id,
            action_identity=row.identity,
            decided_at=row.decided_at.isoformat() if row.decided_at else None,
            answered_by=row.answered_by if human else None,
            read="status" if read == "status" else "enforcer",
        )
        return doc.model_dump(mode="json")
