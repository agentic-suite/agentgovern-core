"""A shadow deny reaches Claude Code as no answer at all (4.3, DE-52, J13).

The same wiring as ``test_refusal_wiring.py``: a captured ``PreToolUse`` payload goes through the real hook
client (a separate process), the real daemon and the real engine with real Cedar. The policy denies
writes; marked shadow, the write is admitted and recorded as a would-have-blocked decision, and with
``shadow`` off the same payload is refused. Claude Code itself is not run.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from agentgovern.decide import cedar, schema
from agentgovern.decide.engine import Engine, FixedSource, Settings
from agentgovern.decision import Decision
from tests.intake.claude_code.test_refusal_wiring import (
    ASK_WRITES,
    OWNER,
    POLICY,
    Builder,
    Loaded,
    Reader,
    captured,
    denials,
    hook,
    reason,
)
from tests.intake.hook_support import Daemon

pytestmark = pytest.mark.req("DE-52", "IN-8")


def engine(owner: str, *, shadow: bool) -> Engine:
    handles = cedar.load_handles(schema_text=schema.base_text(), owner_text=owner, gate_text="")
    return Engine(
        settings=Settings(),
        source=FixedSource(Loaded(policy=POLICY, handles=handles, shadow=shadow)),
        requests=Builder(),
        session=Reader(),
    )


def evaluated(d: Daemon) -> list[Decision]:
    return [
        Decision.model_validate(r["payload"]["decision"])
        for r in d.records()
        if r["type"] == "agentgovern.decision.evaluated.v1"
    ]


@pytest.mark.parametrize("owner", [OWNER, ASK_WRITES], ids=["deny", "ask"])
def test_a_shadow_write_is_admitted_and_recorded_as_would_have_been_blocked(
    rt: Path, tmp_path: Path, owner: str
) -> None:
    store = tmp_path / "s"
    with Daemon(store, decider=engine(owner, shadow=True), adapters=None) as d:
        answer = hook(store, captured("edit-05"))
    assert answer == {}  # nothing for Claude Code to block on: its own rules apply
    assert denials(d) == []
    (recorded,) = evaluated(d)
    assert recorded.shadow is True
    assert recorded.outcome.value in {"deny", "ask"}
    assert recorded.enforced_by.value == "none"


def test_the_same_write_is_refused_once_shadow_is_off(rt: Path, tmp_path: Path) -> None:
    store = tmp_path / "s"
    with Daemon(store, decider=engine(OWNER, shadow=False), adapters=None) as d:
        refused = hook(store, captured("edit-05"))
    assert reason(refused).startswith("agentgovern refused this action (policy_match). ")
    assert evaluated(d) == []
    assert denials(d)[0]["decision"]["shadow"] is False
