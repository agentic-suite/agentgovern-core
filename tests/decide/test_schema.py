"""Declared tools in the Cedar schema (design/decide.md §6.3, §5.5 hazard 7; BX-3, Q12).

When ``tools.toml`` lists tools, the base schema is composed with ``entity DeclaredTool enum [...]``
in the same namespace block and ``DeclaredTool`` joins every action's resource list, so Cedar
refuses a rule that names an undeclared tool. With no tools the base schema is used as it is.
"""

from __future__ import annotations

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


def _request(resource_type: str, resource_id: str) -> dict[str, object]:
    return {
        "principal": {"type": schema.AGENT, "id": "agent-a"},
        "action": {"type": schema.ACTION, "id": "payment.refund"},
        "resource": {"type": resource_type, "id": resource_id},
        "context": CONTEXT,
    }


def _decide(resource_type: str, resource_id: str, rule: str, names: list[str]) -> cedarpy.AuthzResult:
    composed = cedarpy.Schema.from_str(schema.composed_text(names))
    return cedarpy.is_authorized(_request(resource_type, resource_id), rule, [], schema=composed)


def _rule(name: str) -> str:
    return (
        '@id("tools.x") @reason_code("policy_match") '
        f"permit (principal, action, resource == {schema.DECLARED_TOOL}::{schema.quote(name)});"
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
    assert '  entity DeclaredTool enum ["lookup", "refund"];' in text.splitlines()
    applies = _APPLIES.findall(text)
    assert len(applies) == len(_APPLIES.findall(schema.base_text())) > 0
    assert {resource for _, resource, _ in applies} == {"Tool, DeclaredTool"}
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


def test_a_request_for_a_declared_tool_matches_its_rule() -> None:
    allowed = _decide(schema.DECLARED_TOOL, "refund", _rule("refund"), ["refund"])
    assert allowed.decision == cedarpy.Decision.Allow
    plain = _decide(schema.TOOL, "refund", _rule("refund"), ["refund"])
    assert plain.decision == cedarpy.Decision.Deny  # a plain Tool of the same name is another entity


def test_a_request_for_an_id_outside_the_enum_cannot_be_built() -> None:
    """Why the context builder uses DeclaredTool only for names in the inventory (§6.3)."""
    result = _decide(schema.DECLARED_TOOL, "other", _rule("refund"), ["refund"])
    assert result.decision == cedarpy.Decision.NoDecision


ODD_NAMES = ['say "hi"', "back\\slash", "new\nline", "tab\there", "ünïcödé", "a b", "x\x7f"]


@pytest.mark.parametrize("name", ODD_NAMES)
def test_any_tool_name_round_trips_through_quote(name: str) -> None:
    composed = cedarpy.Schema.from_str(schema.composed_text([name, "plain"]))
    assert cedarpy.validate_policies(_rule(name), composed).validation_passed
    result = _decide(schema.DECLARED_TOOL, name, _rule(name), [name, "plain"])
    assert result.decision == cedarpy.Decision.Allow
    assert not result.diagnostics.errors


@pytest.mark.parametrize("name", ["x resource: [Tool] y", "resource: [Tool]", "  entity Tool;"])
def test_a_tool_name_that_holds_schema_text_is_kept_as_written(name: str) -> None:
    """M3-CR-CTX-7: only the schema's own resource lists gain DeclaredTool, never a quoted name."""
    text = schema.composed_text([name])
    assert f"  entity DeclaredTool enum [{schema.quote(name)}];" in text.splitlines()
    assert text.count("resource: [Tool, DeclaredTool]") == text.count("appliesTo")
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
