"""The answer pipeline, first answer wins, the roster and the quorum (6.13, 6.14).

Design: approve.md §12.3 to §12.5, §8.4, §7.4, §13.

An answer is ``{request_id, claim, action_identity, value, reason?, confirmation?}``, as
:func:`~agentgovern.approve.guard.require_structured_answer` defines it.
The principal is not a field: it comes from what the channel established (:class:`Arrival`), never from the
answer (AP-20). :meth:`AnswerPipeline.answer` runs the six steps of AP-21 in order:

1. **Channel authenticity.** :meth:`Arrival.authenticity_cause`.
2. **Claim valid.** :class:`~agentgovern.approve.claims.ClaimChecker`, read only.
3. **Binding.** The claim's request, the answer's action identity, the arrival channel and the ladder tier.
4. **State and deadline.** ``pending`` and ``now < expires_at`` by the store's time guard.
5. **Principal.** On the class roster at this moment, not the requester (Q24 (a)), not yet an answerer.
   The typed confirmation and the deny reason of :mod:`agentgovern.approve.guard` are checked here too.
6. **Commit.** The one write, under the store's commit lock: ``lifecycle.commit_answer``
   (a ledger transaction that prepares the answer, appends ``approval.decided`` as the commit marker and
   finalizes; §8.4), then the claim is used up.

Steps 1 to 5 only verify. Every failing path leaves the request row, the answers and the claim's ``used_at``
as they were. It writes one ``approval.answer-rejected`` event to the ledger (and a lost race also an
``approval.late-answer`` observation), and tells the approver (§12.3). A failure at step 1 or 2 is told in
one uniform body with no step number (PRD 06 §4); steps 3 to 5 run only for the holder of a valid claim, so
they say what went wrong. Nothing here reads a request's text: the answer is a structured mapping and the
principal comes from the channel.

**First answer wins (AP-23).** Steps 4 and 5 run again under the commit lock on a fresh read, so the answer
that gets the lock first commits and every later answer finds the request resolved and is told who answered
and when. The store's ``prepare`` is the last guard behind that (``late``, ``reserved``, ``repeat``).

**Quorum (D-51, §7.4).** :func:`~agentgovern.approve.lifecycle.edge_after` decides whether an approve resolves
the request. With a quorum of 2 the first approve is committed to ``answers[]`` (an ``approval.decided``
record with ``final = false``) and the request stays ``pending``; the second approve from a different
principal resolves it; any valid deny resolves it at once. A principal answers once.

**A ledger failure at step 6 is a terminal deny (§8.4).** The transaction aborts, the store resolves the
request ``denied`` with ``crash_recovered``, and the approver is told that nothing was approved.

**Self-review (Q24 (a)).** The requester is the agent run, not a person, so in 0.1.0
:func:`agent_run_requester` names nobody and no answer is refused for self-review. The seam
(``requester_of``) is how 0.1.1 names a person; a principal equal to the requester is then refused
``self_review``.
"""

from __future__ import annotations

import contextlib
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, Final, Literal, Protocol

from agentgovern import canonical
from agentgovern.approve import lifecycle
from agentgovern.approve.channels.base import ASSURANCE_BY_CHANNEL
from agentgovern.approve.claims import (
    UNIFORM_NEXT,
    UNIFORM_NOW,
    UNIFORM_WHAT,
    ClaimCheck,
    ClaimChecker,
    ParsedClaim,
    reissue,
    uniform_refusal,
)
from agentgovern.approve.contract import ApprovalRecord, State
from agentgovern.approve.guard import (
    IRREVERSIBLE_CLASSES,
    check_confirmation,
    check_deny_reason,
    require_structured_answer,
)
from agentgovern.approve.store import Event, PrepareRefusedError
from agentgovern.errors import AgentgovernError

if TYPE_CHECKING:
    from agentgovern.approve.store import ApprovalStore, Claim
    from agentgovern.config import ApprovalRouting

