"""Explain (0.1.0-M4, 4.1, #282; design/decision-controls.md §3; DE-3, DE-50).

``agentgovern explain ACTION_JSON [--policy PATH] [--json]`` says why a call got its outcome and the one
change that would flip it. It evaluates the call exactly as the engine does (``Engine.evaluate_detailed``),
shows the existing sentence, the factors and the matched rule, and adds ``suggested_change``.

``suggested_change`` is computed here and only here (decision C2): ``Decision.suggested_change`` stays
``None`` on the hot path and in the ledger. It is action-side first, then policy-side (decision C1):

* **action**: a different environment or data class on the call, found by :mod:`agentgovern.decide.flip`
  and re-evaluated to allow (``verified``);
* **policy**: no single change of the call flips it, so the sentence names the matched rule and what to
  change in it (built from a template, not re-evaluated);
* **operator**: a failure, an unknown action or a contributor: there is no rule to edit, so the sentence is
  the refusal hint for the reason code, with a command or a path the operator can act on.

``ACTION_JSON`` is a golden-case call (``testing/golden.py``) with an optional ``agent`` object; the whole
golden case (``{"call": ..., "agent": ...}``) is accepted too, and ``expect`` is ignored. Explain does not
require signatures and writes no ledger record. Exit codes: 0 when an explanation was produced, a failure deny
included; 2 for input that is not a valid call; 4 when it cannot run (the policy cannot be read, or the
engine raised).
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import re
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import ValidationError

from agentgovern.canonical import sorted_json
from agentgovern.clock import FakeClock
from agentgovern.decide.candidate import Candidate, RuleKind
from agentgovern.decide.context import ContextBuilder
from agentgovern.decide.engine import Engine, Evaluation, FixedSource, Settings, Snapshot, Unavailable
from agentgovern.decide.flip import ActionChange, flip_search
from agentgovern.decide.policy import load as loader
from agentgovern.decide.policy.root import PolicyRoot, resolve_root
from agentgovern.decide.refusal import RETRYABLE, TEMPLATES
from agentgovern.decide.session import StaticSessions
from agentgovern.decision import Decision, Outcome
from agentgovern.errors import AgentgovernError
from agentgovern.testing.golden import GoldenCase, action_for, state_for

if TYPE_CHECKING:
    from agentgovern.action import Action

__all__ = [
    "SCHEMA",
    "Change",
    "Explanation",
    "cmd_explain",
    "explain",
    "explain_case",
    "names_a_command_or_path",
    "parse_input",
]

SCHEMA = "agentgovern.explain.v1"
#: The signature state ``explain`` reports when it was not asked to work it out. ``cmd_explain`` reports
#: ``signed``, ``single-signer``, ``unsigned`` or ``unchecked`` from the signing check (§5.6, §5.7) and
#: gates on nothing: ``policy verify`` and the loader do.
UNCHECKED = "unchecked"

_GENERIC_HINT = "Use a narrower action or ask the owner to change the policy."
_TOOL_DECLARATION = " See docs/reference/tool-declaration.md."
_RETRY_POINTER = " If it keeps failing, run agentgovern doctor."
_DOCTOR_POINTER = " Run agentgovern doctor."
_COMMAND = re.compile(r"\bagentgovern [a-z][a-z-]*")
_PATH = re.compile(r"[\w.-]+/[\w./-]+|\b[\w-]+\.(?:toml|cedar|md|json)\b")


# ---- the change -----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Change:
    """The one change that would flip the outcome: ``kind`` is ``action``, ``policy`` or ``operator``.

    ``dimension``, ``from_value`` and ``to_value`` are set only for an ``action`` change. ``verified`` is
    true only for an ``action`` change, which was re-evaluated to allow.
    """

    kind: Literal["action", "policy", "operator"]
    sentence: str
    dimension: str | None = None
    from_value: str | None = None
    to_value: str | None = None
    verified: bool = False

    def document(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "dimension": self.dimension,
            "from": self.from_value,
            "to": self.to_value,
            "verified": self.verified,
        }


@dataclass(frozen=True)
class Explanation:
    """Everything ``explain`` says about one decision."""

    decision: Decision
    rule: dict[str, Any] | None
    change: Change | None
    signature: str = UNCHECKED

    def document(self) -> dict[str, Any]:
        """The ``agentgovern.explain.v1`` document (§3.5)."""
        d = self.decision
        return {
            "schema": SCHEMA,
            "outcome": d.outcome.value,
            "reason_code": d.reason_code,
            "criticality": d.criticality.value,
            "explanation": d.explanation,
            "factors": [f.model_dump(mode="json") for f in d.factors],
            "matched_rule": d.matched_rule,
            "rule": self.rule,
            "policy": d.policy.model_dump(mode="json") if d.policy is not None else None,
            "shadow": d.shadow,
            "suggested_change": None if self.change is None else self.change.sentence,
            "change": None if self.change is None else self.change.document(),
            "signature": self.signature,
        }

    def render(self) -> str:
        """The short text form: the same fields, one per line."""
        d = self.decision
        lines = [
            d.explanation,
            f"outcome: {d.outcome.value} (reason {d.reason_code}, criticality {d.criticality.value})",
        ]
        lines.append(f"rule: {_rule_line(self)}")
        lines.append("factors:")
        lines += [f"  {f.dimension} = {_shown(f.value)} ({f.contribution})" for f in d.factors]
        if d.policy is not None:
            lines.append(f"policy: {d.policy.version} {d.policy.hash} ({d.policy.posture})")
        else:
            lines.append("policy: none")
        lines.append("shadow: true (recorded, not enforced)" if d.shadow else "shadow: false")
        if self.change is None:
            lines.append(f"suggested change: none (the outcome is {d.outcome.value})")
        else:
            lines.append(f"suggested change: {self.change.sentence}")
        lines.append(f"signature: {self.signature}")
        return "\n".join(lines) + "\n"


def _shown(value: Any) -> str:  # noqa: ANN401 - a factor value: text or the session mapping
    return value if isinstance(value, str) else sorted_json(value)


def _rule_line(explained: Explanation) -> str:
    rule = explained.rule
    matched = explained.decision.matched_rule
    if rule is not None:
        where = f", {rule['file']}:{rule['line']}" if rule["file"] is not None else ""
        return f"{rule['id']} ({rule['effect']}{where})"
    if matched is not None and matched.endswith(("default_deny", "default_ask")):
        return f"{matched} (no rule decided this)"
    return f"{matched} (not a rule in the policy files)"


# ---- the rule block -------------------------------------------------------------------------------------


def _find_rule(evaluation: Evaluation) -> Any:  # noqa: ANN401 - the loader's Rule, which a test fake may lack
    snapshot = evaluation.snapshot
    winner = evaluation.winner
    if snapshot is None:
        return None
    rules = getattr(snapshot, "gate" if winner.kind is RuleKind.GATE else "rules", None)
    return rules.get(winner.rule) if isinstance(rules, Mapping) else None


def _rule_block(evaluation: Evaluation) -> dict[str, Any] | None:
    """``{id, effect, file, line, column, reads, annotations}`` of the matched rule, or ``None`` when it is
    not a rule of the policy files (the manifest default, an unknown action, a failure, a contributor)."""
    rule = _find_rule(evaluation)
    if rule is None:
        return None
    meta = rule.meta
    return {
        "id": rule.id,
        "effect": meta.effect,
        "file": rule.file,
        "line": rule.line,
        "column": rule.column,
        "reads": sorted(evaluation.winner.reads),
        "annotations": {
            "reason_code": meta.reason_code,
            "criticality": None if meta.criticality is None else meta.criticality.value,
            "human_gate": meta.human_gate,
            "tags": dict(meta.tags),
        },
    }


# ---- suggested_change -----------------------------------------------------------------------------------


def names_a_command_or_path(text: str) -> bool:
    """True when ``text`` names an ``agentgovern <command>`` or a path or file the person can act on."""
    return bool(_COMMAND.search(text) or _PATH.search(text))


def _operator_sentence(code: str) -> str:
    """The refusal hint for ``code`` (what the agent is told), made actionable for the operator."""
    template = TEMPLATES.get(code)
    hint = template[1] if template is not None else _GENERIC_HINT
    if names_a_command_or_path(hint):
        return hint
    if code == "unknown_action":
        return hint + _TOOL_DECLARATION
    return hint + (_RETRY_POINTER if code in RETRYABLE else _DOCTOR_POINTER)


def _preset(snapshot: Snapshot | None) -> bool:
    return getattr(snapshot, "source", None) == "preset"


def _posture(decision: Decision) -> str:
    return decision.policy.posture if decision.policy is not None else "balanced"


def _policy_sentence(evaluation: Evaluation, rule: dict[str, Any] | None) -> str:
    decision = evaluation.decision
    winner = evaluation.winner
    pair = winner.pair or "this action"
    preset = _preset(evaluation.snapshot)
    copy = (
        f"Run agentgovern init --posture {_posture(decision)} to copy the preset into the policy root, then "
    )
    if winner.kind is RuleKind.GATE:
        what = "asks a human about" if decision.outcome is Outcome.ASK else "denies"
        tail = (
            "so a person has to run it." if decision.outcome is Outcome.ASK else "so the call has to change."
        )
        return (
            f"Rule {winner.rule} is a shipped gate rule that {what} {pair}, "
            f"and no owner rule can lower it, {tail}"
        )
    if winner.kind is RuleKind.DEFAULT:
        effect = "denies it" if decision.outcome is Outcome.DENY else "asks a human"
        lead = f"{copy}add" if preset else "Add"
        place = "" if preset else " to the policy"
        return f"{lead} a permit rule for {pair}{place}: no rule decides it, so {winner.rule} {effect}."
    where = f" in {rule['file']}:{rule['line']}" if rule is not None and rule["file"] and not preset else ""
    lead = f"{copy}edit" if preset else "Edit"
    if decision.outcome is Outcome.DENY:
        tail = f"which denies {pair}: a forbid wins over every permit, so the forbid itself has to change."
    elif decision.outcome is Outcome.ASK:
        tail = f"which makes {pair} ask a human, so it no longer asks."
    else:
        tail = f"which decides {pair}."
    return f"{lead} rule {winner.rule}{where}, {tail}"


def _action_sentence(change: ActionChange) -> str:
    if change.dimension == "environment":
        what = f"Make the call in environment {change.to_value}"
    else:
        what = f"Declare the call's data class as {change.to_value}"
    return f"{what} instead of {change.from_value}: the policy then allows it."


def suggest(
    evaluation: Evaluation,
    action: Action,
    evaluate: Callable[[Action], Decision],
    rule: dict[str, Any] | None,
) -> Change | None:
    """The one change that flips a non-allow outcome; ``None`` for an allow."""
    decision = evaluation.decision
    if decision.outcome is Outcome.ALLOW:
        return None
    winner: Candidate = evaluation.winner
    if winner.kind in (RuleKind.OWNER, RuleKind.GATE, RuleKind.DEFAULT):
        found = flip_search(evaluation, action, evaluate)
        if found is not None:
            return Change(
                "action", _action_sentence(found), found.dimension, found.from_value, found.to_value, True
            )
        return Change("policy", _policy_sentence(evaluation, rule))
    return Change("operator", _operator_sentence(decision.reason_code))


def explain(
    evaluation: Evaluation,
    action: Action,
    evaluate: Callable[[Action], Decision],
    *,
    signature: str = UNCHECKED,
) -> Explanation:
    """The explanation of one evaluation. ``evaluate`` re-decides a changed copy of ``action`` for the
    flip search; the explained decision itself is never changed."""
    rule = _rule_block(evaluation)
    return Explanation(evaluation.decision, rule, suggest(evaluation, action, evaluate, rule), signature)


# ---- the input ------------------------------------------------------------------------------------------


def _bad_input(problem: str) -> AgentgovernError:
    return AgentgovernError(
        "policy_invalid",
        what=f"the call {problem}",
        now="Nothing was evaluated and nothing was written",
        next_step="Give a golden-case call as JSON (design/decide.md §17.1), with an optional agent object",
    )


def _problems(exc: ValidationError) -> str:
    out = []
    for error in exc.errors(include_url=False):
        where = ".".join(str(part) for part in error["loc"]) or "the call"
        out.append(f"{where}: {error['msg']}")
    return "; ".join(out)


def parse_input(text: str) -> GoldenCase:
    """The golden case ``ACTION_JSON`` stands for; :class:`AgentgovernError` (exit 2) when it is not valid.

    The call fields sit at the top level beside an optional ``agent``; the whole golden case, with its
    ``call`` key, is read too. ``expect`` is ignored in both.
    """
    try:
        doc = json.loads(text)
    except (ValueError, RecursionError):
        raise _bad_input("is not JSON") from None
    if not isinstance(doc, dict):
        raise _bad_input("is not a JSON object")
    body = {k: v for k, v in doc.items() if k != "expect"}
    if "call" in body:
        case = {"name": "explain", **body}
    else:
        agent = body.pop("agent", None)
        case = {"name": "explain", "call": body}
        if agent is not None:
            case["agent"] = agent
    try:
        return GoldenCase.model_validate_json(json.dumps(case))
    except ValidationError as exc:
        raise _bad_input(f"is not a valid golden call: {_problems(exc)}") from None


# ---- running it -----------------------------------------------------------------------------------------


def _cannot_run(code: str, what: str) -> AgentgovernError:
    return AgentgovernError(
        code,
        what=what,
        now="No explanation was made and nothing was written",
        next_step="Run agentgovern check to see the policy problem, or agentgovern doctor",
    )


def _source(loaded: loader.Loaded, root: PolicyRoot) -> Snapshot | Unavailable:
    """The snapshot to explain with. A policy the owner wrote wrongly is the deny-all the engine would run,
    so it is explained; a policy that cannot be read at all cannot be explained (exit 4)."""
    if isinstance(loaded, loader.Snapshot):
        return loaded
    if all(e.code == "policy_invalid" for e in loaded.errors):
        return loaded.unavailable
    first = loaded.errors[0]
    where = f"{first.file}: " if first.file else ""
    raise _cannot_run(loaded.code, f"the policy at {root.path} cannot be read ({where}{first.message})")


def explain_case(
    case: GoldenCase, *, root: PolicyRoot, settings: Settings, store: Path, signature: str = UNCHECKED
) -> Explanation:
    """Evaluate ``case`` against the policy at ``root`` as the engine does, and explain it.

    :class:`AgentgovernError` with exit 2 for a call intake cannot build; exit 4 when the policy cannot be
    read or the engine raises.
    """
    try:
        action = action_for(case)
    except ValueError as exc:  # a declaration the builder refuses, or a call intake cannot read
        raise _bad_input(f"cannot be built: {exc}") from None
    environment = case.call.environment
    here = settings if environment is None else dataclasses.replace(settings, environment=environment)
    try:
        source = _source(loader.load(root, here), root)
        engine = Engine(
            store,
            settings=here,
            source=FixedSource(source),
            requests=ContextBuilder(store, here),
            session=StaticSessions(state_for(case)),
            clock=FakeClock(),
            env={},
        )

        def evaluate(changed: Action) -> Decision:
            return engine.evaluate_detailed(changed, changed.ctx).decision

        return explain(engine.evaluate_detailed(action, action.ctx), action, evaluate, signature=signature)
    except AgentgovernError:
        raise
    except Exception as exc:
        raise _cannot_run(
            "engine_unavailable", f"agentgovern hit an unexpected {type(exc).__name__} while explaining"
        ) from None


# ---- the command ----------------------------------------------------------------------------------------


def cmd_explain(args: argparse.Namespace) -> int:
    """``agentgovern explain ACTION_JSON [--policy PATH] [--json]``."""
    from agentgovern import layout  # noqa: PLC0415 - lazy: the CLI stays light
    from agentgovern.decide.engine import load_settings  # noqa: PLC0415

    text = sys.stdin.read() if args.action_json == "-" else args.action_json
    case = parse_input(text)
    env = dict(os.environ)
    flag = Path(args.home) if getattr(args, "home", None) else None
    store = layout.resolve_store(flag=flag, env=env, cwd=Path.cwd(), home=Path.home()).path
    settings = load_settings(store, env)
    root = PolicyRoot(Path(args.policy), "env") if args.policy else resolve_root(store=store, env=env)
    from agentgovern.decide.signing.commands import signature_state  # noqa: PLC0415 - signing loads on use
    from agentgovern.decide.signing.verify import signing_gate  # noqa: PLC0415

    state, _ = signature_state(root, settings, signing_gate(store, env))
    explained = explain_case(case, root=root, settings=settings, store=store, signature=state)
    if args.json:
        print(sorted_json(explained.document()))
    else:
        print(explained.render(), end="")
    return 0
