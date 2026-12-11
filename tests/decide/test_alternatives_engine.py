"""The engine fills ``permitted_alternatives`` of a deny (4.14; design/decision-controls.md §6.3).

Real Cedar policy, fake builder and session reader. A candidate is decided by the same engine, so the
policy that denied the call is the policy that allows each pair that comes back.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest

import agentgovern.decide.engine as engine_mod
from agentgovern.action import Action
from agentgovern.clock import FakeClock
from agentgovern.decide import cedar, failure, schema
from agentgovern.decide.candidate import Request, SessionState
from agentgovern.decide.engine import Engine, Evaluation, FixedSource, Settings, Snapshot
from agentgovern.decision import Decision, Outcome, PolicyRef
from tests.decide.test_engine import Builder, Contrib, Reader, make_action, make_ctx

pytestmark = pytest.mark.req("DE-3", "EN-1")

POLICY = PolicyRef(version="7", hash="sha256:" + "b" * 64, posture="balanced", packs=[])

OWNER = """
@id("allow.query") @reason_code("policy_match")
permit (principal, action in [Agentgovern::Action::"db.query", Agentgovern::Action::"fs.read"], resource);

@id("deny.drop") @reason_code("policy_match") @criticality("critical")
forbid (principal, action == Agentgovern::Action::"db.drop", resource);

@id("deny.update") @reason_code("policy_match")
forbid (principal, action == Agentgovern::Action::"db.update", resource);

