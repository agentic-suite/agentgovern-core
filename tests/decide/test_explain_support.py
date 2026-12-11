"""Helpers the explain and actionability tests share (0.1.0-M4, 4.1, 4.2). It holds no test."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from agentgovern.decide import explain
from agentgovern.decide.engine import Settings
from agentgovern.decide.policy.root import PolicyRoot
from agentgovern.testing.golden import STORE, GoldenCase

#: A small owner policy for the explain tests: what it allows, and the rules that flip on one change.
RULES = """
@id("t.reads") @reason_code("policy_match")
permit (principal, action == Agentgovern::Action::"fs.read", resource);

@id("t.write") @reason_code("policy_match")
permit (principal, action == Agentgovern::Action::"fs.write", resource);

@id("t.no_prod_write") @reason_code("policy_match")
forbid (principal, action == Agentgovern::Action::"fs.write", resource)
when { context.environment == "prod" };

@id("t.no_secret_write") @reason_code("policy_match")
forbid (principal, action == Agentgovern::Action::"fs.append", resource)
when { context.data_class == "secret" };

@id("t.append") @reason_code("policy_match")
permit (principal, action == Agentgovern::Action::"fs.append", resource);

@id("t.ask_prod_copy") @reason_code("human_gate_required") @human_gate("required")
permit (principal, action == Agentgovern::Action::"fs.copy", resource)
when { context.environment == "prod" };

@id("t.copy") @reason_code("policy_match")
permit (principal, action == Agentgovern::Action::"fs.copy", resource);

@id("t.no_prod_move") @reason_code("policy_match")
forbid (principal, action == Agentgovern::Action::"fs.move", resource)
when { context.environment == "prod" };

@id("t.no_secret_move") @reason_code("policy_match")
forbid (principal, action == Agentgovern::Action::"fs.move", resource)
when { context.data_class == "secret" };

@id("t.move") @reason_code("policy_match")
permit (principal, action == Agentgovern::Action::"fs.move", resource);
"""


def line_of(rule_id: str, text: str = RULES) -> int:
    """The line of rule ``rule_id`` in ``text`` (1-based), so a test never counts lines by hand."""
    for number, line in enumerate(text.splitlines(), start=1):
        if f'@id("{rule_id}")' in line:
            return number
    raise KeyError(rule_id)


def declared(pair: str, **extra: Any) -> dict[str, Any]:
    """A raw call to a tool the owner's code declared as ``pair`` (a write)."""
    call: dict[str, Any] = {
        "harness": "raw",
        "tool": pair.replace(".", "_"),
        "declaration": {"action_class": "write", "action": pair},
    }
    call.update(extra)
    return call


def write_policy(
    root: Path, cedar: str = RULES, *, default: str = "deny", posture: str = "balanced", shadow: bool = False
) -> Path:
    """A policy root with one manifest and one rules file; returns the root."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "policy.toml").write_text(
        f'version = "t-1"\nposture = "{posture}"\ndefault = "{default}"\nshadow = {str(shadow).lower()}\n',
        encoding="utf-8",
    )
    (root / "rules.cedar").write_text(cedar, encoding="utf-8")
    return root


def case_of(call: dict[str, Any], agent: dict[str, Any] | None = None) -> GoldenCase:
    return GoldenCase.model_validate({"name": "t", "call": call, "agent": agent or {}})


def run(
    call: dict[str, Any],
    root: Path,
    *,
    kind: Literal["env", "store"] = "env",
    agent: dict[str, Any] | None = None,
    posture: str = "balanced",
) -> explain.Explanation:
    """``explain`` for ``call`` against the policy at ``root``, as the command does it."""
    return explain.explain_case(
        case_of(call, agent),
        root=PolicyRoot(root, kind),
        settings=Settings(posture=posture),
        store=STORE,
    )
