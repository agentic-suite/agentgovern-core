"""Approval intake: an ``ask`` decision becomes one request (6.2, IN-60; design/approve.md §5.6, Q5).

:meth:`ApprovalIntake.raise_request` is what ``Pipeline._decide`` calls for an ``ask`` that a shadow policy
does not let through. It builds the request from the :class:`~agentgovern.action.Action`, the run context and
the :class:`~agentgovern.decision.Decision`, in this order:

1. the approval **class** (Q1) and its deadline from the trusted routing (Q3, Q7);
2. the **identity** of the action (§9, :func:`agentgovern.approve.lifecycle.action_identity`) and the
   deadlines (:func:`agentgovern.approve.scheduler.plan_deadlines`, Q3);
3. the request document: everything the decision stage vouches for is filled from the decision itself, so
   those fields are ``trusted`` (§5.5), including ``matched_rule``; the session tail is the last 5 decisions
   of the session read from the ledger (Q13(a)); then :func:`validate_request` (shape, redaction, size);
4. one idempotent create in the store (IN-63, Q22): the same identity in the same session returns the same
   request, with no new event and no new delivery job (6.4).

**Routing check (IN-65).** Before anything is stored the class is resolved to its tiers, rosters and
channels (:meth:`~agentgovern.config.ApprovalRouting.validate`). A class with no enabled channel that can
answer is ``channel_not_configured`` and nothing is stored; a class with no approver is ``config_invalid``.
A channel that is configured but down passes: delivery fails later as an event and the deadline still
applies.

**One request, one event, one job (IN-63).** :meth:`ApprovalStore.create` says which call created the
request. Only that call writes ``approval.requested`` and publishes the ``deliver`` job, so any number of
concurrent identical asks give one of each.

**Flood control (6.22, §16).** With a :class:`~agentgovern.approve.flood.FloodControl`, a new request is
offered to it inside the create transaction, after the identity lookup and the routing check. A denied ask is
stored ``flood_denied`` and answered ``flood_throttled``; it writes no ``approval.requested`` and no delivery
job. The call that opens a trip makes the trip's one digest job.

What the caller gets back is a :class:`Raised` whose ``decision`` is what the pipeline records and answers.
It always carries the request id in ``Decision.ask_id``. The deny-then-retry flow of Q5(a) is the same code
path for every harness, because Claude Code's guard hook cannot wait for a human (100 ms):

* the **first** ask raises a request and is denied ``human_approval_required``; the refusal text tells the
  agent to stop and ask the user to approve ``req_...`` with ``agentgovern pending``, then retry;
* a **retry while the request is pending** finds the same request (an IN-63 hit) and is denied
  ``deny_request_pending`` with the same text; it notifies nobody;
* a **retry after approval** finds the ``approved``, unconsumed, unexpired request of the same session,
  consumes it (single use, §9.2) and is **allowed once**, ``allow_approved``;
* a retry after a human deny, a cancel or a flood denial finds that request, resolved, and is denied with its
  reason; nobody is asked again (Q22).

A request the stage cannot raise (a config error, a store or ledger failure) raises an ``AgentgovernError``
and nothing is left half done: the pipeline turns it into a deny (I1).

Two more doors share the same steps. :meth:`ApprovalIntake.ask` is the library ``ask()`` (§5.8, Q6 (a)): it
finds or raises the request but never uses an approval, because the caller wants the request and the enforcer
that runs the call is a different step (``consume``). :meth:`ApprovalIntake.submit` is the ``create`` op of
the ``ask`` socket phase (§14.4): a producer's own ``approval-request/1.0`` document, in which nothing is
trusted (§5.5), the deadline is clamped to the class floor and ceiling (§10.2, Q3), and the identity is the
stage's own computation from the keyed digest of the producer's arguments (§9.1, AP-2).
"""

from __future__ import annotations

import contextlib
import dataclasses
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Final, Literal

