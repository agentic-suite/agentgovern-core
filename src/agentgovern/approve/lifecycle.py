"""The approval state machine and the answer commit (6.6, 6.7; design/approve.md §7, §8.4, §9).

One versioned graph: ``pending`` is the only entry and the only state with outgoing edges, and five edges
leave it (§7.1). Terminal is terminal. :func:`transition` is the only code that calls
:meth:`~agentgovern.approve.store.ApprovalStore.cas_status`; a pair that is not in :data:`EDGES` is refused,
changes nothing and is recorded as ``illegal-transition-rejected`` (§7.2).

Three rules shape the module:

* **Timeout is deny on every path** (AP-3, §7.3). ``expire``, ``cancel``, ``flood_deny`` and a deny hold in
  the store even when the ledger is down: the change and its event commit together in the store, and the
  event reaches the ledger when it can (the store's outbox). ``approved`` is reached by one route only: the
  answer commit, a ledger transaction (§8.4). :func:`transition` refuses the ``approve`` edge.
* **Only the commit step changes approval state on an answer** (AP-21). :func:`commit_answer` prepares the
  answer, appends ``approval.decided`` as the commit marker and lets the ledger finalize the store's
  change. An aborted answer, from a crash or from a failed append, resolves the request ``denied`` with
  ``crash_recovered`` (§8.4): the two paths cannot be told apart, so they end the same way.
* **Binding** (§9): :func:`action_identity` is the one function that computes the identity of an action,
  and :func:`consume` is the single use of an approval, with the deadline and the ledger cross-check.
"""

from __future__ import annotations

import contextlib
import json
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final, Literal, get_args

from agentgovern import canonical
from agentgovern.action import Action, Principal, Resource
from agentgovern.approve.contract import (
    Answer,
    ApprovalRecord,
    Quorum,
    Request,
    Resolution,
    State,
    resolution_for,
)
from agentgovern.approve.store import PrepareRefusedError
from agentgovern.errors import AgentgovernError
from agentgovern.record.ledger.dedup import keyed_digest, local_key
from agentgovern.record.ledger.transaction import FinalizeError, TransactionRecovery, recover_transactions

if TYPE_CHECKING:
    from agentgovern.approve.store import ApprovalStore, Event
    from agentgovern.config import ClassRouting

__all__ = [
    "CANCELLED_TYPE",
    "DECIDED_TYPE",
    "EDGES",
    "EXPIRED_TYPE",
    "GRAPH_VERSION",
    "ILLEGAL_TYPE",
    "CommitResult",
    "Consumed",
    "Edge",
    "action_identity",
    "arguments_digest",
    "cancel",
    "commit_answer",
    "consume",
    "edge_after",
    "event_for",
    "expire_overdue",
    "quorum_for",
    "recover",
    "request_action",
    "required_approvers",
    "target_of",
    "transition",
]

#: Stored on every request and written into every transition event (§7.1).
GRAPH_VERSION: Final = 1
Edge = Literal["approve", "deny", "expire", "cancel", "flood_deny"]
EDGE_NAMES: Final[tuple[str, ...]] = get_args(Edge)

#: The one edge table (§7.1). ``pending`` is the only entry and the only state with edges; no edge leaves
#: a terminal state, and ``pending`` has no edge to itself.
EDGES: Final[Mapping[tuple[State, str], State]] = MappingProxyType(
    {
        (State.PENDING, "approve"): State.APPROVED,
        (State.PENDING, "deny"): State.DENIED,
        (State.PENDING, "expire"): State.EXPIRED,
        (State.PENDING, "cancel"): State.CANCELLED,
        (State.PENDING, "flood_deny"): State.FLOOD_DENIED,
    }
)

DECIDED_TYPE: Final = "agentgovern.approval.decided.v1"
EXPIRED_TYPE: Final = "agentgovern.approval.expired.v1"
CANCELLED_TYPE: Final = "agentgovern.approval.cancelled.v1"
ILLEGAL_TYPE: Final = "agentgovern.illegal-transition-rejected.v1"


