"""The Cedar evaluator: handles, validation, evaluation and result mapping (3.1 seam for 3.3; DE-10;
design/decide.md §5.2 to §5.5).

Hazards checked here (§5.5): the schema is always passed, any ``diagnostics.errors`` entry fails
closed, nothing is printed, and ``cedarpy`` is imported by ``decide/cedar.py`` only, lazily.
"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from agentgovern.decide import cedar, failure, gate, schema
from agentgovern.decide.candidate import Request, RuleKind
from agentgovern.decide.combine import combine
from agentgovern.decide.shape import shape
from agentgovern.decision import Criticality, Outcome

pytestmark = pytest.mark.req("DE-10", "DE-2", "DE-7")

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "src" / "agentgovern"

OWNER = """
@id("allow.reads") @reason_code("policy_match") @criticality("low")
permit (principal, action in [Agentgovern::Action::"fs.read", Agentgovern::Action::"fs.list"], resource);

// a permit that asks a human (DE-10 advice)
@id("ask.writes") @reason_code("human_gate_required") @human_gate("required")
permit (principal, action == Agentgovern::Action::"fs.write", resource)
when { context.environment == "prod" };

@id("allow.writes") @reason_code("policy_match")
permit (principal, action == Agentgovern::Action::"fs.write", resource);

@id("deny.prod_db_drop") @reason_code("policy_match") @criticality("critical")
forbid (principal, action == Agentgovern::Action::"db.drop", resource)
when { context.environment == "prod" || context.environment == "unknown" };

@id("deny.probation") @reason_code("agent_probation")
forbid (principal, action, resource) when { context.session.agent_status == "probation" };
"""

GATE = """
@id("gate.money") @reason_code("human_gate_required") @criticality("high")
permit (principal, action in Agentgovern::Action::"payment", resource);

