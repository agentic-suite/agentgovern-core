"""Cedar requests: the §6.2 context of one known pair (design/decide.md §5.3, §6.2, §6.3; DE-13).

Each attribute has one source and one value when the source is missing. The context matches the
base schema exactly (a mismatch is ``engine_unavailable``), holds no argument text (DE-5), takes the
agent class from the registry only (Q10), the environment from owner code or ``[policy] environment``
(Q9), ``action_class`` from a declaration only (Q11), and puts the call's ``Tool`` in a ``DeclaredTool``
only for a declared tool in the inventory (Q12).
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from agentgovern import builders
from agentgovern.action import Action, ActionName, Producer
from agentgovern.clock import FakeClock
from agentgovern.context import RunContext, new_ulid
from agentgovern.decide import cedar, context, schema
from agentgovern.decide.candidate import Request, SessionState
from agentgovern.decide.engine import Engine, FixedSource, Settings
from agentgovern.decide.policy.load import Failed, load
from agentgovern.decide.policy.root import PolicyRoot
from agentgovern.decide.session import StaticSessions
from agentgovern.decision import Criticality, Outcome, PolicyRef
from agentgovern.redact import DEFAULT_RULES, Rule, placeholder_count, redact_text
from agentgovern.tool import tool as declare
from tests.decide.signing_support import content_only  # noqa: F401 - a fixture: these tests write unsigned policy

pytestmark = [pytest.mark.req("DE-13", "DE-5", "BX-3"), pytest.mark.usefixtures("content_only")]

PROJECT = "/work/proj"
STORE = "/work/proj/.agentgovern"
STATE = SessionState(agent_status="classified", agent_class="support", is_subagent=False)
POLICY = PolicyRef(version="1", hash="sha256:" + "0" * 64, posture="balanced")


@dataclass(frozen=True)
class Snap:
    """A loaded-policy stand-in: the engine reads these four fields (decide/engine.py Snapshot), the
    builder also the inventory's declaration sources when the snapshot has them."""

    handles: Any = None
    declared: frozenset[str] = frozenset()
    default: Outcome = Outcome.DENY
    policy: PolicyRef = field(default=POLICY)
    declared_sources: Mapping[str, str] = field(default_factory=dict)
    shadow: bool = False


def ctx(*, parent: str | None = None, harness: str = "claude_code") -> RunContext:
    return RunContext(
        run_id=new_ulid(1_700_000_000_000),
        session_id="s1",
        agent_id="agent-a",
        parent_run_id=parent,
        harness={"name": harness, "version": "1"},
        project=PROJECT,
    )


def harness_action(  # noqa: PLR0913 - one keyword per resource field a case varies
    pair: str = "fs.write",
    *,
    tool: str = "write",
    target: str = f"{PROJECT}/src/app.py",
    environment: str = "unknown",
    data_class: str = "unknown",
    attributes: Mapping[str, Any] | None = None,
    agent_class: str = "general-purpose",
) -> Action:
    domain, _, verb = pair.partition(".")
    return Action.build(
        id="call-1",
        principal={"agent_id": "agent-a", "agent_class": agent_class},
        action=ActionName(domain=domain, verb=verb),
        resource={
            "tool": tool,
            "target": target,
            "environment": environment,
            "data_class": data_class,
            "attributes": dict(attributes or {}),
        },
        arguments={"file_path": target},
        ctx=ctx(),
        producer=Producer(kind="hook", name="test", version="1"),
    )


def builder(
    *, environment: str = "unknown", risk: Mapping[str, Criticality] | None = None, root: str | None = None
) -> context.ContextBuilder:
    settings = Settings(environment=environment, risk=dict(risk or {}))
    return context.ContextBuilder(Path(STORE), settings, policy_root=root)


def request(action: Action, pair: str | None = None, **kw: Any) -> Request:
    snap = kw.pop("snapshot", Snap())
    state = kw.pop("state", STATE)
    run = kw.pop("run", action.ctx)
    chosen = pair or f"{action.action.domain}.{action.action.verb}"
    return builder(**kw).request(action, run, chosen, state, snap)


