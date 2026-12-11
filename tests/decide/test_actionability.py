"""Gate G5: every deny is actionable (0.1.0-M4, 4.2, #283; design/decision-controls.md §3.6; DE-50).

"Actionable" is made precise by an oracle that reads only the ``agentgovern explain --json`` document and the
call, never engine internals. For each ``deny`` and ``ask`` it checks:

1. ``matched_rule`` names a rule of the policy (the document's ``rule`` block holds it) or a reserved
   ``engine.`` id. A deny with no matched rule is a test failure.
2. ``suggested_change`` is a sentence.
3. An ``action`` change: applying ``from -> to`` to the call and explaining again gives ``allow``.
4. A ``policy`` change: the sentence contains the matched rule id.
5. An ``operator`` change: the sentence names an ``agentgovern`` command or a path or file.

The cases are every ``deny`` and ``ask`` of the acceptance matrix in all three presets, of the golden sets,
of the failure codes, and of ``tests/fixtures/decide/actionability.toml``. The fixture's cases also name, by
hand, the one change that flips each outcome, and the test compares the explanation with it. 100% must pass.
"""

from __future__ import annotations

import copy
import json
import re
import tomllib
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import pytest

from agentgovern.action import Action
from agentgovern.cli import main
from agentgovern.clock import FakeClock
from agentgovern.decide import explain, failure, schema
from agentgovern.decide.context import ContextBuilder
from agentgovern.decide.engine import Engine, Evaluation, FixedSource, Settings
from agentgovern.decide.policy import load as loader
from agentgovern.decide.policy.root import PolicyRoot
from agentgovern.decide.session import StaticSessions
from agentgovern.decide.shape import shape
from agentgovern.decision import Decision
from agentgovern.testing.golden import STORE as GOLDEN_STORE
from agentgovern.testing.golden import read_golden
from tests.decide import matrix
from tests.decide.test_engine import make_action
from tests.decide.test_explain_support import case_of, write_policy

pytestmark = pytest.mark.req("DE-50", "DE-3")

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "decide" / "actionability.toml"
GOLDEN = Path(__file__).resolve().parents[1] / "fixtures" / "golden"
DOC: dict[str, Any] = tomllib.loads(FIXTURE.read_text(encoding="utf-8"))
PRESETS = matrix.PRESETS

DOES_NOT_PROVE = (
    "does not prove: passing shows that every deny and ask has a sentence, that an action change flips the "
    "outcome, and that a policy change names the rule; it does not prove a person understood the sentence, "
    "and a policy change is not re-evaluated"
)


# ---- the oracle -----------------------------------------------------------------------------------------

_COMMAND = re.compile(r"\bagentgovern [a-z][a-z-]*")
_PATH = re.compile(r"[\w.-]+/[\w./-]+|\b[\w-]+\.(?:toml|cedar|md|json)\b")
#: ``rerun(dimension, value)``: the explanation of the call with that one value changed.
Rerun = Callable[[str, str], dict[str, Any]]


def check_actionable(doc: dict[str, Any], rerun: Rerun) -> str:
    """The kind of the one change that flips ``doc``'s outcome, after the five checks. Raises on a failure."""
    assert doc["outcome"] in ("deny", "ask"), f"not a refusal: {doc['outcome']}"
    rule = doc["matched_rule"]
    assert isinstance(rule, str), "a refusal with no matched rule"
    assert rule, "a refusal with no matched rule"
    named = doc["rule"] is not None and doc["rule"]["id"] == rule
    assert rule.startswith("engine.") or named, f"{rule} is neither a rule of the policy nor an engine rule"
    sentence = doc["suggested_change"]
    assert isinstance(sentence, str), "no suggested change"
    assert sentence.strip(), "no suggested change"
    change = doc["change"]
    assert change is not None
    kind = change["kind"]
    if kind == "action":
        dimension, before, after = change["dimension"], change["from"], change["to"]
        shown = {f["dimension"]: f["value"] for f in doc["factors"]}
        assert shown[dimension] == before, f"{dimension} is {shown[dimension]}, not {before}"
        assert before in sentence, sentence
        assert after in sentence, sentence
        assert change["verified"] is True
        flipped = rerun(dimension, after)
        assert flipped["outcome"] == "allow", f"{dimension} {before} -> {after} gives {flipped['outcome']}"
    elif kind == "policy":
        assert rule in sentence, f"the sentence does not name {rule}: {sentence}"
        assert change["verified"] is False
    else:
        assert kind == "operator", kind
        assert _COMMAND.search(sentence) or _PATH.search(sentence), f"no command or path: {sentence}"
        assert change["verified"] is False
    return str(kind)