@id("gate.self_protect") @reason_code("policy_match")
forbid (principal, action == Agentgovern::Action::"fs.write", resource)
when { context.path_scope == "store" };
"""

RISK = {"none": 0, "low": 1, "med": 2, "high": 3, "critical": 4}


def context(pair: str, **over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "tool_category": pair.partition(".")[0],
        "action_class": "unknown",
        "environment": "dev",
        "data_class": "unknown",
        "agent_class": "unknown",
        "risk": 1,
        "human_gate": "default",
        "declared": False,
        "target": "x",
        "path_scope": "project",
        "harness": "raw",
        "session": {"is_subagent": False, "agent_status": "classified"},
    }
    base.update(over)
    return base


def request(pair: str, **over: Any) -> Request:
    return Request(principal="agent-1", pair=pair, resource="Tool", context=context(pair, **over))


@pytest.fixture(scope="module")
def handles() -> cedar.Handles:
    return cedar.load_handles(schema_text=schema.base_text(), owner_text=OWNER, gate_text=GATE)


def outcomes(cands: list[Any]) -> list[tuple[str, str, str]]:
    return sorted((c.outcome.value, c.rule, c.reason_code) for c in cands)


# ---- handles (§5.2) -------------------------------------------------------------------------------


def test_rules_are_keyed_by_their_id_annotation(handles: cedar.Handles) -> None:
    assert set(handles.owner.rules) == {
        "allow.reads",
        "ask.writes",
        "allow.writes",
        "deny.prod_db_drop",
        "deny.probation",
    }
    assert set(handles.gate.rules) == {"gate.money", "gate.self_protect"}
    rule = handles.owner.rules["ask.writes"]
    assert (rule.effect, rule.reason_code, rule.human_gate, rule.criticality) == (
        "permit",
        "human_gate_required",
        True,
        None,
    )
    assert handles.owner.rules["deny.prod_db_drop"].criticality is Criticality.CRITICAL


def test_rules_know_which_dimensions_they_read(handles: cedar.Handles) -> None:
    rules = handles.owner.rules
    assert rules["allow.reads"].reads == {"action"}
    assert rules["ask.writes"].reads == {"action", "environment"}
    assert rules["deny.probation"].reads == {"session_state"}


def test_a_rule_that_tests_the_action_in_its_condition_reads_the_action() -> None:
    """M3-CR-ENG-5: ``action in [...]`` in a ``when`` reads the action as much as a scoped one does."""
    text = (
        '@id("ask.money") @reason_code("human_gate_required") permit (principal, action, resource)\n'
        'when { action in [Agentgovern::Action::"payment.charge"] || context.action_class == "money" };\n'
        '@id("deny.prod") @reason_code("policy_match") forbid (principal, action, resource)\n'
        'when { context.environment == "prod" };'
    )
    loaded = cedar.load_handles(schema_text=schema.base_text(), owner_text=text, gate_text="")
    assert loaded.owner.rules["ask.money"].reads == {"action", "action_class"}
    assert loaded.owner.rules["deny.prod"].reads == {"environment"}


def test_the_shipped_gate_rules_that_test_the_action_read_it() -> None:
    owner = '@id("allow.all") @reason_code("policy_match") permit (principal, action, resource);'
    loaded = cedar.load_handles(schema_text=schema.base_text(), owner_text=owner, gate_text=gate.gate_text())
    assert loaded.gate.rules["gate.money"].reads == {"action", "action_class"}
    assert loaded.gate.rules["gate.irreversible"].reads == {"action", "action_class", "risk"}
    money = cedar.evaluate(loaded, request("payment.charge", risk=3), default=Outcome.DENY)
    decided = shape(combine(money), policy=None)
    assert decided.matched_rule == "gate.money"
    contribution = {f.dimension: f.contribution for f in decided.factors}
    assert contribution["action"] == "matched"  # it was "input": the scope is (principal, action, resource)
    assert contribution["environment"] == "input"


@pytest.mark.parametrize(
    ("pair", "risk", "rule"),
    [("email.send", 3, "gate.external_send"), ("payment.charge", 4, "gate.irreversible")],
)
def test_the_gate_rule_that_asked_is_named_over_an_equal_default_ask(pair: str, risk: int, rule: str) -> None:
    """LEAD-1: with ``default = "ask"`` and no owner rule, the default asks as strongly as the gate."""
    loaded = cedar.load_handles(schema_text=schema.base_text(), owner_text="", gate_text=gate.gate_text())
    cands = cedar.evaluate(loaded, request(pair, risk=risk), default=Outcome.ASK)
    assert ("ask", "engine.default_ask", "default_ask") in outcomes(cands)
    decided = shape(combine(cands), policy=None)
    assert (decided.outcome, decided.matched_rule) == (Outcome.ASK, rule)
    assert decided.explanation == f"Asked by {rule} for {pair}."


def test_empty_sets_load() -> None:
    loaded = cedar.load_handles(schema_text=schema.base_text(), owner_text="", gate_text="// none\n")
    assert loaded.owner.rules == {}
    assert loaded.gate.rules == {}


@pytest.mark.parametrize(
    ("text", "kind", "needle"),
    [
        ("permit (principal, action, resourcee);", "parse", "resourcee"),
        ('@reason_code("policy_match") permit (principal, action, resource);', "annotation", "@id"),
        ('@id("a") permit (principal, action, resource);', "annotation", "@reason_code"),
        ('@id("a") @reason_code("made_up") permit (principal, action, resource);', "annotation", "made_up"),
        (
            '@id("a") @reason_code("policy_match") @criticality("severe")\n'
            "permit (principal, action, resource);",
            "annotation",
            "severe",
        ),
        (
            '@id("a") @reason_code("policy_match") @human_gate("maybe")\n'
            "permit (principal, action, resource);",
            "annotation",
            "maybe",
        ),
        (
            '@id("a") @reason_code("policy_match") permit (principal, action, resource);\n'
            '@id("a") @reason_code("policy_match") forbid (principal, action, resource);',
            "annotation",
            "twice",
        ),
        (
            '@id("t") @reason_code("policy_match") permit (principal == ?principal, action, resource);',
            "annotation",
            "template",
        ),
        (
            '@id("engine.x") @reason_code("policy_match") permit (principal, action, resource);',
            "annotation",
            "reserved",
        ),
        (
            '@id("v") @reason_code("policy_match")\n'
            'permit (principal, action, resource) when { context.enviroment == "prod" };',
            "validation",
            "enviroment",
        ),
    ],
)
def test_a_bad_owner_set_is_refused_with_a_problem(text: str, kind: str, needle: str) -> None:
    with pytest.raises(cedar.CedarLoadError) as err:
        cedar.load_handles(schema_text=schema.base_text(), owner_text=text, gate_text="")
    problem = err.value.problems[0]
    assert problem.kind == kind
    assert needle in problem.message


def test_a_validation_problem_names_the_rule_and_its_position() -> None:
    text = (
        '@id("ok") @reason_code("policy_match") permit (principal, action, resource);\n'
        '@id("bad") @reason_code("policy_match")\n'
        'permit (principal, action, resource) when { context.enviroment == "prod" };'
    )
    with pytest.raises(cedar.CedarLoadError) as err:
        cedar.load_handles(schema_text=schema.base_text(), owner_text=text, gate_text="")
    problem = err.value.problems[0]
    assert (problem.policy_id, problem.index) == ("bad", 1)
    assert "`bad`" in problem.message
    assert "policy1" not in problem.message


def test_a_gate_rule_must_use_the_gate_prefix() -> None:
    text = '@id("money") @reason_code("human_gate_required") permit (principal, action, resource);'
    with pytest.raises(cedar.CedarLoadError, match="gate"):
        cedar.load_handles(schema_text=schema.base_text(), owner_text="", gate_text=text)


def test_a_schema_that_does_not_compile_is_a_schema_problem() -> None:
    with pytest.raises(cedar.CedarLoadError) as err:
        cedar.load_handles(schema_text="namespace A {} namespace A {}", owner_text="", gate_text="")
    assert err.value.problems[0].kind == "schema"


def test_parse_json_gives_the_normalized_form() -> None:
    one = cedar.parse_json('@id("a") @reason_code("policy_match")\npermit(principal,action,resource);')
    two = cedar.parse_json(
        '// c\n@id("a")   @reason_code("policy_match")  permit (principal, action, resource);\n'
    )
    assert one == two


# ---- nesting limits: policy text is untrusted parser input (§24, M3-CR-ENG-2, M3-CR-POL-5) ----------


def rule_when(condition: str) -> str:
    head = '@id("allow.deep") @reason_code("policy_match")\n'
    return head + f"permit (principal, action, resource) when {{ {condition} }};\n"


#: Shapes that overflow Cedar's native parser stack on an 8 MiB main thread (SIGSEGV) without the limits.
CRASHING = {
    "parentheses": "(" * 1000 + "true" + ")" * 1000,
    "sets": "[" * 1000 + "1" + "]" * 1000 + " == [1]",
    "records": "{a: " * 1000 + "1" + "}" * 1000 + " == {}",
    "negated groups": "!(" * 1000 + "true" + ")" * 1000,
    "an operator chain": " && ".join(["true"] * 20000),
    "nested ifs": "if true then " * 5000 + "true" + " else false" * 5000,
}

_CHILD = """
import sys
from pathlib import Path
from agentgovern.decide import cedar, schema
text = Path(sys.argv[1]).read_text(encoding="utf-8")
try:
    cedar.load_handles(schema_text=schema.base_text(), owner_text=text, gate_text="")