@id("ask.insert") @reason_code("human_gate_required") @human_gate("required")
permit (principal, action == Agentgovern::Action::"db.insert", resource);
"""


@dataclass(frozen=True)
class Loaded:
    policy: PolicyRef
    handles: cedar.Handles
    default: Outcome = Outcome.DENY
    declared: frozenset[str] = frozenset()
    shadow: bool = False


@pytest.fixture(scope="module")
def handles() -> cedar.Handles:
    return cedar.load_handles(schema_text=schema.base_text(), owner_text=OWNER, gate_text="")


def make_engine(  # noqa: PLR0913 - one keyword per seam
    handles: cedar.Handles,
    *,
    default: Outcome = Outcome.DENY,
    shadow: bool = False,
    builder: Builder | None = None,
    reader: Reader | None = None,
    clock: FakeClock | None = None,
    contributors: tuple[Contrib, ...] = (),
) -> Engine:
    return Engine(
        settings=Settings(),
        source=FixedSource(Loaded(POLICY, handles, default, shadow=shadow)),
        requests=builder or Builder(),
        session=reader or Reader(),
        contributors=contributors,
        clock=clock or FakeClock(),
    )


def ev(engine: Engine, action: Action) -> Decision:
    return engine.evaluate(action, make_ctx())


def test_a_deny_lists_the_curated_pairs_the_same_policy_allows(handles: cedar.Handles) -> None:
    got = ev(make_engine(handles), make_action("db", "delete"))
    assert (got.outcome, got.matched_rule) == (Outcome.DENY, "engine.default_deny")
    # db.update is denied by a rule, db.insert asks, db.export has no rule: only db.query is allowed
    assert got.permitted_alternatives == ["db.query"]


def test_every_returned_alternative_re_evaluates_to_allow_through_the_same_engine(
    handles: cedar.Handles,
) -> None:
    engine = make_engine(handles)
    got = ev(engine, make_action("db", "delete"))
    assert got.permitted_alternatives
    for pair in got.permitted_alternatives:
        domain, verb = pair.split(".")
        assert ev(engine, make_action(domain, verb)).outcome is Outcome.ALLOW


def test_the_outcome_and_everything_else_of_the_deny_are_unchanged(handles: cedar.Handles) -> None:
    engine = make_engine(handles)
    action = make_action("db", "delete")
    plain = engine._evaluate(action, make_ctx(), engine_mod._Seen(), enrich=False).decision
    got = ev(engine, action)
    assert plain.permitted_alternatives == []
    assert got.model_copy(update={"permitted_alternatives": []}) == plain
    assert got.permitted_alternatives == ["db.query"]


def test_a_shell_action_with_segments_still_gets_alternatives(handles: cedar.Handles) -> None:
    action = make_action("shell", "exec", segments=["shell.exec", "db.drop"])
    got = ev(make_engine(handles), action)
    assert got.matched_rule == "deny.drop"  # the riskier segment decided it
    assert got.permitted_alternatives == ["db.query"]  # the candidate was decided with no segments


def test_a_candidate_is_decided_by_the_gate_too(handles: cedar.Handles) -> None:
    got = ev(make_engine(handles), make_action("db", "drop"))
    assert got.permitted_alternatives == ["db.query"]
    assert "db.insert" not in got.permitted_alternatives


def test_allow_and_ask_get_no_alternatives(handles: cedar.Handles) -> None:
    engine = make_engine(handles)
    assert ev(engine, make_action("db", "query")).permitted_alternatives == []
    asked = ev(engine, make_action("db", "insert"))
    assert asked.outcome is Outcome.ASK
    assert asked.permitted_alternatives == []
    default_ask = ev(make_engine(handles, default=Outcome.ASK), make_action("db", "delete"))
    assert default_ask.outcome is Outcome.ASK
    assert default_ask.permitted_alternatives == []


def test_a_shadow_deny_still_gets_alternatives(handles: cedar.Handles) -> None:
    got = ev(make_engine(handles, shadow=True), make_action("db", "drop"))
    assert (got.outcome, got.shadow) == (Outcome.DENY, True)
    assert got.permitted_alternatives == ["db.query"]


def test_decide_and_evaluate_detailed_carry_the_alternatives(handles: cedar.Handles) -> None:
    engine = make_engine(handles)
    action = make_action("db", "drop")
    assert engine.decide(action, make_ctx()).permitted_alternatives == ["db.query"]
    detailed = engine.evaluate_detailed(action, make_ctx())
    assert isinstance(detailed, Evaluation)
    assert detailed.decision.permitted_alternatives == ["db.query"]
    assert detailed.winner.rule == "deny.drop"


# ---- failure and unknown winners ------------------------------------------------------------------


class CountingReader(Reader):
    def __init__(self, fail: bool = False) -> None:
        super().__init__(fail)
        self.reads = 0

    def read(self, action: Action, ctx: Any) -> SessionState:
        self.reads += 1
        return super().read(action, ctx)


def test_a_failure_deny_never_gains_alternatives_and_no_candidate_is_decided(handles: cedar.Handles) -> None:
    reader = CountingReader(fail=True)
    got = ev(make_engine(handles, reader=reader), make_action("db", "delete"))
    assert got.reason_code == "session_store_unavailable"
    assert got.permitted_alternatives == []
    assert reader.reads == 1  # the call itself; no candidate was decided


def test_no_valid_policy_never_gains_alternatives() -> None:
    engine = Engine(
        settings=Settings(),
        source=FixedSource(engine_mod.Unavailable(failure.unavailable_policy("balanced"))),
        requests=Builder(),
        session=CountingReader(),
    )
    got = engine.decide(make_action("db", "delete"), make_ctx())
    assert (got.outcome, got.reason_code) == (Outcome.DENY, "policy_unavailable")
    assert got.permitted_alternatives == []


def test_an_unknown_action_deny_never_gains_alternatives(handles: cedar.Handles) -> None:
    reader = CountingReader()
    got = ev(make_engine(handles, reader=reader), make_action("unknown", "unknown"))
    assert got.reason_code == "unknown_action"
    assert got.permitted_alternatives == []
    assert reader.reads == 1


# ---- the candidates are never enriched in turn ----------------------------------------------------


def test_a_nested_candidate_decision_gets_no_alternatives(
    handles: cedar.Handles, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[bool, Decision]] = []
    plain = Engine._evaluate

    def spy(self: Engine, action: Action, ctx: Any, seen: Any, enrich: bool = True) -> Evaluation:
        got = plain(self, action, ctx, seen, enrich=enrich)
        calls.append((enrich, got.decision))
        return got

    monkeypatch.setattr(Engine, "_evaluate", spy)
    got = ev(make_engine(handles), make_action("db", "delete"))
    assert got.permitted_alternatives == ["db.query"]
    nested = calls[:-1]
    assert nested, "the candidates were decided"
    assert not any(enrich for enrich, _ in nested)
    # db.update is a deny whose own table entry would give db.query: it must not be enriched
    denied = [d for _, d in nested if d.outcome is Outcome.DENY]
    assert denied
    assert all(d.permitted_alternatives == [] for d in denied)
    assert calls[-1] == (True, got)


# ---- best effort ----------------------------------------------------------------------------------


class FailingOn(Builder):
    def __init__(self, pair: str) -> None:
        super().__init__()
        self.bad = pair

    def request(
        self, action: Action, ctx: Any, pair: str, state: SessionState, snapshot: Snapshot
    ) -> Request:
        if pair == self.bad:
            raise RuntimeError("builder bug on a candidate")
        return super().request(action, ctx, pair, state, snapshot)


def test_an_error_while_deciding_a_candidate_leaves_the_deny_with_no_alternatives(
    handles: cedar.Handles,
) -> None:
    engine = make_engine(handles, builder=FailingOn("db.query"))
    got = ev(engine, make_action("db", "delete"))  # evaluate may raise, but not for this
    assert (got.outcome, got.matched_rule) == (Outcome.DENY, "engine.default_deny")
    assert got.permitted_alternatives == []
    assert engine.decide(make_action("db", "delete"), make_ctx()).outcome is Outcome.DENY


class Slow(Builder):
    """Moves the engine's clock while a candidate is being decided."""

    def __init__(self, clock: FakeClock, ns_ms: float, only: str) -> None:
        super().__init__()
        self.clock, self.ms, self.only = clock, ns_ms, only

    def request(
        self, action: Action, ctx: Any, pair: str, state: SessionState, snapshot: Snapshot
    ) -> Request:
        if pair == self.only:
            self.clock.advance(self.ms / 1000)
        return super().request(action, ctx, pair, state, snapshot)