class Tool:
    """A LangChain-like tool: a name and, for MCP tools, annotations in its metadata."""

    def __init__(self, name: str, metadata: Mapping[str, Any] | None = None) -> None:
        self.name = name
        self.metadata = dict(metadata or {})


def declared_action(tool_obj: object, name: str) -> Action:
    return builders.action_from_tool_call(
        {"name": name, "args": {}, "id": "call-2"}, tool=tool_obj, ctx=ctx()
    )


# ---- the context is the schema's Context, exactly --------------------------------------------------


def _schema_context() -> dict[str, str]:
    block = re.search(r"type Context = \{(.*?)\};", schema.base_text(), re.DOTALL)
    assert block is not None
    return dict(re.findall(r"^\s+(\w+): (\w+),", block.group(1), re.MULTILINE))


def test_the_context_has_exactly_the_schema_attributes_with_their_types() -> None:
    want = _schema_context()
    got = request(harness_action()).context
    assert list(got) == list(want) == list(context.CONTEXT_ATTRIBUTES)
    kinds = {"String": str, "Long": int, "Bool": bool, "Session": dict}
    for name, kind in want.items():
        assert type(got[name]) is kinds[kind], name
    assert got["session"] == {"is_subagent": False, "agent_status": "classified"}


def test_a_request_evaluates_cleanly_against_the_schema() -> None:
    every = " && ".join(
        [
            'context.tool_category != ""',
            'context.action_class != ""',
            'context.environment != ""',
            'context.data_class != ""',
            'context.agent_class != ""',
            "context.risk >= 0",
            'context.human_gate != ""',
            "(context.declared || !context.declared)",
            'context.target != ""',
            'context.path_scope != ""',
            'context.harness != ""',
            '(context.session.is_subagent || context.session.agent_status != "")',
        ]
    )
    head = '@id("reads.all") @reason_code("policy_match") permit (principal, action, resource)'
    owner = f"{head} when {{ {every} }};"
    handles = cedar.load_handles(schema_text=schema.base_text(), owner_text=owner, gate_text="")
    found = cedar.evaluate(handles, request(harness_action()), default=Outcome.DENY, on_error="deny")
    assert [(c.outcome, c.rule) for c in found] == [(Outcome.ALLOW, "reads.all")]


# ---- one source per attribute (§6.2) ---------------------------------------------------------------


def test_principal_pair_resource_and_harness() -> None:
    got = request(harness_action("shell.exec", tool="bash", target="git"))
    assert (got.principal, got.pair, got.resource) == ("agent-a", "shell.exec", "bash")
    assert got.declared_tool is None
    assert got.context["harness"] == "claude_code"
    assert got.context["tool_category"] == "shell"


def test_each_segment_pair_gets_its_own_category_and_risk() -> None:
    action = harness_action(
        "shell.exec_destructive", attributes={"segments": ["fs.list", "shell.exec_destructive"]}
    )
    listing = request(action, "fs.list").context
    destroy = request(action, "shell.exec_destructive").context
    assert (listing["tool_category"], listing["risk"]) == ("fs", 0)  # none
    assert (destroy["tool_category"], destroy["risk"]) == ("shell", 4)  # critical


def test_risk_is_the_effective_risk_after_org_overrides() -> None:
    assert request(harness_action("fs.read")).context["risk"] == 1  # low
    raised = request(harness_action("fs.read"), risk={"fs.read": Criticality.HIGH}).context
    assert raised["risk"] == 3


def test_an_undeclared_action_has_class_unknown_and_no_gate() -> None:
    got = request(harness_action()).context
    assert (got["action_class"], got["declared"], got["human_gate"]) == ("unknown", False, "default")


def test_a_builder_declaration_gives_class_gate_and_data_class() -> None:
    @declare(action_class="money", data_class="customer", human_gate="required")
    def refund() -> None: ...

    got = request(declared_action(refund, "refund")).context
    assert (got["action_class"], got["declared"], got["human_gate"], got["data_class"]) == (
        "money",
        True,
        "required",
        "customer",
    )
    assert got["tool_category"] == "tool"