except cedar.CedarLoadError as exc:
    print(exc.problems[0].kind, exc.problems[0].message)
else:
    print("loaded")
"""


@pytest.mark.parametrize("shape", sorted(CRASHING))
def test_a_deeply_nested_rule_is_refused_before_cedar_parses_it(shape: str, tmp_path: Path) -> None:
    """Without the limits this child process dies with SIGSEGV inside ``policies_to_json_str``."""
    path = tmp_path / "rules.cedar"
    path.write_text(rule_when(CRASHING[shape]), encoding="utf-8")
    done = subprocess.run(
        [sys.executable, "-c", _CHILD, str(path)], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, (
        f"the parse crashed the process: exit {done.returncode}\n{done.stderr[-2000:]}"
    )
    kind, _, message = done.stdout.strip().partition(" ")
    assert kind == "parse"
    assert "deep" in message


def nest(n: int) -> str:
    """``n`` parentheses inside the rule's ``when { }``, which is one bracket more."""
    return "(" * n + "true" + ")" * n


@pytest.mark.parametrize(
    ("condition", "refused"),
    [
        (nest(cedar.MAX_NESTING - 1), False),
        (nest(cedar.MAX_NESTING), True),
        ("[" * cedar.MAX_NESTING + "1" + "]" * cedar.MAX_NESTING + " == [1]", True),
        (" || ".join(f'context.target == "h{i}.example.com"' for i in range(70)), False),
        (" && ".join(["true"] * cedar.MAX_DEPTH), False),
        (" && ".join(["true"] * (cedar.MAX_DEPTH + 1)), True),
        ("if true then " * (cedar.MAX_DEPTH + 1) + "true" + " else false" * (cedar.MAX_DEPTH + 1), True),
        ("context" + ".target" * (cedar.MAX_DEPTH + 1) + ' == ""', True),
        ("context.target in [" + ", ".join(f'"t{i}" && true' for i in range(2000)) + "]", False),  # siblings
        ('context.target == "' + "(" * 2000 + '"', False),  # brackets in a string are data
        ('context.target == "\\\\" && ' + nest(cedar.MAX_NESTING), True),  # an escape ends no string early
    ],
)
def test_the_nesting_limits(condition: str, refused: bool) -> None:
    text = rule_when(condition)
    if not refused:
        cedar.check_nesting(text)
        return
    with pytest.raises(cedar.CedarLoadError) as err:
        cedar.parse_json(text)
    assert err.value.problems[0].kind == "parse"
    assert "deep" in err.value.problems[0].message
    with pytest.raises(cedar.CedarLoadError):
        cedar.validate(text, cedar.load_schema(schema.base_text()))