__all__ = [
    "LATE_TYPE",
    "REJECTED_TYPE",
    "AnswerPipeline",
    "AnswerResult",
    "Arrival",
    "ConfigRoster",
    "Roster",
    "agent_run_requester",
    "rejection_payload",
    "well_formed_request",
]

REJECTED_TYPE: Final = "agentgovern.approval.answer-rejected.v1"
LATE_TYPE: Final = "agentgovern.approval.late-answer.v1"
TERMINAL: Final = "terminal"

_REQUEST_ID: Final = re.compile(r"req_[0-9a-f]{16}")
_CHANNEL_LOG_CAP: Final = 64


# ---------------------------------------------------------------------------- step 1: what the channel knew


@dataclass(frozen=True)
class Arrival:
    """What the channel established about an answer, outside the answer itself (§12.3 step 1, §14.2).

    ``principal`` is the authenticated principal: an OS user name for the terminal. ``peer_uid_ok`` says the
    socket peer's uid equals the daemon's, and ``tty`` that the client attests a terminal it owns. A channel
    that is not the terminal must have checked the raw-body HMAC and the +-5 minute window before parsing
    (``signature_ok``; 0.1.1). ``can_answer`` is the channel's contract flag: a display-only channel never
    answers (§13).
    """

    channel: str
    principal: str | None
    can_answer: bool = True
    peer_uid_ok: bool = False
    tty: bool = False
    signature_ok: bool | None = None

    def authenticity_cause(self) -> str | None:
        """The reason code to log when the channel cannot vouch for this answer, or ``None``.

        ``bad_signature`` for a channel that cannot answer, no authenticated principal, a wrong socket peer,
        or a failed HMAC or window; ``confirmation_required`` for a terminal client with no TTY (§12.3).
        """
        principal_ok = type(self.principal) is str and bool(self.principal.strip())
        if not self.can_answer or not principal_ok:
            return "bad_signature"
        if self.channel == TERMINAL:
            if not self.peer_uid_ok:
                return "bad_signature"
            return None if self.tty else "confirmation_required"
        return None if self.signature_ok is True else "bad_signature"


# ---------------------------------------------------------------------------- step 5: roster and requester


class Roster(Protocol):
    """Who may answer a class at a ladder tier, read at answer time (AP-77, §12.5)."""

    def members(self, class_name: str, tier: int) -> tuple[str, ...] | None:
        """The principals of that tier's roster, or ``None`` when the class or tier is not configured."""
        ...


class ConfigRoster:
    """The roster of the trusted config layers (Q7), read again on every answer (an edit applies at once).

    ``routing`` is called for each lookup (for example ``functools.partial(approval_routing, ...)``). A config
    that cannot be read puts nobody on the roster: the answer is refused (I1).
    """

    def __init__(self, routing: Callable[[], ApprovalRouting]) -> None:
        self._routing = routing

    def members(self, class_name: str, tier: int) -> tuple[str, ...] | None:
        try:
            routing = self._routing()
        except AgentgovernError:
            return None
        klass = routing.classes.get(class_name)
        if klass is None or not 1 <= tier <= len(klass.tiers):
            return None
        return klass.tiers[tier - 1].members


def agent_run_requester(record: ApprovalRecord) -> str | None:
    """Q24 (a): the requester is the agent run, not a person, so no principal is the requester in 0.1.0."""
    del record
    return None


# ---------------------------------------------------------------------------- what the approver is told