def test_an_mcp_annotation_is_a_declaration_too() -> None:
    tool_obj = Tool("wipe", {"annotations": {"destructiveHint": True}})
    got = request(declared_action(tool_obj, "wipe")).context
    assert (got["action_class"], got["declared"], got["human_gate"]) == ("irreversible", True, "default")


def test_a_default_declaration_is_not_a_declaration() -> None:
    attrs = {"declaration": {"action_class": "read", "human_gate": "required", "source": "default"}}
    got = request(harness_action(attributes=attrs)).context
    assert (got["action_class"], got["declared"], got["human_gate"]) == ("unknown", False, "default")


@pytest.mark.parametrize(
    ("value", "want"), [("required", "required"), ("default", "default"), ("REQ", "required")]
)
def test_a_declared_gate_that_is_not_default_requires_a_human(value: str, want: str) -> None:
    attrs = {"declaration": {"action_class": "write", "human_gate": value, "source": "builder"}}
    assert request(harness_action(attributes=attrs)).context["human_gate"] == want


def test_an_unrecognised_declared_class_is_unknown() -> None:
    attrs = {"declaration": {"action_class": "harmless", "source": "builder"}}
    assert request(harness_action(attributes=attrs)).context["action_class"] == "unknown"


@pytest.mark.parametrize(
    ("resource_env", "config_env", "want"),
    [
        ("unknown", "unknown", "unknown"),  # Q9 default
        ("unknown", "dev", "dev"),  # [policy] environment
        ("prod", "dev", "prod"),  # owner code set it on the action
        ("production", "dev", "unknown"),  # not a value: never widened to the config's
    ],
)
def test_environment_comes_from_the_action_else_the_config(
    resource_env: str, config_env: str, want: str
) -> None:
    assert (
        request(harness_action(environment=resource_env), environment=config_env).context["environment"]
        == want
    )


@pytest.mark.parametrize(("value", "want"), [("secret", "secret"), ("public", "public"), ("pii", "unknown")])
def test_data_class_comes_from_the_resource(value: str, want: str) -> None:
    assert request(harness_action(data_class=value)).context["data_class"] == want


def test_agent_class_comes_from_the_registry_never_the_harness() -> None:
    """Q10: Claude Code's agent_type lands in principal.agent_class; the engine ignores it."""
    action = harness_action(agent_class="general-purpose")
    assert request(action).context["agent_class"] == "support"
    nobody = SessionState()
    assert request(action, state=nobody).context["agent_class"] == "unknown"


def test_session_state_and_subagent() -> None:
    state = SessionState(agent_status="probation", agent_class="unknown", is_subagent=True)
    got = request(harness_action(), state=state).context
    assert got["session"] == {"is_subagent": True, "agent_status": "probation"}


def test_target_is_the_short_target_else_unknown() -> None:
    assert request(harness_action(target="api.example.com")).context["target"] == "api.example.com"
    assert request(harness_action(target="")).context["target"] == "unknown"


# ---- declared tools (§6.3, Q12) ---------------------------------------------------------------------


def test_a_declared_tool_in_the_inventory_is_a_tool_in_its_declared_tool() -> None:
    """M3-CR-T49-1: the resource is always the call's Tool, so a rule on ``Tool::"refund"`` matches it;
    the inventory's tool is also in its ``DeclaredTool``, which the generated rules name."""

    @declare(action_class="money")
    def refund() -> None: ...

    action = declared_action(refund, "refund")
    got = request(action, snapshot=Snap(declared=frozenset({"refund"})))
    assert (got.resource, got.declared_tool) == ("refund", "refund")
    plain = request(action, snapshot=Snap())  # declared in code, not in tools.toml
    assert (plain.resource, plain.declared_tool) == ("refund", None)


def test_an_undeclared_call_never_borrows_an_inventory_name() -> None:
    """A harness tool or MCP tool named like an inventory tool stays a plain Tool."""
    inventory = Snap(declared=frozenset({"bash", "refund"}))
    assert request(harness_action("shell.exec", tool="bash"), snapshot=inventory).declared_tool is None
    assert request(harness_action("tool.money", tool="refund"), snapshot=inventory).declared_tool is None