from agentgovern.approve import lifecycle
from agentgovern.approve.bus import Bus, new_job
from agentgovern.approve.contract import (
    ApprovalRecord,
    BlastRadius,
    Request,
    RequestRejected,
    SessionTailItem,
    State,
    Trust,
    TrustSource,
    approval_class_for,
    resolution_for,
    validate_request,
)
from agentgovern.approve.flood import digest_job
from agentgovern.approve.scheduler import Deadlines, plan_deadlines
from agentgovern.approve.store import ApprovalStore, Created, Event, Trip
from agentgovern.decide.context import declared_action_class
from agentgovern.decide.refusal import refusal_code
from agentgovern.decision import Decision, Outcome
from agentgovern.errors import AgentgovernError
from agentgovern.record import tail as session_tail

if TYPE_CHECKING:
    from agentgovern.action import Action
    from agentgovern.approve.flood import FloodControl
    from agentgovern.clock import Clock
    from agentgovern.config import ApprovalRouting, ClassRouting
    from agentgovern.context import RunContext

__all__ = [
    "REQUESTED_TYPE",
    "ApprovalIntake",
    "Raised",
    "TailReader",
]

REQUESTED_TYPE: Final = "agentgovern.approval.requested.v1"
#: Stands in for ``action_identity`` while a producer's document is checked, before the stage computes it.
_PENDING_IDENTITY: Final = "sha256:" + "0" * 64
#: ``tail(store, session_id)``: the session's last decisions, oldest first (Q13(a)).
TailReader = Callable[[ApprovalStore, str], list[SessionTailItem]]

#: How the call was answered: a request ``raised`` by this call; an earlier one still ``pending``; an
#: approval ``consumed`` (allowed once); an earlier one already ``resolved`` without approval; an approval
#: that could not be consumed (``spent``: used, or past its deadline); a new ask the flood control denied
#: (``flooded``, §16).
Kind = Literal["raised", "pending", "consumed", "resolved", "spent", "flooded"]

_RAISED_TEXT: Final = "An approval request was raised, so the call is denied until a human approves it."
_APPROVED_TEXT: Final = "A human approved this exact action, so it is allowed once."
_FLOOD_TEXT: Final = "Too many approval requests came in at once, so this one was denied."
_SPENT_TEXT: Final = "The approval for this action was already used or has run out, so it is denied."


@dataclass(frozen=True)
class Raised:
    """What :meth:`ApprovalIntake.raise_request` did."""

    #: What the pipeline records and answers: an allow for a consumed approval, else a deny. Its ``ask_id``
    #: is always the request id.
    decision: Decision
    kind: Kind
    record: ApprovalRecord

    @property
    def request_id(self) -> str:
        return self.record.request_id


@dataclass(frozen=True)
class _Opened:
    """A request after its one idempotent create: what the store said, the class route and the deadlines."""

    created: Created
    route: ClassRouting
    deadlines: Deadlines


def _recent(store: ApprovalStore, session_id: str) -> list[SessionTailItem]:
    """The last decisions of the session from the ledger. Unreadable is an empty list: ``[unknown]`` on the
    card (I3), never a failure of the ask."""
    with contextlib.suppress(AgentgovernError, OSError, ValueError), store.commit_lock:
        return [
            SessionTailItem(title=d.title, outcome=d.outcome)
            for d in session_tail.recent_decisions(store.ledger, session_id)
        ]
    return []


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat()


def _blast_radius(declared: str | None, decision: Decision) -> BlastRadius:
    """Q13(a): reversibility from the declared or gate class only. Everything else stays ``unknown``."""
    if declared == "irreversible" or decision.reason_code == "irreversible_action":
        return BlastRadius(reversibility="irreversible")
    return BlastRadius()


def _answer(decision: Decision, request_id: str, outcome: Outcome, code: str, sentence: str) -> Decision:
    """``decision`` turned into the answer for this call: its rule, policy and criticality stay, so the
    record still names what asked; the code and the request id are the approval stage's."""
    base = decision.explanation.strip().rstrip(".")
    return decision.model_copy(
        update={
            "outcome": outcome,
            "reason_code": code,
            "explanation": f"{base}. {sentence}" if base else sentence,
            "ask_id": request_id,
        }
    )


