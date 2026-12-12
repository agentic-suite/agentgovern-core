"""The four approval frames of the library path (design/approve.md §5.6, §5.8, §6.3, §9.2, §7.5).

The SDK and the LangGraph recorder reach the approval stage through four frame operations that the pipeline
answers next to ``evaluate``. This module is what answers them, over the real stage: the one
:class:`~agentgovern.approve.intake.ApprovalIntake` (raise or find a request), the store (read a request),
:func:`~agentgovern.approve.lifecycle.consume` (use an approval once) and
:func:`~agentgovern.approve.lifecycle.cancel` (a producer withdraws). Every body is JSON, every reply is a
JSON object, and nothing is decided here that the stage does not already decide.

``ask``      ``{ctx, action, expires_in?}`` ->
             ``{request_id, action_identity, expires_at, resolution}``
``resolve``  ``{request_id, read: "status" | "enforcer"}`` -> ``{resolution}``
``consume``  ``{ctx, action, request_id, arguments?}`` -> ``{outcome, reason_code, resolution}``
``cancel``   ``{request_id, run_id}`` -> ``{resolution}``

``ask`` never uses an approval and never upgrades a policy deny (§6.3, Q6): it decides the action itself,
with the pipeline's decider, and refuses a ``deny``. A ``decision`` in the body is never read, so a caller
cannot upgrade a deny or make its own fields look trusted (IN-62, G6). The identity an approval is bound
to is always computed here, from the action (§9.1); the caller never supplies it.

A request a producer made with the socket ``create`` op bound the keyed digest of the producer's own arguments
(AP-2, I9). The producer holds no store key, so ``consume`` takes those ``arguments`` again: the stage
recomputes the keyed digest from them, ignores the ``args_digest`` of the ``action``, and a difference is
``deny_action_identity_mismatch`` (G6). Without ``arguments`` the action's own digest is used, as for the
library ``ask``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any, Final

from agentgovern.action import Action
from agentgovern.approve import lifecycle
from agentgovern.approve.contract import current_resolution
from agentgovern.context import RunContext
from agentgovern.decision import Decision, Outcome

if TYPE_CHECKING:
    from agentgovern.approve.intake import ApprovalIntake

__all__ = ["ApprovalFrames", "FrameRefused"]

_READS: Final = ("status", "enforcer")


class FrameRefused(Exception):  # noqa: N818 - named for the outcome
    """A frame that is refused with a registered reason code. The pipeline turns it into a refused reply."""

    def __init__(self, reason: str, message: str, decision: Decision | None = None) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message
        #: The decision the refusal came from, for the pipeline to record (``None``: it has none of its own).
        self.decision = decision


class FrameBad(ValueError):  # noqa: N818 - the name the pipeline and its tests catch
    """A frame body that is not the shape of the contract (the pipeline's ``socket_protocol_error``)."""


def _text(body: Mapping[str, Any], name: str) -> str:
    value = body.get(name)
    if type(value) is not str or not value:
        raise FrameBad(f"{name} must be text")
    return value


def _action(body: Mapping[str, Any], ctx: RunContext) -> Action:
    action: Action = Action.model_validate(body.get("action"))
    return action.model_copy(update={"ctx": ctx})


class ApprovalFrames:
    """The four frames, over one intake (and so one store)."""

    def __init__(self, intake: ApprovalIntake, decide: Callable[[Action, RunContext], Decision]) -> None:
        self._intake = intake
        self._store = intake.store
        self._decide = decide

    def ask(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """Raise the request for ``action``, or find the identical one this session already has (IN-63)."""
        ctx = RunContext.model_validate(body.get("ctx"))
        action = _action(body, ctx)
        try:
            decision = self._decide(action, ctx)  # the policy's own decision: nothing the caller sent
        except Exception:  # any decider failure is a refusal (R-1)
            raise FrameRefused(
                "engine_unavailable", "The decision engine failed, so nothing was asked."
            ) from None
        if decision.outcome is Outcome.DENY:
            raise FrameRefused(decision.reason_code, "A policy deny raises no approval request.", decision)
        expires_in = body.get("expires_in")
        if expires_in is not None and (type(expires_in) is not int or expires_in <= 0):
            raise FrameBad("expires_in must be a positive number of seconds")
        record, answered = self._intake.ask_decided(action, ctx, decision, expires_in=expires_in)
        return {
            # The pipeline records this decision and takes it off the reply.
            "decision": answered.model_dump(mode="json"),
            "request_id": record.request_id,
            "action_identity": record.action_identity,
            "expires_at": record.expires_at,
            "resolution": current_resolution(record, read="status").model_dump(mode="json"),
        }

    def resolve(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """What a read of the request says now. A request past its deadline reads ``expired`` (AP-3)."""
        request_id = _text(body, "request_id")
        read = body.get("read", "enforcer")
        if read not in _READS:
            raise FrameBad("read must be status or enforcer")
        record = self._store.get(request_id)
        return {"resolution": current_resolution(record, read=read).model_dump(mode="json")}

    def consume(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """Use the approval for the call the enforcer is about to run: allow once, or a deny (§9.2)."""
        ctx = RunContext.model_validate(body.get("ctx"))
        action = _action(body, ctx)
        if "arguments" in body:
            arguments = body["arguments"]
            if not isinstance(arguments, Mapping):
                raise FrameBad("arguments must be an object")
            # AP-2, I9: the keyed digest is the stage's own computation, so a caller cannot supply a match.
            digest = lifecycle.arguments_digest(self._store, arguments)
            action = action.model_copy(update={"args_digest": digest})
        used = lifecycle.consume(self._store, _text(body, "request_id"), action)
        return {
            "outcome": "allow" if used.allow else "deny",
            "reason_code": used.reason_code,
            "resolution": None if used.resolution is None else used.resolution.model_dump(mode="json"),
        }

    def cancel(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """The run that raised a request withdraws it (AP-7). Another run, or no such request, is refused."""
        request_id, run_id = _text(body, "request_id"), _text(body, "run_id")
        record = self._store.read(request_id)
        if record is None or record.ctx.run_id != run_id:
            raise FrameRefused("deny_request_unknown", "No such request for this run.")
        lifecycle.cancel(self._store, request_id, run_id=run_id)
        now = current_resolution(self._store.get(request_id), read="enforcer")
        return {"resolution": now.model_dump(mode="json")}
