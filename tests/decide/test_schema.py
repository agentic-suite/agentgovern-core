"""Declared tools in the Cedar schema (design/decide.md §6.3, §5.5 hazard 7; BX-3, Q12).

When ``tools.toml`` lists tools, the base schema is composed with ``entity DeclaredTool enum [...]``
in the same namespace block and ``entity Tool in [DeclaredTool]``, so Cedar refuses a rule that
names an undeclared tool. Every request's resource stays ``Tool::"<resource.tool>"``; a call that is
the inventory's tool is a member of its ``DeclaredTool``, so a rule on ``Tool::"x"`` keeps matching x
after x is declared (M3-CR-T49-1). With no tools the base schema is used as it is.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import cedarpy
import pytest

from agentgovern.action import load_vocabulary
from agentgovern.cli import generated_assets
from agentgovern.decide import schema

pytestmark = pytest.mark.req("DE-13", "BX-3", "DE-63")

_APPLIES = re.compile(r"appliesTo \{ principal: \[([^\]]*)\], resource: \[([^\]]*)\], context: (\w+) \}")
CONTEXT = {
    "tool_category": "payment",
    "action_class": "money",
    "environment": "prod",
    "data_class": "customer",
    "agent_class": "unknown",
    "risk": 4,
    "human_gate": "default",
    "declared": True,
    "target": "refund",
    "path_scope": "none",
    "harness": "raw",
    "session": {"is_subagent": False, "agent_status": "probation"},
}


def _request(tool: str) -> dict[str, object]:
    return {
        "principal": {"type": schema.AGENT, "id": "agent-a"},
        "action": {"type": schema.ACTION, "id": "payment.refund"},
        "resource": {"type": schema.TOOL, "id": tool},
        "context": CONTEXT,
    }


def _entities(composed: cedarpy.Schema, tool: str, declared: str | None) -> cedarpy.Entities:
    """The request's Tool, as a member of its DeclaredTool when the call is the inventory's tool."""
    base = cedarpy.Entities.from_json_str("[]", composed)
    if declared is None:
        return base
    parent = {"type": schema.DECLARED_TOOL, "id": declared}
    member = [{"uid": {"type": schema.TOOL, "id": tool}, "attrs": {}, "parents": [parent]}]
    return base.with_added_json_str(json.dumps(member), composed)


def _decide(tool: str, declared: str | None, rules: str, names: list[str]) -> cedarpy.AuthzResult:
    composed = cedarpy.Schema.from_str(schema.composed_text(names))
    entities = _entities(composed, tool, declared)
    return cedarpy.is_authorized(_request(tool), rules, entities, schema=composed)


def _rule(name: str) -> str:
    """The rule ``policy init`` writes for a declared tool (§14)."""
    return (
        '@id("tools.x") @reason_code("policy_match") '
        f"permit (principal, action, resource in {schema.DECLARED_TOOL}::{schema.quote(name)});"
    )


def test_entity_type_names() -> None:
    assert (schema.AGENT, schema.TOOL, schema.DECLARED_TOOL, schema.ACTION) == (
        "Agentgovern::Agent",
        "Agentgovern::Tool",
        "Agentgovern::DeclaredTool",
        "Agentgovern::Action",
    )


def test_no_declared_tools_leaves_the_base_schema_unchanged() -> None:
    base = schema.base_text()
    assert schema.compose(base, []) == base
    assert schema.composed_text() == base


def test_declared_tools_join_the_one_namespace_block() -> None:
    text = schema.composed_text(["refund", "lookup"])
    assert text.count("namespace Agentgovern {") == 1
    lines = text.splitlines()
    assert '  entity DeclaredTool enum ["lookup", "refund"];' in lines
    (tool,) = [line for line in lines if line.startswith("  entity Tool")]
    assert tool.startswith("  entity Tool in [DeclaredTool];  // ")
    applies = _APPLIES.findall(text)
    assert len(applies) == len(_APPLIES.findall(schema.base_text())) > 0
    assert {resource for _, resource, _ in applies} == {"Tool"}  # a request's resource is always a Tool
    assert {(principal, ctx) for principal, _, ctx in applies} == {("Agent", "Context")}
    cedarpy.Schema.from_str(text)


def test_composition_does_not_depend_on_order_or_repeats() -> None:
    assert schema.composed_text(["b", "a"]) == schema.composed_text(["a", "b", "a"])
    # a new tool changes the text, so it changes the policy hash (§10.1)
    assert schema.composed_text(["a"]) != schema.composed_text(["a", "b"])


ONE_TOOL = [["DropTables", "droptables"], ["refund", "REFUND"], ["r\u0435fund", "refund"]]


@pytest.mark.parametrize("names", ONE_TOOL)
def test_two_names_of_one_tool_are_refused(names: list[str]) -> None:
    """M3-CR-CTX-3: tool names compare in their normalized form (IN-2), so these name one tool and the
    inventory could not say which entry a call is."""
    with pytest.raises(ValueError, match="name one tool"):
        schema.composed_text(names)


def test_a_rule_naming_an_undeclared_tool_fails_validation() -> None:
    composed = cedarpy.Schema.from_str(schema.composed_text(["refund"]))
    assert cedarpy.validate_policies(_rule("refund"), composed).validation_passed
    typo = cedarpy.validate_policies(_rule("refnud"), composed)
    assert not typo.validation_passed
    assert "is not declared as a valid eid" in str(typo.errors[0])


#: An owner's forbid on the plain Tool, and the rules ``policy init`` writes for two declared tools.
OWNER_AND_TOOLS = (
    'forbid (principal, action, resource == Agentgovern::Tool::"refund");\n'  # policy0
    'permit (principal, action, resource in Agentgovern::DeclaredTool::"refund");\n'  # policy1
    'permit (principal, action, resource in Agentgovern::DeclaredTool::"lookup");\n'  # policy2
)


def test_a_rule_on_a_tool_keeps_matching_its_calls_once_the_tool_is_declared() -> None:
    """M3-CR-T49-1, the owner's decision of 2026-12-04: an owner forbid on ``Tool::"refund"`` still denies
    the declared refund call while the generated permit on its DeclaredTool exists."""
    names = ["lookup", "refund"]
    refund = _decide("refund", "refund", OWNER_AND_TOOLS, names)
    assert (refund.decision, sorted(refund.diagnostics.reasons)) == (cedarpy.Decision.Deny, ["policy0"])
    lookup = _decide("lookup", "lookup", OWNER_AND_TOOLS, names)
    assert (lookup.decision, sorted(lookup.diagnostics.reasons)) == (cedarpy.Decision.Allow, ["policy2"])
    other = _decide("other", None, OWNER_AND_TOOLS, names)  # not declared: no DeclaredTool rule matches it
    assert (other.decision, sorted(other.diagnostics.reasons)) == (cedarpy.Decision.Deny, [])
    plain = _decide("refund", None, OWNER_AND_TOOLS, names)  # a call that is not the inventory's refund
    assert (plain.decision, sorted(plain.diagnostics.reasons)) == (cedarpy.Decision.Deny, ["policy0"])
    for result in (refund, lookup, other, plain):
        assert not list(result.diagnostics.errors)


def test_a_rule_equal_to_a_declared_tool_fails_validation() -> None:
    """No request's resource is a DeclaredTool, so Cedar refuses ``resource ==`` one (scope)."""
    composed = cedarpy.Schema.from_str(schema.composed_text(["refund"]))
    rule = 'permit (principal, action, resource == Agentgovern::DeclaredTool::"refund");'
    result = cedarpy.validate_policies(rule, composed)
    assert not result.validation_passed
    assert "unable to find an applicable action given the policy scope constraints" in str(result.errors[0])