@dataclass
class Tally:
    """What a run checked: the cases, and how many each kind of change."""

    cases: int = 0
    allows: int = 0
    kinds: Counter[str] = field(default_factory=Counter)
    failures: list[str] = field(default_factory=list)

    def report(self, name: str) -> str:
        counts = {k: self.kinds.get(k, 0) for k in ("action", "policy", "operator")}
        return (
            f"actionability {name}: cases={self.cases} allows={self.allows} "
            f"with_action_change={counts['action']} with_policy_change={counts['policy']} "
            f"with_operator_change={counts['operator']} failed={len(self.failures)}. {DOES_NOT_PROVE}."
        )


def settle(tally: Tally, label: str, doc: dict[str, Any], rerun: Rerun) -> None:
    """Count one case: allows are not refusals; a refusal must pass the oracle."""
    tally.cases += 1
    if doc["outcome"] == "allow":
        tally.allows += 1
        return
    try:
        tally.kinds[check_actionable(doc, rerun)] += 1
    except AssertionError as exc:
        tally.failures.append(f"{label}: {exc}")


def conclude(tally: Tally, name: str) -> None:
    print(tally.report(name))
    assert tally.cases > 0
    assert tally.cases == tally.allows + sum(tally.kinds.values()) + len(tally.failures)
    assert not tally.failures, "\n".join(tally.failures[:20])


# ---- the oracle itself ----------------------------------------------------------------------------------


def _doc(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "outcome": "deny",
        "matched_rule": "t.rule",
        "rule": {"id": "t.rule"},
        "factors": [{"dimension": "environment", "value": "prod", "contribution": "matched"}],
        "suggested_change": "Edit rule t.rule in rules.cedar:1, which denies fs.write.",
        "change": {"kind": "policy", "dimension": None, "from": None, "to": None, "verified": False},
    }
    base.update(over)
    return base


def _no_rerun(_dimension: str, _value: str) -> dict[str, Any]:
    raise AssertionError("no rerun expected")


def test_the_oracle_accepts_a_policy_change_that_names_its_rule() -> None:
    assert check_actionable(_doc(), _no_rerun) == "policy"


@pytest.mark.parametrize("rule", [None, ""])
def test_a_deny_with_no_matched_rule_is_a_failure(rule: str | None) -> None:
    with pytest.raises(AssertionError, match="no matched rule"):
        check_actionable(_doc(matched_rule=rule), _no_rerun)


def test_a_deny_whose_rule_is_not_in_the_policy_is_a_failure() -> None:
    with pytest.raises(AssertionError, match="neither a rule of the policy nor an engine rule"):
        check_actionable(_doc(rule=None), _no_rerun)
    with pytest.raises(AssertionError, match="neither a rule"):
        check_actionable(_doc(rule={"id": "other"}), _no_rerun)


def test_an_engine_rule_needs_no_rule_block() -> None:
    doc = _doc(
        matched_rule="engine.default_deny",
        rule=None,
        suggested_change="Add a permit rule for fs.write: no rule decides it, so engine.default_deny denies.",
    )
    assert check_actionable(doc, _no_rerun) == "policy"


@pytest.mark.parametrize("sentence", [None, "", "   "])
def test_a_deny_with_no_sentence_is_a_failure(sentence: str | None) -> None:
    with pytest.raises(AssertionError, match="no suggested change"):
        check_actionable(_doc(suggested_change=sentence), _no_rerun)


