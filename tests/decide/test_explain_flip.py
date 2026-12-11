"""The flip search behind ``suggested_change`` (0.1.0-M4, 4.1; design/decision-controls.md §3.4, §3.7).

The search takes the evaluate function as a parameter, so a fake proves the order of the tries, the "one
change at a time" limit and the cases where nothing is tried, with no policy and no engine.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from agentgovern.action import Action
from agentgovern.decide import context
from agentgovern.decide.candidate import Candidate, RuleKind
from agentgovern.decide.engine import Evaluation
from agentgovern.decide.flip import DIMENSIONS, VALUES, ActionChange, apply, flip_search
from agentgovern.decision import Criticality, Decision, Factor, Outcome
from tests.decide.test_engine import make_action

pytestmark = pytest.mark.req("DE-50")


def _decision(outcome: Outcome) -> Decision:
    return Decision(
        outcome=outcome, reason_code="policy_match", criticality=Criticality.HIGH, explanation="x"
    )


def _evaluation(
    outcome: Outcome = Outcome.DENY, *, matched: tuple[str, ...] = ("environment",), **values: str
) -> Evaluation:
    """A decision whose ``matched`` factors are ``matched``; ``values`` gives each dimension's value."""
    given = {"environment": "prod", "data_class": "secret", **values}
    factors = [
        Factor(dimension=d, value=v, contribution="matched" if d in matched else "input")
        for d, v in given.items()
    ]
    decision = _decision(outcome).model_copy(update={"factors": factors, "matched_rule": "t.rule"})
    winner = Candidate(outcome, "policy_match", "t.rule", Criticality.HIGH, RuleKind.OWNER, pair="fs.write")
    return Evaluation(decision, winner, (winner,), snapshot=None, state=None)


def _action(*, source: str | None = "builder") -> Action:
    base = make_action("fs", "write")
    if source is None:
        return base
    declaration = {"action_class": "write", "source": source, "human_gate": "default"}
    resource = base.resource.model_copy(update={"attributes": {"declaration": declaration}})
    return base.model_copy(update={"resource": resource})


class Recorder:
    """A fake ``evaluate``: records the actions it is given and allows the ones ``allow_if`` accepts."""

    def __init__(self, allow_if: Callable[[Action], bool] = lambda a: False) -> None:
        self.allow_if = allow_if
        self.seen: list[tuple[str, str]] = []
        self.actions: list[Action] = []

    def __call__(self, action: Action) -> Decision:
        self.actions.append(action)
        self.seen.append((action.resource.environment, action.resource.data_class))
        return _decision(Outcome.ALLOW if self.allow_if(action) else Outcome.DENY)


# ---- the sets and the order -----------------------------------------------------------------------------


def test_the_value_sets_are_the_context_sets_without_unknown() -> None:
    assert DIMENSIONS == ("environment", "data_class")
    assert set(VALUES["environment"]) == context.ENVIRONMENTS - {"unknown"}
    assert set(VALUES["data_class"]) == context.DATA_CLASSES - {"unknown"}


def test_environment_is_tried_before_data_class_each_in_the_fixed_order() -> None:
    fake = Recorder()
    found = flip_search(_evaluation(matched=("environment", "data_class")), _action(), fake)
    assert found is None
    # the current value is skipped; every try changes one dimension and leaves the other as it was
    assert fake.seen == [
        ("dev", "unknown"),
        ("test", "unknown"),
        ("staging", "unknown"),
        ("unknown", "public"),
        ("unknown", "internal"),
        ("unknown", "customer"),
    ]


def test_an_unknown_current_value_is_skipped_as_a_try_but_not_as_a_value() -> None:
    fake = Recorder()
    flip_search(_evaluation(environment="unknown"), _action(), fake)
    assert fake.seen == [("dev", "unknown"), ("test", "unknown"), ("staging", "unknown"), ("prod", "unknown")]


def test_the_search_costs_at_most_eight_evaluations() -> None:
    fake = Recorder()
    flip_search(
        _evaluation(matched=("environment", "data_class"), environment="unknown", data_class="unknown"),
        _action(),
        fake,
    )
    assert len(fake.seen) == 8


def test_the_first_value_that_allows_is_the_change_and_the_search_stops() -> None:
    fake = Recorder(lambda a: a.resource.environment == "staging")
    found = flip_search(_evaluation(), _action(), fake)
    assert found == ActionChange("environment", "prod", "staging")
    assert [env for env, _ in fake.seen] == ["dev", "test", "staging"]


