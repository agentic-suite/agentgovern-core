"""Shared builders for the approve tests (design/approve.md §5)."""

from __future__ import annotations

import random
from typing import Any

from agentgovern.action import Action, ActionName, Producer
from agentgovern.context import RunContext, new_ulid
from agentgovern.decision import Criticality, Decision, Outcome, PolicyRef

IDENTITY = "sha256:" + "ab" * 32
EXPIRES = "2030-01-01T00:05:00+00:00"
POLICY_HASH = "sha256:" + "cd" * 32


def make_ctx(**kw: Any) -> RunContext:
    base: dict[str, Any] = {
        "run_id": new_ulid(1_700_000_000_000, random.Random(1)),  # noqa: S311 - deterministic on purpose
        "session_id": "s1",
        "agent_id": "agent-a",
        "harness": {"name": "claude_code", "version": "1.2.3"},
        "project": "/work/p",
    }
    base.update(kw)
    return RunContext(**base)


def make_action(args: dict[str, Any] | None = None) -> Action:
    return Action.build(
        id="call-1",
        principal={"agent_id": "agent-a", "agent_class": "unknown"},
        action=ActionName(domain="db", verb="drop"),
        resource={"tool": "psql", "target": "prod", "environment": "prod", "data_class": "customer"},
        arguments=args if args is not None else {"sql": "drop table t"},
        ctx=make_ctx(),
        producer=Producer(kind="hook", name="claude", version="1"),
    )


def make_decision(**kw: Any) -> Decision:
    base: dict[str, Any] = {
        "outcome": Outcome.ASK,
        "reason_code": "irreversible_action",
        "criticality": Criticality.HIGH,
        "explanation": "The action cannot be undone.",
        "matched_rule": "gate.destructive_shell",
        "policy": PolicyRef(version="3", hash=POLICY_HASH, posture="balanced"),
        "permitted_alternatives": ["fs.read"],
        "ledger_ref": {"ledger_id": "L1", "seq": 7},
    }
    base.update(kw)
    return Decision(**base)


def good_request(**over: Any) -> dict[str, Any]:
    """A valid producer-supplied ``approval-request/1.0`` as plain JSON-like data."""
    body: dict[str, Any] = {
        "schema": "approval-request/1.0",
        "action_identity": IDENTITY,
        "tool": "psql",
        "server": None,
        "action": {"domain": "db", "verb": "drop"},
        "arguments": {"sql": "drop table t"},
        "ctx": make_ctx().model_dump(mode="json"),
        "environment": "prod",
        "data_class": "customer",
        "class": "irreversible",
        "reason_code": "irreversible_action",
        "policy_ref": {"version": "3", "hash": POLICY_HASH, "posture": "balanced", "packs": []},
        "criticality": "high",
        "expires_at": EXPIRES,
        "requested_by": {"kind": "hook", "name": "claude", "version": "1"},
        "blast_radius": {
            "resource": "prod db",
            "reversibility": "irreversible",
            "affected_estimate": 1,
            "credential_class": "unknown",
        },
        "session_tail": [{"title": "db.query", "outcome": "allow"}],
        "alternatives": ["fs.read"],
        "decision_ref": {"ledger_id": "L1", "seq": 7},
    }
    body.update(over)
    return body
