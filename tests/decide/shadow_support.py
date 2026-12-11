"""Helpers for the shadow-mode tests (4.3): scripted decisions and a ledger made through the pipeline.

A ledger for the ``audit query`` tests is written by the real pipeline, so the records are the ones the
daemon writes. ``ScriptedDecider`` answers by the call's ``domain.verb`` and can mark a decision shadow.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from agentgovern.action import Action
from agentgovern.config import Config
from agentgovern.context import RunContext
from agentgovern.decision import Criticality, Decision, Outcome, PolicyRef
from tests.intake.hook_support import Rig, payload, rig, tool_raw

POLICY = PolicyRef(version="7", hash="sha256:" + "a" * 64, posture="balanced", packs=[])


def decision(
    outcome: Outcome,
    *,
    shadow: bool = True,
    reason: str = "policy_match",
    rule: str | None = "deny.writes",
    policy: PolicyRef | None = POLICY,
) -> Decision:
    return Decision(
        outcome=outcome,
        reason_code=reason,
        criticality=Criticality.HIGH,
        explanation="scripted",
        matched_rule=rule,
        policy=policy,
        shadow=shadow,
    )


class ScriptedDecider:
    """Answers each harness tool name (``Write``, ``Read``) from a table; others get a plain allow."""

    def __init__(self, table: Mapping[str, Decision]) -> None:
        self.table = dict(table)
        self.calls = 0

    def decide(self, action: Action, ctx: RunContext) -> Decision:
        self.calls += 1
        found = self.table.get(str(action.resource.attributes.get("raw_tool")))
        return found if found is not None else decision(Outcome.ALLOW, shadow=False, rule="allow.reads")


#: ``Write`` is a shadow deny, ``Read`` a shadow allow, ``Bash`` a shadow ask.
SHADOW_TABLE = {
    "Write": decision(Outcome.DENY, rule="deny.writes"),
    "Read": decision(Outcome.ALLOW, rule="allow.reads"),
    "Bash": decision(Outcome.ASK, reason="human_gate_required", rule="ask.shell"),
}


def write_call(n: int, session: str = "s1", **extra: Any) -> dict[str, Any]:
    """A ``Write`` tool call (``fs.write``)."""
    return tool_raw(
        n, session=session, tool_name="Write", tool_input={"file_path": f"/work/p/w{n}.txt"}, **extra
    )


def read_call(n: int, session: str = "s1") -> dict[str, Any]:
    return tool_raw(n, session=session)


def shell_call(n: int, session: str = "s1") -> dict[str, Any]:
    return tool_raw(n, session=session, tool_name="Bash", tool_input={"command": f"echo {n}"})


def send(r: Rig, raw: dict[str, Any], mode: str = "guard") -> Any:
    return r.pipeline.handle("pre", payload(raw, mode))


def make_ledger(store: Path, config: Config | None = None) -> None:
    """A store whose ledger holds, in order: a shadow deny, a shadow ask, a shadow allow, a normal deny
    (no shadow), a normal allow, and a shadow deny in a second session."""
    table = dict(SHADOW_TABLE)
    table["Delete"] = decision(Outcome.DENY, shadow=False, rule="deny.deletes")
    with rig(store, config=config, decider=ScriptedDecider(table)) as r:
        send(r, write_call(1))
        r.clock.advance(60)
        send(r, shell_call(2))
        r.clock.advance(60)
        send(r, read_call(3))
        r.clock.advance(60)
        send(r, tool_raw(4, tool_name="Delete", tool_input={"file_path": "/work/p/d.txt"}))
        r.clock.advance(60)
        send(r, tool_raw(5, tool_name="Glob", tool_input={"pattern": "*"}))
        r.clock.advance(60)
        send(r, write_call(6, session="s2"))


def ledger_records(store: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for file in sorted((store / "ledger").glob("seg-*.jsonl")):
        out += [json.loads(x) for x in file.read_text().splitlines() if x.strip()]
    return out