def test_a_tool_cannot_be_a_member_of_a_name_outside_the_enum() -> None:
    """Why the context builder names a DeclaredTool only for names in the inventory (§6.3)."""
    composed = cedarpy.Schema.from_str(schema.composed_text(["refund"]))
    with pytest.raises(ValueError, match="does not conform to the schema"):
        _entities(composed, "other", "other")


def test_without_declared_tools_a_tool_has_no_declared_tool() -> None:
    composed = cedarpy.Schema.from_str(schema.composed_text())
    with pytest.raises(ValueError, match="does not conform to the schema"):
        _entities(composed, "refund", "refund")


ODD_NAMES = ['say "hi"', "back\\slash", "new\nline", "tab\there", "ünïcödé", "a b", "x\x7f"]


@pytest.mark.parametrize("name", ODD_NAMES)
def test_any_tool_name_round_trips_through_quote(name: str) -> None:
    composed = cedarpy.Schema.from_str(schema.composed_text([name, "plain"]))
    assert cedarpy.validate_policies(_rule(name), composed).validation_passed
    result = _decide(name, name, _rule(name), [name, "plain"])
    assert result.decision == cedarpy.Decision.Allow
    assert not result.diagnostics.errors


@pytest.mark.parametrize("name", ["x resource: [Tool] y", "resource: [Tool]", "  entity Tool;"])
def test_a_tool_name_that_holds_schema_text_is_kept_as_written(name: str) -> None:
    """M3-CR-CTX-7: only the schema's own Tool entity gains its parent, never a quoted name."""
    text = schema.composed_text([name])
    lines = text.splitlines()
    assert f"  entity DeclaredTool enum [{schema.quote(name)}];" in lines
    assert sum(line.startswith("  entity Tool in [DeclaredTool];") for line in lines) == 1
    assert all("resource: [Tool]," in line for line in lines if "appliesTo" in line)
    composed = cedarpy.Schema.from_str(text)
    assert cedarpy.validate_policies(_rule(name), composed).validation_passed


def test_quote_escapes_what_cedar_needs() -> None:
    assert schema.quote('a"b\\c\nd') == '"a\\"b\\\\c\\u{a}d"'
    assert schema.quote("plain") == '"plain"'


@pytest.mark.parametrize("bad", ["", 7, None])
def test_compose_refuses_a_name_that_is_not_a_non_empty_string(bad: object) -> None:
    with pytest.raises(ValueError, match="declared tool name"):
        schema.compose(schema.base_text(), [bad])  # type: ignore[list-item]


def test_compose_refuses_a_base_it_cannot_extend() -> None:
    with pytest.raises(ValueError, match="base schema"):
        schema.compose("namespace Agentgovern {\n}\n", ["refund"])


# ---- the copy under schemas/ (§10.3, Q30) ------------------------------------------------------------


def test_the_schema_copy_under_schemas_is_generated_and_matches_the_package() -> None:
    root = Path(__file__).resolve().parents[2]
    files = schema.generated_files(load_vocabulary())
    copy = "/".join(schema.COPY_PATH)
    assert copy == f"schemas/{schema.SCHEMA_NAME}.cedarschema"
    assert files == {"src/agentgovern/" + "/".join(schema.SCHEMA_PATH): files[copy], copy: files[copy]}
    assert {k: generated_assets()[k] for k in files} == files  # `make generate` writes both
    assert (root / copy).read_text(encoding="utf-8") == schema.base_text(), "stale: run make generate"
    assert (root / "schemas" / f"CHANGELOG.{schema.SCHEMA_NAME}.md").is_file()