@dataclass(frozen=True)
class AnswerResult:
    """What an answer came to and what the approver is told (§12.3).

    ``status`` is ``approved`` or ``denied`` (this answer resolved the request), ``recorded`` (a quorum answer
    that left it pending), ``rejected`` (verification failed; nothing changed), ``late`` (the request was
    already resolved, or expired; ``winner`` and ``decided_at`` say who and when), or ``crash_recovered`` (the
    ledger could not record the answer, so the request is denied). A failure at step 1 or 2 has ``step`` of
    ``None`` and one fixed text for every cause.
    """

    status: Literal["approved", "denied", "recorded", "rejected", "late", "crash_recovered"]
    reason_code: str
    what: str
    now: str
    next_step: str
    step: int | None = None
    request_id: str | None = None
    state: str | None = None
    winner: str | None = None
    decided_at: str | None = None

    @property
    def accepted(self) -> bool:
        """True when this answer was committed: it resolved the request or counted towards its quorum."""
        return self.status in ("approved", "denied", "recorded")

    def to_error(self) -> AgentgovernError | None:
        """The refusal as the one error type, or ``None`` when the answer was committed."""
        if self.accepted:
            return None
        return AgentgovernError(self.reason_code, what=self.what, now=self.now, next_step=self.next_step)


_UNCHANGED: Final = "Nothing was approved or denied and the request is unchanged"


def _uniform_result() -> AnswerResult:
    """The one outward body of a failure at step 1 or 2: the same for every cause, with no step number."""
    return AnswerResult("rejected", "claim_invalid", UNIFORM_WHAT, UNIFORM_NOW, UNIFORM_NEXT)


# ---------------------------------------------------------------------------- the pipeline