def test_a_policy_sentence_must_name_the_rule() -> None:
    with pytest.raises(AssertionError, match=r"does not name t\.rule"):
        check_actionable(_doc(suggested_change="Change the policy."), _no_rerun)


def test_an_operator_sentence_must_name_a_command_or_a_path() -> None:
    change = {"kind": "operator", "dimension": None, "from": None, "to": None, "verified": False}
    ok = _doc(suggested_change="Run agentgovern doctor.", change=change)
    assert check_actionable(ok, _no_rerun) == "operator"
    with pytest.raises(AssertionError, match="no command or path"):
        check_actionable(_doc(suggested_change="Retry the same call.", change=change), _no_rerun)


def _action_doc(**over: Any) -> dict[str, Any]:
    change = {"kind": "action", "dimension": "environment", "from": "prod", "to": "dev", "verified": True}
    base = {"suggested_change": "Make the call in environment dev instead of prod.", "change": change}
    return _doc(**{**base, **over})


def test_an_action_change_must_flip_the_outcome() -> None:
    allow = lambda _d, _v: {"outcome": "allow"}  # noqa: E731
    deny = lambda _d, _v: {"outcome": "deny"}  # noqa: E731
    assert check_actionable(_action_doc(), allow) == "action"
    with pytest.raises(AssertionError, match="environment prod -> dev gives deny"):
        check_actionable(_action_doc(), deny)


def test_an_action_change_must_start_from_the_value_the_factors_show() -> None:
    allow = lambda _d, _v: {"outcome": "allow"}  # noqa: E731
    change = {"kind": "action", "dimension": "environment", "from": "test", "to": "dev", "verified": True}
    with pytest.raises(AssertionError, match="environment is prod, not test"):
        check_actionable(_action_doc(change=change), allow)


def test_an_allow_is_not_a_refusal() -> None:
    with pytest.raises(AssertionError, match="not a refusal"):
        check_actionable(_doc(outcome="allow"), _no_rerun)


def test_a_failing_case_fails_the_run_and_names_the_case() -> None:
    tally = Tally()
    settle(tally, "a deny with no rule", _doc(matched_rule=""), _no_rerun)
    settle(tally, "an allow", {"outcome": "allow"}, _no_rerun)
    assert (tally.cases, tally.allows, len(tally.failures)) == (2, 1, 1)
    assert tally.failures[0].startswith("a deny with no rule: ")
    with pytest.raises(AssertionError, match="a deny with no rule"):
        conclude(tally, "unit")


def test_the_report_states_the_counts_and_what_a_pass_does_not_prove() -> None:
    tally = Tally(cases=5, allows=1, kinds=Counter({"action": 1, "policy": 2, "operator": 1}))
    report = tally.report("x")
    assert (
        "cases=5 allows=1 with_action_change=1 with_policy_change=2 with_operator_change=1 failed=0" in report
    )
    assert "does not prove" in report
    assert "does not prove a person understood" in DOES_NOT_PROVE


# ---- the acceptance matrix, every preset ------------------------------------------------------------------


def _preset_snapshot(preset: str, tmp_path: Path) -> loader.Snapshot:
    """The shipped preset as a store with no policy files loads it, with the matrix's declared tools."""
    inventory = matrix.inventory()

    def compose(tools: bytes | None) -> tuple[str, frozenset[str]]:
        assert tools is None
        return schema.composed_text(inventory), inventory

    loaded = loader.load(
        PolicyRoot(tmp_path / "no-policy", "store"), Settings(posture=preset), compose=compose
    )
    assert isinstance(loaded, loader.Snapshot), getattr(loaded, "errors", loaded)
    return loaded


