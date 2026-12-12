"""The ``ask`` socket phase: ``create``, ``get``, ``wait``, ``cancel``, ``pending``, ``open``, ``answer``
(6.17; design/approve.md §14.4, §12.1, §13).

:meth:`AskService.handle` is the :data:`~agentgovern.service.socket.PhaseHandler` the daemon passes to
:class:`~agentgovern.intake.server.IntakeService` (``ask=``). It runs on the connection thread, not the
worker, because it needs the peer uid the server learned
(:func:`~agentgovern.service.socket.current_peer_uid`).

Every op checks that uid again and fails closed: a call on a thread that serves no connection, or whose
peer is not the daemon's own uid, is refused. The transport already closes such a connection; this is the
second check.

* ``open`` issues the terminal claim and returns its secret in the reply (Q10 (a)). The client keeps it in
  memory. A re-open revokes the earlier unused claim of that ladder tier.
* ``answer`` authenticates the principal through the channel (pipeline step 1), checks the typed
  confirmation and
  the deny reason (§13), and hands the structured answer to the answer pipeline, the only code that commits.
  The principal is never a field of the answer (AP-20).
* **A step 1 failure is logged here, because the pipeline is never reached.** A wrong peer uid, a client with
  no TTY it owns, or a channel that cannot answer writes one ``approval.answer-rejected`` event with
  ``step = 1`` and its cause (§12.3: ``bad_signature``, or ``confirmation_required`` for no TTY), the same
  event the pipeline writes for its own refusals. The reply stays the one uniform body whatever the cause
  (PRD 06 §4). The event holds no claim secret and no text of the answer's own, only ids of the right shape.
* A channel that cannot answer is given no claim, and no answer is taken through it.
"""

from __future__ import annotations

import math
import os
import re
import threading
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any, Final, Protocol

from agentgovern.approve.answer import REJECTED_TYPE, rejection_payload, well_formed_request
from agentgovern.approve.channels.base import (
    AnsweringChannel,
    Authenticated,
    PeerInfo,
    TtyAttestation,
    authenticate_answer,
)
from agentgovern.approve.channels.terminal import TERMINAL, TerminalChannel, summarize
from agentgovern.approve.claims import uniform_refusal
from agentgovern.approve.contract import ApprovalRecord, Resolution, State, current_resolution
from agentgovern.approve.escalation import shows_exact_time_left
from agentgovern.approve.guard import check_confirmation, check_deny_reason, require_structured_answer
from agentgovern.approve.store import Event
from agentgovern.config import Tier
from agentgovern.errors import AgentgovernError
from agentgovern.service.socket import (
    PROTOCOL_VERSION,
    REASON_PROTOCOL,
    current_peer_uid,
    encode_body,
    error_reply,
)

if TYPE_CHECKING:
    from agentgovern.approve.store import ApprovalStore

__all__ = ["DEFAULT_MAX_WAIT", "AnswerPipeline", "AskService", "RaiseRequest", "TiersFor"]

DEFAULT_MAX_WAIT: Final = 25.0
_WAIT_POLL: Final = 0.2
_REQUEST_ID: Final = re.compile(r"req_[0-9a-f]{16}")
_CLAIM_ID: Final = re.compile(r"cl_[0-9a-f]{12}")
_SECRET_HEX: Final = re.compile(r"[0-9a-f]{32}")


class AnswerPipeline(Protocol):
    """The one entry point of the answer pipeline (``approve/answer.py``, §12.3): the structured answer, the
    claim in its wire form, and the principal step 1 authenticated. It returns the resolution, or raises an
    ``AgentgovernError`` whose reason is the failure cause."""

    def __call__(
        self, answer: Mapping[str, Any], claim: str, principal: Authenticated, /
    ) -> Resolution | Mapping[str, Any]: ...


#: ``raise_request(body)``: intake (6.2, 6.4) for the ``create`` op. It returns the stored record.
RaiseRequest = Callable[[Mapping[str, Any]], ApprovalRecord]

#: ``tiers_for(record)``: the ladder of the record's class, tier 1 first (``[]`` when the class has none).
TiersFor = Callable[[ApprovalRecord], Sequence[Tier]]


def _uniform() -> AgentgovernError:
    """Steps 1 and 2 of the pipeline fail with one body whatever the cause (§12.1, PRD 06 §4): the pipeline's
    own, so a refusal here and one from the pipeline cannot be told apart."""
    return uniform_refusal()


