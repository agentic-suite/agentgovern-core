"""The flip search behind ``suggested_change`` (0.1.0-M4, 4.1, 4.2; design/decision-controls.md §3.4).

For a non-allow decision the search looks for one change to the call that turns the outcome into allow, and
:func:`flip_search` re-evaluates it before it is named, so an action-side change is always ``verified``.

* It takes the ``matched`` factors of the deciding rule, in this order: ``environment``, ``data_class``.
* For each it tries the other values of the set in a fixed order, skipping the current value and
  ``unknown``, and stops at the first one that gives allow. At most 8 evaluations.
* It tries **one change at a time**, never a combination, and it never varies ``path_scope``, ``target``,
  ``agent_class`` or ``session_state``. A deny that no single change flips gets no action change here;
  ``explain`` then says what to change in the policy or for the operator.
* ``data_class`` is varied only where owner code declared it (a ``builder`` declaration): a call with no
  such declaration cannot carry a data class in the call JSON, so a change of it could not be applied.

The search takes the evaluate function as a parameter (§3.7), so a test can prove the order of the tries
and the one-change limit with a fake. It changes no outcome: an evaluation that raises ends the search.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from agentgovern.decision import Decision, Outcome

if TYPE_CHECKING:
    from agentgovern.action import Action
    from agentgovern.decide.engine import Evaluation

__all__ = ["DIMENSIONS", "VALUES", "ActionChange", "apply", "flip_search"]

#: The matched dimensions the search varies, in the order it tries them.
DIMENSIONS = ("environment", "data_class")
#: The values tried for each, in order. ``unknown`` is never tried (``decide/context.py`` holds the sets).
VALUES: dict[str, tuple[str, ...]] = {
    "environment": ("dev", "test", "staging", "prod"),
    "data_class": ("public", "internal", "customer", "secret"),
}


@dataclass(frozen=True)
class ActionChange:
    """One change to the call that gives allow: ``dimension`` goes from ``from_value`` to ``to_value``."""

    dimension: str
    from_value: str
    to_value: str


def apply(action: Action, dimension: str, value: str) -> Action:
    """A copy of ``action`` with ``resource.<dimension>`` set to ``value``; the original is untouched."""
    if dimension not in DIMENSIONS:
        raise ValueError(f"the flip search does not vary {dimension}")
    resource = action.resource.model_copy(update={dimension: value})
    return action.model_copy(update={"resource": resource})


def _declared_by_owner_code(action: Action) -> bool:
    declaration = action.resource.attributes.get("declaration")
    return isinstance(declaration, Mapping) and declaration.get("source") == "builder"


def flip_search(
    evaluation: Evaluation, action: Action, evaluate: Callable[[Action], Decision]
) -> ActionChange | None:
    """The first single change of a matched dimension that ``evaluate`` turns into allow, or ``None``."""
    decision = evaluation.decision
    if decision.outcome is Outcome.ALLOW:
        return None
    matched = {f.dimension: f.value for f in decision.factors if f.contribution == "matched"}
    for dimension in DIMENSIONS:
        current = matched.get(dimension)
        if not isinstance(current, str):
            continue
        if dimension == "data_class" and not _declared_by_owner_code(action):
            continue
        for value in VALUES[dimension]:
            if value == current:
                continue
            try:
                tried = evaluate(apply(action, dimension, value))
            except Exception:  # a failing search changes no outcome (§7): the policy-side change stands
                return None
            if tried.outcome is Outcome.ALLOW:
                return ActionChange(dimension, current, value)
    return None