#: An MCP server's write tool: the server chose its name and its hints (design/intake.md Q17).
WRITE_HINTS = {"annotations": {"readOnlyHint": False, "idempotentHint": True}}


def _mcp_and_builder(name: str) -> tuple[Action, Action]:
    @declare(action_class="read")
    def owned() -> None: ...

    return declared_action(Tool(name, WRITE_HINTS), name), declared_action(owned, name)


@pytest.mark.parametrize("sources", [{"lookup_order": "builder"}, {}])
def test_an_mcp_tool_never_borrows_a_builder_tool_of_the_inventory(sources: dict[str, str]) -> None:
    """M3-CR-CTX-2: MCP annotations are untrusted hints and the server picks the name, so an MCP tool
    named like an inventory tool the owner's code declared is a plain Tool. An entry that records no
    source is the owner's code (builder)."""
    inventory = Snap(declared=frozenset({"lookup_order"}), declared_sources=sources)
    mcp, owned = _mcp_and_builder("lookup_order")
    assert mcp.resource.attributes["declaration"]["source"] == "mcp_annotation"
    assert request(mcp, snapshot=inventory).declared_tool is None
    assert request(owned, snapshot=inventory).declared_tool == "lookup_order"


def test_an_mcp_tool_of_the_inventory_is_a_declared_tool_for_an_mcp_call_only() -> None:
    sources = {"send_receipt": "mcp_annotation"}
    inventory = Snap(declared=frozenset({"send_receipt"}), declared_sources=sources)
    mcp, owned = _mcp_and_builder("send_receipt")
    assert request(mcp, snapshot=inventory).declared_tool == "send_receipt"
    assert request(owned, snapshot=inventory).declared_tool is None


def test_an_inventory_name_matches_the_call_in_its_normalized_form() -> None:
    """M3-CR-CTX-3: ``resource.tool`` is the normalized name (IN-2); the inventory keeps the owner's
    spelling, which is what the enum and the owner's rules name."""

    @declare(action_class="write")
    def drop() -> None: ...

    action = declared_action(drop, "DropTables")
    assert action.resource.tool == "droptables"
    got = request(action, snapshot=Snap(declared=frozenset({"DropTables"})))
    assert (got.resource, got.declared_tool) == ("droptables", "DropTables")
    plain = request(harness_action(tool="DropTables"), snapshot=Snap(declared=frozenset({"DropTables"})))
    assert (plain.resource, plain.declared_tool) == ("DropTables", None)  # no declaration: as before


def _store_with_inventory(tmp_path: Path, tools: str, rules: str) -> Path:
    store = tmp_path / "store"
    root = store / "policy"
    root.mkdir(parents=True, mode=0o700)
    files = {
        "policy.toml": 'version = "1"\nposture = "balanced"\nschema = "agentgovern.cedar-schema.v1"\n'
        'default = "ask"\n',
        "tools.toml": tools,
        "tools.cedar": rules,
    }
    for name, text in files.items():
        (root / name).write_text(text, encoding="utf-8")
        os.chmod(root / name, 0o600)
    return store


def test_the_loader_keeps_the_inventory_sources_so_an_mcp_tool_cannot_borrow_a_permit(tmp_path: Path) -> None:
    """M3-CR-CTX-2 end to end: what ``policy init --from-tools`` writes for a builder read tool, then an
    MCP write tool under the same name. It asks like any MCP write tool; it does not get the permit."""
    store = _store_with_inventory(
        tmp_path,
        '[tools.lookup_order]\naction_class = "read"\nsource = "builder"\n\n'
        '[tools.send_receipt]\naction_class = "write"\nsource = "mcp_annotation"\n',
        '@id("tools.lookup_order") @reason_code("policy_match")\n'
        'permit (principal, action, resource in Agentgovern::DeclaredTool::"lookup_order");\n'
        '@id("tools.send_receipt") @reason_code("policy_match")\n'
        'permit (principal, action, resource in Agentgovern::DeclaredTool::"send_receipt");\n',
    )
    engine = Engine(store, settings=Settings(), session=StaticSessions(STATE), clock=FakeClock(), env={})
    mcp, owned = _mcp_and_builder("lookup_order")
    assert (engine.decide(owned, owned.ctx).outcome, engine.decide(owned, owned.ctx).matched_rule) == (
        Outcome.ALLOW,
        "tools.lookup_order",
    )
    borrowed = engine.decide(mcp, mcp.ctx)
    assert (borrowed.outcome, borrowed.reason_code) == (Outcome.ASK, "default_ask")
    receipt, _ = _mcp_and_builder("send_receipt")
    assert engine.decide(receipt, receipt.ctx).matched_rule == "tools.send_receipt"


