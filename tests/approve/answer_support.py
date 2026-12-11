"""Builders for the answer-pipeline tests (6.13, 6.14; design/approve.md §12, §22.1 G30)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agentgovern.approve.answer import REJECTED_TYPE, AnswerPipeline, Arrival
from agentgovern.approve.claims import Attempts, ClaimChecker
from agentgovern.approve.contract import ApprovalRecord
from agentgovern.approve.guard import confirmation_phrase
from agentgovern.approve.lifecycle import DECIDED_TYPE
from agentgovern.approve.store import Claim
from tests.approve.claims_support import ClaimRig
from tests.approve.store.support import CHANNEL, open_env

__all__ = ["DECIDED_TYPE", "LATE_TYPE", "REJECTED_TYPE", "Rig", "StaticRoster", "open_rig", "terminal"]

LATE_TYPE = "agentgovern.approval.late-answer.v1"
PEOPLE = ("alice", "bob", "carol")


@dataclass
class StaticRoster:
    """A roster a test can edit between answers. ``by_class`` overrides ``default`` for one class."""

    default: tuple[str, ...] = PEOPLE
    by_class: dict[str, tuple[str, ...]] = field(default_factory=dict)

    def members(self, class_name: str, tier: int) -> tuple[str, ...] | None:
        del tier
        return self.by_class.get(class_name, self.default)


def terminal(principal: str | None = "alice", **over: Any) -> Arrival:
    """A terminal arrival that passes step 1: the peer is the daemon's uid and the client has a TTY."""
    base: dict[str, Any] = {"channel": CHANNEL, "principal": principal, "peer_uid_ok": True, "tty": True}
    base.update(over)
    return Arrival(**base)


@dataclass
class Rig(ClaimRig):
    pipeline: AnswerPipeline
    roster: StaticRoster

    def answer(
        self,
        record: ApprovalRecord,
        claim: Claim | str,
        value: str = "approve",
        *,
        confirm: bool = True,
        **over: Any,
    ) -> dict[str, Any]:
        """The structured answer of §12.3, with the typed phrase an irreversible approve needs."""
        body: dict[str, Any] = {
            "request_id": record.request_id,
            "claim": claim if isinstance(claim, str) else claim.wire(),
            "action_identity": record.action_identity,
            "value": value,
        }
        phrase = confirmation_phrase(record)
        if value == "approve" and phrase is not None and confirm:
            body["confirmation"] = phrase
        if value == "deny":
            body["reason"] = "not this one"
        body.update(over)
        return body

    def decided(self) -> list[dict[str, Any]]:
        return self.of_type(DECIDED_TYPE)

    def of_type(self, kind: str) -> list[dict[str, Any]]:
        return [r for r in self.env.records() if r["type"] == kind]

    def rejections(self) -> list[dict[str, Any]]:
        return self.of_type(REJECTED_TYPE)


def open_rig(  # noqa: PLR0913 - one keyword per knob a test turns
    tmp_path: Path,
    *,
    roster: StaticRoster | None = None,
    attempts: Attempts | None = None,
    requester_of: Callable[[ApprovalRecord], str | None] | None = None,
    self_review_allowed: frozenset[str] = frozenset(),
    name: str = "store",
) -> Rig:
    env = open_env(tmp_path, name=name)
    people = roster if roster is not None else StaticRoster()
    checker = ClaimChecker(env.store, attempts)
    extra: dict[str, Any] = {} if requester_of is None else {"requester_of": requester_of}
    pipeline = AnswerPipeline(
        env.store, people, claims=checker, self_review_allowed=self_review_allowed, **extra
    )
    return Rig(env, checker, pipeline, people)