def test_a_rule_at_the_bracket_limit_still_loads() -> None:
    text = rule_when(nest(cedar.MAX_NESTING - 1))
    loaded = cedar.load_handles(schema_text=schema.base_text(), owner_text=text, gate_text="")
    assert set(loaded.owner.rules) == {"allow.deep"}


@pytest.mark.parametrize(
    "hiding",
    [
        "// " + "(" * 40 + "\r",  # Cedar ends a comment at a carriage return too
        '"unterminated ',  # a lone quote opens no string, so what follows is measured
    ],
)
def test_text_cedar_reads_as_code_is_always_measured(hiding: str) -> None:
    with pytest.raises(cedar.CedarLoadError, match="deep"):
        cedar.check_nesting(rule_when(hiding + nest(cedar.MAX_NESTING)))


def test_brackets_in_comments_do_not_count() -> None:
    text = "// " + "(" * 1000 + "\n" + rule_when("true")
    assert cedar.parse_json(text)["staticPolicies"]


def test_balanced_statements_do_not_add_up() -> None:
    cedar.check_nesting(rule_when(nest(cedar.MAX_NESTING - 1)) * 50)


def hosts(n: int) -> str:
    """A forbid on ``n`` hosts in one ``||`` chain: valid Cedar, about one level deeper per host."""
    chain = " || ".join(f'context.target == "host{i}.example.com"' for i in range(n))
    return (
        '@id("deny.hosts") @reason_code("policy_match")\n'
        f'forbid (principal, action in Agentgovern::Action::"http", resource) when {{ {chain} }};\n'
    )