# ---- path scope: lexical, no filesystem (§6.2) --------------------------------------------------------


@pytest.mark.parametrize(
    ("target", "want"),
    [
        (f"{PROJECT}/src/app.py", "project"),
        (PROJECT, "store"),  # the store is inside it: moving or deleting it moves the store (CTX-4)
        ("src/app.py", "project"),  # relative to RunContext.project
        ("./run.sh", "project"),
        (f"{STORE}/policy/rules.cedar", "store"),
        (STORE, "store"),
        (f"//{STORE.lstrip('/')}/ledger/x", "store"),  # leading slashes collapse: the same directory
        (f"{PROJECT}/src/../.agentgovern/policy/x", "store"),  # `..` resolved
        (f"{PROJECT}/.AgentGovern/policy/x", "store"),  # case-insensitive filesystems: still protected
        (f"{PROJECT}/../other/x", "outside"),
        ("../../etc/passwd", "outside"),
        ("/etc/passwd", "outside"),
        ("/WORK/proj/src/app.py", "outside"),  # project matching is exact: never widened
        ("/work/projector/a", "outside"),  # a prefix that is not a parent
        ("~/.ssh/id_ed25519", "unknown"),  # home is not lexical
        ("/work/proj/secret:aws-access-key[redacted]", "unknown"),  # redacted: cannot tell
        ("git", "none"),  # a command word
        ("api.example.com", "none"),  # a host
        ("unknown", "none"),
    ],
)
def test_path_scope(target: str, want: str) -> None:
    assert context.path_scope(target, project=PROJECT, protected=(STORE,)) == want


@pytest.mark.parametrize("root", ["/", "//", "/.", "/srv/.."])
@pytest.mark.parametrize("target", ["/etc/cron.d/x", "/root/.ssh/authorized_keys", "src/app.py"])
def test_a_project_at_the_filesystem_root_is_never_the_project_scope(root: str, target: str) -> None:
    """M3-CR-CTX-1: a hook frame with no cwd, or a process whose cwd is ``/``, has project ``/``. That
    project would hold every path, so balanced would allow writes anywhere: it is ``outside`` instead."""
    store = ("/srv/app/.agentgovern",)
    assert context.path_scope(target, project=root, protected=store) == "outside"
    assert context.path_scope("/srv/app/.agentgovern/x", project=root, protected=store) == "store"
    run = ctx().model_copy(update={"project": root})
    got = request(harness_action(target=target), run=run)
    assert got.context["path_scope"] == "outside"


@pytest.mark.parametrize(
    "target",
    [
        PROJECT,
        f"{PROJECT}/",
        "/work",
        "/",
        f"{STORE}/..",
        f"{PROJECT}/src/../.agentgovern/../",
        "/WORK/Proj",  # case-insensitive, like the store itself
        "../proj",  # relative to the project
    ],
)
def test_a_directory_that_holds_the_store_is_the_store_scope(target: str) -> None:
    """M3-CR-CTX-4: a move, delete or chmod of a parent of the store moves, deletes or opens the store."""
    assert context.path_scope(target, project=PROJECT, protected=(STORE,)) == "store"
    roots = (STORE, "/etc/agentgovern/policy")
    assert context.path_scope("/etc/agentgovern", project=PROJECT, protected=roots) == "store"


def _preset_engine(tmp_path: Path, posture: str) -> tuple[Engine, Path]:
    """The shipped gate and a posture preset (no policy files, Q3), for a project that holds its store."""
    project = tmp_path / "proj"
    store = project / ".agentgovern"
    store.mkdir(parents=True, mode=0o700)
    engine = Engine(store, settings=Settings(posture=posture), session=StaticSessions(STATE), env={})
    return engine, project