@pytest.mark.parametrize("preset", PRESETS)
def test_every_deny_and_ask_of_the_acceptance_matrix_is_actionable(preset: str, tmp_path: Path) -> None:
    snapshot = _preset_snapshot(preset, tmp_path)
    ctx = matrix.run_context()
    engines: dict[str, Engine] = {}
    tally = Tally()
    for case in matrix.cases():
        engine = engines.get(case.environment)
        if engine is None:
            settings = Settings(environment=case.environment)
            engine = engines[case.environment] = Engine(
                matrix_store(),
                settings=settings,
                source=FixedSource(snapshot),
                requests=ContextBuilder(matrix_store(), settings),
                session=StaticSessions(matrix.session_state()),
                clock=FakeClock(),
            )
        action = matrix.action(case, ctx)
        evaluate = _evaluator(engine)
        explained = explain.explain(engine.evaluate_detailed(action, ctx), action, evaluate)
        settle(tally, case.label, explained.document(), _action_rerun(engine, action, evaluate))
    conclude(tally, f"matrix {preset}")


def matrix_store() -> Path:
    return Path(matrix.fixture()["store"])


def _evaluator(engine: Engine) -> Callable[[Action], Decision]:
    return lambda action: engine.evaluate_detailed(action, action.ctx).decision


def _action_rerun(engine: Engine, action: Action, evaluate: Callable[[Action], Decision]) -> Rerun:
    """Apply one change to ``action`` and explain it again, with the resource field the oracle names."""

    def rerun(dimension: str, value: str) -> dict[str, Any]:
        resource = action.resource.model_copy(update={dimension: value})
        changed = action.model_copy(update={"resource": resource})
        return explain.explain(engine.evaluate_detailed(changed, changed.ctx), changed, evaluate).document()

    return rerun


# ---- the golden sets --------------------------------------------------------------------------------------


@pytest.mark.parametrize("preset", PRESETS)
def test_every_deny_and_ask_of_the_golden_sets_is_actionable(preset: str, tmp_path: Path) -> None:
    golden = read_golden(GOLDEN / preset / f"{preset}.json")
    root = PolicyRoot(tmp_path / "no-policy", "store")
    tally = Tally()
    for golden_case in golden.cases:
        call = golden_case.call.model_dump(mode="json", exclude_none=True)
        agent = golden_case.agent.model_dump(mode="json")
        doc = _explain_call(call, agent, root, preset)
        settle(tally, golden_case.name, doc, _call_rerun(call, agent, root, preset))
    conclude(tally, f"golden {preset}")


def _explain_call(
    call: dict[str, Any], agent: dict[str, Any], root: PolicyRoot, posture: str
) -> dict[str, Any]:
    case = case_of(call, agent)
    return explain.explain_case(
        case, root=root, settings=Settings(posture=posture), store=GOLDEN_STORE
    ).document()


def _call_rerun(call: dict[str, Any], agent: dict[str, Any], root: PolicyRoot, posture: str) -> Rerun:
    """Apply one change to the call JSON (its ``environment`` or ``data_class`` key) and explain it again."""

    def rerun(dimension: str, value: str) -> dict[str, Any]:
        changed = {**copy.deepcopy(call), dimension: value}
        return _explain_call(changed, agent, root, posture)

    return rerun


# ---- the failure codes ------------------------------------------------------------------------------------


@pytest.mark.parametrize("on_error", ["deny", "ask"])
@pytest.mark.parametrize("code", sorted(failure.ON_ERROR_CODES))
def test_every_failure_code_is_actionable(code: str, on_error: Literal["deny", "ask"]) -> None:
    candidate = failure.candidate(code, on_error=on_error)
    evaluation = Evaluation(shape(candidate, policy=None), candidate, (candidate,), snapshot=None, state=None)
    action = make_action("fs", "read")
    doc = explain.explain(evaluation, action, _no_decision).document()
    tally = Tally()
    settle(tally, code, doc, _no_rerun)
    conclude(tally, f"failure {code} on_error={on_error}")
    assert tally.kinds == {"operator": 1}


def _no_decision(_action: Action) -> Decision:
    raise AssertionError("a failure has no flip to try")


# ---- the fixture ------------------------------------------------------------------------------------------

CASES: list[dict[str, Any]] = DOC["case"]