class AnswerPipeline:
    """The six steps of AP-21 over one approval store (§12.3)."""

    def __init__(
        self,
        store: ApprovalStore,
        roster: Roster,
        *,
        claims: ClaimChecker | None = None,
        requester_of: Callable[[ApprovalRecord], str | None] = agent_run_requester,
        self_review_allowed: frozenset[str] = frozenset(),
    ) -> None:
        self._store = store
        self._roster = roster
        self._claims = claims if claims is not None else ClaimChecker(store)
        self._requester_of = requester_of
        #: Classes that config lets a requester approve; never an ``irreversible`` class (PRD 23 §1).
        self._self_review_allowed = self_review_allowed - IRREVERSIBLE_CLASSES

    @property
    def claims(self) -> ClaimChecker:
        return self._claims

    # ------------------------------------------------------------------ open (Q10 (a))

    def open(self, request_id: str, arrival: Arrival) -> Claim:
        """Issue the terminal's claim after the channel checks of step 1 (Q10 (a)).

        The secret is in the returned :class:`~agentgovern.approve.store.Claim` and nowhere else: the client
        keeps it in memory and sends it back in the answer. A re-open revokes the unused earlier claim. A
        channel that fails step 1 gets the uniform refusal.
        """
        if arrival.authenticity_cause() is not None:
            raise uniform_refusal()
        record = self._store.read(request_id)
        if record is None:
            raise AgentgovernError(
                "deny_request_unknown",
                what="No approval request with that id exists",
                now="No claim was issued",
                next_step="Run `agentgovern pending` to list the requests",
            )
        return reissue(self._store, record.request_id, arrival.channel, record.tier)

    # ------------------------------------------------------------------ answer

    def answer(self, raw: object, arrival: Arrival) -> AnswerResult:
        """Run the six steps. Never raises for a refused answer; the result says what happened."""
        try:
            return self._run(raw, arrival)
        except (AgentgovernError, OSError):  # the store or the clock failed: nothing is approved (I1)
            self._reject(4, "approval_store_unavailable", arrival)
            return AnswerResult(
                "rejected",
                "approval_store_unavailable",
                "The approval store could not be read",
                _UNCHANGED,
                "Run `agentgovern doctor`, then answer again",
                step=4,
            )

    def _run(self, raw: object, arrival: Arrival) -> AnswerResult:
        structured = _structured(raw)
        # Steps 1 and 2 both always run, so a failure of either does the same work (PRD 06 §4).
        auth = arrival.authenticity_cause()
        check = self._claims.check(structured["claim"] if structured is not None else None)
        scope, parsed = check.scope, check.parsed
        if auth is not None or structured is None or not check.ok or scope is None or parsed is None:
            cause = auth or ("claim_invalid" if structured is None else check.cause or "claim_invalid")
            self._reject(1 if auth is not None else 2, cause, arrival, structured=structured, check=check)
            return _uniform_result()
        # Step 3
        record = self._store.read(scope.request_id) if scope.request_id is not None else None
        if record is None or scope.request_id != structured["request_id"]:
            return self._refuse(3, "claim_scope_mismatch", _SCOPE, arrival, record, check)
        if scope.channel != arrival.channel or scope.tier != record.tier:
            return self._refuse(3, "claim_scope_mismatch", _SCOPE, arrival, record, check)
        if structured["action_identity"] != record.action_identity:
            return self._refuse(3, "deny_action_identity_mismatch", _IDENTITY, arrival, record, check)
        # Steps 4 and 5
        failed = self._verify(record, arrival, check, structured)
        if failed is not None:
            return failed
        # Step 6
        return self._commit(record, arrival, check, structured, parsed)

    # ------------------------------------------------------------------ steps 4 and 5

    def _verify(
        self, record: ApprovalRecord, arrival: Arrival, check: ClaimCheck, structured: Mapping[str, Any]
    ) -> AnswerResult | None:
        """Steps 4 and 5 on ``record``. ``None`` means the answer may be committed."""
        late = self._late(record, arrival, check)
        if late is not None:
            return late
        principal = str(arrival.principal)
        members = self._roster.members(record.class_, record.tier)
        if members is None or principal not in members:
            return self._refuse(5, "off_roster", _ROSTER, arrival, record, check)
        if self._is_self_review(record, principal):
            return self._refuse(5, "self_review", _SELF, arrival, record, check)
        if any(a.principal == principal for a in record.answers):
            return self._refuse(5, "request_not_decisionable", _REPEAT, arrival, record, check)
        try:  # the typed confirmation and the deny reason, before the commit (§13, AP-25)
            if structured["value"] == "approve":
                check_confirmation(record, structured.get("confirmation"))
            else:
                check_deny_reason(record, structured.get("reason"))
        except AgentgovernError as exc:
            return self._refuse(5, exc.reason, _CONFIRM, arrival, record, check)
        return None

    def _late(self, record: ApprovalRecord, arrival: Arrival, check: ClaimCheck) -> AnswerResult | None:
        """Step 4: ``pending`` and inside the deadline. A late answer is an observation."""
        now = self._store.now()
        expires = datetime.fromisoformat(record.expires_at)
        if record.state is State.PENDING and now < expires:
            return None
        resolution = record.resolution
        winner = resolution.answered_by if resolution is not None else None
        decided = record.decided_at or record.expires_at
        state = record.state.value
        if winner is not None:
            what = f"The request was already {state}: answered by {winner} at {decided}"
        elif record.state is State.PENDING or record.state is State.EXPIRED:
            what = f"The request expired at {record.expires_at}"
        else:
            what = f"The request was already {state} at {decided}"
        self._observe_late(record, arrival, check, state, winner, decided)
        self._reject(4, "late", arrival, record=record, check=check)
        return AnswerResult(
            "late",
            "late",
            what,
            _UNCHANGED,
            "Run `agentgovern pending` to see what is still waiting",
            step=4,
            request_id=record.request_id,
            state=state,
            winner=winner,
            decided_at=decided,
        )

    def _is_self_review(self, record: ApprovalRecord, principal: str) -> bool:
        """True when ``principal`` is the requester and config does not allow it for this class (Q24 (a))."""
        requester = self._requester_of(record)
        same = requester is not None and requester == principal
        return same and record.class_ not in self._self_review_allowed

    def _provenance(self, record: ApprovalRecord, principal: str, channel: str) -> dict[str, Any]:
        """The PRD 23 §4 fields of a committed answer: self-review status, roster version, assurance tier.

        Q24 (a): in 0.1.0 the requester is the agent run, not a person, so an answer reaching step 6 is
        ``not_applicable`` unless config allowed a principal who is also the requester (``allowed``).
        """
        members = self._roster.members(record.class_, record.tier) or ()
        requester = self._requester_of(record)
        row = ASSURANCE_BY_CHANNEL.get(channel)
        return {
            "self_review": "allowed"
            if requester is not None and requester == principal
            else "not_applicable",
            "roster_version": canonical.digest(
                {"class": record.class_, "tier": record.tier, "members": sorted(members)}
            ),
            "assurance_tier": row.tier if row is not None else None,
        }

    # ------------------------------------------------------------------ step 6

    def _commit(
        self,
        record: ApprovalRecord,
        arrival: Arrival,
        check: ClaimCheck,
        structured: Mapping[str, Any],
        parsed: ParsedClaim,
    ) -> AnswerResult:
        """Step 6 under the commit lock (§8.4): one commit at a time, and a fresh read for each."""
        store = self._store
        with store.commit_lock:
            # First answer wins: re-read and re-verify under the lock, so the loser finds the winner's commit.
            fresh = store.read(record.request_id)
            if fresh is None:
                return self._refuse(4, "deny_request_unknown", _GONE, arrival, record, check)
            again = store.check_claim(parsed.claim_id, parsed.secret)
            if not again.ok and again.status != "expired":
                cause = "used_claim" if again.status == "used" else "revoked_claim"
                self._reject(2, cause, arrival, record=fresh, check=check)
                return _uniform_result()
            failed = self._verify(fresh, arrival, check, structured)
            if failed is not None:
                return failed
            return self._transact(fresh, arrival, check, structured, parsed)

    def _transact(
        self,
        record: ApprovalRecord,
        arrival: Arrival,
        check: ClaimCheck,
        structured: Mapping[str, Any],
        parsed: ParsedClaim,
    ) -> AnswerResult:
        """The one write: :func:`~agentgovern.approve.lifecycle.commit_answer`, then the claim is used up."""
        store = self._store
        reason = structured.get("reason")
        rationale = (
            canonical.bytes_digest(reason.encode("utf-8", "replace"))
            if isinstance(reason, str) and reason.strip()
            else None
        )
        done = lifecycle.commit_answer(
            store,
            record.request_id,
            principal=str(arrival.principal),
            value=structured["value"],
            channel=arrival.channel,
            tier=record.tier,
            claim_id=parsed.claim_id,
            rationale_hash=rationale,
            extra=self._provenance(record, str(arrival.principal), arrival.channel),
        )
        if done.outcome == "lost" and done.lost is not None:
            return self._prepare_refused(done.lost, done.record or record, arrival, check)
        if done.outcome == "aborted":
            return self._commit_failed(done.record, record.request_id, arrival, check)
        with contextlib.suppress(Exception):  # the answer is committed; a claim left unused is inert
            store.consume_claim(parsed.claim_id, parsed.secret)
        self._claims.attempts.clear(parsed.claim_id)
        return self._told(done.record)

    @staticmethod
    def _told(after: ApprovalRecord | None) -> AnswerResult:
        """What the committed answer came to, read back from the store."""
        if after is None:  # the row cannot vanish; say only what is certain
            return AnswerResult(
                "recorded", "allow_approved", "The answer was recorded", UNIFORM_NOW, "Nothing more"
            )
        rid = after.request_id
        if after.state is State.APPROVED:
            return AnswerResult(
                "approved",
                "allow_approved",
                "The request is approved for the exact action",
                "The agent may run it once, until the deadline",
                "Nothing more is needed from you",
                request_id=rid,
                state="approved",
                decided_at=after.decided_at,
            )
        if after.state is State.DENIED:
            return AnswerResult(
                "denied",
                "deny_denied",
                "The request is denied",
                "The action stays blocked",
                "Nothing more is needed from you",
                request_id=rid,
                state="denied",
                decided_at=after.decided_at,
            )
        if after.state is State.PENDING:  # a quorum answer: counted, not yet enough
            needed = after.quorum.required if after.quorum is not None else 1
            return AnswerResult(
                "recorded",
                "allow_approved",
                f"Your approval was recorded and the request is still pending: it needs {needed} approvers",
                "Nothing is allowed until another approver answers",
                "Nothing more is needed from you",
                request_id=rid,
                state="pending",
            )
        return AnswerResult(  # the deadline (or a cancel) came first: timeout is deny
            "late",
            "late",
            f"The request {after.state.value} before the answer landed",
            "Nothing was approved",
            "Run `agentgovern pending` to see what is still waiting",
            step=6,
            request_id=rid,
            state=after.state.value,
            decided_at=after.decided_at,
        )

    def _prepare_refused(
        self, refused: PrepareRefusedError, record: ApprovalRecord, arrival: Arrival, check: ClaimCheck
    ) -> AnswerResult:
        """The store's ``prepare`` is the last guard of first answer wins (§8.4)."""
        if refused.reason == "repeat":
            return self._refuse(5, "request_not_decisionable", _REPEAT, arrival, record, check)
        if refused.reason == "unknown":
            return self._refuse(4, "deny_request_unknown", _GONE, arrival, record, check)
        decided = refused.decided_at or record.expires_at
        state = refused.state or record.state.value
        who = f"answered by {refused.winner} at {decided}" if refused.winner else "already being answered"
        self._observe_late(record, arrival, check, state, refused.winner, decided)
        self._reject(4, "late", arrival, record=record, check=check)
        return AnswerResult(
            "late",
            "late",
            f"The request was {who}",
            _UNCHANGED,
            "Run `agentgovern pending` to see what is still waiting",
            step=4,
            request_id=record.request_id,
            state=state,
            winner=refused.winner,
            decided_at=decided,
        )

    def _commit_failed(
        self, record: ApprovalRecord | None, rid: str, arrival: Arrival, check: ClaimCheck
    ) -> AnswerResult:
        """The commit aborted. The store has denied the request with ``crash_recovered`` (§8.4)."""
        self._reject(6, "audit_sink_error", arrival, record=record, check=check)
        if record is not None and record.state is State.DENIED:
            return AnswerResult(
                "crash_recovered",
                "crash_recovered",
                "The answer could not be recorded, so nothing was approved and the request is denied",
                "The action stays blocked",
                "Ask the agent to raise a new request",
                step=6,
                request_id=rid,
                state="denied",
                decided_at=record.decided_at,
            )
        return AnswerResult(
            "rejected",
            "audit_sink_error",
            "The answer could not be recorded",
            _UNCHANGED,
            "Run `agentgovern doctor`, then answer again",
            step=6,
            request_id=rid,
            state=record.state.value if record is not None else None,
        )

    # ------------------------------------------------------------------ the log

    def _refuse(  # noqa: PLR0913, PLR0917 - the step, the cause, the words and what the event names
        self,
        step: int,
        cause: str,
        words: tuple[str, str],
        arrival: Arrival,
        record: ApprovalRecord | None,
        check: ClaimCheck,
    ) -> AnswerResult:
        """A specific refusal at steps 3 to 5 (the claim was valid): log it and tell the approver."""
        self._reject(step, cause, arrival, record=record, check=check)
        return AnswerResult(
            "rejected",
            cause,
            words[0],
            _UNCHANGED,
            words[1],
            step=step,
            request_id=record.request_id if record is not None else None,
            state=record.state.value if record is not None else None,
        )

    def _reject(  # noqa: PLR0913 - the step, the cause, the channel and what the event names
        self,
        step: int,
        cause: str,
        arrival: Arrival,
        *,
        record: ApprovalRecord | None = None,
        check: ClaimCheck | None = None,
        structured: Mapping[str, Any] | None = None,
    ) -> None:
        """Write ``approval.answer-rejected``: the step, the cause, the claim id (never the secret), the
        channel and the principal when the channel established one (§12.3). Malformed text is not logged.
        A ledger that cannot take it never breaks the refusal."""
        request_id = record.request_id if record is not None else _well_formed_request(structured)
        payload = rejection_payload(
            step,
            cause,
            channel=arrival.channel,
            request_id=request_id,
            claim_id=check.claim_id if check is not None else None,
        )
        if step >= 3:  # the channel vouched for the principal
            payload["principal"] = arrival.principal
        self._append(REJECTED_TYPE, payload, record)

    def _observe_late(  # noqa: PLR0913, PLR0917 - the observation of §12.4 and what it names
        self,
        record: ApprovalRecord,
        arrival: Arrival,
        check: ClaimCheck,
        state: str,
        winner: str | None,
        decided_at: str,
    ) -> None:
        payload: dict[str, Any] = {
            "request_id": record.request_id,
            "state": state,
            "decided_at": decided_at,
            "principal": arrival.principal,
            "channel": arrival.channel,
        }
        if winner is not None:
            payload["winner"] = winner
        if check.claim_id is not None:
            payload["claim_id"] = check.claim_id
        self._append(LATE_TYPE, payload, record)

    def _append(self, type_: str, payload: dict[str, Any], record: ApprovalRecord | None) -> None:
        ctx = record.ctx.model_dump(mode="json") if record is not None else None
        with contextlib.suppress(AgentgovernError, OSError):  # a refusal must not break on the log
            self._store.append_event(Event(type_, payload, ctx))