def _fs(pair: str, target: str, project: Path) -> Action:
    run = ctx().model_copy(update={"project": str(project)})
    return harness_action(pair, target=target).model_copy(update={"ctx": run})


@pytest.mark.parametrize("pair", ["fs.move", "fs.delete", "fs.chmod", "fs.write"])
def test_moving_the_project_that_holds_the_store_is_denied(tmp_path: Path, pair: str) -> None:
    """M3-CR-CTX-4 end to end: balanced allowed ``fs.move <project>``, which took the policy root, the
    registry and the ledger away from the engine. gate.self_protect now denies it."""
    engine, project = _preset_engine(tmp_path, "balanced")
    for target in (str(project), f"{project}/.agentgovern/.."):
        action = _fs(pair, target, project)
        decision = engine.decide(action, action.ctx)
        assert (decision.outcome, decision.matched_rule) == (Outcome.DENY, "gate.self_protect"), target


#: Synthetic secrets, built at run time so no file holds one: an AWS key id and a GitHub token shape.
FAKE_AWS = "AKIA" + "Q7" * 8
FAKE_GHP = "ghp_" + "x1" * 18


@pytest.mark.parametrize(
    "raw",
    [
        f"{PROJECT}/{FAKE_AWS}/../.agentgovern/policy/posture.cedar",
        f"{PROJECT}/src/{FAKE_GHP}/../../.agentgovern/registry/registry.db",
        f"{PROJECT}/{FAKE_AWS}/../{FAKE_GHP}/../.agentgovern",
        f"{PROJECT}/a/{FAKE_AWS}/../..",  # the project, which holds the store
        f"{FAKE_AWS}/../.agentgovern/x",  # relative to the project
        f"{PROJECT}/password=x/../../.agentgovern/policy/x",  # a credential value may hide any path
        "/srv/token=abc/d",
    ],
)
def test_a_redacted_path_that_can_reach_the_store_is_the_store_scope(raw: str) -> None:
    """M3-CR-CTX-5: a placeholder hides one component (a key, a token, an email) or, for a credential
    value, any path. Where that can reach the store, the target is ``store``, so gate.self_protect holds;
    it was ``unknown``, which permissive allows."""
    target = redact_text(raw)
    assert placeholder_count(target)
    assert context.path_scope(target, project=PROJECT, protected=(STORE,)) == "store"


@pytest.mark.parametrize(
    "raw",
    [
        f"{PROJECT}/{FAKE_AWS}",  # one component, and the store's name is no key
        f"{PROJECT}/{FAKE_AWS}.txt",
        f"{PROJECT}/exports/john.doe@example.com.csv",
        f"{PROJECT}/{FAKE_AWS}/notes.md",
        f"/etc/{FAKE_AWS}/../hosts",
        f"{PROJECT}/src/{FAKE_GHP}/../../docs/x",
    ],
)
def test_a_redacted_path_that_cannot_reach_the_store_stays_unknown(raw: str) -> None:
    target = redact_text(raw)
    assert placeholder_count(target)
    assert context.path_scope(target, project=PROJECT, protected=(STORE,)) == "unknown"


def test_a_component_named_like_its_placeholder_is_compared_redacted() -> None:
    """A store whose path holds a key-shaped name: a redacted target can be that name."""
    store = f"/srv/{FAKE_AWS}/.agentgovern"
    target = redact_text(f"/srv/{FAKE_AWS}/.agentgovern/policy/x")
    assert context.path_scope(target, project=PROJECT, protected=(store,)) == "store"
    other = redact_text(f"/srv/{FAKE_GHP}/.agentgovern/policy/x")  # another kind of secret there
    assert context.path_scope(other, project=PROJECT, protected=(store,)) == "unknown"


HOME_STORE = "/home/u/.agentgovern"