def target_of(state: State, edge: str) -> State | None:
    """The state ``edge`` leads to from ``state``, or ``None`` when the graph has no such edge."""
    return EDGES.get((state, edge))


# ---------------------------------------------------------------------------- the quorum rule (§7.4)


def required_approvers(record: ApprovalRecord) -> int:
    """How many distinct principals must approve: one by default, 2 for a class configured ``critical``."""
    return record.quorum.required if record.quorum is not None else 1


def edge_after(record: ApprovalRecord, answer: Answer) -> Edge | None:
    """The edge ``answer`` drives on ``record`` (§7.4), or ``None`` when the request stays pending.

    A valid deny commits ``denied`` at once: a deny cannot be out-voted. An approve commits ``approved``
    when the distinct principals who approved, this one included, reach the quorum; otherwise it is only
    recorded in ``answers[]``. There is no half-approved state.
    """
    if answer.value == "deny":
        return "deny"
    approvers = {a.principal for a in record.answers if a.value == "approve"} | {answer.principal}
    return "approve" if len(approvers) >= required_approvers(record) else None


# ---------------------------------------------------------------------------- events


def _ctx(record: ApprovalRecord) -> dict[str, Any]:
    return record.ctx.model_dump(mode="json")


def event_for(  # noqa: PLR0913 - the record, the edge and the optional fields of its event
    record: ApprovalRecord,
    edge: str,
    *,
    at: str,
    marker: str | None = None,
    crash_recovered: bool = False,
    reason_code: str | None = None,
) -> Event | None:
    """The ledger event a deny-direction edge writes, or ``None`` for an edge with no event of its own.

    ``flood_deny`` has none: the flood event is one per trip, not one per request (§16.3, 6.22).
    """
    from agentgovern.approve.store import Event  # noqa: PLC0415 - the store imports this module

    base: dict[str, Any] = {
        "request_id": record.request_id,
        "action_identity": record.action_identity,
        "graph_version": GRAPH_VERSION,
        "from": record.state.value,
        "edge": edge,
        "decided_at": at,
    }
    if marker is not None:
        base["marker"] = marker
    if edge == "expire":
        payload = {**base, "status": "expired", "reason_code": reason_code or "human_approval_timeout"}
        return Event(EXPIRED_TYPE, payload, _ctx(record))
    if edge == "cancel":
        return Event(CANCELLED_TYPE, {**base, "status": "cancelled"}, _ctx(record))
    if edge == "deny":
        payload = {
            **base,
            "status": "denied",
            "final": True,
            "reason_code": "crash_recovered" if crash_recovered else "deny_denied",
        }
        return Event(DECIDED_TYPE, payload, _ctx(record))
    return None


# ---------------------------------------------------------------------------- the one transition


def _record_illegal(store: ApprovalStore, record: ApprovalRecord, edge: str, caller: str, why: str) -> None:
    from agentgovern.approve.store import Event  # noqa: PLC0415 - the store imports this module

    payload = {
        "request_id": record.request_id,
        "from": record.state.value,
        "edge": edge,
        "graph_version": GRAPH_VERSION,
        "caller": caller,
        "why": why,
    }
    with contextlib.suppress(AgentgovernError, OSError):  # a rejection must not break the caller
        store.append_event(Event(ILLEGAL_TYPE, payload, _ctx(record)))


def _flush(store: ApprovalStore) -> None:
    with contextlib.suppress(AgentgovernError, OSError):  # still queued; the next flush retries
        store.flush_outbox()


#: The edges that can come from a timer or a producer while an answer is being committed (§8.4, I8).
_RACES_A_COMMIT: Final = frozenset({"expire", "cancel"})


