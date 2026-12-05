"""Cedar binding and shipped policy data: the base schema agrees with the vocabulary, the data files
ship in the package, ``cedarpy`` is a pinned base dependency and importing the package does not load it.

design/decide.md §5.1, §5.5 (hazard 5), §6.1, §21 items 4 and 5 (3.1, #255).
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from importlib import metadata, resources
from pathlib import Path

import cedarpy
import pytest

from agentgovern.action import load_vocabulary
from agentgovern.cli import generated_assets
from agentgovern.decide import cedar, schema

pytestmark = pytest.mark.req("DE-10", "DE-13", "DE-63")

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "src" / "agentgovern"
SCHEMA_FILE = "src/agentgovern/data/policy/schema.cedarschema"
_ACTION = re.compile(r'^  action "([a-z_]+)\.([a-z_]+)" in \["([a-z_]+)"\] appliesTo ', re.MULTILINE)
_GROUP = re.compile(r'^  action "([a-z_]+)";$', re.MULTILINE)


def _policy_data(name: str) -> str:
    return (resources.files("agentgovern") / "data" / "policy" / name).read_text(encoding="utf-8")


# ---- the base schema (agentgovern.cedar-schema.v1) ---------------------------------------------


def test_committed_schema_is_generated_from_the_vocabulary() -> None:
    expected = schema.render_base(load_vocabulary())
    assert generated_assets()[SCHEMA_FILE] == expected
    assert (ROOT / SCHEMA_FILE).read_text(encoding="utf-8") == expected, "stale: run make generate"
    assert schema.base_text() == expected


def test_schema_names_its_version() -> None:
    assert schema.SCHEMA_NAME == "agentgovern.cedar-schema.v1"
    assert schema.base_text().startswith(f"// {schema.SCHEMA_NAME}\n")


def test_every_vocabulary_pair_has_one_action_in_its_domain_group() -> None:
    text = schema.base_text()
    vocab = load_vocabulary()
    actions = [(d, v, group) for d, v, group in _ACTION.findall(text)]
    assert [(d, v) for d, v, _ in actions] == list(vocab.pairs())
    assert all(d == group for d, _, group in actions)
    assert _GROUP.findall(text) == list(vocab.domains())


def test_unknown_unknown_has_no_action() -> None:
    assert '"unknown.unknown"' not in schema.base_text()
    assert ("unknown", "unknown") not in load_vocabulary().pairs()


def test_schema_parses_as_one_namespace_block() -> None:
    text = schema.base_text()
    assert text.count("namespace Agentgovern {") == 1  # hazard 7: two blocks fail in Cedar
    assert "DeclaredTool" not in text  # composed in only when tools are declared (§6.3)
    cedarpy.Schema.from_str(text)


def test_context_has_the_design_attributes() -> None:
    text = schema.base_text()
    for attr, kind in (
        ("tool_category", "String"),
        ("action_class", "String"),
        ("environment", "String"),
        ("data_class", "String"),
        ("agent_class", "String"),
        ("risk", "Long"),
        ("human_gate", "String"),
        ("declared", "Bool"),
        ("target", "String"),
        ("path_scope", "String"),
        ("harness", "String"),
        ("session", "Session"),
        ("is_subagent", "Bool"),
        ("agent_status", "String"),
    ):
        assert re.search(rf"^    {attr}: {kind},", text, re.MULTILINE), attr


def test_a_rule_that_reads_a_missing_attribute_fails_validation() -> None:
    rule = '@id("x") permit (principal, action, resource) when { context.enviroment == "prod" };'
    result = cedarpy.validate_policies(rule, cedarpy.Schema.from_str(schema.base_text()))
    assert not result.validation_passed


# ---- shipped data files -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "phase"),
    [
        ("gate.cedar", "gate"),
        ("presets/strict.cedar", "owner"),
        ("presets/balanced.cedar", "owner"),
        ("presets/permissive.cedar", "owner"),
    ],
)
def test_policy_files_ship_and_validate_against_the_base_schema(name: str, phase: cedar.Phase) -> None:
    # Their content is WBS 3.9 and 3.10 (tests/decide/test_gate.py, test_presets.py, the G3 matrix).
    text = _policy_data(name)
    statics = json.loads(cedarpy.policies_to_json_str(text))["staticPolicies"]
    handle = cedar.load_policies(text, cedar.load_schema(schema.base_text()), phase=phase)
    assert len(handle.rules) == len(statics)


def test_package_data_is_inside_the_wheel_package() -> None:
    # hatch builds the wheel from src/agentgovern with every file in it (pyproject: packages).
    for rel in ("schema.cedarschema", "gate.cedar", "presets/balanced.cedar"):
        assert (PACKAGE / "data" / "policy" / rel).is_file()


# ---- the binding (Q1) ---------------------------------------------------------------------------


def test_cedarpy_is_a_pinned_base_dependency() -> None:
    requires = metadata.requires("agentgovern-core") or []
    assert "cedarpy<4.13,>=4.12.2" in requires
    assert metadata.version("cedarpy").startswith("4.12.")


@pytest.mark.parametrize("module", ["agentgovern", "agentgovern.decide.engine", "agentgovern.sdk"])
def test_importing_does_not_load_cedarpy(module: str) -> None:
    code = f"import sys, {module}; print('cedarpy' in sys.modules)"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "False"