def _cedar(rules: str, oracle: dict[str, Any]) -> str:
    """The policy text with the oracle's fix applied: a rule removed, or a rule added."""
    fix: dict[str, str] = oracle["fix"]
    if "remove_rule" in fix:
        blocks = [b for b in rules.strip().split("\n\n") if f'@id("{fix["remove_rule"]}")' not in b]
        assert len(blocks) == len(rules.strip().split("\n\n")) - 1, "the fix removes exactly one rule"
        return "\n\n".join(blocks) + "\n"
    return rules + "\n" + str(fix["add_rule"])


def _root(case: dict[str, Any], tmp_path: Path, *, fix: bool = False) -> tuple[PolicyRoot, str]:
    """The policy root of a case (with the oracle's fix when asked) and its posture."""
    name = case["policy"]
    if name.startswith("preset:"):
        return PolicyRoot(tmp_path / "no-policy", "store"), name.partition(":")[2]
    policy = DOC["policies"][name]
    rules = _cedar(policy["rules"], case["oracle"]) if fix else policy["rules"]
    root = write_policy(
        tmp_path / ("fixed" if fix else "policy"),
        rules,
        default=policy["default"],
        shadow=policy.get("shadow", False),
    )
    return PolicyRoot(root, "env"), "balanced"


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_the_explanation_names_the_change_the_fixture_oracle_names(
    case: dict[str, Any], tmp_path: Path
) -> None:
    root, posture = _root(case, tmp_path)
    call, agent, oracle = case["call"], case.get("agent", {}), case["oracle"]
    doc = _explain_call(call, agent, root, posture)
    assert doc["outcome"] == case["outcome"]
    assert check_actionable(doc, _call_rerun(call, agent, root, posture)) == oracle["kind"]
    change = doc["change"]
    if oracle["kind"] == "action":
        assert (change["dimension"], change["from"], change["to"]) == (
            oracle["dimension"],
            oracle["from"],
            oracle["to"],
        )
    elif oracle["kind"] == "policy":
        if "rule_prefix" in oracle:
            assert doc["matched_rule"].startswith(oracle["rule_prefix"])
        else:
            assert doc["matched_rule"] == oracle["rule"]
    else:
        assert doc["reason_code"] == oracle["reason_code"]


@pytest.mark.parametrize(
    "case", [c for c in CASES if "fix" in c["oracle"]], ids=[c["name"] for c in CASES if "fix" in c["oracle"]]
)
def test_the_policy_change_the_fixture_oracle_names_flips_the_outcome(
    case: dict[str, Any], tmp_path: Path
) -> None:
    root, posture = _root(case, tmp_path, fix=True)
    doc = _explain_call(case["call"], case.get("agent", {}), root, posture)
    assert doc["outcome"] == "allow", doc["explanation"]


def test_the_fixture_covers_each_kind_of_change_and_each_outcome() -> None:
    tally = Tally()
    for index, case in enumerate(CASES):
        tally.kinds[case["oracle"]["kind"]] += 1
        tally.cases += 1
        assert case["outcome"] in ("deny", "ask"), index
    assert set(tally.kinds) == {"action", "policy", "operator"}
    assert {c["outcome"] for c in CASES} == {"deny", "ask"}
    assert len({c["name"] for c in CASES}) == len(CASES)


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_the_fixture_explanation_is_deterministic(case: dict[str, Any], tmp_path: Path) -> None:
    root, posture = _root(case, tmp_path)
    first = _explain_call(case["call"], case.get("agent", {}), root, posture)
    assert first == _explain_call(case["call"], case.get("agent", {}), root, posture)


def test_the_cli_document_equals_the_one_the_gate_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The gate reads ``explain_case(...)``; ``agentgovern explain --json`` prints the same document."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENTGOVERN_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENTGOVERN_POLICY_PATH", raising=False)
    case = CASES[0]
    root, _ = _root(case, tmp_path)
    code = main(["explain", json.dumps(case["call"]), "--policy", str(root.path), "--json"])
    assert code == 0
    printed = json.loads(capsys.readouterr().out)
    # The command also reports the root signature state (4.11); the gate document leaves it unchecked.
    gate_doc = _explain_call(case["call"], {}, root, "balanced")
    assert (printed.pop("signature"), gate_doc.pop("signature")) == ("unsigned", "unchecked")
    assert printed == gate_doc
