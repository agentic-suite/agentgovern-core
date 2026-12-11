"""A shadow policy lets a call through only when no candidate that must enforce is also against it (4.3, C3).

Decision C3: shadow lets through a deny or ask from owner rules and the default only. A gate ask, a
``gate.self_protect`` forbid, an unknown action and every failure still enforce. The winner of the
combination is one candidate; a gate or failure candidate that lost to a stronger owner deny must still
keep the call blocked (M4-CR-DEC-1).
"""

from __future__ import annotations

import pytest

from agentgovern.clock import FakeClock
from agentgovern.decide import cedar, gate, schema
from agentgovern.decide.engine import Engine, Evaluation, FixedSource, Settings
from agentgovern.decision import Outcome
from tests.decide.test_alternatives_engine import POLICY, Loaded
from tests.decide.test_engine import Builder, Contrib, Reader, make_action, make_ctx

pytestmark = pytest.mark.req("DE-52")

OWNER = """
@id("a.deny.send") @reason_code("policy_match")
forbid (principal, action == Agentgovern::Action::"email.send", resource);

@id("a.deny.write") @reason_code("policy_match") @criticality("critical")
forbid (principal, action == Agentgovern::Action::"fs.write", resource);

@id("a.ask.insert") @reason_code("human_gate_required") @human_gate("required")
permit (principal, action == Agentgovern::Action::"db.insert", resource);
"""


def evaluation(
    action_domain: str, verb: str, *, segments: object = None, contrib: bool = False
) -> Evaluation:
    handles = cedar.load_handles(schema_text=schema.base_text(), owner_text=OWNER, gate_text=gate.gate_text())
    engine = Engine(
        settings=Settings(),
        source=FixedSource(Loaded(POLICY, handles, Outcome.DENY, shadow=True)),
        requests=Builder(),
        session=Reader(),
        contributors=[Contrib("late", first=False, failure_code="engine_unavailable", boom=True)]
        if contrib
        else [],
        clock=FakeClock(),
        alternatives=False,
    )
    return engine.evaluate_detailed(make_action(action_domain, verb, segments), make_ctx())


def test_an_owner_deny_alone_is_shadow() -> None:
    got = evaluation("fs", "write").decision
    assert (got.outcome, got.matched_rule, got.shadow) == (Outcome.DENY, "a.deny.write", True)


def test_an_owner_ask_alone_is_shadow() -> None:
    got = evaluation("db", "insert").decision
    assert (got.outcome, got.matched_rule, got.shadow) == (Outcome.ASK, "a.ask.insert", True)


def test_an_owner_deny_that_beats_a_gate_ask_still_enforces() -> None:
    found = evaluation("email", "send")
    assert any(c.rule == "gate.external_send" for c in found.candidates)  # the gate asks as well
    assert (found.decision.outcome, found.decision.matched_rule) == (Outcome.DENY, "a.deny.send")
    assert found.decision.shadow is False


def test_an_owner_deny_beside_an_unknown_action_segment_still_enforces() -> None:
    found = evaluation("shell", "exec", segments=["fs.write", "bogus.verb"])
    assert found.decision.matched_rule == "a.deny.write"
    assert found.decision.shadow is False


def test_an_owner_deny_beside_a_failed_contributor_still_enforces() -> None:
    found = evaluation("fs", "write", contrib=True)
    assert found.decision.matched_rule == "a.deny.write"
    assert found.decision.shadow is False


def test_a_default_deny_beside_a_gate_ask_still_enforces() -> None:
    found = evaluation("secrets", "write")  # no owner rule; the gate asks, the manifest default denies
    assert (found.decision.outcome, found.decision.matched_rule) == (Outcome.DENY, "engine.default_deny")
    assert any(c.rule == "gate.secrets_write" for c in found.candidates)
    assert found.decision.shadow is False
