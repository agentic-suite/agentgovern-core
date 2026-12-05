"""The Cedar schema policies are written against (design/decide.md §6, §10.3).

``agentgovern.cedar-schema.v1`` is versioned by name: adding an action or an attribute stays v1;
removing or retyping one needs v2 (Q30). The action list is generated from ``data/vocabulary.toml``:
one action group per domain and one action per (domain, verb) pair, each in its domain's group.
``unknown.unknown`` has no action, because it never reaches Cedar. ``make generate`` writes
``data/policy/schema.cedarschema`` and a test checks that it agrees with the vocabulary.

The schema is one ``namespace`` block (Cedar refuses a second block of the same namespace) and names
no ``DeclaredTool`` type: that is composed in only when tools are declared (§6.3).
"""

from __future__ import annotations

from importlib import resources

from agentgovern.action import Vocabulary

SCHEMA_NAME = "agentgovern.cedar-schema.v1"
#: The packaged file, relative to the ``agentgovern`` package.
SCHEMA_PATH = ("data", "policy", "schema.cedarschema")

_HEADER = (
    f"// {SCHEMA_NAME}\n// Generated from data/vocabulary.toml by `make generate`. Do not edit by hand.\n"
)

_TYPES = """\
namespace Agentgovern {
  entity Agent;  // id = agent_id
  entity Tool;  // id = resource.tool (harness, MCP or undeclared tool)
  type Session = {
    is_subagent: Bool,
    agent_status: String,  // probation | classified | retired | unknown
  };
  type Context = {
    tool_category: String,  // the domain of this pair
    action_class: String,  // read | write | external_send | irreversible | money | unknown
    environment: String,  // dev | test | staging | prod | unknown
    data_class: String,  // public | internal | customer | secret | unknown
    agent_class: String,  // owner-set class from the registry, else unknown
    risk: Long,  // 0 none, 1 low, 2 med, 3 high, 4 critical; after org overrides
    human_gate: String,  // required | default
    declared: Bool,  // a declaration exists (builder or MCP annotation)
    target: String,  // the short, non-secret target
    path_scope: String,  // project | store | outside | none | unknown
    harness: String,  // RunContext.harness.name
    session: Session,
  };
"""

_APPLIES = "appliesTo { principal: [Agent], resource: [Tool], context: Context };"


def render_base(vocabulary: Vocabulary) -> str:
    """The base schema text for ``vocabulary``: types, then per domain its group and its actions."""
    lines = [_HEADER + _TYPES.rstrip("\n")]
    for domain in vocabulary.domains():
        lines.append(f'  action "{domain}";')
        lines.extend(
            f'  action "{domain}.{verb}" in ["{domain}"] {_APPLIES}' for verb in vocabulary.verbs(domain)
        )
    lines.append("}")
    return "\n".join(lines) + "\n"


def base_text() -> str:
    """The packaged base schema, as committed."""
    return resources.files("agentgovern").joinpath(*SCHEMA_PATH).read_text(encoding="utf-8")
