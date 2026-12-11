"""``permitted_alternatives`` keeps only pairs that evaluate to ``allow`` (4.14; decision-controls.md §6.3).

The evaluator is a parameter, so a fake allows exactly the pairs a test names.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest

from agentgovern.action import Action, ActionName, Producer
from agentgovern.context import RunContext, new_ulid
from agentgovern.decide import alternatives as alt
from agentgovern.decide import failure
from agentgovern.decide.candidate import Candidate, RuleKind
from agentgovern.decide.engine import Evaluation
from agentgovern.decision import Criticality, Decision, Outcome

pytestmark = pytest.mark.req("DE-3", "EN-1")

SOURCE = {"db.delete": ("db.update", "db.query", "db.export", "db.insert", "db.drop")}


def make_action(domain: str = "db", verb: str = "delete", segments: object = None) -> Action:
    attributes = {} if segments is None else {"segments": segments}
    ctx = RunContext(
        run_id=new_ulid(1_700_000_000_000),
        session_id="s1",
        agent_id="agent-a",
        harness={"name": "claude_code", "version": "1"},
        project="/work/p",
    )
    return Action.build(
        id="call-1",
        principal={"agent_id": "agent-a"},
        action=ActionName(domain=domain, verb=verb),
        resource={"tool": "Bash", "target": "x", "attributes": attributes},
        arguments={"command": "SECRETARGUMENT"},
        ctx=ctx,
        producer=Producer(kind="hook", name="claude", version="1"),
    )


def evaluation(
    outcome: Outcome = Outcome.DENY, kind: RuleKind = RuleKind.OWNER, pair: str | None = "db.delete"
) -> Evaluation:
    winner = Candidate(
        outcome=outcome,
        reason_code="policy_match",
        rule="deny.x",
        criticality=Criticality.HIGH,
        kind=kind,
        pair=pair,
    )
    decision = Decision(
        outcome=outcome,
        reason_code="policy_match",
        criticality=Criticality.HIGH,
        explanation="x",
        matched_rule="deny.x",
    )
    return Evaluation(decision, winner, (winner,), snapshot=None, state=None)


def decision(outcome: Outcome) -> Decision:
    return Decision(
        outcome=outcome,
        reason_code="policy_match",
        criticality=Criticality.LOW,
        explanation="x",
        matched_rule="r",
    )


class Fake:
    """An evaluator that allows exactly ``allowed`` and records the actions it was asked about."""

    def __init__(
        self, allowed: set[str], *, asks: frozenset[str] = frozenset(), boom: frozenset[str] = frozenset()
    ) -> None:
        self.allowed, self.asks, self.boom = allowed, asks, boom
        self.seen: list[Action] = []

    def __call__(self, action: Action) -> Decision:
        self.seen.append(action)
        pair = f"{action.action.domain}.{action.action.verb}"
        if pair in self.boom:
            raise RuntimeError("evaluator bug")
        if pair in self.asks:
            return decision(Outcome.ASK)
        return decision(Outcome.ALLOW if pair in self.allowed else Outcome.DENY)

    @property
    def pairs(self) -> list[str]:
        return [f"{a.action.domain}.{a.action.verb}" for a in self.seen]


def run(
    ev: Evaluation,
    evaluate: Callable[[Action], Decision],
    action: Action | None = None,
    **kw: object,
) -> list[str]:
    return alt.permitted_alternatives(action or make_action(), ev, evaluate, source=SOURCE, **kw)  # type: ignore[arg-type]


def test_a_pair_is_returned_only_when_it_evaluates_to_allow() -> None:
    fake = Fake({"db.query", "db.insert"})
    assert run(evaluation(), fake) == ["db.query", "db.insert"]


def test_none_allowed_gives_an_empty_list() -> None:
    assert run(evaluation(), Fake(set())) == []


def test_more_than_the_return_cap_is_cut_in_candidate_order() -> None:
    fake = Fake({"db.update", "db.query", "db.export", "db.insert"})
    assert run(evaluation(), fake) == ["db.update", "db.query", "db.export"]
    assert len(fake.seen) == 3  # no need to try the rest


def test_at_most_max_tried_candidates_are_evaluated(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(alt, "MAX_TRIED", 2)
    fake = Fake(set())
    run(evaluation(), fake)
    assert fake.pairs == ["db.update", "db.query"]


def test_a_candidate_that_asks_or_is_redacted_is_not_listed() -> None:
    fake = Fake({"db.query"}, asks=frozenset({"db.update"}))
    assert run(evaluation(), fake) == ["db.query"]


def test_the_order_is_stable() -> None:
    first = run(evaluation(), Fake({"db.insert", "db.update"}))
    assert first == run(evaluation(), Fake({"db.insert", "db.update"})) == ["db.update", "db.insert"]


def test_an_evaluator_that_raises_gives_an_empty_list() -> None:
    assert run(evaluation(), Fake({"db.query"}, boom=frozenset({"db.update"}))) == []
    assert run(evaluation(), Fake({"db.query"}, boom=frozenset({"db.query"}))) == []


@pytest.mark.parametrize("kind", [RuleKind.FAILURE, RuleKind.UNKNOWN, RuleKind.CONTRIBUTOR])
def test_a_failure_unknown_or_contributor_winner_never_calls_the_evaluator(kind: RuleKind) -> None:
    fake = Fake({"db.query"})
    assert run(evaluation(kind=kind), fake) == []
    assert fake.seen == []


@pytest.mark.parametrize("kind", [RuleKind.OWNER, RuleKind.GATE, RuleKind.DEFAULT])
def test_an_owner_gate_or_default_winner_runs(kind: RuleKind) -> None:
    assert run(evaluation(kind=kind), Fake({"db.query"})) == ["db.query"]


@pytest.mark.parametrize(
    "outcome", [Outcome.ALLOW, Outcome.ASK, Outcome.REDACT, Outcome.RATE_LIMIT, Outcome.STOP]
)
def test_only_a_deny_gets_alternatives(outcome: Outcome) -> None:
    fake = Fake({"db.query"})
    assert run(evaluation(outcome=outcome), fake) == []
    assert fake.seen == []


def test_a_winner_without_a_pair_or_a_pair_with_no_entry_gives_nothing() -> None:
    fake = Fake({"db.query"})
    assert run(evaluation(pair=None), fake) == []
    assert run(evaluation(pair="fs.list"), fake) == []
    assert fake.seen == []


def test_a_candidate_action_is_the_call_with_the_pair_replaced_and_segments_removed() -> None:
    action = make_action("shell", "exec", segments=["shell.exec", "db.delete"])
    fake = Fake({"db.query"})
    run(evaluation(), fake, action)
    got = fake.seen[0]
    assert (got.action.domain, got.action.verb) == ("db", "update")
    assert "segments" not in got.resource.attributes
    assert (got.id, got.args_digest, got.arguments, got.resource.tool) == (
        action.id,
        action.args_digest,
        action.arguments,
        action.resource.tool,
    )
    # the call itself is not touched
    assert (action.action.domain, action.action.verb) == ("shell", "exec")
    assert action.resource.attributes["segments"] == ["shell.exec", "db.delete"]


def test_other_resource_attributes_are_kept() -> None:
    action = make_action()
    action = action.model_copy(
        update={
            "resource": action.resource.model_copy(update={"attributes": {"segments": ["a.b"], "keep": 1}})
        }
    )
    fake = Fake(set())
    run(evaluation(), fake, action)
    assert fake.seen[0].resource.attributes == {"keep": 1}


# ---- the sub-budget -------------------------------------------------------------------------------


def test_the_sub_budget_is_a_quarter_of_the_evaluation_budget() -> None:
    assert alt.BUDGET_NS == failure.BUDGET_NS // 4 == 12_500_000


class Ticking:
    """A monotonic clock that moves ``step`` ns each time a candidate is evaluated."""

    def __init__(self, step: int) -> None:
        self.now, self.step = 0, step

    def read(self) -> int:
        return self.now

    def wrap(self, inner: Fake) -> Callable[[Action], Decision]:
        def evaluate(action: Action) -> Decision:
            self.now += self.step
            return inner(action)

        return evaluate


def test_running_over_the_sub_budget_gives_an_empty_list() -> None:
    clock = Ticking(step=alt.BUDGET_NS + 1)
    fake = Fake({"db.update", "db.query"})
    assert run(evaluation(), clock.wrap(fake), monotonic_ns=clock.read) == []
    assert len(fake.seen) == 1  # it stops after the candidate that ran over


def test_staying_inside_the_sub_budget_keeps_the_result() -> None:
    clock = Ticking(step=alt.BUDGET_NS // 6)  # five candidates, all tried: 5/6 of the budget
    assert run(evaluation(), clock.wrap(Fake({"db.update", "db.query"})), monotonic_ns=clock.read) == [
        "db.update",
        "db.query",
    ]


def test_a_budget_already_spent_before_the_first_candidate_runs_nothing() -> None:
    fake = Fake({"db.query"})
    assert run(evaluation(), fake, monotonic_ns=lambda: 0, budget_ns=-1) == []
    assert fake.seen == []
