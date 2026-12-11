"""The real approval stage behind a fake terminal principal (6.24; design/approve.md §18.2).

``StageHarness`` is what the conformance runner's approve cases and the live leg talk to. Nothing in it is
faked but the person. The request is raised by the one :class:`~agentgovern.approve.intake.ApprovalIntake`
into the SQLite store, the answer goes through the real :class:`~agentgovern.approve.answer.AnswerPipeline`
(a claim the store issued, the roster of the routing, the typed confirmation, the ledger transaction), and the
enforcer uses the approval with ``lifecycle.consume``, which computes the identity, checks the deadline and
the ledger cross-check and consumes it once. The clock is a ``FakeClock``, so a deadline passes on demand.

``StageFrames`` answers the four library frames (``ask``, ``resolve``, ``consume``, ``cancel``) with
:class:`~agentgovern.approve.frames.ApprovalFrames`, the code the pipeline routes those frames to, so the
guard above it meets the same replies the daemon gives. Only the person is faked: ``answer`` plays what the
terminal channel does once a person is authenticated, a principal that is on the roster of the routing.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from agentgovern.action import Action
from agentgovern.approve import lifecycle
from agentgovern.approve.answer import AnswerPipeline, Arrival, ConfigRoster
from agentgovern.approve.claims import ClaimChecker
from agentgovern.approve.frames import ApprovalFrames, FrameBad, FrameRefused
from agentgovern.approve.guard import confirmation_phrase
from agentgovern.approve.intake import ApprovalIntake
from agentgovern.decision import Criticality, Decision, Outcome
from agentgovern.intake.library import LibraryError
from agentgovern.testing.conformance.runner import Raised, Used
from tests.approve.intake_support import make_routing
from tests.approve.store.support import Env, open_env

PRINCIPAL = "terminal-approver"
CHANNEL = "terminal"


def ask_decision() -> Decision:
    """The ``ask`` a policy returns for the call (the stage routes it by its reason code and class)."""
    return Decision(
        outcome=Outcome.ASK,
        reason_code="human_gate_required",
        criticality=Criticality.HIGH,
        explanation="A human gate.",
    )


class StageHarness:
    """Satisfies :class:`agentgovern.testing.conformance.runner.ApproveHarness`."""

    def __init__(self, root: Path) -> None:
        self.env: Env = open_env(root)
        routing = make_routing(members=(PRINCIPAL,))
        self.intake = ApprovalIntake(self.env.store, routing)
        self.frames = ApprovalFrames(self.intake, lambda _action, _ctx: ask_decision())
        self.answers = AnswerPipeline(
            self.env.store, ConfigRoster(lambda: routing), claims=ClaimChecker(self.env.store)
        )

    def close(self) -> None:
        self.env.close()

    # ---- ApproveHarness ----------------------------------------------------------------------

    def ask(self, action: Action) -> Raised:
        record = self.intake.ask(action, action.ctx, ask_decision())
        return Raised(record.request_id, record.state.value == "pending")

    def answer(self, request_id: str, value: Literal["approve", "deny"]) -> None:
        """What a terminal approver does: open the claim, then answer it through the pipeline."""
        record = self.env.store.read(request_id)
        if record is None:
            raise RuntimeError("the answer was unknown")
        arrival = Arrival(channel=CHANNEL, principal=PRINCIPAL, peer_uid_ok=True, tty=True)
        claim = self.answers.open(request_id, arrival)
        body: dict[str, Any] = {
            "request_id": request_id,
            "claim": claim.wire(),
            "action_identity": record.action_identity,
            "value": value,
        }
        phrase = confirmation_phrase(record)
        if value == "approve" and phrase is not None:
            body["confirmation"] = phrase
        if value == "deny":
            body["reason"] = "not this one"
        done = self.answers.answer(body, arrival)
        if not done.accepted:
            raise RuntimeError(f"the answer was {done.status}")

    def use(self, action: Action, request_id: str) -> Used:
        used = lifecycle.consume(self.env.store, request_id, action)
        return Used(used.allow, used.reason_code)

    def expire(self, request_id: str) -> None:
        """Move the clock past the deadline of ``request_id`` (each class has its own)."""
        record = self.env.store.read(request_id)
        if record is None:
            raise RuntimeError("no such request")
        left = datetime.fromisoformat(record.expires_at) - self.env.clock.now()
        self.env.advance(left.total_seconds() + 1)


class StageFrames:
    """The approval frames of ``tests/approve/frames.py`` over the real stage (the live leg).

    ``LedgerRecorder(lambda: StageFrames(...))`` is what the pipeline's library gives the LangGraph guard:
    the same four frames, answered by the same code. A frame it refuses is a ``LibraryError`` with the
    refusal's reason code, as the library raises it for the pipeline's refused reply.
    """

    def __init__(self, harness: StageHarness) -> None:
        self.harness = harness
        self.calls: list[tuple[str, dict[str, Any]]] = []

    @property
    def store(self) -> Any:
        return self.harness.env.store

    def call(self, op: str, **body: Any) -> dict[str, Any]:
        self.calls.append((op, body))
        handler = getattr(self.harness.frames, op)
        try:
            result: dict[str, Any] = handler(body)
        except FrameRefused as refused:
            raise LibraryError(refused.reason, refused.message) from None
        except FrameBad as bad:
            raise LibraryError("socket_protocol_error", str(bad)) from None
        return result

    def count(self, op: str) -> int:
        return sum(1 for name, _ in self.calls if name == op)

    # ---- the person ----------------------------------------------------------------------------

    def answer(self, request_id: str, value: str = "approve") -> bool:
        """What a terminal approver does; True when the answer was committed."""
        try:
            self.harness.answer(request_id, value)  # type: ignore[arg-type]
        except RuntimeError:
            return False
        return True

    def expire(self, request_id: str) -> None:
        self.harness.expire(request_id)