def transition(  # noqa: PLR0913 - the one function that changes state, all its inputs named
    store: ApprovalStore,
    request_id: str,
    edge: str,
    *,
    caller: str = "lifecycle",
    principal: str | None = None,
    crash_recovered: bool = False,
    marker: str | None = None,
) -> bool:
    """Take ``edge`` out of ``pending``. True only when this call won (§7.1).

    The one caller of ``cas_status``. A refused edge returns ``False``, changes nothing and writes an
    ``illegal-transition-rejected`` event with the request, the state, the edge, the graph version and
    ``caller``. A request that is not found, and a race this call lost, also return ``False`` and are not
    illegal edges. The ``approve`` edge is refused here: approval is reached only through
    :func:`commit_answer` (§7.3).

    ``expire`` and ``cancel`` take the store's commit lock and leave a request with a prepared answer alone,
    so they never land between the commit marker in the ledger and the store's finalize: the ledger never
    holds a final ``approved`` decision for a request the store ends ``expired`` or ``cancelled`` (I8).
    """
    if edge in _RACES_A_COMMIT:
        with store.commit_lock:  # an answer commit is prepare, ledger append and finalize under this lock
            return _take(
                store,
                request_id,
                edge,
                caller=caller,
                principal=principal,
                crash_recovered=crash_recovered,
                marker=marker,
            )
    return _take(
        store,
        request_id,
        edge,
        caller=caller,
        principal=principal,
        crash_recovered=crash_recovered,
        marker=marker,
    )


def _take(  # noqa: PLR0913 - what ``transition`` was given
    store: ApprovalStore,
    request_id: str,
    edge: str,
    *,
    caller: str,
    principal: str | None,
    crash_recovered: bool,
    marker: str | None,
) -> bool:
    record = store.read(request_id)
    if record is None:
        return False
    if edge in _RACES_A_COMMIT and record.tx_pending is not None:
        return False  # an answer is prepared and not yet finalized: its commit or recovery decides, not this
    target = target_of(record.state, edge)
    if target is None:
        _record_illegal(store, record, edge, caller, "the graph has no such edge")
        return False
    if edge == "approve":
        _record_illegal(store, record, edge, caller, "approval is reached only by the answer commit")
        return False
    stamp = store.expiry_now().isoformat()
    resolution = resolution_for(
        target.value,
        request_id=record.request_id,
        action_identity=record.action_identity,
        decided_at=stamp,
        answered_by=principal if edge == "deny" and not crash_recovered else None,
        crash_recovered=crash_recovered,
    )
    event = event_for(record, edge, at=stamp, marker=marker, crash_recovered=crash_recovered)
    won = store.cas_status(
        request_id, State.PENDING.value, target.value, resolution=resolution, decided_at=stamp, event=event
    )
    if won:
        _flush(store)
    return won


def expire_overdue(store: ApprovalStore, record: ApprovalRecord) -> ApprovalRecord:
    """Lazy expiry (§10.3): a ``pending`` request past its deadline is moved to ``expired`` and returned so.

    Every read that can lead to an allow calls this, so expiry is true whether or not a scheduler runs.
    """
    if record.state is not State.PENDING:
        return record
    if store.expiry_now() < datetime.fromisoformat(record.expires_at):
        return record
    transition(store, record.request_id, "expire", caller="lazy-expiry")
    return store.read(record.request_id) or record


def quorum_for(klass: ClassRouting) -> Quorum | None:
    """The quorum a new request of ``klass`` carries (§7.4, Q2 (a)): none for the default of any one
    approver, 2 of the roster's distinct members for a class configured ``critical``."""
    if not klass.critical:
        return None
    return Quorum(required=klass.approvers_required, of=len(set(klass.tiers[0].members)))


def cancel(store: ApprovalStore, request_id: str, *, run_id: str) -> bool:
    """The producer withdraws a request (AP-7, §7.5). Only the run that raised it may: ``run_id`` must
    match ``ctx.run_id`` of the request, else nothing happens and ``False`` is returned."""
    record = store.read(request_id)
    if record is None or record.ctx.run_id != run_id:
        return False
    return transition(store, request_id, "cancel", caller="producer")