def _unavailable(what: str) -> AgentgovernError:
    return AgentgovernError(
        "approval_store_unavailable",
        what=what,
        now="Nothing was decided and every request is unchanged",
        next_step="Run `agentgovern doctor` to see what is missing",
    )


def _request_id(payload: Mapping[str, Any]) -> str:
    value = payload.get("request_id")
    if type(value) is not str or not _REQUEST_ID.fullmatch(value):
        raise AgentgovernError(
            "request_invalid",
            what="The field `request_id` is not a request id",
            now="Nothing was read or changed",
            next_step="Send the id as `req_` and 16 hex characters",
        )
    return value


def _split_claim(text: object) -> tuple[str, bytes] | None:
    """``<claim_id>.<32 hex>`` to the id and the secret, or ``None``."""
    if type(text) is not str:
        return None
    claim_id, _, secret = text.partition(".")
    if not _CLAIM_ID.fullmatch(claim_id) or not _SECRET_HEX.fullmatch(secret):
        return None
    return claim_id, bytes.fromhex(secret)


def _tty(raw: object) -> TtyAttestation | None:
    if not isinstance(raw, Mapping):
        return None
    path = raw.get("path")
    return TtyAttestation(path if isinstance(path, str) else "", raw.get("owned") is True)


class AskService:
    """The ``ask`` phase of the daemon socket (§14.4). See the module text."""

    def __init__(  # noqa: PLR0913 - the collaborators a daemon or a test injects
        self,
        store: ApprovalStore,
        *,
        accept: AnswerPipeline | None = None,
        raise_request: RaiseRequest | None = None,
        tiers_for: TiersFor | None = None,
        channel: AnsweringChannel | None = None,
        uid: int | None = None,
        log: Callable[[str, Mapping[str, Any]], None] | None = None,
        max_wait: float = DEFAULT_MAX_WAIT,
    ) -> None:
        self._store = store
        self._accept = accept
        self._raise = raise_request
        self._tiers_for = tiers_for
        self._channel: AnsweringChannel = channel if channel is not None else TerminalChannel()
        self._uid = os.getuid() if uid is None else uid
        self._log = log if log is not None else (lambda _cause, _detail: None)
        self._max_wait = max_wait
        self._ops: dict[str, Callable[[Mapping[str, Any], int], dict[str, Any]]] = {
            "create": self._op_create,
            "get": self._op_get,
            "wait": self._op_wait,
            "cancel": self._op_cancel,
            "pending": self._op_pending,
            "open": self._op_open,
            "answer": self._op_answer,
        }

    def handle(self, request: dict[str, Any]) -> dict[str, Any]:
        """The :data:`~agentgovern.service.socket.PhaseHandler` of the ``ask`` phase."""
        req_id = request.get("id")
        rid = req_id if isinstance(req_id, str) else None
        peer = current_peer_uid()
        if peer is None or peer != self._uid:
            self._log("peer-uid", {"uid": peer})
            self._reject_step_one("bad_signature", request.get("payload"))
            return self._refusal(rid, _uniform())
        payload = request.get("payload")
        if not isinstance(payload, dict):
            return error_reply(rid, REASON_PROTOCOL, "the ask payload is not an object")
        op = payload.get("op")
        run = self._ops.get(op) if isinstance(op, str) else None
        if run is None:
            return error_reply(rid, REASON_PROTOCOL, "unknown ask op")
        try:
            body = run(payload, peer)
        except AgentgovernError as err:
            return self._refusal(rid, err)
        except Exception:  # a store or ledger fault is a refusal, never a crash and never an allow
            return self._refusal(rid, _unavailable("The approval store failed while handling the request"))
        return {"v": PROTOCOL_VERSION, "id": rid, "ok": True, "payload": body}

    @staticmethod
    def _refusal(rid: str | None, err: AgentgovernError) -> dict[str, Any]:
        return error_reply(rid, err.reason, err.message)

    # -- step 1 of the answer pipeline, logged here (§12.3) ---------------------------------------

    def _step_one_cause(self, tty: TtyAttestation | None) -> str:
        """The cause to log when the channel did not authenticate an answer: ``confirmation_required`` for a
        terminal client with no TTY it owns, else ``bad_signature`` (§12.3 step 1)."""
        if self._channel.name == TERMINAL and (tty is None or not tty.owned or not tty.path):
            return "confirmation_required"
        return "bad_signature"

    def _reject_step_one(self, cause: str, payload: object) -> None:
        """Write ``approval.answer-rejected`` for a refusal at step 1, for an ``answer`` op only (the other
        ops take no answer). Only an id of the right shape is kept from the caller's frame. A ledger that
        cannot take the event never changes the refusal."""
        if not isinstance(payload, Mapping) or payload.get("op") != "answer":
            return
        given = payload.get("answer")
        body = given if isinstance(given, Mapping) else {}
        parsed = _split_claim(body.get("claim"))
        event = rejection_payload(
            1,
            cause,
            channel=self._channel.name,
            request_id=well_formed_request(body.get("request_id")),
            claim_id=parsed[0] if parsed is not None else None,
        )
        try:
            self._store.append_event(Event(REJECTED_TYPE, event))
        except Exception:  # the reply is the same without it, and a store fault is not an answer
            self._log("answer-rejected-unwritten", {"cause": cause})

    def _reject_unstructured(self, payload: Mapping[str, Any], principal: str) -> None:
        """Write ``approval.answer-rejected`` for an answer that is not structured: no claim can be read from
        it, so it fails at step 2 as ``claim_invalid`` (AP-21: every failure is logged; AP-20: a name in the
        frame is not a principal, so the one step 1 authenticated is recorded). Only ids of the right shape
        are kept from the frame; a ledger that cannot take the event never changes the refusal."""
        given = payload.get("answer")
        body = given if isinstance(given, Mapping) else {}
        parsed = _split_claim(body.get("claim"))
        event = rejection_payload(
            2,
            "claim_invalid",
            channel=self._channel.name,
            request_id=well_formed_request(body.get("request_id")),
            claim_id=parsed[0] if parsed is not None else None,
            principal=principal,
        )
        try:
            self._store.append_event(Event(REJECTED_TYPE, event))
        except Exception:  # the reply is the same without it, and a store fault is not an answer
            self._log("answer-rejected-unwritten", {"cause": "claim_invalid"})

    def _exact_time_left(self, record: ApprovalRecord) -> bool:
        """True when ``record`` is at the last ladder tier it can reach, so its card shows the exact time left
        (AP-42, §15.2). A daemon with no ladder to read, or a class it does not know, shows none."""
        if self._tiers_for is None:
            return False
        try:
            return shows_exact_time_left(record, self._tiers_for(record))
        except Exception:  # a card is never withheld for want of a ladder; it just shows minutes
            return False

    # -- views ----------------------------------------------------------------------------------

    def _resolution(self, record: ApprovalRecord | None) -> Resolution:
        return current_resolution(record, read="status", at=self._store.expiry_now().isoformat())

    def _view(self, record: ApprovalRecord | None) -> dict[str, Any]:
        return {
            "found": record is not None,
            "record": record.model_dump(mode="json") if record is not None else None,
            "resolution": self._resolution(record).model_dump(mode="json"),
            "now": self._store.expiry_now().isoformat(),
        }

    # -- ops ------------------------------------------------------------------------------------

    def _op_create(self, payload: Mapping[str, Any], peer: int) -> dict[str, Any]:
        if self._raise is None:
            raise _unavailable("This daemon has no approval intake wired, so it cannot create a request")
        body = payload.get("request")
        if not isinstance(body, Mapping):
            raise AgentgovernError(
                "request_invalid",
                what="The field `request` is not an approval request object",
                now="Nothing was stored",
                next_step="Send an `approval-request/1.0` object",
            )
        record = self._raise(body)
        return {**self._view(record), "request_id": record.request_id}

    def _op_get(self, payload: Mapping[str, Any], peer: int) -> dict[str, Any]:
        return self._view(self._store.get(_request_id(payload)))

    def _op_wait(self, payload: Mapping[str, Any], peer: int) -> dict[str, Any]:
        rid = _request_id(payload)
        asked = payload.get("timeout_s", self._max_wait)
        seconds = float(asked) if type(asked) in (int, float) and math.isfinite(asked) else self._max_wait
        seconds = min(max(seconds, 0.0), self._max_wait)
        pause = threading.Event()
        record = self._store.get(rid)
        for _ in range(math.ceil(seconds / _WAIT_POLL)):
            if record is None or record.state is not State.PENDING:
                break
            pause.wait(_WAIT_POLL)
            record = self._store.get(rid)
        return self._view(record)

    def _op_cancel(self, payload: Mapping[str, Any], peer: int) -> dict[str, Any]:
        from agentgovern.approve.lifecycle import cancel  # noqa: PLC0415 - the lifecycle imports the store

        rid = _request_id(payload)
        run_id = payload.get("run_id")
        if type(run_id) is not str or not cancel(self._store, rid, run_id=run_id):
            raise AgentgovernError(
                "request_not_decisionable",
                what="The request was not cancelled: it is not pending, or the run did not raise it",
                now="Nothing was changed",
                next_step="Only the run that raised a pending request may cancel it",
            )
        return self._view(self._store.read(rid))

    def _op_pending(self, payload: Mapping[str, Any], peer: int) -> dict[str, Any]:
        now = self._store.expiry_now()
        return {
            "requests": [
                summarize(r, now, exact_time_left=self._exact_time_left(r))
                for r in self._store.list_pending()
            ],
            "now": now.isoformat(),
        }

    def _op_open(self, payload: Mapping[str, Any], peer: int) -> dict[str, Any]:
        if self._channel.can_answer is not True:
            raise AgentgovernError(
                "channel_not_configured",
                what=f"The channel `{self._channel.name}` cannot answer, so it is given no claim",
                now="Nothing was opened",
                next_step="Answer in the terminal",
            )
        rid = _request_id(payload)
        record = self._store.get(rid)
        if record is None:
            raise AgentgovernError(
                "deny_request_unknown",
                what="There is no approval request with that id",
                now="Nothing was opened",
                next_step="Run `agentgovern pending` to list what is waiting",
            )
        if record.state is not State.PENDING:
            raise AgentgovernError(
                "request_not_decisionable",
                what=f"The request is already {record.state.value}",
                now="Nothing was opened and nothing can change it",
                next_step="Run `agentgovern pending` to list what is still waiting",
            )
        self._store.revoke_claims(rid, tier=record.tier)  # a re-open voids the earlier unused claim (Q10)
        claim = self._store.issue_claim(rid, self._channel.name, record.tier)
        return {
            "record": record.model_dump(mode="json"),
            "claim": claim.wire(),
            "claim_id": claim.claim_id,
            "expires_at": claim.expires_at,
            "assurance": self._channel.assurance,
            "exact_time_left": self._exact_time_left(record),
            "now": self._store.expiry_now().isoformat(),
        }

    def _op_answer(self, payload: Mapping[str, Any], peer: int) -> dict[str, Any]:
        if self._accept is None:
            raise _unavailable("This daemon has no answer pipeline wired, so it cannot take an answer")
        # Step 1 runs before the answer is parsed (AP-21): a frame from no TTY is refused whatever it holds.
        principal = authenticate_answer(
            self._channel, encode_body(dict(payload)), PeerInfo(peer, _tty(payload.get("tty")))
        )
        if principal is None:
            self._log("channel-authenticity", {"channel": self._channel.name, "uid": peer})
            self._reject_step_one(self._step_one_cause(_tty(payload.get("tty"))), payload)
            raise _uniform()
        try:
            answer = require_structured_answer(payload.get("answer"))
        except AgentgovernError:
            self._reject_unstructured(payload, principal.principal)
            raise _uniform() from None
        self._check_typing(answer, principal.principal)
        resolution = self._accept(answer, answer["claim"], principal)
        doc = resolution.model_dump(mode="json") if isinstance(resolution, Resolution) else dict(resolution)
        return {"resolution": doc, "now": self._store.expiry_now().isoformat()}

    def _check_typing(self, answer: Mapping[str, Any], principal: str) -> None:
        """The typed confirmation and the deny reason, before the commit (§13). Only a holder of a valid claim
        for this request is told, so a stranger learns nothing about the request. A failure is logged as
        ``approval.answer-rejected`` at step 5 like every other, and never with what was typed (AP-21)."""
        record = self._store.get(answer["request_id"])
        parsed = _split_claim(answer["claim"])
        if record is None or parsed is None or record.state is not State.PENDING:
            return
        found = self._store.check_claim(*parsed)
        if not found.ok or found.request_id != record.request_id:
            return
        try:
            if answer["value"] == "approve":
                check_confirmation(record, answer.get("confirmation"))
            else:
                check_deny_reason(record, answer.get("reason"))
        except AgentgovernError as refused:
            event = rejection_payload(
                5,
                refused.reason,
                channel=self._channel.name,
                request_id=record.request_id,
                claim_id=found.claim_id,
                principal=principal,
            )
            try:
                self._store.append_event(Event(REJECTED_TYPE, event, record.ctx.model_dump(mode="json")))
            except Exception:  # the reply is the same without it, and a store fault is not an answer
                self._log("answer-rejected-unwritten", {"cause": refused.reason})
            raise
