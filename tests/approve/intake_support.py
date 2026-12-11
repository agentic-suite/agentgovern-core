"""Builders for the approval intake tests (6.2, 6.4, 6.22; design/approve.md §5.6, §5.7, §16)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

from agentgovern.action import Action, ActionName, Producer
from agentgovern.approve.bus import Bus
from agentgovern.approve.intake import ApprovalIntake
from agentgovern.approve.lifecycle import commit_answer
from agentgovern.approve.store.sqlite import SqliteApprovalStore
from agentgovern.config import ApprovalRouting, ClassMapping, ClassRouting, Tier
from agentgovern.context import RunContext
from agentgovern.decision import Decision
from agentgovern.intake.pipeline import Pipeline
from agentgovern.intake.registry import AdapterRegistry
from tests.approve.store.support import Env
from tests.approve.support import make_ctx
from tests.intake.hook_support import Rig, rig

TTLS = (("irreversible", 300), ("external-send", 900), ("bulk", 1800))


def make_routing(
    *, terminal: bool = True, members: tuple[str, ...] = ("alice",), warning_s: int = 60
) -> ApprovalRouting:
    """The trusted routing a test needs: the three default classes, one roster, the terminal on or off."""
    tiers = (Tier(1, 0, "owners", members, ("terminal",)),)
    classes = {
        name: ClassRouting(name, ttl, warning_s, warning_s + 60, ttl, ttl, tiers) for name, ttl in TTLS
    }
    return ApprovalRouting(
        MappingProxyType(classes),
        MappingProxyType({"owners": members}),
        MappingProxyType({"terminal": terminal}),
        ClassMapping(),
        262_144,
    )


def make_intake(
    env: Env, routing: ApprovalRouting | None = None, bus: Bus | None = None, **kw: Any
) -> ApprovalIntake:
    return ApprovalIntake(
        env.store,
        routing if routing is not None else make_routing(),
        bus=bus,
        clock=env.clock if bus is not None else None,
        **kw,
    )


def approve(store: SqliteApprovalStore, request_id: str, principal: str = "alice") -> None:
    """A human approve, through the one answer commit."""
    done = commit_answer(
        store,
        request_id,
        principal=principal,
        value="approve",
        channel="terminal",
        tier=1,
        claim_id="cl_0123456789ab",
    )
    assert done.outcome == "committed"


def deny(store: SqliteApprovalStore, request_id: str, principal: str = "alice") -> None:
    done = commit_answer(
        store,
        request_id,
        principal=principal,
        value="deny",
        channel="terminal",
        tier=1,
        claim_id="cl_0123456789ab",
    )
    assert done.outcome == "committed"


def count(env: Env, suffix: str) -> int:
    return sum(1 for t in env.types() if t.endswith(suffix))


class Asker:
    """A decider that answers every action with one ``ask`` decision."""

    def __init__(self, decision: Decision) -> None:
        self.decision = decision
        self.calls = 0

    def decide(self, action: Action, ctx: object) -> Decision:
        self.calls += 1
        return self.decision


@dataclass
class AskRig:
    """The hook pipeline with an approval stage on the same ledger, clock and store directory."""

    rig: Rig
    store: SqliteApprovalStore
    intake: ApprovalIntake

    def send(self, n: int = 1, **extra: Any) -> dict[str, Any]:
        from tests.intake.hook_support import payload, tool_raw  # noqa: PLC0415 - next to its only use

        reply = self.rig.pipeline.handle("pre", payload(tool_raw(n, **extra)))
        assert reply.ok, reply
        return reply.payload

    def denied_with(self, answer: str) -> str:
        """The reason code a guard answer carries (the fake hook prints ``{"deny": <code>}``)."""
        got: str = json.loads(answer)["deny"]
        return got


@contextmanager
def ask_rig(
    tmp_path: Path, decision: Decision, routing: ApprovalRouting | None = None, bus: Bus | None = None
) -> Iterator[AskRig]:
    with rig(tmp_path / "store", decider=Asker(decision)) as r:
        store = SqliteApprovalStore(r.store, r.ledger, r.guard)
        stage = ApprovalIntake(
            store,
            routing if routing is not None else make_routing(),
            bus=bus,
            clock=r.clock if bus is not None else None,
        )
        r.pipeline = Pipeline(
            ledger=r.ledger,
            intake=r.intake,
            adapters=AdapterRegistry({"fake_hook": r.hook}),
            decider=r.decider,
            tracker=r.tracker,
            capture=r.config.capture,
            guard=r.guard,
            home=r.store / "home",
            approvals=stage,
        )
        try:
            yield AskRig(r, store, stage)
        finally:
            store.close()


def flood_ask(
    n: int, *, session: str = "s1", agent: str = "agent-a", environment: str = "prod"
) -> tuple[Action, RunContext]:
    """A distinct ask (``n`` is in its arguments) from one source: agent, session and environment."""
    ctx = make_ctx(session_id=session, agent_id=agent)
    action = Action.build(
        id=f"call-{n}",
        principal={"agent_id": agent, "agent_class": "unknown"},
        action=ActionName(domain="db", verb="drop"),
        resource={"tool": "psql", "target": "prod", "environment": environment, "data_class": "customer"},
        arguments={"sql": f"drop table t{n}"},
        ctx=ctx,
        producer=Producer(kind="hook", name="claude", version="1"),
    )
    return action, ctx