def recover(store: ApprovalStore) -> TransactionRecovery:
    """Finish or roll back every answer a crash left prepared, then queue-flush (§8.4). Run at start.

    A prepared answer whose commit marker is in the ledger is finalized; any other is aborted, which
    resolves the request ``denied`` with ``crash_recovered``.
    """
    with store.commit_lock:
        result = recover_transactions(store.ledger, store)
    _flush(store)
    return result


# ---------------------------------------------------------------------------- the answer commit (§8.4)


@dataclass(frozen=True)
class CommitResult:
    """What :func:`commit_answer` did.

    ``committed``: the answer is in the ledger and applied (the request may still be ``pending`` when a
    quorum of 2 has one approver). ``lost``: another answer or a resolution got there first; ``lost`` says
    why and who won (AP-23). ``aborted``: the answer could not be recorded, so nothing was approved and the
    request was denied with ``crash_recovered``.
    """

    outcome: Literal["committed", "lost", "aborted"]
    request_id: str
    #: The request as stored after the call; ``None`` only for an id the store does not have.
    record: ApprovalRecord | None
    answer_id: str | None = None
    #: The ledger seq of the ``approval.decided`` record.
    seq: int | None = None
    lost: PrepareRefusedError | None = None


def _lost(request_id: str, record: ApprovalRecord | None, why: PrepareRefusedError) -> CommitResult:
    return CommitResult("lost", request_id, record, lost=why)


def commit_answer(  # noqa: PLR0913 - the answer's fields, all named
    store: ApprovalStore,
    request_id: str,
    *,
    principal: str,
    value: Literal["approve", "deny"],
    channel: str,
    tier: int,
    claim_id: str,
    rationale_hash: str | None = None,
    extra: Mapping[str, Any] | None = None,
) -> CommitResult:
    """The one write of the answer pipeline (step 6): a ledger transaction around the store's change.

    ``prepare`` reserves the request (first answer wins), the ``approval.decided`` record is the commit
    marker, and the ledger's ``finalize`` applies the answer: approved, denied, or (quorum not yet met)
    only logged. ``extra`` adds the PRD 23 §4 fields the answer pipeline knows (``self_review``,
    ``roster_version``, ``assurance_tier``); it never replaces a field set here. Commits go one at a time
    under the store's commit lock. When the append fails the
    reservation is aborted and the request resolves ``denied`` with ``crash_recovered``, exactly as a
    crash between prepare and append would leave it (§8.4). The key is the answer's own id, so the two
    answers of a quorum of 2 are two transactions with two keys.
    """
    answer_id = "ans_" + secrets.token_hex(8)
    key = (DECIDED_TYPE, answer_id)
    with store.commit_lock:
        record = store.get(request_id)  # lazy expiry: an answer after the deadline is late
        if record is None:
            return _lost(request_id, None, PrepareRefusedError("unknown"))
        if record.state is not State.PENDING:
            winner = record.resolution.answered_by if record.resolution is not None else None
            why = PrepareRefusedError(
                "late", state=record.state.value, winner=winner, decided_at=record.decided_at
            )
            return _lost(request_id, record, why)
        answer = Answer(
            principal=principal,
            value=value,
            at=store.now().isoformat(),
            channel=channel,
            tier=tier,
            claim_id=claim_id,
            rationale_hash=rationale_hash,
        )
        edge = edge_after(record, answer)
        status = {"approve": "approved", "deny": "denied"}.get(edge or "", "pending")
        payload: dict[str, Any] = {
            "request_id": request_id,
            "answer_id": answer_id,
            "action_identity": record.action_identity,
            "graph_version": GRAPH_VERSION,
            "status": status,
            "final": edge is not None,
            "value": value,
            "principal": principal,
            "channel": channel,
            "tier": tier,
            "claim_id": claim_id,
            "answered_at": answer.at,
            "reason_code": {"approved": "allow_approved", "denied": "deny_denied"}.get(status),
        }
        for name, value_ in (extra or {}).items():
            payload.setdefault(name, value_)
        tx = store.ledger.transaction(store, key=key)
        records: tuple[Any, ...] = ()
        try:
            with tx:
                tx.stage(request_id, answer, key)
                tx.append(DECIDED_TYPE, payload, ctx=_ctx(record))
            records = tx.records
        except PrepareRefusedError as lost:
            return _lost(request_id, store.read(request_id), lost)
        except FinalizeError as committed:  # the record is in the ledger; recovery finalizes the store
            records = committed.records
            with contextlib.suppress(Exception):
                recover_transactions(store.ledger, store)
        except Exception:  # the ledger could not take the answer: fail closed (§8.4, §19)
            return _aborted(store, request_id, tx.tx_id, answer_id)
        if records:
            with contextlib.suppress(Exception):  # a missing seq only costs a scan at the cross-check
                store.note_decided(request_id, records[-1].seq)
        return CommitResult(
            "committed",
            request_id,
            store.read(request_id),
            answer_id,
            records[-1].seq if records else None,
        )