class ApprovalIntake:
    """The approval stage's front door. One per process, over one :class:`ApprovalStore`.

    ``routing`` is the trusted routing (rosters, ladders, channels, deadlines; Q7), read once at start.
    ``bus`` and ``clock`` are where the first delivery job goes (AP-95); without a bus no job is published.
    ``flood`` is the admission policy (§16); without it every ask is admitted. ``tail`` is a seam for tests;
    the default reads the ledger.
    """

    def __init__(  # noqa: PLR0913 - one keyword per seam a test may inject
        self,
        store: ApprovalStore,
        routing: ApprovalRouting,
        *,
        bus: Bus | None = None,
        clock: Clock | None = None,
        flood: FloodControl | None = None,
        tail: TailReader | None = None,
    ) -> None:
        if bus is not None and clock is None:
            raise ValueError("a bus needs a clock to stamp its jobs")
        self._store = store
        self._routing = routing
        self._bus = bus
        self._clock = clock
        self._flood = flood
        self._tail = tail if tail is not None else _recent

    @property
    def store(self) -> ApprovalStore:
        """The store this stage works over (the library frames and the answer path read it)."""
        return self._store

    # ------------------------------------------------------------------ run end (AP-7, Q23 (b))

    def cancel_run(self, run_id: str) -> int:
        """A run has ended: cancel the pending requests *it* raised, and only those (``ctx.run_id`` is
        ``run_id``). Each goes ``cancelled`` with ``request_cancelled`` and one ``approval.cancelled``
        event, so a human is never asked to approve an action whose agent is gone. A request another run
        raised, or one already resolved, is left alone. Returns how many this call cancelled."""
        return sum(
            lifecycle.transition(self._store, record.request_id, "cancel", caller="run-end")
            for record in self._store.list_pending()
            if record.ctx.run_id == run_id
        )

    # ------------------------------------------------------------------ raise

    def raise_request(
        self, action: Action, ctx: RunContext, decision: Decision, *, expires_in: int | None = None
    ) -> Raised:
        """Raise the request for an ``ask`` ``decision``, or find the one an identical ask raised.

        ``expires_in`` is the caller's own deadline in seconds (the library ``ask``), clamped between the
        class floor and ceiling (§10.2, Q3); without it the request gets the class deadline.

        Raises :class:`~agentgovern.errors.AgentgovernError` when nothing could be raised
        (``request_invalid``, ``config_invalid``, ``audit_sink_error``, ``approval_store_unavailable``);
        nothing is stored in that case, or the half-made request is cancelled.
        """
        opened = self._open(action, ctx, decision, expires_in)
        created, route = opened.created, opened.route
        record = created.record
        if created.admission is not None and not created.admission.admit:
            return self._flooded(created, decision)
        if created.created:
            self._announce(record, route, opened.deadlines)
            return Raised(
                _answer(
                    decision,
                    record.request_id,
                    Outcome.DENY,
                    refusal_code(decision),
                    _RAISED_TEXT,
                ),
                "raised",
                record,
            )
        return self._existing(record, action, decision)

    def ask(
        self, action: Action, ctx: RunContext, decision: Decision, *, expires_in: int | None = None
    ) -> ApprovalRecord:
        """The library ``ask()`` (§5.8, Q6 (a)): the request for ``action``, raised or found, as it stands.

        It never uses an approval: an identical earlier request comes back whatever its state, unused, so the
        caller can wait on it, and the enforcer that runs the call consumes it in its own step. ``expires_in``
        is a producer's deadline in seconds, clamped between the class floor and ceiling (§10.2, Q3). A flood
        denial comes back as the ``flood_denied`` request it was stored as.
        """
        return self.ask_decided(action, ctx, decision, expires_in=expires_in)[0]

    def ask_decided(
        self, action: Action, ctx: RunContext, decision: Decision, *, expires_in: int | None = None
    ) -> tuple[ApprovalRecord, Decision]:
        """:meth:`ask`, and the decision the call ends in, for the pipeline to record (every decision is).

        It is always a deny that names the request (``ask_id``), as :meth:`raise_request` answers a call that
        is not approved, and it is never an allow: nothing is used here.
        """
        opened = self._open(action, ctx, decision, expires_in)
        created = opened.created
        record = created.record
        if created.admission is not None and not created.admission.admit:
            self._flood_effects(created)
            resolved = record.resolution
            code = "flood_throttled" if resolved is None else resolved.reason_code
            said = _FLOOD_TEXT if resolved is None else resolved.explanation
            return record, _answer(decision, record.request_id, Outcome.DENY, code, said)
        if created.created:
            self._announce(record, opened.route, opened.deadlines)
            return record, _answer(
                decision, record.request_id, Outcome.DENY, refusal_code(decision), _RAISED_TEXT
            )
        return record, self._seen(record, decision)

    @staticmethod
    def _seen(record: ApprovalRecord, decision: Decision) -> Decision:
        """The decision of an ask that found its request: it is still waiting (``pending``, or approved and
        not yet used) or it ended without an approval. Never an allow."""
        rid = record.request_id
        if record.state in (State.PENDING, State.APPROVED):
            said = resolution_for(
                "pending", request_id=rid, action_identity=record.action_identity, read="enforcer"
            )
            return _answer(decision, rid, Outcome.DENY, said.reason_code, said.explanation)
        resolved = record.resolution
        if resolved is None:
            return _answer(decision, rid, Outcome.DENY, "request_not_decisionable", _SPENT_TEXT)
        return _answer(decision, rid, Outcome.DENY, resolved.reason_code, resolved.explanation)

    def submit(self, body: Mapping[str, Any]) -> ApprovalRecord:
        """A producer's own ``approval-request/1.0`` document (the ``create`` op of §14.4).

        Nothing in it is trusted (§5.5): it is validated, redacted and size-checked (IN-64), its class is
        routed (IN-65), its deadline is clamped to the class floor and ceiling (§10.2), and the identical
        request in the same session is the one request (IN-63).

        The document carries no ``action_identity``: a producer holds no store key, so the stage computes it
        (§9.1, AP-2, I9). It takes the keyed ``args_digest`` of the producer's own unredacted ``arguments``
        and stores the identity built from that, with the arguments redacted. A document that carries an
        ``action_identity`` was written for an older contract and is ``request_invalid`` naming the field.
        """
        if "action_identity" in body:
            raise RequestRejected(
                "action_identity", "the daemon computes the identity; send the arguments and not this field"
            )
        # The identity is not known yet, so a placeholder of the same length stands in for it: the shape and
        # the size checks then see the document exactly as it will be stored.
        checked = validate_request(
            {**body, "action_identity": _PENDING_IDENTITY}, max_bytes=self._routing.max_request_bytes
        )
        digest = lifecycle.arguments_digest(self._store, body["arguments"])
        identity = lifecycle.action_identity(lifecycle.request_action(checked.request, digest))
        klass = checked.request.class_
        self._routing.validate(klass)
        route = self._route(klass)
        now = self._store.now()
        asked = datetime.fromisoformat(checked.request.expires_at)
        deadlines = plan_deadlines(route, now, asked)
        request = checked.request.model_copy(
            update={"action_identity": identity, "expires_at": _iso(deadlines.expires_at)}
        )
        created = self._create(request, checked.trust, route, now, deadlines)
        if created.admission is not None and not created.admission.admit:
            self._flood_effects(created)
        elif created.created:
            self._announce(created.record, route, deadlines)
        return created.record

    # ------------------------------------------------------------------ the steps raise and ask share

    def _open(self, action: Action, ctx: RunContext, decision: Decision, expires_in: int | None) -> _Opened:
        """Class, routing check, deadlines, the request document and one idempotent create (steps 1 to 4)."""
        declared = declared_action_class(action)
        klass = approval_class_for(
            rule_id=decision.matched_rule,
            reason_code=decision.reason_code,
            declared_class=declared,
            owner=self._routing.mapping,
        )
        self._routing.validate(klass)  # IN-65: before anything is stored
        route = self._route(klass)
        now = self._store.now()
        asked = None if expires_in is None else now + timedelta(seconds=expires_in)
        deadlines = plan_deadlines(route, now, asked)
        source = TrustSource.from_decision(
            decision, action, approval_class=klass, blast_radius=_blast_radius(declared, decision)
        )
        built = validate_request(
            self._body(action, ctx, source, deadlines),
            max_bytes=self._routing.max_request_bytes,
            source=source,
        )
        created = self._create(built.request, built.trust, route, now, deadlines)
        return _Opened(created, route, deadlines)

    def _create(
        self,
        request: Request,
        trust: Mapping[str, Trust],
        route: ClassRouting,
        now: datetime,
        deadlines: Deadlines,
    ) -> Created:
        return self._store.create(
            request,
            trust=trust,
            quorum=lifecycle.quorum_for(route),
            warn_at=None if deadlines.warn_at is None else _iso(deadlines.warn_at),
            escalate_at=self._escalate_at(route, now),
            admit=None if self._flood is None else self._flood.admit,
        )

    def _announce(self, record: ApprovalRecord, route: ClassRouting, deadlines: Deadlines) -> None:
        """What only the call that created the request does: its one event and its one delivery job."""
        self._record_requested(record, deadlines)
        self._publish_delivery(record, route)

    # ------------------------------------------------------------------ a flood denial (§16)

    def _flooded(self, created: Created, decision: Decision) -> Raised:
        """A new ask the flood control denied: stored ``flood_denied`` in the create transaction, so there is
        no ``approval.requested`` and no delivery. The trip's one event was queued in that commit and is sent
        now (it stays queued if the ledger is down); the call that opened the trip makes its one digest job.
        """
        record = created.record
        self._flood_effects(created)
        resolved = record.resolution
        code = "flood_throttled" if resolved is None else resolved.reason_code
        said = _FLOOD_TEXT if resolved is None else resolved.explanation
        return Raised(_answer(decision, record.request_id, Outcome.DENY, code, said), "flooded", record)

    def _flood_effects(self, created: Created) -> None:
        """The trip's one event, sent now, and its one digest job, made by the ask that opened the trip."""
        with contextlib.suppress(AgentgovernError, OSError):
            self._store.flush_outbox()
        trip = None if created.admission is None else created.admission.trip
        if created.admission is not None and created.admission.opened and trip is not None:
            self._publish_digest(trip)

    def _publish_digest(self, trip: Trip) -> None:
        """One digest job per trip, due when the window ends. Never fails the ask: a job the bus loses is
        rebuilt from the store at start (:func:`~agentgovern.approve.flood.republish_digests`)."""
        if self._bus is None or self._clock is None:
            return
        with contextlib.suppress(Exception):
            self._bus.publish(digest_job(self._clock, trip))

    # ------------------------------------------------------------------ an earlier request (IN-63, Q5)

    def _existing(self, record: ApprovalRecord, action: Action, decision: Decision) -> Raised:
        """An ask whose identity already has a request in this session inside its window (Q22)."""
        rid = record.request_id

        def answer(kind: Kind, outcome: Outcome, code: str, sentence: str) -> Raised:
            return Raised(_answer(decision, rid, outcome, code, sentence), kind, record)

        if record.state is State.APPROVED:
            # The store's window skips an approval that was consumed, so this one is unused. Single use: one
            # atomic update, so two concurrent retries cannot both run (§9.2). The binding also checks the
            # identity and the ledger's commit record (Q20).
            used = lifecycle.consume(self._store, rid, action)
            if used.allow:
                return answer("consumed", Outcome.ALLOW, "allow_approved", _APPROVED_TEXT)
            return answer("spent", Outcome.DENY, used.reason_code, _SPENT_TEXT)
        if record.state is State.PENDING:
            said = resolution_for(
                "pending", request_id=rid, action_identity=record.action_identity, read="enforcer"
            )
            return answer("pending", Outcome.DENY, said.reason_code, said.explanation)
        resolved = record.resolution
        if resolved is None:  # a terminal request always has one; if not, it is not one to decide on
            return answer("spent", Outcome.DENY, "request_not_decisionable", _SPENT_TEXT)
        return answer("resolved", Outcome.DENY, resolved.reason_code, resolved.explanation)

    # ------------------------------------------------------------------ building

    def _route(self, klass: str) -> ClassRouting:
        route = self._routing.classes.get(klass)
        if route is None:
            self._routing.validate(klass)  # names the class and raises config_invalid
            raise AssertionError("validate accepted a class the routing does not hold")  # pragma: no cover
        return route

    def _body(
        self, action: Action, ctx: RunContext, source: TrustSource, deadlines: Deadlines
    ) -> dict[str, Any]:
        """The ``approval-request/1.0`` document; what the decision stage vouches for is ``source``'s."""
        radius = source.blast_radius if source.blast_radius is not None else BlastRadius()
        return {
            "schema": "approval-request/1.0",
            "action_identity": lifecycle.action_identity(action),
            "tool": action.resource.tool,
            "server": action.resource.server,
            "action": action.action.model_dump(),
            "arguments": action.arguments,
            "ctx": ctx.model_dump(mode="json"),
            **source.fields(),
            "expires_at": _iso(deadlines.expires_at),
            "requested_by": action.producer.model_dump(mode="json"),
            "blast_radius": radius.model_dump(),
            "session_tail": [item.model_dump() for item in self._tail(self._store, ctx.session_id)],
        }

    @staticmethod
    def _escalate_at(route: ClassRouting, now: datetime) -> str | None:
        """When tier 2 starts (§15.2); none for a one-tier class or a tier the deadline would pass first."""
        if len(route.tiers) < 2 or route.tiers[1].delay_s >= route.deadline_s:
            return None
        return _iso(now + timedelta(seconds=route.tiers[1].delay_s))

    # ------------------------------------------------------------------ the record

    def _record_requested(self, record: ApprovalRecord, deadlines: Deadlines) -> None:
        """``approval.requested``, once, for the call that created the request (IN-63). If the ledger refuses
        it the request is cancelled, so no request exists that the record does not know of."""
        clamp = deadlines.clamp
        event = Event(
            REQUESTED_TYPE,
            {
                "request_id": record.request_id,
                "action_identity": record.action_identity,
                "class": record.class_,
                "tier": record.tier,
                "expires_at": record.expires_at,
                "reason_code": record.reason_code,
                "criticality": record.criticality.value,
                "matched_rule": record.matched_rule,
                # Q3 (i): a producer deadline that was clamped says so, with both bounds.
                "clamp": None if clamp is None else dataclasses.asdict(clamp),
            },
            record.ctx.model_dump(mode="json"),
        )
        try:
            self._store.append_event(event)
        except (AgentgovernError, OSError):
            with contextlib.suppress(AgentgovernError, OSError):
                lifecycle.transition(self._store, record.request_id, "cancel", caller="intake")
            raise

    def _publish_delivery(self, record: ApprovalRecord, route: ClassRouting) -> None:
        """The first ``deliver`` job: tier 1, its first channel (the bus fails over to the rest, §17.4).

        Never blocks and never fails the ask (AP-44): the request is in the store, and a job the bus loses
        is rebuilt from the store at start (§17.3).
        """
        if self._bus is None or self._clock is None:
            return
        channels = route.tiers[0].channels
        if not channels:
            return
        with contextlib.suppress(Exception):
            self._bus.publish(
                new_job(
                    self._clock,
                    kind="deliver",
                    request_id=record.request_id,
                    tier=record.tier,
                    channel=channels[0],
                )
            )