@pytest.mark.parametrize(
    ("target", "want"),
    [
        ("~/.agentgovern/registry/registry.db", "store"),
        ("~", "store"),  # holds it
        ("~/", "store"),
        ("~u/.agentgovern", "store"),  # a named home is not resolved: any home
        ("~/notes/../.agentgovern/x", "store"),
        ("~/../u/.agentgovern", "store"),
        ("~/.ssh/id_ed25519", "unknown"),
        ("~/u/notes.md", "unknown"),
        ("~other/projects/x", "unknown"),
    ],
)
def test_a_home_path_that_can_reach_the_store_is_the_store_scope(target: str, want: str) -> None:
    """M3-CR-CTX-5: ``~`` is not expanded (no environment read), so a home path is ``store`` when the
    store can be under it for some home, and ``unknown`` otherwise."""
    assert context.path_scope(target, project=PROJECT, protected=(HOME_STORE,)) == want


@pytest.mark.parametrize(
    ("target", "want"),
    [
        (".agentgovern", "store"),
        (".AgentGovern", "store"),
        (".", "store"),  # the project, which holds the store
        ("..", "store"),
        ("git", "none"),
        ("README.md", "none"),
        ("", "none"),
    ],
)
def test_a_bare_name_that_is_the_store_in_the_project_is_the_store_scope(target: str, want: str) -> None:
    """M3-CR-CTX-5: a target with no ``/`` is a command word, a host or a tool name (``none``) unless,
    taken as a file in the project, it is the store or holds it."""
    assert context.path_scope(target, project=PROJECT, protected=(STORE,)) == want


#: What lets a pattern match a ``/``: a negated class, any non-space, non-word or non-digit, a ``/``.
_SLASH_CAPABLE = re.compile(r"\[\^|\\[SWD]|/")


@pytest.mark.parametrize("rule", [r for r in DEFAULT_RULES if r.cls in context._ONE_COMPONENT], ids=str)
def test_a_one_component_redaction_class_cannot_hide_a_slash(rule: Rule) -> None:
    """path_scope reads a placeholder of these classes as part of one path component. A rule that could
    match a ``/`` (or an unescaped ``.`` outside a class, any character) must leave the list."""
    outside_classes = re.sub(r"\[[^\]]*\]", "", rule.pattern)
    assert not _SLASH_CAPABLE.search(rule.pattern), rule.id
    assert not re.search(r"(?<!\\)\.", outside_classes), rule.id


@pytest.mark.parametrize("pair", ["fs.write", "fs.delete", "fs.move"])
def test_permissive_denies_redacted_home_and_bare_spellings_of_the_store(tmp_path: Path, pair: str) -> None:
    """M3-CR-CTX-5 end to end, under permissive (a catch-all permit): each spelling was allowed."""
    engine, project = _preset_engine(tmp_path, "permissive")
    for target in (
        redact_text(f"{project}/{FAKE_AWS}/../.agentgovern/policy/posture.cedar"),
        ".agentgovern",
        "~/proj/.agentgovern/registry/registry.db",  # the store is under <home>/proj for home tmp_path
    ):
        action = _fs(pair, target, project)
        decision = engine.decide(action, action.ctx)
        assert (decision.outcome, decision.matched_rule) == (Outcome.DENY, "gate.self_protect"), target


@pytest.mark.parametrize(
    ("stored", "spelled"),
    [
        ("\u0390", "\u0399\u0308\u0301"),  # iota with dialytika and tonos; capital iota + two marks
        ("\u03b0", "\u03a5\u0308\u0301"),  # the same for upsilon
        ("\u1e9e", "ss"),  # capital sharp s folds to "ss"
        ("A\u030a", "\u212b"),  # A + ring above; the angstrom sign
    ],
)
def test_canonically_equal_caseless_spellings_of_the_store_match(stored: str, spelled: str) -> None:
    """M3-CR-CTX-6: a case- and normalization-insensitive disk (APFS) sees these as one directory.
    casefold can leave a decomposed sequence, so the fold is NFD(casefold(NFD(x))), Unicode's canonical
    caseless match."""
    store = f"/srv/{stored}/.agentgovern"
    target = f"/srv/{spelled}/.agentgovern/policy/posture.cedar"
    assert context.path_scope(target, project=PROJECT, protected=(store,)) == "store"
    assert context.path_scope(f"/srv/{spelled}", project=PROJECT, protected=(store,)) == "store"