def test_a_rule_too_deep_for_cedar_to_load_is_a_load_problem_naming_it() -> None:
    """M3-CR-ENG-4: Cedar parses and validates a 70-host chain but cannot rebuild the set from JSON."""
    allowed = '@id("allow.reads") @reason_code("policy_match") permit (principal, action, resource);\n'
    with pytest.raises(cedar.CedarLoadError) as err:
        cedar.load_handles(schema_text=schema.base_text(), owner_text=allowed + hosts(70), gate_text="")
    (problem,) = err.value.problems
    assert (problem.kind, problem.policy_id, problem.index) == ("parse", "deny.hosts", 1)
    assert "deny.hosts" in problem.message
    assert "too deep" in problem.message


def test_a_long_chain_cedar_can_rebuild_still_loads() -> None:
    loaded = cedar.load_handles(schema_text=schema.base_text(), owner_text=hosts(40), gate_text="")
    assert loaded.owner.rules["deny.hosts"].reads == {"action", "target"}


def test_the_rebuild_limit_matches_the_binding() -> None:
    """The longest ``&&`` chain the binding can rebuild loads; one more term is refused before it."""
    longest = rule_when(" && ".join(["true"] * 61))
    assert cedar.load_handles(schema_text=schema.base_text(), owner_text=longest, gate_text="").owner.rules
    with pytest.raises(cedar.CedarLoadError, match="too deep for Cedar to load"):
        cedar.parse_json(rule_when(" && ".join(["true"] * 62)))


def test_reading_a_rule_does_not_recurse() -> None:
    """``_reads`` walks the parsed form with its own stack: deeper than Python's recursion limit is fine."""
    target = {".": {"left": {"Var": "context"}, "attr": "target"}}
    node: dict[str, Any] = {"Value": True}
    for _ in range(sys.getrecursionlimit() * 2):
        node = {"&&": {"left": node, "right": target}}
    policy = {"action": {"op": "All"}, "conditions": [{"kind": "when", "body": node}]}
    assert cedar._reads(policy) == {"target"}


def test_the_shipped_policy_is_well_inside_the_limits() -> None:
    for path in sorted((PACKAGE / "data" / "policy").rglob("*.cedar")):
        cedar.check_nesting(path.read_text(encoding="utf-8"))


# ---- evaluation and result mapping (§5.4) ---------------------------------------------------------


def test_a_plain_permit_allows(handles: cedar.Handles) -> None:
    cands = cedar.evaluate(handles, request("fs.read"), default=Outcome.DENY)
    assert outcomes(cands) == [("allow", "allow.reads", "policy_match")]
    (only,) = cands
    assert (only.kind, only.criticality, only.pair) == (RuleKind.OWNER, Criticality.LOW, "fs.read")
    assert only.reads == {"action"}


def test_every_satisfied_rule_is_a_candidate_and_human_gate_asks(handles: cedar.Handles) -> None:
    cands = cedar.evaluate(handles, request("fs.write", environment="prod", risk=2), default=Outcome.DENY)
    assert outcomes(cands) == [
        ("allow", "allow.writes", "policy_match"),
        ("ask", "ask.writes", "human_gate_required"),
    ]
    asked = next(c for c in cands if c.outcome is Outcome.ASK)
    assert asked.criticality is Criticality.MED  # no @criticality: the pair's effective risk


def test_a_forbid_denies(handles: cedar.Handles) -> None:
    cands = cedar.evaluate(handles, request("db.drop", environment="unknown", risk=4), default=Outcome.ASK)
    assert outcomes(cands) == [("deny", "deny.prod_db_drop", "policy_match")]