def _aborted(store: ApprovalStore, request_id: str, tx_id: str, answer_id: str) -> CommitResult:
    """Deny after a failed answer commit, and say so. Aborting is idempotent; recovery may have done it."""
    with contextlib.suppress(Exception):
        store.abort(tx_id)
    record = store.read(request_id)
    if record is not None and record.state is State.PENDING:  # nothing was prepared: still fail closed
        transition(store, request_id, "deny", caller="commit_answer", crash_recovered=True)
        record = store.read(request_id)
    _flush(store)
    return CommitResult("aborted", request_id, record, answer_id)


# ---------------------------------------------------------------------------- binding (§9, Q4 (c), AP-2)


def action_identity(action: Action) -> str:
    """The one computation of an action's identity (§9.1, Q4 (c)).

    ``canonical.digest`` of the tool, the server, ``[domain, verb]``, the keyed ``args_digest`` of the
    unredacted arguments, the run, the session and the tool-declaration digest (``None`` when the tool has no
    declaration). ``Action.id`` is never an input: a retried call carries a new one (Q5).
    """
    declaration = action.resource.attributes.get("declaration")
    declared = declaration.get("digest") if isinstance(declaration, Mapping) else None
    return canonical.digest(
        [
            action.resource.tool,
            action.resource.server,
            [action.action.domain, action.action.verb],
            action.args_digest,
            action.ctx.run_id,
            action.ctx.session_id,
            declared,
        ]
    )


def arguments_digest(store: ApprovalStore, arguments: Mapping[str, Any]) -> str:
    """The keyed ``args_digest`` of a producer's own, **unredacted** arguments (§9.1, AP-2, I9).

    ``hmac-sha256`` under the store key, over the canonical form of the arguments, so two key orders give
    one digest. The key never leaves the daemon: a producer sends its arguments and never sees this value,
    so a stored identity cannot be used to test guesses at redacted arguments offline.
    """
    key, _persistent = local_key(store.ledger)
    return keyed_digest(key, canonical.decimalize(dict(arguments)))


def request_action(request: Request, args_digest: str) -> Action:
    """The :class:`~agentgovern.action.Action` a producer's request describes, to compute its identity.

    ``args_digest`` is the daemon's keyed digest of the producer's unredacted arguments
    (:func:`arguments_digest`); the identity binds that, never the redacted copy a request keeps (§9.1). A
    request carries no tool declaration, so none enters the identity. A producer never builds the identity:
    ``ApprovalIntake.submit`` computes it, and a request that carries one is refused.
    """
    return Action(
        id="producer-request",  # never an input to the identity (Q5)
        principal=Principal(agent_id=request.ctx.agent_id),
        action=request.action,
        resource=Resource(
            tool=request.tool,
            server=request.server,
            target=request.blast_radius.resource,
            environment=request.environment,
            data_class=request.data_class,
        ),
        arguments=request.arguments,
        args_digest=args_digest,
        ctx=request.ctx,
        producer=request.requested_by,
    )