def test_candidates_over_the_sub_budget_give_no_alternatives_and_the_same_deny(
    handles: cedar.Handles,
) -> None:
    clock = FakeClock()
    engine = make_engine(handles, builder=Slow(clock, 13, "db.query"), clock=clock)  # 12.5 ms is the budget
    got = engine.decide(make_action("db", "delete"), make_ctx())
    assert (got.outcome, got.reason_code) == (Outcome.DENY, "default_deny")
    assert got.permitted_alternatives == []


def test_candidates_inside_the_sub_budget_keep_their_alternatives(handles: cedar.Handles) -> None:
    clock = FakeClock()
    engine = make_engine(handles, builder=Slow(clock, 10, "db.query"), clock=clock)
    assert engine.decide(make_action("db", "delete"), make_ctx()).permitted_alternatives == ["db.query"]


class Costly(Builder):
    """The call itself costs ``first_ms``; every candidate decided after it costs ``each_ms``."""

    def __init__(self, clock: FakeClock, first_ms: float, each_ms: float) -> None:
        super().__init__()
        self.clock, self.first, self.each = clock, first_ms, each_ms

    def request(
        self, action: Action, ctx: Any, pair: str, state: SessionState, snapshot: Snapshot
    ) -> Request:
        self.clock.advance((self.each if self.pairs else self.first) / 1000)
        return super().request(action, ctx, pair, state, snapshot)


@pytest.mark.parametrize("shadow", [False, True])
def test_alternatives_never_push_a_decision_past_the_evaluation_budget(
    handles: cedar.Handles, shadow: bool
) -> None:
    """The call takes 45 ms of the 50 ms budget and each candidate 3 ms: the step runs out of what is left
    and gives no alternatives, but the deny stays the deny the policy made (M4-CR-DEC-2)."""
    clock = FakeClock()
    engine = make_engine(handles, builder=Costly(clock, 45, 3), clock=clock, shadow=shadow)
    got = engine.decide(make_action("db", "delete"), make_ctx())
    assert (got.outcome, got.reason_code, got.matched_rule) == (
        Outcome.DENY,
        "default_deny",
        "engine.default_deny",
    )
    assert got.shadow is shadow  # a shadow deny is still let through, not turned into a timeout
    assert got.permitted_alternatives == []


def test_alternatives_use_only_what_is_left_of_the_budget(handles: cedar.Handles) -> None:
    clock = FakeClock()
    engine = make_engine(handles, builder=Costly(clock, 30, 3), clock=clock)  # 20 ms left: both are tried
    got = engine.decide(make_action("db", "delete"), make_ctx())
    assert (got.reason_code, got.permitted_alternatives) == ("default_deny", ["db.query"])