@pytest.mark.parametrize(("default", "code"), [(Outcome.DENY, "default_deny"), (Outcome.ASK, "default_ask")])
def test_no_rule_is_the_manifest_default(handles: cedar.Handles, default: Outcome, code: str) -> None:
    cands = cedar.evaluate(handles, request("fs.delete", risk=3), default=default)
    assert outcomes(cands) == [(default.value, f"engine.{code}", code)]
    assert cands[0].kind is RuleKind.DEFAULT
    assert cands[0].criticality is Criticality.HIGH


def test_the_default_must_be_deny_or_ask(handles: cedar.Handles) -> None:
    with pytest.raises(ValueError, match="default"):
        cedar.evaluate(handles, request("fs.delete"), default=Outcome.ALLOW)


def test_a_gate_permit_asks(handles: cedar.Handles) -> None:
    for pair in ("payment.refund", "payment.charge"):
        cands = cedar.evaluate(handles, request(pair, risk=3), default=Outcome.DENY)
        gate = [c for c in cands if c.kind is RuleKind.GATE]
        assert [(c.outcome, c.rule) for c in gate] == [(Outcome.ASK, "gate.money")]


def test_a_gate_forbid_denies(handles: cedar.Handles) -> None:
    cands = cedar.evaluate(handles, request("fs.write", path_scope="store"), default=Outcome.DENY)
    assert ("deny", "gate.self_protect", "policy_match") in outcomes(cands)


def test_no_gate_match_adds_no_candidate(handles: cedar.Handles) -> None:
    cands = cedar.evaluate(handles, request("fs.read"), default=Outcome.DENY)
    assert not [c for c in cands if c.kind is RuleKind.GATE]


def test_an_evaluation_error_fails_closed_naming_the_rule() -> None:
    text = (
        '@id("deny.overflow") @reason_code("policy_match")\n'
        "forbid (principal, action, resource) when { context.risk + 9223372036854775807 > 0 };\n"
        '@id("allow.all") @reason_code("policy_match") permit (principal, action, resource);'
    )
    loaded = cedar.load_handles(schema_text=schema.base_text(), owner_text=text, gate_text="")
    # Cedar skips the erroring forbid and says Allow; any diagnostics error must fail closed (hazard 2).
    cands = cedar.evaluate(loaded, request("fs.read"), default=Outcome.DENY)
    assert outcomes(cands) == [("deny", "deny.overflow", "policy_evaluation_error")]
    asked = cedar.evaluate(loaded, request("fs.read"), default=Outcome.DENY, on_error="ask")
    assert outcomes(asked) == [("ask", "deny.overflow", "policy_evaluation_error")]


MATCHED_FORBID_AND_ERROR = """
@id("deny.drop") @reason_code("irreversible_action") @criticality("critical")
forbid (principal, action == Agentgovern::Action::"db.drop", resource);

@id("allow.audit") @reason_code("policy_match")
permit (principal, action, resource) when { context.risk * 3074457345618258603 > 0 };
"""


@pytest.mark.parametrize("on_error", ["deny", "ask"])
def test_a_forbid_that_matched_is_kept_next_to_an_evaluation_error(on_error: failure.OnError) -> None:
    """M3-CR-ENG-1: Cedar says Deny for the forbid that matched and an error for another rule. The
    forbid stays a candidate, so a fault that would only ask never loosens it (DE-2, §5.4)."""
    owner = MATCHED_FORBID_AND_ERROR
    loaded = cedar.load_handles(schema_text=schema.base_text(), owner_text=owner, gate_text="")
    cands = cedar.evaluate(loaded, request("db.drop", risk=4), default=Outcome.DENY, on_error=on_error)
    assert ("deny", "deny.drop", "irreversible_action") in outcomes(cands)
    assert (on_error, "allow.audit", "policy_evaluation_error") in outcomes(cands)  # the fault stays visible
    winner = combine(cands)
    assert (winner.outcome, winner.rule) == (Outcome.DENY, "deny.drop")


