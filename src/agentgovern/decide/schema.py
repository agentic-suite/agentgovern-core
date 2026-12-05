"""The Cedar schema policies are written against (design/decide.md §6, §10.3).

``agentgovern.cedar-schema.v1`` is versioned by name: adding an action or an attribute stays v1;
removing or retyping one needs v2 (Q30). The action list is generated from ``data/vocabulary.toml``:
one action group per domain and one action per (domain, verb) pair, each in its domain's group.
``unknown.unknown`` has no action, because it never reaches Cedar. ``make generate`` writes
``data/policy/schema.cedarschema`` and a test checks that it agrees with the vocabulary.

The schema is one ``namespace`` block (Cedar refuses a second block of the same namespace) and names
no ``DeclaredTool`` type: :func:`compose` adds it only when tools are declared (§6.3, Q12), because
an empty ``enum []`` does not parse. Every request's resource is a ``Tool``; a call that is a declared
tool's is also a member of its ``DeclaredTool``. The composed text is what Cedar loads and what the
policy hash covers (§10.1).
"""

from __future__ import annotations

from collections.abc import Iterable
from importlib import resources

from agentgovern.action import Vocabulary, normalize_tool_name

SCHEMA_NAME = "agentgovern.cedar-schema.v1"
#: The packaged file, relative to the ``agentgovern`` package.
SCHEMA_PATH = ("data", "policy", "schema.cedarschema")
#: The copy under ``schemas/`` (repository-relative) that ``make check-schemas`` guards: it may grow
#: within its version, never lose or retype a declaration (§10.3, Q30).
COPY_PATH = ("schemas", f"{SCHEMA_NAME}.cedarschema")

NAMESPACE = "Agentgovern"
#: Entity types of a request (§5.3). Agents and tools carry no attributes. A request's resource is a
#: ``Tool``; a declared tool's call is a ``Tool`` in a ``DeclaredTool`` (the one entity a request adds).
AGENT = f"{NAMESPACE}::Agent"
TOOL = f"{NAMESPACE}::Tool"
DECLARED_TOOL = f"{NAMESPACE}::DeclaredTool"
ACTION = f"{NAMESPACE}::Action"

_TOOL_LINE = "  entity Tool;"
#: The base's Tool entity, composed: a tool's call may be a member of its DeclaredTool (§6.3).
_MEMBER_LINE = "  entity Tool in [DeclaredTool];"

_HEADER = (
    f"// {SCHEMA_NAME}\n// Generated from data/vocabulary.toml by `make generate`. Do not edit by hand.\n"
)

_TYPES = """\
namespace Agentgovern {
  entity Agent;  // id = agent_id
  entity Tool;  // id = resource.tool, for every call (harness, MCP or declared tool)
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


def generated_files(vocabulary: Vocabulary) -> dict[str, str]:
    """Repository-relative path to text: the packaged base schema and its copy under ``schemas/``."""
    text = render_base(vocabulary)
    return {"src/agentgovern/" + "/".join(SCHEMA_PATH): text, "/".join(COPY_PATH): text}


def base_text() -> str:
    """The packaged base schema, as committed."""
    return resources.files("agentgovern").joinpath(*SCHEMA_PATH).read_text(encoding="utf-8")


def quote(text: str) -> str:
    """``text`` as a Cedar string literal: quote, backslash and control characters escaped."""
    out = []
    for ch in text:
        if ch in '"\\':
            out.append("\\" + ch)
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append(f"\\u{{{ord(ch):x}}}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def _tool_names(declared_tools: Iterable[object]) -> list[str]:
    names: set[str] = set()
    for name in declared_tools:
        if not isinstance(name, str) or not name:
            raise ValueError(f"declared tool name {name!r} is not a non-empty string")
        try:
            name.encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError(f"declared tool name {name!r} is not valid text") from None
        names.add(name)
    ordered = sorted(names)
    seen: dict[str, str] = {}
    for name in ordered:  # a call's tool is compared in this form (IN-2): two names here are one tool
        other = seen.setdefault(normalize_tool_name(name), name)
        if other != name:
            raise ValueError(f"declared tool names {other!r} and {name!r} name one tool; keep one of them")
    return ordered


def compose(base: str, declared_tools: Iterable[str]) -> str:
    """``base`` with the declared tools as ``entity DeclaredTool enum [...]`` (§6.3, Q12).

    The names are sorted and de-duplicated, so the text (and the policy hash over it) does not depend
    on their order. They keep the inventory's spelling, which is what rules name; the request builder
    finds a call's entry by the normalized tool name. ``Tool`` becomes ``Tool in [DeclaredTool]``, and
    every action's resource list stays ``[Tool]``: a request's resource is always the call's ``Tool``,
    in its ``DeclaredTool`` when it is the inventory's tool, so a rule on ``Tool::"x"`` keeps matching
    x once x is declared and the generated rules name ``resource in DeclaredTool::"x"`` (M3-CR-T49-1).
    With no names, ``base`` is returned unchanged. ``ValueError`` for a name that is not non-empty
    text, two names that normalize alike, or a base with no ``Tool`` entity.
    """
    names = _tool_names(declared_tools)
    if not names:
        return base
    lines = base.split("\n")
    at = next((i for i, line in enumerate(lines) if line.startswith(_TOOL_LINE)), None)
    if at is None:
        raise ValueError("the base schema has no Tool entity")
    # Only the base's own Tool line changes, before the quoted names join: a name is never rewritten.
    lines[at] = _MEMBER_LINE + lines[at][len(_TOOL_LINE) :]
    lines.insert(at + 1, f"  entity DeclaredTool enum [{', '.join(quote(n) for n in names)}];")
    return "\n".join(lines)


def composed_text(declared_tools: Iterable[str] = ()) -> str:
    """The packaged base schema composed with ``declared_tools``: the text Cedar loads (§5.2)."""
    return compose(base_text(), declared_tools)