# ---------------------------------------------------------------------------- helpers

_SCOPE: Final = (
    "The claim is for another request, channel or tier",
    "Open the request again in this terminal with `agentgovern pending`",
)
_IDENTITY: Final = (
    "The action the claim was given for is not the action of this request",
    "Open the request again with `agentgovern pending` and check the action",
)
_ROSTER: Final = (
    "You are not on the roster for this request's class",
    "Ask a person on the roster to answer",
)
_SELF: Final = (
    "You may not answer a request you made",
    "Ask another person on the roster to answer",
)
_REPEAT: Final = (
    "You already answered this request",
    "Another approver must answer; a person answers once",
)
_CONFIRM: Final = (
    "The typed confirmation or the deny reason this class needs is missing or does not match",
    "Answer again at the card with what it asks for, or leave the request pending",
)
_GONE: Final = ("The request is no longer in the store", "Run `agentgovern pending` to list the requests")


def rejection_payload(  # noqa: PLR0913 - the fields of the one event, all named
    step: int,
    cause: str,
    *,
    channel: str | None = None,
    request_id: str | None = None,
    claim_id: str | None = None,
    principal: str | None = None,
) -> dict[str, Any]:
    """The payload of ``approval.answer-rejected`` (§12.3): the step and its cause, then only what is known.

    The one place the event is shaped, so the pipeline and the ``ask`` service (which refuses at step 1,
    before the pipeline is reached) write the same thing. A channel name that is not a short identifier is
    left out, so a log line cannot be made to hold caller text; the claim secret is never an input.
    """
    payload: dict[str, Any] = {"step": step, "cause": cause}
    if request_id is not None:
        payload["request_id"] = request_id
    if claim_id is not None:
        payload["claim_id"] = claim_id
    if channel and len(channel) <= _CHANNEL_LOG_CAP and channel.isidentifier():
        payload["channel"] = channel
    if principal is not None:
        payload["principal"] = principal
    return payload


def well_formed_request(value: object) -> str | None:
    """``value`` when it has the shape of a request id, else ``None`` (never echo anything else)."""
    return value if type(value) is str and _REQUEST_ID.fullmatch(value) else None


def _structured(raw: object) -> dict[str, Any] | None:
    try:
        return require_structured_answer(raw)
    except AgentgovernError:
        return None


def _well_formed_request(structured: Mapping[str, Any] | None) -> str | None:
    """The request id of an answer for the log, only when it has the shape of one."""
    if structured is None:
        return None
    return well_formed_request(structured.get("request_id"))