def test_an_error_next_to_a_satisfied_permit_still_fails_closed_alone() -> None:
    """An Allow with an error: the erroring rule may be a forbid Cedar skipped, so no permit is kept."""
    text = (
        '@id("deny.overflow") @reason_code("policy_match")\n'
        "forbid (principal, action, resource) when { context.risk * 3074457345618258603 > 0 };\n"
        '@id("allow.all") @reason_code("policy_match") permit (principal, action, resource);'
    )
    loaded = cedar.load_handles(schema_text=schema.base_text(), owner_text=text, gate_text="")
    cands = cedar.evaluate(loaded, request("fs.read", risk=4), default=Outcome.DENY, on_error="ask")
    assert outcomes(cands) == [("ask", "deny.overflow", "policy_evaluation_error")]


@pytest.mark.parametrize("order", ["as written", "reversed"])
def test_the_failing_rule_named_does_not_depend_on_rule_order(order: str) -> None:
    """M3-CR-ENG-6: with several failing rules, the error names the first by id bytes (§4.2), not by file
    order."""
    rules = [
        f'@id("allow.r{i:02d}") @reason_code("policy_match")\n'
        f"permit (principal, action, resource) when {{ context.risk * 3074457345618258603 > {i} }};\n"
        for i in range(12)
    ]
    text = "\n".join(rules if order == "as written" else rules[::-1])
    loaded = cedar.load_handles(schema_text=schema.base_text(), owner_text=text, gate_text="")
    cands = cedar.evaluate(loaded, request("db.drop", risk=4), default=Outcome.DENY)
    assert outcomes(cands) == [("deny", "allow.r00", "policy_evaluation_error")]


def test_a_request_that_does_not_fit_the_schema_is_engine_unavailable(handles: cedar.Handles) -> None:
    bad = Request(principal="a", pair="fs.read", resource="Read", context={"tool_category": "fs"})
    cands = cedar.evaluate(handles, bad, default=Outcome.DENY)
    assert {(c.outcome.value, c.reason_code) for c in cands} == {("deny", "engine_unavailable")}
    unknown = Request(principal="a", pair="zz.top", resource="x", context=context("zz.top"))
    assert {c.reason_code for c in cedar.evaluate(handles, unknown, default=Outcome.DENY)} == {
        "engine_unavailable"
    }


# ---- declared tools: the call's Tool in its DeclaredTool (§6.3, Q12) --------------------------------

#: An owner forbid on a plain Tool, and the rules ``policy init`` writes for two declared tools.
DECLARED_OWNER = """
@id("deny.refund") @reason_code("policy_match")
forbid (principal, action, resource == Agentgovern::Tool::"refund");

@id("tools.refund") @reason_code("policy_match")
permit (principal, action, resource in Agentgovern::DeclaredTool::"refund");

@id("tools.lookup") @reason_code("policy_match")
permit (principal, action, resource in Agentgovern::DeclaredTool::"lookup");
"""


@pytest.fixture
def declared() -> cedar.Handles:
    return cedar.load_handles(
        schema_text=schema.composed_text(["lookup", "refund"]), owner_text=DECLARED_OWNER, gate_text=""
    )


def _call(tool: str, declared_tool: str | None) -> Request:
    return Request(
        principal="agent-1",
        pair="tool.read",
        resource=tool,
        declared_tool=declared_tool,
        context=context("tool.read", declared=True, action_class="read"),
    )


def test_a_declared_call_is_its_tool_in_its_declared_tool(declared: cedar.Handles) -> None:
    """M3-CR-T49-1: the owner's forbid on ``Tool::"refund"`` matches the declared refund call next to the
    generated permit; a rule on a DeclaredTool matches only a call that is in it."""
    assert outcomes(cedar.evaluate(declared, _call("refund", "refund"), default=Outcome.DENY)) == [
        ("deny", "deny.refund", "policy_match")
    ]
    assert outcomes(cedar.evaluate(declared, _call("lookup", "lookup"), default=Outcome.DENY)) == [
        ("allow", "tools.lookup", "policy_match")
    ]
    assert outcomes(cedar.evaluate(declared, _call("lookup", None), default=Outcome.DENY)) == [
        ("deny", "engine.default_deny", "default_deny")
    ]