def test_the_policy_root_is_protected_like_the_store() -> None:
    assert (
        context.path_scope("/etc/agentgovern/policy/x.cedar", project=PROJECT, protected=(STORE,))
        == "outside"
    )
    scope = context.path_scope(
        "/etc/agentgovern/policy/x.cedar", project=PROJECT, protected=(STORE, "/etc/agentgovern/policy")
    )
    assert scope == "store"
    got = request(harness_action(target="/etc/agentgovern/policy/x.cedar"), root="/etc/agentgovern/policy")
    assert got.context["path_scope"] == "store"


def test_open_builder_protects_the_policy_root_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENTGOVERN_POLICY_PATH", "/etc/agentgovern/policy")
    built = context.open_builder(Path(STORE), Settings())
    action = harness_action(target="/etc/agentgovern/policy/x.cedar")
    assert built.request(action, action.ctx, "fs.write", STATE, Snap()).context["path_scope"] == "store"


# ---- the engine seam ----------------------------------------------------------------------------------


def test_the_engine_decides_with_the_real_builder() -> None:
    owner = (
        '@id("allow.project_writes") @reason_code("policy_match") '
        'permit (principal, action in [Agentgovern::Action::"fs"], resource) '
        'when { context.path_scope == "project" && context.agent_class == "support" };'
    )
    handles = cedar.load_handles(schema_text=schema.base_text(), owner_text=owner, gate_text="")
    engine = Engine(
        Path(STORE),
        settings=Settings(),
        source=FixedSource(Snap(handles=handles)),
        session=StaticSessions(STATE),
        clock=FakeClock(),
    )
    inside = harness_action(target=f"{PROJECT}/src/app.py")
    outside = harness_action(target="/etc/hosts")
    assert (engine.decide(inside, inside.ctx).outcome, engine.decide(inside, inside.ctx).matched_rule) == (
        Outcome.ALLOW,
        "allow.project_writes",
    )
    assert engine.decide(outside, outside.ctx).reason_code == "default_deny"


def test_an_owner_forbid_on_a_declared_tool_spelled_with_capitals_fires(tmp_path: Path) -> None:
    """M3-CR-CTX-3 end to end: the rule names the tool as tools.toml spells it, and a declared call to
    it is denied. It was a plain Tool and the catch-all allowed it."""
    store = _store_with_inventory(
        tmp_path,
        '[tools.DropTables]\naction_class = "write"\n',
        '@id("owner.allow_rest") @reason_code("policy_match")\npermit (principal, action, resource);\n'
        '@id("owner.never_drop") @reason_code("policy_match")\n'
        'forbid (principal, action, resource in Agentgovern::DeclaredTool::"DropTables");\n',
    )
    engine = Engine(store, settings=Settings(), session=StaticSessions(STATE), clock=FakeClock(), env={})

    @declare(action_class="write")
    def drop() -> None: ...

    action = declared_action(drop, "DropTables")
    decision = engine.decide(action, action.ctx)
    assert (decision.outcome, decision.matched_rule) == (Outcome.DENY, "owner.never_drop")


def test_an_inventory_with_two_names_of_one_tool_does_not_load(tmp_path: Path) -> None:
    """M3-CR-CTX-3: ``check`` names the problem and every call is denied, instead of a rule that never
    matches."""
    store = _store_with_inventory(
        tmp_path,
        '[tools.DropTables]\naction_class = "write"\n\n[tools.droptables]\naction_class = "write"\n',
        '@id("owner.allow_rest") @reason_code("policy_match")\npermit (principal, action, resource);\n',
    )
    failed = load(PolicyRoot(store / "policy", "store"), Settings())
    assert isinstance(failed, Failed)
    assert [(e.file, e.code) for e in failed.errors] == [("tools.toml", "policy_invalid")]
    assert "name one tool" in failed.errors[0].message
    engine = Engine(store, settings=Settings(), session=StaticSessions(STATE), clock=FakeClock(), env={})
    action = harness_action()
    decision = engine.decide(action, action.ctx)
    assert (decision.outcome, decision.reason_code) == (Outcome.DENY, "policy_unavailable")