def test_data_class_is_tried_when_no_environment_value_allows() -> None:
    fake = Recorder(lambda a: a.resource.data_class == "internal")
    found = flip_search(_evaluation(matched=("environment", "data_class")), _action(), fake)
    assert found == ActionChange("data_class", "secret", "internal")


# ---- the limits -----------------------------------------------------------------------------------------


def test_one_change_at_a_time_never_a_combination() -> None:
    """A deny that only a change of both dimensions flips gets no action change."""
    fake = Recorder(lambda a: a.resource.environment == "dev" and a.resource.data_class == "public")
    found = flip_search(_evaluation(matched=("environment", "data_class")), _action(), fake)
    assert found is None
    original = _action()
    for action in fake.actions:
        changed = [d for d in DIMENSIONS if getattr(action.resource, d) != getattr(original.resource, d)]
        assert len(changed) == 1


def test_only_matched_dimensions_are_tried() -> None:
    fake = Recorder()
    assert flip_search(_evaluation(matched=("action",)), _action(), fake) is None
    assert fake.seen == []


def test_a_decision_with_no_factors_tries_nothing() -> None:
    evaluation = _evaluation()
    bare = Evaluation(
        evaluation.decision.model_copy(update={"factors": []}),
        evaluation.winner,
        evaluation.candidates,
        None,
        None,
    )
    fake = Recorder()
    assert flip_search(bare, _action(), fake) is None
    assert fake.seen == []


def test_an_allow_has_nothing_to_flip() -> None:
    fake = Recorder()
    assert flip_search(_evaluation(Outcome.ALLOW), _action(), fake) is None
    assert fake.seen == []


@pytest.mark.parametrize("source", [None, "mcp_annotation"])
def test_data_class_is_varied_only_where_owner_code_declared_it(source: str | None) -> None:
    """A call with no builder declaration cannot carry a data class in the call JSON, so a change of it
    could not be applied to the call: it is not tried."""
    fake = Recorder()
    flip_search(_evaluation(matched=("data_class",)), _action(source=source), fake)
    assert fake.seen == []


def test_data_class_is_varied_for_a_builder_declaration() -> None:
    fake = Recorder()
    flip_search(_evaluation(matched=("data_class",)), _action(source="builder"), fake)
    assert [dc for _, dc in fake.seen] == ["public", "internal", "customer"]


def test_a_declaration_that_is_not_a_mapping_does_not_count() -> None:
    base = make_action("fs", "write")
    resource = base.resource.model_copy(update={"attributes": {"declaration": "builder"}})
    fake = Recorder()
    flip_search(_evaluation(matched=("data_class",)), base.model_copy(update={"resource": resource}), fake)
    assert fake.seen == []


def test_a_failing_evaluation_ends_the_search_without_a_change() -> None:
    calls: list[Action] = []

    def evaluate(action: Action) -> Decision:
        calls.append(action)
        raise RuntimeError("the engine failed")

    assert flip_search(_evaluation(matched=("environment", "data_class")), _action(), evaluate) is None
    assert len(calls) == 1  # it does not go on to the next value


def test_a_value_that_is_not_text_is_not_flipped() -> None:
    evaluation = _evaluation()
    odd: Any = 3
    factors = [
        f.model_copy(update={"value": odd}) if f.dimension == "environment" else f
        for f in evaluation.decision.factors
    ]
    bare = Evaluation(
        evaluation.decision.model_copy(update={"factors": factors}),
        evaluation.winner,
        evaluation.candidates,
        None,
        None,
    )
    fake = Recorder()
    assert flip_search(bare, _action(), fake) is None
    assert fake.seen == []


# ---- applying a change ----------------------------------------------------------------------------------


def test_apply_changes_one_field_of_a_copy() -> None:
    original = _action()
    changed = apply(original, "environment", "dev")
    assert (changed.resource.environment, changed.resource.data_class) == ("dev", "unknown")
    assert original.resource.environment == "unknown"  # the original is untouched
    assert apply(original, "data_class", "public").resource.data_class == "public"


def test_apply_refuses_a_dimension_the_search_does_not_vary() -> None:
    with pytest.raises(ValueError, match="agent_class"):
        apply(_action(), "agent_class", "x")