def test_a_declared_tool_the_schema_does_not_have_fails_closed(
    declared: cedar.Handles, handles: cedar.Handles
) -> None:
    """The request builder names only inventory tools; anything else is our bug, never an allow."""
    for loaded, name in ((declared, "other"), (handles, "refund")):
        cands = cedar.evaluate(loaded, _call("refund", name), default=Outcome.DENY)
        assert {(c.outcome.value, c.reason_code) for c in cands} == {("deny", "engine_unavailable")}


def test_a_declared_tools_entities_are_built_once(declared: cedar.Handles) -> None:
    for _ in range(3):
        cedar.evaluate(declared, _call("lookup", "lookup"), default=Outcome.DENY)
    assert list(declared.members) == [("lookup", "lookup")]
    assert declared.members[("lookup", "lookup")] is not declared.entities


def test_the_declared_tool_entities_kept_are_bounded(
    declared: cedar.Handles, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cedar, "MAX_MEMBERS", 1)
    for tool in ("lookup", "Lookup", "LOOKUP"):
        cands = cedar.evaluate(declared, _call(tool, "lookup"), default=Outcome.DENY)
        assert outcomes(cands) == [("allow", "tools.lookup", "policy_match")]
    assert list(declared.members) == [("lookup", "lookup")]


def test_odd_entity_ids_are_passed_as_data(handles: cedar.Handles) -> None:
    odd = Request(principal='a"b\nc', pair="fs.read", resource="mcp__x\u0000y", context=context("fs.read"))
    assert outcomes(cedar.evaluate(handles, odd, default=Outcome.DENY)) == [
        ("allow", "allow.reads", "policy_match")
    ]


def test_evaluation_prints_nothing(handles: cedar.Handles, capfd: pytest.CaptureFixture[str]) -> None:
    cedar.evaluate(handles, request("fs.write", environment="prod"), default=Outcome.DENY)
    out, err = capfd.readouterr()
    assert (out, err) == ("", "")  # hazard 3: a hook's stdout is the harness answer


def test_verbose_is_never_passed() -> None:
    source = (PACKAGE / "decide" / "cedar.py").read_text(encoding="utf-8")
    calls = [
        n
        for n in ast.walk(ast.parse(source))
        if isinstance(n, ast.Call) and any(k.arg == "verbose" for k in n.keywords)
    ]
    assert calls == []


def test_a_missing_binding_is_reported_as_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "cedarpy", None)  # import cedarpy now raises ImportError
    with pytest.raises(cedar.BindingUnavailableError):
        cedar.load_handles(schema_text=schema.base_text(), owner_text="", gate_text="")


# ---- the one home of cedarpy (hazard 5) -----------------------------------------------------------


def _imports_cedarpy(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(a.name.split(".")[0] == "cedarpy" for a in node.names):
            return True
        if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "cedarpy":
            return True
    return False


def test_only_decide_cedar_imports_cedarpy() -> None:
    found = sorted(
        path.relative_to(PACKAGE).as_posix()
        for path in PACKAGE.rglob("*.py")
        if _imports_cedarpy(ast.parse(path.read_text(encoding="utf-8")))
    )
    assert found == ["decide/cedar.py"]


def test_decide_cedar_imports_cedarpy_lazily() -> None:
    tree = ast.parse((PACKAGE / "decide" / "cedar.py").read_text(encoding="utf-8"))
    top_level = [n for n in tree.body if isinstance(n, ast.Import | ast.ImportFrom)]
    assert not any(_imports_cedarpy(n) for n in top_level)
    code = "import sys, agentgovern.decide.cedar; print('cedarpy' in sys.modules)"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "False"