@dataclass(frozen=True)
class Consumed:
    """The enforcer's answer for one call: ``allow`` is True for exactly one reason, a single use of an
    approval of this exact action (§9.2). Every other path is a deny with a registered ``reason_code``.

    ``resolution`` is the stored resolution of a request that was decided, ``None`` for a deny the binding
    itself made (a mismatch, a pending request, a used or unprovable approval).
    """

    allow: bool
    reason_code: str
    request_id: str | None
    resolution: Resolution | None = None


def _deny(request_id: str | None, code: str, resolution: Resolution | None = None) -> Consumed:
    return Consumed(False, code, request_id, resolution)


def _decided_record(store: ApprovalStore, record: ApprovalRecord) -> dict[str, Any] | None:
    """The ``approval.decided`` record the store points at, or the last one for the request in the ledger."""
    seq = store.decided_seq(record.request_id)
    if seq is not None:
        for line in store.ledger.sink.read(seq, seq):
            found: dict[str, Any] = json.loads(line)
            if found.get("type") == DECIDED_TYPE:
                return found
    best: dict[str, Any] | None = None
    for line in store.ledger.sink.read():
        doc: dict[str, Any] = json.loads(line)
        payload = doc.get("payload", {})
        if (
            doc.get("type") == DECIDED_TYPE
            and payload.get("request_id") == record.request_id
            and (payload.get("final") is True and payload.get("status") == "approved")
        ):
            best = doc
    return best


def _ledger_holds_the_approval(store: ApprovalStore, record: ApprovalRecord) -> bool:
    """Q20 (a): the allow needs the final ``approved`` ``approval.decided`` record for this request and
    identity. A store row flipped by another process is then a deny, not an allow (detection, §21)."""
    try:
        doc = _decided_record(store, record)
    except (AgentgovernError, OSError, ValueError):
        return False
    if doc is None:
        return False
    p = doc.get("payload", {})
    return bool(
        p.get("request_id") == record.request_id
        and p.get("action_identity") == record.action_identity
        and p.get("status") == "approved"
        and p.get("final") is True
    )


def consume(  # noqa: PLR0911 - one return per refusal of §9.3
    store: ApprovalStore, request_id: str, action: Action
) -> Consumed:
    """Resolve and use an approval for the call the enforcer is about to run (§9.2, §9.3).

    Allow only when the request exists, is ``approved`` (lazy expiry has run), its identity is the one
    computed from ``action``, the ledger holds the matching ``approval.decided`` record (Q20), and the
    store's single atomic ``consume`` wins (state, unused, identity and ``now < expires_at``). Anything
    else denies; a second call is ``request_not_decisionable``.
    """
    identity = action_identity(action)
    record = store.get(request_id)  # lazy expiry: a request past its deadline is expired here
    if record is None:
        res = resolution_for("unknown", request_id=None, action_identity=None)
        return _deny(None, res.reason_code, res)
    if record.action_identity != identity:
        return _deny(request_id, "deny_action_identity_mismatch")
    if record.state is State.PENDING:
        res = resolution_for("pending", request_id=request_id, action_identity=identity)
        return _deny(request_id, res.reason_code, res)
    if record.state is not State.APPROVED:
        code = record.resolution.reason_code if record.resolution is not None else "deny_denied"
        return _deny(request_id, code, record.resolution)
    if record.consumed_at is not None:
        return _deny(request_id, "request_not_decisionable")
    if store.expiry_now() >= datetime.fromisoformat(record.expires_at):
        # §9.2: an approval expires with its request. Terminal has no edges, so the state stays approved
        # and the deadline is checked here, with no scheduler (G7). Nothing is consumed.
        return _deny(request_id, "human_approval_timeout")
    if not _ledger_holds_the_approval(store, record):
        return _deny(request_id, "request_not_decisionable")
    if not store.consume(request_id, identity):
        return _deny(request_id, "request_not_decisionable")
    return Consumed(True, "allow_approved", request_id, record.resolution)
