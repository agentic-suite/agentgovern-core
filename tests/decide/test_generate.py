"""``agentgovern policy init --from-tools`` (design/decide.md §14, §25 "3.22"; BX-3, Q12, Q20, Q28, D-84).

Acceptance (WBS 3.22): the command writes the inventory of the declared tools and their classes
(``tools.toml``, which the loader composes into the schema), a rule with a reason code for every
declared tool, and shadow mode on; the policy loads and ``check`` is clean; a re-run after adding a tool
adds only that tool's entry and rule, shows the diff of added and reclassified tools without changing
an existing rule, and names every tool still ``unknown``.
"""

from __future__ import annotations

import json
import os
import re
import sys
import textwrap
from collections.abc import Iterator
from pathlib import Path

import pytest

from agentgovern import builders, layout
from agentgovern.cli import main
from agentgovern.config import parse_toml
from agentgovern.decide import generate, posture
from agentgovern.decide.engine import Engine, Settings
from agentgovern.decide.generate import Entry, rule_id, rule_text
from agentgovern.decide.policy.annotations import ID_PATTERN, REASON_CODES
from agentgovern.decide.policy.check import run_check
from agentgovern.decide.policy.load import Snapshot, load
from agentgovern.decide.policy.manifest import POSTURES
from agentgovern.decide.policy.root import POLICY_PATH_ENV, PolicyRoot
from agentgovern.decide.policy.tools import declared_tools
from agentgovern.decision import Decision, Outcome
from agentgovern.errors import AgentgovernError, ExitCode, reason
from agentgovern.tool import DeclarationRefused, declaration_of, govern_tools

pytestmark = pytest.mark.req("BX-3")

TOOLS_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "decide" / "tools"
SHOP = "shop_tools"
SETTINGS = Settings()
MANIFEST = """\
version = "1"
posture = "balanced"
schema = "agentgovern.cedar-schema.v1"
default = "ask"
shadow = true
"""
DECLARED = ("close_account", "drop_customer_table", "lookup_order", "refund", "send_receipt")


@pytest.fixture
def shop(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """The fixture tool module's directory as the working directory; the module is imported fresh."""
    monkeypatch.chdir(TOOLS_DIR)
    monkeypatch.delitem(sys.modules, SHOP, raising=False)
    yield TOOLS_DIR
    sys.modules.pop(SHOP, None)


def _tools(name: str = "TOOLS") -> tuple[Entry, ...]:
    return generate.inventory(generate.resolve_tools(f"{SHOP}:{name}", TOOLS_DIR))


def _root(tmp_path: Path, *, manifest: str | None = MANIFEST) -> PolicyRoot:
    root = tmp_path / "policy"
    root.mkdir()
    if manifest is not None:
        (root / "policy.toml").write_text(manifest, encoding="utf-8")
    return PolicyRoot(root, "env")


def _run(root: PolicyRoot, entries: tuple[Entry, ...]) -> generate.Plan:
    plan = generate.plan(root, entries, settings=SETTINGS, posture="balanced", source=f"{SHOP}:TOOLS")
    generate.apply(plan)
    return plan


def _read(root: PolicyRoot, name: str) -> str:
    return (root.path / name).read_text(encoding="utf-8")


def _kinds(plan: generate.Plan) -> dict[str, str]:
    return {line.tool: line.kind for line in plan.lines if line.tool}


# ---- reading <module:object> ----------------------------------------------------------------------


def test_a_list_and_a_factory_give_the_same_tools(shop: Path) -> None:
    listed = generate.resolve_tools(f"{SHOP}:TOOLS", shop)
    made = generate.resolve_tools(f"{SHOP}:make_tools", shop)
    assert [generate.tool_name(t) for t in listed] == [generate.tool_name(t) for t in made]
    assert [generate.tool_name(t) for t in listed] == [
        "refund",
        "lookup_order",
        "close_account",
        "drop_customer_table",
        "summarize",
        "send_receipt",
    ]


def test_the_working_directory_is_on_the_path_only_while_importing(shop: Path) -> None:
    before = list(sys.path)
    generate.resolve_tools(f"{SHOP}:TOOLS", shop)
    assert sys.path == before


def _module(tmp_path: Path, name: str, source: str) -> str:
    (tmp_path / f"{name}.py").write_text(textwrap.dedent(source), encoding="utf-8")
    return name


@pytest.mark.parametrize(
    ("spec", "source", "what"),
    [
        ("no_colon", None, "--from-tools needs module:object, not 'no_colon'"),
        ("bad-name:TOOLS", None, "--from-tools needs module:object, not 'bad-name:TOOLS'"),
        (
            "gen_missing_mod:TOOLS",
            None,
            "The module gen_missing_mod could not be imported (ModuleNotFoundError",
        ),
        ("gen_syntax:TOOLS", "def broken(:\n", "The module gen_syntax could not be imported (SyntaxError"),
        ("gen_raises:TOOLS", "raise RuntimeError('boom')\n", "could not be imported (RuntimeError: boom)"),
        ("gen_exits:TOOLS", "raise SystemExit(3)\n", "could not be imported (SystemExit: 3)"),
        ("gen_noattr:TOOLS", "OTHER = []\n", "The module gen_noattr has no attribute TOOLS"),
        (
            "gen_factory:make",
            "def make():\n    raise ValueError('no tools today')\n",
            "Calling gen_factory:make() failed (ValueError: no tools today)",
        ),
        ("gen_int:TOOLS", "TOOLS = 42\n", "gen_int:TOOLS is int, not a list of tools or a callable"),
        ("gen_str:TOOLS", "TOOLS = 'refund'\n", "gen_str:TOOLS is str, not a list of tools or a callable"),
        ("gen_bad_factory:make", "def make():\n    return 7\n", "gen_bad_factory:make() returned int"),
        ("gen_unnamed:TOOLS", "TOOLS = [object()]\n", "Tool 1 in gen_unnamed:TOOLS has no name"),
        (
            "gen_twice:TOOLS",
            "def a(): ...\ndef b(): ...\nb.__name__ = 'a'\nTOOLS = [a, b]\n",
            "Two tools in gen_twice:TOOLS are named 'a'",
        ),
        (
            "gen_lazy:TOOLS",
            "def __getattr__(name):\n    raise RuntimeError('lazy')\n",
            "Reading gen_lazy:TOOLS failed (RuntimeError: lazy)",
        ),
        (
            "gen_surrogate:TOOLS",
            "def a(): ...\na.__name__ = '\\ud800'\nTOOLS = [a]\n",
            "Tool 1 in gen_surrogate:TOOLS has a name that is not valid text",
        ),
        (
            "gen_same_id:TOOLS",  # "X" gets tools.x-<8 hex of its digest>, which "x-<those hex>" is plainly
            "def a(): ...\ndef b(): ...\na.__name__ = 'X'\nb.__name__ = 'x-4b68ab38'\nTOOLS = [a, b]\n",
            "The tools 'X' and 'x-4b68ab38' in gen_same_id:TOOLS would get the same rule id tools.x-4b68ab38",
        ),
        (
            "gen_bad_tool:TOOLS",
            "class T:\n    name = 't'\n    def __getattr__(self, key):\n        raise RuntimeError('no')\n"
            "TOOLS = [T()]\n",
            "The declaration of tool 't' could not be read (RuntimeError: no)",
        ),
    ],
)
def test_a_tool_list_that_cannot_be_read_is_tools_unresolved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, spec: str, source: str | None, what: str
) -> None:
    module = spec.partition(":")[0]
    if source is not None:
        _module(tmp_path, module, source)
    monkeypatch.delitem(sys.modules, module, raising=False)
    try:
        with pytest.raises(AgentgovernError) as caught:
            generate.inventory(generate.resolve_tools(spec, tmp_path), source=spec)
    finally:
        sys.modules.pop(module, None)
    err = caught.value
    assert (err.reason, err.code) == ("tools_unresolved", ExitCode.USAGE)
    assert what in err.message
    assert "Nothing was written." in err.message
    assert err.message.count(". ") >= 2  # three sentences (X-9)


# ---- the inventory -------------------------------------------------------------------------------


def test_each_tool_becomes_an_entry_with_its_declared_classes(shop: Path) -> None:
    entries = {e.name: e for e in _tools()}
    assert sorted(entries) == [*DECLARED[:3], "refund", "send_receipt", "summarize"]
    refund = entries["refund"]
    assert (refund.action_class, refund.data_class, refund.human_gate, refund.credential, refund.source) == (
        "money",
        "customer",
        "default",
        "ref:payments",
        "builder",
    )
    assert entries["drop_customer_table"].action == "db.drop"
    assert (entries["send_receipt"].action_class, entries["send_receipt"].source) == (
        "external_send",
        "mcp_annotation",
    )
    assert (entries["summarize"].action_class, entries["summarize"].declared) == ("unknown", False)
    module = sys.modules[SHOP]
    assert refund.digest == declaration_of(module.refund).digest


def test_the_inventory_is_exactly_what_the_loader_reads(shop: Path) -> None:
    text = generate.inventory_text(_tools())
    assert declared_tools(text.encode()) == frozenset(DECLARED)
    parsed = parse_toml(text)["tools"]
    assert parsed["summarize"]["action_class"] == "unknown"  # listed, not declared (§14)
    assert parsed["refund"] == {
        "action_class": "money",
        "data_class": "customer",
        "human_gate": "default",
        "credential": "ref:payments",
        "source": "builder",
        "digest": parsed["refund"]["digest"],
    }
    assert "action" not in parsed["refund"]  # written only when the declaration names one
    assert parsed["drop_customer_table"]["action"] == "db.drop"


@pytest.mark.parametrize("name", ["refund", "Refund", "a.b", 'we"ird\\name', "line\nbreak", "x" * 80, "ünï"])
def test_any_tool_name_round_trips_through_the_inventory(name: str) -> None:
    entry = Entry(name=name, action_class="read", data_class="public", source="builder", digest="sha256:0")
    text = generate.inventory_text([entry])
    assert list(parse_toml(text)["tools"]) == [name]
    assert declared_tools(text.encode()) == frozenset({name})


# ---- rule ids and rules -------------------------------------------------------------------------


def test_a_rule_id_is_tools_dot_name_when_the_name_allows_it() -> None:
    assert rule_id("refund") == "tools.refund"
    assert rule_id("send-receipt_2.v1") == "tools.send-receipt_2.v1"


@pytest.mark.parametrize("name", ["Refund", "lookupOrder", "a b", "x" * 80, "ünï", "tool/1"])
def test_other_names_get_a_valid_stable_rule_id(name: str) -> None:
    rid = rule_id(name)
    assert re.fullmatch(ID_PATTERN, rid), rid
    assert rid.startswith("tools.")
    assert rid == rule_id(name)
    assert rid != rule_id(name + "x")


def test_names_that_differ_only_in_case_get_different_rule_ids() -> None:
    assert len({rule_id("refund"), rule_id("Refund"), rule_id("REFUND")}) == 3


def test_the_rule_is_the_one_in_the_design() -> None:
    assert rule_text("refund") == (
        '@id("tools.refund") @reason_code("policy_match")\n'
        'permit (principal, action, resource == Agentgovern::DeclaredTool::"refund");\n'
    )
    assert 'Agentgovern::DeclaredTool::"we\\"ird"' in rule_text('we"ird')


# ---- the first run ------------------------------------------------------------------------------


def test_the_first_run_writes_the_inventory_and_one_rule_per_declared_tool(
    shop: Path, tmp_path: Path
) -> None:
    root = _root(tmp_path)
    plan = _run(root, _tools())
    assert sorted(w.name for w in plan.writes) == ["tools.cedar", "tools.toml"]
    assert declared_tools(_read(root, "tools.toml").encode()) == frozenset(DECLARED)
    rules = _read(root, "tools.cedar")
    for name in DECLARED:
        assert rule_text(name) in rules
    assert "summarize" not in rules  # unknown tools get no rule, so the engine denies them
    assert _kinds(plan) == {
        "close_account": "added",
        "drop_customer_table": "added",
        "lookup_order": "added",
        "refund": "added",
        "send_receipt": "added",
        "summarize": "unknown",
    }
    assert (root.path / "tools.toml").stat().st_mode & 0o777 == 0o600
    assert (root.path / "tools.cedar").stat().st_mode & 0o777 == 0o600


def test_the_generated_policy_loads_and_check_is_clean(shop: Path, tmp_path: Path) -> None:
    root = _root(tmp_path)
    _run(root, _tools())
    snap = load(root, SETTINGS)
    assert isinstance(snap, Snapshot), getattr(snap, "errors", snap)
    assert snap.declared == frozenset(DECLARED)
    for name in DECLARED:
        rule = snap.rules[rule_id(name)]
        assert (rule.file, rule.meta.reason_code, rule.meta.effect) == (
            "tools.cedar",
            "policy_match",
            "permit",
        )
    report = run_check(root, SETTINGS, cwd=tmp_path)
    assert report.exit_code is ExitCode.OK, report.items
    assert all(i.level == "note" for i in report.items)  # the shadow note only (Q28)


def test_a_run_with_nothing_new_changes_nothing(shop: Path, tmp_path: Path) -> None:
    root = _root(tmp_path)
    _run(root, _tools())
    before = {p.name: p.read_bytes() for p in root.path.iterdir()}
    again = generate.plan(root, _tools(), settings=SETTINGS, posture="balanced", source=f"{SHOP}:TOOLS")
    assert again.writes == ()
    assert not again.pending
    assert _kinds(again) == {"summarize": "unknown"}  # still named on every run
    generate.apply(again)
    assert {p.name: p.read_bytes() for p in root.path.iterdir()} == before


# ---- re-runs ------------------------------------------------------------------------------------


def test_a_rerun_after_adding_a_tool_adds_only_that_tool(shop: Path, tmp_path: Path) -> None:
    root = _root(tmp_path)
    _run(root, _tools())
    rules_before = _read(root, "tools.cedar")
    inventory_before = _read(root, "tools.toml")
    plan = _run(root, _tools("TOOLS_PLUS_ONE"))
    assert _kinds(plan) == {"tag_order": "added", "summarize": "unknown"}
    rules_after = _read(root, "tools.cedar")
    assert rules_after.startswith(rules_before)
    assert rules_after[len(rules_before) :].strip() == rule_text("tag_order").strip()
    inventory_after = _read(root, "tools.toml")
    assert inventory_after.startswith(inventory_before)
    assert list(parse_toml(inventory_after[len(inventory_before) :])["tools"]) == ["tag_order"]
    diff = generate.render(plan, cwd=tmp_path)
    assert "+[tools.tag_order]" in diff
    assert '+@id("tools.tag_order") @reason_code("policy_match")' in diff
    assert isinstance(load(root, SETTINGS), Snapshot)


def test_a_rerun_never_changes_an_edited_rule(shop: Path, tmp_path: Path) -> None:
    root = _root(tmp_path)
    _run(root, _tools())
    rules = root.path / "tools.cedar"
    edited = _read(root, "tools.cedar").replace(
        'resource == Agentgovern::DeclaredTool::"lookup_order");',
        'resource == Agentgovern::DeclaredTool::"lookup_order")\nwhen { context.environment != "prod" };',
    )
    edited = edited.replace(rule_text("refund"), "")  # the owner removed a rule
    rules.write_text(edited + "\n// owner note\n", encoding="utf-8")
    plan = _run(root, _tools("TOOLS_PLUS_ONE"))
    after = _read(root, "tools.cedar")
    assert after.startswith(edited + "\n// owner note\n")
    assert rule_text("refund") not in after  # a removed rule is not written back
    assert _kinds(plan)["tag_order"] == "added"
    assert isinstance(load(root, SETTINGS), Snapshot)


def test_a_reclassified_tool_updates_its_entry_and_shows_its_rule_without_writing_it(
    shop: Path, tmp_path: Path
) -> None:
    root = _root(tmp_path)
    _run(root, _tools())
    rules = root.path / "tools.cedar"
    edited = _read(root, "tools.cedar").replace(
        'resource == Agentgovern::DeclaredTool::"lookup_order");',
        'resource == Agentgovern::DeclaredTool::"lookup_order")\nwhen { context.environment != "prod" };',
    )
    rules.write_text(edited, encoding="utf-8")
    plan = _run(root, _tools("RAISED"))
    assert _kinds(plan)["lookup_order"] == "reclassified"
    assert [w.name for w in plan.writes] == ["tools.toml"]
    assert _read(root, "tools.cedar") == edited  # the rule is never rewritten
    table = parse_toml(_read(root, "tools.toml"))["tools"]["lookup_order"]
    assert table["action_class"] == "write"  # classes come from code
    (line,) = [x for x in plan.lines if x.tool == "lookup_order"]
    assert "action_class read -> write" in line.message
    assert 'when { context.environment != "prod" };' in line.detail  # the owner's rule, shown
    assert "not written" in line.message
    shown = generate.render(plan, cwd=tmp_path)
    assert '-action_class = "read"' in shown
    assert '+action_class = "write"' in shown


def test_a_reclassification_keeps_the_rest_of_the_inventory_as_written(shop: Path, tmp_path: Path) -> None:
    root = _root(tmp_path)
    _run(root, _tools())
    path = root.path / "tools.toml"
    path.write_text("# kept by the owner\n" + _read(root, "tools.toml"), encoding="utf-8")
    before = _read(root, "tools.toml")
    _run(root, _tools("RAISED"))
    after = _read(root, "tools.toml")
    assert after.startswith("# kept by the owner\n")
    pairs = zip(before.splitlines(), after.splitlines(), strict=True)
    changed = [(a, b) for a, b in pairs if a != b]  # only the lines of the reclassified table differ
    assert len(changed) == 2
    assert changed[0] == ('action_class = "read"', 'action_class = "write"')
    assert changed[1][0].startswith("digest = ")
    assert changed[1][1].startswith("digest = ")


def test_a_tool_that_gets_its_first_declaration_gets_its_rule(shop: Path, tmp_path: Path) -> None:
    root = _root(tmp_path)
    _run(root, _tools())
    plan = _run(root, _tools("DECLARED"))
    assert _kinds(plan) == {"summarize": "declared"}
    assert rule_text("summarize") in _read(root, "tools.cedar")
    assert "summarize" in declared_tools((root.path / "tools.toml").read_bytes())
    assert isinstance(load(root, SETTINGS), Snapshot)


def test_a_lowering_reclassification_is_not_written(shop: Path, tmp_path: Path) -> None:
    root = _root(tmp_path)
    _run(root, _tools())
    before = {p.name: p.read_bytes() for p in root.path.iterdir()}
    plan = _run(root, _tools("LOWERED"))
    assert _kinds(plan)["refund"] == "refused"
    (line,) = [x for x in plan.lines if x.tool == "refund"]
    assert line.code == "declaration_unsigned"
    assert "signed policy change" in line.message
    assert line.pending
    assert line.exit is ExitCode.FAIL_CLOSED
    assert {p.name: p.read_bytes() for p in root.path.iterdir()} == before  # D-84: it must not load


def test_a_tool_that_lost_its_declaration_is_held(shop: Path, tmp_path: Path) -> None:
    root = _root(tmp_path)
    _run(root, _tools())
    before = {p.name: p.read_bytes() for p in root.path.iterdir()}
    plan = _run(root, _tools("UNDECLARED"))
    assert _kinds(plan)["drop_customer_table"] == "held"
    (line,) = [x for x in plan.lines if x.tool == "drop_customer_table"]
    assert line.pending
    assert "tools.drop_customer_table" in line.message
    assert {p.name: p.read_bytes() for p in root.path.iterdir()} == before
    assert isinstance(load(root, SETTINGS), Snapshot)  # removing it from the enum would break the load


#: An owner rule that names the plain Tool entity of lookup_order, in each form Cedar accepts.
_TOOL_RULES = {
    "scope ==": 'forbid (principal, action, resource == Agentgovern::Tool::"lookup_order");',
    "scope in": 'forbid (principal, action, resource in Agentgovern::Tool::"lookup_order");',
    "is in": (
        'forbid (principal, action, resource is Agentgovern::Tool in Agentgovern::Tool::"lookup_order");'
    ),
    "when ==": 'forbid (principal, action, resource) when { resource == Agentgovern::Tool::"lookup_order" };',
    "when in set": (
        "forbid (principal, action, resource) when "
        '{ resource in [Agentgovern::Tool::"other", Agentgovern::Tool::"lookup_order"] };'
    ),
    "unless !=": (
        'forbid (principal, action, resource) unless { resource != Agentgovern::Tool::"lookup_order" };'
    ),
    "escaped id": 'forbid (principal, action, resource == Agentgovern::Tool::"lookup\\u{5f}order");',
}


def _owner_rule(root: PolicyRoot, rule: str) -> None:
    (root.path / "owner.cedar").write_text(
        f'// The owner blocks one tool.\n@id("deny.lookup_order") @reason_code("policy_match")\n{rule}\n',
        encoding="utf-8",
    )


@pytest.mark.parametrize("form", sorted(_TOOL_RULES))
def test_a_new_tool_an_owner_rule_names_as_tool_is_held(shop: Path, tmp_path: Path, form: str) -> None:
    """M3-CR-T49-1: once declared, a call is DeclaredTool, so a rule naming its Tool would stop matching."""
    root = _root(tmp_path)
    _owner_rule(root, _TOOL_RULES[form])
    entries = _tools()
    assert _decide(root, tmp_path, "lookup_order").outcome is Outcome.DENY
    plan = _run(root, entries)
    assert _kinds(plan)["lookup_order"] == "held"
    (line,) = [x for x in plan.lines if x.tool == "lookup_order"]
    assert line.pending
    assert line.exit is ExitCode.LINT_FINDINGS
    assert plan.exit_code is ExitCode.LINT_FINDINGS
    assert "rule deny.lookup_order (owner.cedar:2:1)" in line.message
    assert 'Agentgovern::DeclaredTool::"lookup_order"' in line.message
    assert "lookup_order" not in parse_toml(_read(root, "tools.toml"))["tools"]  # not declared
    assert rule_text("lookup_order") not in _read(root, "tools.cedar")
    assert rule_text("refund") in _read(root, "tools.cedar")  # the other tools still go in
    d = _decide(root, tmp_path, "lookup_order")
    assert (d.outcome, d.matched_rule) == (Outcome.DENY, "deny.lookup_order")  # the owner's deny holds
    again = generate.plan(root, _tools(), settings=SETTINGS, posture="balanced", source=f"{SHOP}:TOOLS")
    assert again.writes == ()
    assert again.pending  # --check keeps exiting 14 until the owner changes the rule


def test_a_rule_naming_another_spelling_of_the_tool_holds_it_too(shop: Path, tmp_path: Path) -> None:
    """A call's tool name is compared in normalized form (IN-2), so any spelling of it is the tool."""
    root = _root(tmp_path)
    _owner_rule(root, 'forbid (principal, action, resource == Agentgovern::Tool::"LOOKUP_ORDER");')
    plan = _run(root, _tools())
    assert _kinds(plan)["lookup_order"] == "held"
    assert 'names Agentgovern::Tool::"LOOKUP_ORDER"' in next(
        x.message for x in plan.lines if x.kind == "held"
    )


def test_a_tool_an_owner_rule_names_as_tool_is_not_declared_on_a_rerun(shop: Path, tmp_path: Path) -> None:
    root = _root(tmp_path)
    _run(root, _tools())  # summarize is listed as unknown
    _owner_rule(root, 'forbid (principal, action, resource == Agentgovern::Tool::"summarize");')
    before = {p.name: p.read_bytes() for p in root.path.iterdir()}
    plan = _run(root, _tools("DECLARED"))
    assert _kinds(plan) == {"summarize": "held"}
    assert plan.exit_code is ExitCode.LINT_FINDINGS
    assert {p.name: p.read_bytes() for p in root.path.iterdir()} == before
    snap = load(root, SETTINGS)
    assert isinstance(snap, Snapshot)
    assert "summarize" not in snap.declared


def test_a_rule_that_names_another_tool_holds_nothing(shop: Path, tmp_path: Path) -> None:
    root = _root(tmp_path)
    _owner_rule(root, 'forbid (principal, action, resource == Agentgovern::Tool::"lookup_orders");')
    (root.path / "tagged.cedar").write_text(
        '@id("allow.tagged") @reason_code("policy_match") @type("Agentgovern::Tool") @id2("lookup_order")\n'
        "permit (principal, action, resource);\n",
        encoding="utf-8",
    )
    plan = _run(root, _tools())
    assert _kinds(plan)["lookup_order"] == "added"
    assert not any(line.pending for line in plan.lines)


def test_a_tool_gone_from_the_list_is_named_and_kept(shop: Path, tmp_path: Path) -> None:
    root = _root(tmp_path)
    _run(root, _tools())
    before = {p.name: p.read_bytes() for p in root.path.iterdir()}
    plan = _run(root, _tools("REMOVED"))
    assert _kinds(plan) == {"refund": "removed", "summarize": "unknown"}
    assert not plan.pending
    assert {p.name: p.read_bytes() for p in root.path.iterdir()} == before


def test_a_new_tool_whose_rule_id_is_taken_is_not_written_twice(shop: Path, tmp_path: Path) -> None:
    root = _root(tmp_path)
    (root.path / "mine.cedar").write_text(
        '@id("tools.refund") @reason_code("policy_match")\npermit (principal, action == '
        'Agentgovern::Action::"tool.money", resource);\n',
        encoding="utf-8",
    )
    plan = _run(root, _tools())
    assert rule_text("refund") not in _read(root, "tools.cedar")
    (line,) = [x for x in plan.lines if x.tool == "refund"]
    assert "mine.cedar" in line.message
    assert isinstance(load(root, SETTINGS), Snapshot)


def test_a_plan_that_would_not_load_is_refused(shop: Path, tmp_path: Path) -> None:
    root = _root(tmp_path)
    (root.path / "broken.cedar").write_text("permit (principal, action, resource)\n", encoding="utf-8")
    with pytest.raises(AgentgovernError) as caught:
        generate.plan(root, _tools(), settings=SETTINGS, posture="balanced", source=f"{SHOP}:TOOLS")
    assert caught.value.reason == "policy_invalid"
    assert "broken.cedar" in caught.value.message
    assert sorted(p.name for p in root.path.iterdir()) == ["broken.cedar", "policy.toml"]


def test_an_inventory_that_cannot_be_read_is_refused(shop: Path, tmp_path: Path) -> None:
    root = _root(tmp_path)
    (root.path / "tools.toml").write_text('[tools.refund]\naction_class = "money\n', encoding="utf-8")
    with pytest.raises(AgentgovernError) as caught:
        generate.plan(root, _tools(), settings=SETTINGS, posture="balanced", source=f"{SHOP}:TOOLS")
    assert caught.value.reason == "policy_invalid"
    assert "tools.toml" in caught.value.message


def test_an_inventory_in_another_form_is_not_rewritten(shop: Path, tmp_path: Path) -> None:
    root = _root(tmp_path)
    (root.path / "tools.toml").write_text(
        'tools = { lookup_order = { action_class = "write" } }\n', encoding="utf-8"
    )
    with pytest.raises(AgentgovernError) as caught:
        generate.plan(root, _tools(), settings=SETTINGS, posture="balanced", source=f"{SHOP}:TOOLS")
    assert caught.value.reason == "policy_invalid"
    assert "[tools.<name>]" in caught.value.message


def test_the_inventory_is_written_before_the_rules(shop: Path, tmp_path: Path) -> None:
    plan = generate.plan(
        _root(tmp_path), _tools(), settings=SETTINGS, posture="balanced", source=f"{SHOP}:TOOLS"
    )
    assert [w.name for w in plan.writes] == ["tools.toml", "tools.cedar"]  # each step loads


def _interrupted(root: PolicyRoot, entries: tuple[Entry, ...], monkeypatch: pytest.MonkeyPatch) -> None:
    """Apply a plan that dies after tools.toml and before tools.cedar (a crash, a Ctrl-C)."""
    plan = generate.plan(root, entries, settings=SETTINGS, posture="balanced", source=f"{SHOP}:TOOLS")
    real = layout.write_file_atomic

    def dies_at_the_rules(path: Path, data: bytes) -> None:
        if path.name == "tools.cedar":
            raise KeyboardInterrupt
        real(path, data)

    with monkeypatch.context() as m:
        m.setattr(generate, "write_file_atomic", dies_at_the_rules)
        with pytest.raises(KeyboardInterrupt):
            generate.apply(plan)


def test_a_rerun_after_an_interrupted_run_writes_the_missing_rules(
    shop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M3-CR-T49-5: the inventory was written, the rules were not; the re-run must converge."""
    root = _root(tmp_path)
    _interrupted(root, _tools(), monkeypatch)
    assert not (root.path / "tools.cedar").exists()
    assert declared_tools((root.path / "tools.toml").read_bytes()) == frozenset(DECLARED)
    again = generate.plan(root, _tools(), settings=SETTINGS, posture="balanced", source=f"{SHOP}:TOOLS")
    assert [w.name for w in again.writes] == ["tools.cedar"]
    assert {line.tool: line.kind for line in again.lines if line.tool in DECLARED} == dict.fromkeys(
        DECLARED, "added"
    )
    assert all(
        "an earlier run stopped before writing its rule" in x.message
        for x in again.lines
        if x.tool in DECLARED
    )
    generate.apply(again)
    for name in DECLARED:
        assert rule_text(name) in _read(root, "tools.cedar")
    assert sorted(p.name for p in root.path.iterdir()) == ["policy.toml", "tools.cedar", "tools.toml"]
    final = generate.plan(root, _tools(), settings=SETTINGS, posture="balanced", source=f"{SHOP}:TOOLS")
    assert not final.pending


def test_after_a_complete_run_a_rule_the_owner_removed_is_not_written_again(
    shop: Path, tmp_path: Path
) -> None:
    """Only rules an interrupted run owed come back: one the owner took out stays out."""
    root = _root(tmp_path)
    _run(root, _tools())
    text = _read(root, "tools.cedar").replace(rule_text("lookup_order"), "")
    (root.path / "tools.cedar").write_text(text, encoding="utf-8")
    again = generate.plan(root, _tools(), settings=SETTINGS, posture="balanced", source=f"{SHOP}:TOOLS")
    assert again.writes == ()
    assert not again.pending


def test_an_owed_rule_of_a_reclassified_tool_is_written(
    shop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _root(tmp_path)
    _interrupted(root, _tools(), monkeypatch)
    plan = _run(root, _tools("RAISED"))
    (line,) = [x for x in plan.lines if x.tool == "lookup_order"]
    assert line.kind == "reclassified"
    assert "an earlier run stopped before writing it, so it is written now" in line.message
    assert line.detail == ""
    assert rule_text("lookup_order") in _read(root, "tools.cedar")
    assert not (root.path / generate.PENDING).exists()


def test_an_owed_rule_held_with_its_tool_stays_owed_until_the_hold_clears(
    shop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _root(tmp_path)
    _interrupted(root, _tools(), monkeypatch)
    assert isinstance(load(root, SETTINGS), Snapshot)  # the marker is hidden: the loader skips it
    plan = _run(root, _tools("LOWERED"))  # refund's change is refused, so its rule waits with it
    assert plan.owed == ("refund",)
    assert _kinds(plan)["refund"] == "refused"
    assert rule_text("refund") not in _read(root, "tools.cedar")
    assert rule_text("lookup_order") in _read(root, "tools.cedar")
    assert json.loads((root.path / generate.PENDING).read_text(encoding="utf-8")) == {"rules": ["refund"]}
    again = _run(root, _tools())
    assert _kinds(again) == {"refund": "added", "summarize": "unknown"}
    assert rule_text("refund") in _read(root, "tools.cedar")
    assert not (root.path / generate.PENDING).exists()


def test_an_owed_rule_of_a_tool_gone_from_the_list_is_still_written(
    shop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _root(tmp_path)
    _interrupted(root, _tools(), monkeypatch)
    plan = _run(root, _tools("REMOVED"))
    assert [(x.kind, x.message.split(";")[-1].strip()) for x in plan.lines if x.tool == "refund"] == [
        ("removed", "its entry and its rule stay as they are"),
        ("added", "rule tools.refund"),
    ]
    assert rule_text("refund") in _read(root, "tools.cedar")  # tools.toml still declares it


def test_an_owed_rule_of_a_tool_no_longer_declared_is_dropped(
    shop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _root(tmp_path)
    _interrupted(root, _tools(), monkeypatch)
    text = _read(root, "tools.toml").replace(
        '[tools.refund]\naction_class = "money"', '[tools.refund]\naction_class = "unknown"'
    )
    (root.path / "tools.toml").write_text(text, encoding="utf-8")  # the owner undeclared it by hand
    plan = _run(root, _tools("REMOVED"))  # and refund is gone from the list
    assert "refund" not in plan.rules
    assert "lookup_order" in plan.rules
    assert rule_text("refund") not in _read(root, "tools.cedar")
    assert not (root.path / generate.PENDING).exists()
    assert isinstance(load(root, SETTINGS), Snapshot)


def test_an_owed_rule_the_owner_wrote_meanwhile_is_not_written_twice(
    shop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _root(tmp_path)
    _interrupted(root, _tools(), monkeypatch)
    (root.path / "mine.cedar").write_text(
        '@id("tools.refund") @reason_code("policy_match")\nforbid (principal, action, resource == '
        'Agentgovern::DeclaredTool::"refund");\n',
        encoding="utf-8",
    )
    _run(root, _tools())
    assert rule_text("refund") not in _read(root, "tools.cedar")
    assert rule_text("lookup_order") in _read(root, "tools.cedar")
    assert isinstance(load(root, SETTINGS), Snapshot)


@pytest.mark.parametrize("data", [b"not json", b'{"rules": "refund"}', b'{"rules": [1]}', b"[]", b"\xff"])
def test_a_pending_marker_that_cannot_be_read_is_refused(shop: Path, tmp_path: Path, data: bytes) -> None:
    root = _root(tmp_path)
    (root.path / generate.PENDING).write_bytes(data)
    with pytest.raises(AgentgovernError) as caught:
        generate.plan(root, _tools(), settings=SETTINGS, posture="balanced", source=f"{SHOP}:TOOLS")
    assert caught.value.reason == "policy_invalid"
    assert generate.PENDING in caught.value.message


def test_a_pending_marker_that_is_a_link_is_refused(shop: Path, tmp_path: Path) -> None:
    root = _root(tmp_path)
    (tmp_path / "elsewhere").write_text('{"rules": []}', encoding="utf-8")
    (root.path / generate.PENDING).symlink_to(tmp_path / "elsewhere")
    with pytest.raises(AgentgovernError) as caught:
        generate.plan(root, _tools(), settings=SETTINGS, posture="balanced", source=f"{SHOP}:TOOLS")
    assert caught.value.reason == "policy_unavailable"


def test_a_refused_declaration_in_the_code_is_named(shop: Path, tmp_path: Path) -> None:
    generate.resolve_tools(f"{SHOP}:TOOLS", shop)
    module = sys.modules[SHOP]
    with pytest.warns(DeclarationRefused):
        (lowered,) = govern_tools([module.refund], overrides={"refund": {"action_class": "read"}})
    (entry,) = generate.inventory([lowered], source="test")
    assert (entry.action_class, entry.refused) == ("money", True)  # the code's lowering did not apply
    plan = _run(_root(tmp_path), (entry,))
    notes = [x for x in plan.lines if x.kind == "note"]
    assert [(x.tool, x.code) for x in notes] == [("refund", "declaration_unsigned")]


def test_a_label_names_a_required_human_gate() -> None:
    entry = Entry(name="pay", action_class="money", data_class="customer", human_gate="required")
    assert entry.label() == "money, customer data, human gate required"
    assert Entry(name="t", action_class="read").label() == "read"


def test_a_declared_action_counts_only_when_the_vocabulary_knows_it() -> None:
    """D-84 compares declarations; an action the vocabulary does not know reads as none."""
    known = Entry(name="t", action_class="irreversible", action="db.drop")
    unknown = Entry(name="t", action_class="irreversible", action="db.nope")
    assert not generate.lowers(known, known)
    assert generate.lowers(known, Entry(name="t", action_class="read", action="db.drop"))
    assert generate.lowers(unknown, known) is generate.lowers(
        Entry(name="t", action_class="irreversible"), known
    )


def test_a_reclassified_tool_whose_rule_was_removed_shows_the_rule_it_would_get(
    shop: Path, tmp_path: Path
) -> None:
    root = _root(tmp_path)
    _run(root, _tools())
    edited = _read(root, "tools.cedar").replace(rule_text("lookup_order"), "")
    (root.path / "tools.cedar").write_text(edited, encoding="utf-8")
    plan = _run(root, _tools("RAISED"))
    (line,) = [x for x in plan.lines if x.tool == "lookup_order"]
    assert line.message.endswith(
        "there is no rule tools.lookup_order; the rule it would get is shown, not written"
    )
    assert rule_text("lookup_order").splitlines()[1] in line.detail
    assert _read(root, "tools.cedar") == edited  # removed by the owner, so not written again


def test_an_inventory_with_other_tables_keeps_them_when_an_entry_is_updated(
    shop: Path, tmp_path: Path
) -> None:
    root = _root(tmp_path)
    _run(root, _tools())
    text = _read(root, "tools.toml")
    owner = 'notes = [\n  [1, 2],\n]\n\n[meta]\nowner = "shop team"\n\n'
    head, sep, tables = text.partition("\n[tools.")
    (root.path / "tools.toml").write_text(head + "\n" + owner + sep.lstrip("\n") + tables, encoding="utf-8")
    plan = _run(root, _tools("RAISED"))
    assert _kinds(plan)["lookup_order"] == "reclassified"
    parsed = parse_toml(_read(root, "tools.toml"))
    assert (parsed["notes"], parsed["meta"]) == ([[1, 2]], {"owner": "shop team"})
    assert parsed["tools"]["lookup_order"]["action_class"] == "write"


@pytest.mark.parametrize(
    "inventory",
    [
        # the entry has no table of its own; the entry has a sub-table
        'tools = { lookup_order = { action_class = "unknown" } }\n',
        '[tools.lookup_order]\naction_class = "unknown"\n\n[tools.lookup_order.extra]\nx = 1\n',
    ],
)
def test_an_entry_policy_init_cannot_replace_in_place_is_refused(
    shop: Path, tmp_path: Path, inventory: str
) -> None:
    root = _root(tmp_path)
    (root.path / "tools.toml").write_text(inventory, encoding="utf-8")
    with pytest.raises(AgentgovernError) as caught:
        generate.plan(root, _tools(), settings=SETTINGS, posture="balanced", source=f"{SHOP}:TOOLS")
    assert caught.value.reason == "policy_invalid"
    assert "[tools.<name>]" in caught.value.message
    assert (root.path / "tools.toml").read_text(encoding="utf-8") == inventory


def test_files_without_a_final_line_break_are_extended_cleanly(shop: Path, tmp_path: Path) -> None:
    root = _root(tmp_path)
    _run(root, _tools("REMOVED"))
    for name in ("tools.toml", "tools.cedar"):
        (root.path / name).write_text(_read(root, name).rstrip("\n"), encoding="utf-8")
    plan = _run(root, _tools())
    assert _kinds(plan)["refund"] == "added"
    assert parse_toml(_read(root, "tools.toml"))["tools"]["refund"]["action_class"] == "money"
    assert "\n\n" + rule_text("refund") in _read(root, "tools.cedar")
    assert isinstance(load(root, SETTINGS), Snapshot)


def test_a_change_that_would_not_load_names_an_error_with_no_place(shop: Path, tmp_path: Path) -> None:
    """Two declared names that normalize alike are one tool (IN-2): the load refuses tools.toml whole."""
    root = _root(tmp_path)
    (root.path / "tools.toml").write_text('[tools.Refund]\naction_class = "money"\n', encoding="utf-8")
    with pytest.raises(AgentgovernError) as caught:
        generate.plan(root, _tools(), settings=SETTINGS, posture="balanced", source=f"{SHOP}:TOOLS")
    assert caught.value.reason == "policy_invalid"
    assert (
        "would not load after this change: tools.toml: tools.toml: declared tool names"
        in caught.value.message
    )


@pytest.mark.parametrize(
    ("name", "data"),
    [("broken.cedar", b"\xff\xfe not text\n"), ("noid.cedar", b"permit (principal, action, resource);\n")],
)
def test_a_rule_file_the_planner_cannot_read_is_left_to_the_load_check(
    shop: Path, tmp_path: Path, name: str, data: bytes
) -> None:
    root = _root(tmp_path)
    (root.path / name).write_bytes(data)
    with pytest.raises(AgentgovernError) as caught:
        generate.plan(root, _tools(), settings=SETTINGS, posture="balanced", source=f"{SHOP}:TOOLS")
    assert caught.value.reason == "policy_invalid"
    assert f"{name}:1:1" in caught.value.message


def test_a_manifest_that_does_not_parse_gets_no_posture_note(shop: Path, tmp_path: Path) -> None:
    root = _root(tmp_path, manifest='version = "1"\nflavour = "x"\n')
    with pytest.raises(AgentgovernError) as caught:
        generate.plan(root, _tools(), settings=SETTINGS, posture="strict", source=f"{SHOP}:TOOLS")
    assert caught.value.reason == "policy_invalid"
    assert "policy.toml:2" in caught.value.message


def test_a_policy_root_that_is_a_file_is_refused(shop: Path, tmp_path: Path) -> None:
    (tmp_path / "policy").write_text("not a folder\n", encoding="utf-8")
    with pytest.raises(AgentgovernError) as caught:
        _plan_new(PolicyRoot(tmp_path / "policy", "env"))
    assert caught.value.reason == "init_conflict"
    assert "exists and is not a directory" in caught.value.message


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file permissions")
@pytest.mark.parametrize("locked", ["root", "marker"])
def test_a_policy_root_or_marker_that_cannot_be_read_is_policy_unavailable(
    shop: Path, tmp_path: Path, locked: str
) -> None:
    root = _root(tmp_path)
    marker = root.path / generate.PENDING
    marker.write_text('{"rules": []}\n', encoding="utf-8")
    target = root.path if locked == "root" else marker
    target.chmod(0o000)
    try:
        with pytest.raises(AgentgovernError) as caught:
            generate.plan(root, _tools(), settings=SETTINGS, posture="balanced", source=f"{SHOP}:TOOLS")
    finally:
        target.chmod(0o700)
    assert caught.value.reason == "policy_unavailable"
    assert "could not be read (PermissionError)" in caught.value.message


def test_a_plan_is_not_applied_over_a_root_made_or_a_file_written_since(shop: Path, tmp_path: Path) -> None:
    new_root = PolicyRoot(tmp_path / "new", "env")
    made = _plan_new(new_root)
    new_root.path.mkdir()
    with pytest.raises(AgentgovernError) as caught:
        generate.apply(made)
    assert caught.value.reason == "init_conflict"
    assert "was created after the plan was made" in caught.value.message
    root = _root(tmp_path)
    plan = generate.plan(root, _tools(), settings=SETTINGS, posture="balanced", source=f"{SHOP}:TOOLS")
    (root.path / "tools.toml").write_text("# mine\n", encoding="utf-8")
    with pytest.raises(AgentgovernError) as caught:
        generate.apply(plan)
    assert caught.value.reason == "init_conflict"
    assert "tools.toml changed after the plan was made" in caught.value.message
    assert sorted(p.name for p in root.path.iterdir()) == ["policy.toml", "tools.toml"]


# ---- a root with no policy: the posture scaffold (§12, Q28) ---------------------------------------


def _plan_new(root: PolicyRoot, *, settings: Settings = SETTINGS, chosen: str | None = None) -> generate.Plan:
    return generate.plan(root, _tools(), settings=settings, posture=chosen, source=f"{SHOP}:TOOLS")


@pytest.mark.parametrize("chosen", POSTURES)
def test_a_root_with_no_policy_gets_the_posture_scaffold_with_shadow_on(
    shop: Path, tmp_path: Path, chosen: str
) -> None:
    root = PolicyRoot(tmp_path / "policy", "env")
    plan = _plan_new(root, chosen=chosen)
    assert [w.name for w in plan.writes] == ["policy.toml", "posture.cedar", "tools.toml", "tools.cedar"]
    generate.apply(plan)
    assert root.path.stat().st_mode & 0o777 == 0o700
    assert all((root.path / w.name).stat().st_mode & 0o777 == 0o600 for w in plan.writes)
    assert _read(root, "policy.toml") == posture.manifest_text(chosen, shadow=True)
    assert (root.path / "posture.cedar").read_bytes() == posture.preset_bytes(chosen)
    snap = load(root, SETTINGS)
    assert isinstance(snap, Snapshot), getattr(snap, "errors", snap)
    assert (snap.manifest.posture, snap.manifest.shadow) == (chosen, True)
    assert all(rule.meta.reason_code in REASON_CODES for rule in snap.rules.values())
    assert {rule_id(name) for name in DECLARED} <= set(snap.rules)
    report = run_check(root, SETTINGS, cwd=tmp_path)
    assert report.exit_code is ExitCode.OK, report.items
    assert [i.level for i in report.items] == ["note"]  # shadow is read, not acted on (Q28)


def test_without_a_chosen_posture_the_config_posture_is_scaffolded(shop: Path, tmp_path: Path) -> None:
    root = PolicyRoot(tmp_path / "policy", "env")
    generate.apply(_plan_new(root, settings=Settings(posture="strict")))
    assert _read(root, "policy.toml") == posture.manifest_text("strict", shadow=True)


def test_a_rerun_on_a_scaffolded_root_touches_only_the_tool_files(shop: Path, tmp_path: Path) -> None:
    root = PolicyRoot(tmp_path / "policy", "env")
    generate.apply(_plan_new(root))
    scaffolded = {n: (root.path / n).read_bytes() for n in ("policy.toml", "posture.cedar")}
    plan = generate.plan(
        root, _tools("TOOLS_PLUS_ONE"), settings=SETTINGS, posture="strict", source=f"{SHOP}:TOOLS_PLUS_ONE"
    )
    assert [w.name for w in plan.writes] == ["tools.toml", "tools.cedar"]
    (note,) = [x for x in plan.lines if x.kind == "note"]
    assert note.tool == ""
    assert "posture balanced" in note.message
    assert "--posture strict is not applied" in note.message
    generate.apply(plan)
    assert {n: (root.path / n).read_bytes() for n in scaffolded} == scaffolded


def test_a_different_posture_file_without_a_manifest_is_init_conflict(shop: Path, tmp_path: Path) -> None:
    root = _root(tmp_path, manifest=None)
    (root.path / "posture.cedar").write_text("// mine\n", encoding="utf-8")
    with pytest.raises(AgentgovernError) as caught:
        _plan_new(root)
    assert caught.value.reason == "init_conflict"
    assert "posture.cedar" in caught.value.message
    assert sorted(p.name for p in root.path.iterdir()) == ["posture.cedar"]


def _link(root: PolicyRoot, name: str, target: Path, data: str) -> None:
    target.write_text(data, encoding="utf-8")
    (root.path / name).unlink(missing_ok=True)
    (root.path / name).symlink_to(target)


@pytest.mark.parametrize("name", ["policy.toml", "tools.toml", "owner.cedar", "tools.cedar"])
def test_a_policy_file_that_is_a_link_is_refused_as_the_loader_refuses_it(
    shop: Path, tmp_path: Path, name: str
) -> None:
    """GEN-extra-1: the loader refuses a policy-named entry that is not a regular file (lstat), so
    policy init does not read through it: it would check one policy and leave another on disk."""
    root = _root(tmp_path)
    data = {
        "policy.toml": MANIFEST,
        "tools.toml": generate.inventory_text(()),
        "owner.cedar": (
            '@id("allow.reads") @reason_code("policy_match")\npermit (principal, action, resource);\n'
        ),
        "tools.cedar": "// rules\n",
    }[name]
    _link(root, name, tmp_path / f"elsewhere-{name}", data)
    before = {p.name: (p.is_symlink(), p.read_bytes()) for p in root.path.iterdir()}
    with pytest.raises(AgentgovernError) as caught:
        generate.plan(root, _tools(), settings=SETTINGS, posture="balanced", source=f"{SHOP}:TOOLS")
    assert caught.value.reason == "policy_unavailable"
    assert f"{name} in the policy root" in caught.value.message
    assert "not a regular file" in caught.value.message
    assert {p.name: (p.is_symlink(), p.read_bytes()) for p in root.path.iterdir()} == before
    assert not isinstance(load(root, SETTINGS), Snapshot)  # the loader refuses the same root


def test_a_folder_with_a_policy_name_is_refused(shop: Path, tmp_path: Path) -> None:
    root = _root(tmp_path)
    (root.path / "team.cedar").mkdir()
    with pytest.raises(AgentgovernError) as caught:
        generate.plan(root, _tools(), settings=SETTINGS, posture="balanced", source=f"{SHOP}:TOOLS")
    assert caught.value.reason == "policy_unavailable"
    assert "team.cedar in the policy root" in caught.value.message
    assert sorted(p.name for p in root.path.iterdir()) == ["policy.toml", "team.cedar"]


def test_links_the_loader_skips_are_skipped_too(shop: Path, tmp_path: Path) -> None:
    root = _root(tmp_path)
    _link(root, "README.md", tmp_path / "readme", "notes\n")
    _link(root, ".hidden.cedar", tmp_path / "hidden", "not a rule\n")
    plan = _run(root, _tools())
    assert [w.name for w in plan.writes] == ["tools.toml", "tools.cedar"]
    assert isinstance(load(root, SETTINGS), Snapshot)


def test_a_policy_root_that_is_a_dangling_link_is_refused(shop: Path, tmp_path: Path) -> None:
    path = tmp_path / "policy"
    path.symlink_to(tmp_path / "nowhere")
    with pytest.raises(AgentgovernError) as caught:
        _plan_new(PolicyRoot(path, "store"))
    assert caught.value.reason == "init_conflict"
    assert not (tmp_path / "nowhere").exists()


def test_the_policy_root_is_created_only_inside_an_existing_directory(shop: Path, tmp_path: Path) -> None:
    root = PolicyRoot(tmp_path / "no-store" / "policy", "store")
    plan = _plan_new(root)
    with pytest.raises(AgentgovernError) as caught:
        generate.apply(plan)
    assert caught.value.reason == "store_unwritable"
    assert "agentgovern init" in caught.value.message
    assert not (tmp_path / "no-store").exists()


# ---- acceptance through the real engine (WBS 3.22) -----------------------------------------------


def _decide(root: PolicyRoot, tmp_path: Path, name: str, *, settings: Settings = SETTINGS) -> Decision:
    """The engine's decision for one call of the fixture tool ``name``, as a builder makes the Action."""
    tool_obj = next(t for t in sys.modules[SHOP].TOOLS if generate.tool_name(t) == name)
    engine = Engine(tmp_path / "store", settings=settings, env={POLICY_PATH_ENV: str(root.path)})
    ctx = builders.context(agent="shop", session_id="s-1")
    action = builders.action_from_tool_call(
        {"name": name, "args": {}, "id": "call-1"}, tool=tool_obj, ctx=ctx
    )
    return engine.decide(action, ctx)


@pytest.mark.parametrize("chosen", POSTURES)
def test_the_generated_policy_asks_on_money_and_irreversible_allows_reads_and_denies_unknown(
    shop: Path, tmp_path: Path, chosen: str
) -> None:
    root = PolicyRoot(tmp_path / "policy", "env")
    generate.apply(_plan_new(root, chosen=chosen))  # no hand edits
    got = {
        name: (d.outcome, d.reason_code, d.matched_rule)
        for name in ("refund", "close_account", "send_receipt", "lookup_order", "summarize")
        for d in [_decide(root, tmp_path, name)]
    }
    # tool.money is a critical pair, so gate.money and gate.irreversible both ask; the gate names one.
    assert got["refund"][0] is Outcome.ASK
    assert got["refund"][2] in {"gate.money", "gate.irreversible"}
    assert got["close_account"] == (Outcome.ASK, "irreversible_action", "gate.irreversible")
    assert got["send_receipt"] == (Outcome.ASK, "human_gate_required", "gate.external_send")
    assert got["lookup_order"][:2] == (Outcome.ALLOW, "policy_match")
    assert got["summarize"] == (Outcome.DENY, "unknown_action", "engine.unknown_action")
    decision = _decide(root, tmp_path, "refund")
    assert decision.policy is not None
    assert decision.policy.posture == chosen
    assert decision.shadow is False  # shadow = true is recorded, not acted on until 0.1.0-M4 (Q28)


def test_a_rerun_after_adding_a_tool_decides_the_new_tool_by_its_own_rule(shop: Path, tmp_path: Path) -> None:
    root = PolicyRoot(tmp_path / "policy", "env")
    generate.apply(_plan_new(root))
    entries = _tools("TOOLS_PLUS_ONE")
    generate.apply(
        generate.plan(root, entries, settings=SETTINGS, posture=None, source=f"{SHOP}:TOOLS_PLUS_ONE")
    )
    tag = next(t for t in sys.modules[SHOP].TOOLS_PLUS_ONE if generate.tool_name(t) == "tag_order")
    engine = Engine(tmp_path / "store", settings=SETTINGS, env={POLICY_PATH_ENV: str(root.path)})
    ctx = builders.context(agent="shop", session_id="s-1")
    action = builders.action_from_tool_call({"name": "tag_order", "args": {}}, tool=tag, ctx=ctx)
    d = engine.decide(action, ctx)
    assert (d.outcome, d.matched_rule) == (Outcome.ALLOW, "tools.tag_order")


# ---- the command --------------------------------------------------------------------------------


@pytest.fixture
def cli(shop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> PolicyRoot:
    """``policy init`` run from the fixture directory, with a store and a policy root of its own."""
    monkeypatch.setenv("AGENTGOVERN_HOME", str(tmp_path / "store"))
    monkeypatch.delenv(POLICY_PATH_ENV, raising=False)
    return _root(tmp_path)


def _main(root: PolicyRoot, *argv: str, spec: str = f"{SHOP}:TOOLS") -> int:
    return main(["policy", "init", "--from-tools", spec, "--policy", str(root.path), *argv])


def test_the_command_writes_the_policy_and_names_unknown_tools(
    cli: PolicyRoot, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _main(cli) == 0
    out = capsys.readouterr().out
    assert out.startswith(f"policy init: importing {SHOP}:TOOLS (this runs its code)\n")
    assert "  create tools.toml\n  create tools.cedar\n" in out
    assert "added refund: money, customer data; rule tools.refund" in out
    assert "unknown summarize: has no declaration, so every call to it is denied" in out
    assert out.rstrip().endswith("wrote 2 files")
    assert isinstance(load(cli, SETTINGS), Snapshot)
    assert main(["check", "--policy", str(cli.path)]) == 0


def test_in_a_store_with_no_policy_the_command_scaffolds_the_store_root(
    cli: PolicyRoot, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = tmp_path / "store"
    store.mkdir()
    argv = ["policy", "init", "--from-tools", f"{SHOP}:TOOLS", "--posture", "strict"]
    assert main(argv) == 0
    out = capsys.readouterr().out
    assert "  create directory " in out
    assert "  create policy.toml\n  create posture.cedar\n  create tools.toml\n  create tools.cedar\n" in out
    root = PolicyRoot(store / "policy", "store")
    snap = load(root, SETTINGS)
    assert isinstance(snap, Snapshot)
    assert (snap.source, snap.manifest.posture, snap.manifest.shadow) == ("files", "strict", True)
    assert main(["check"]) == 0  # the store root, as the engine resolves it
    assert main([*argv, "--check"]) == 0  # nothing pending after the run


def test_check_writes_nothing_and_exits_14_while_anything_is_pending(
    cli: PolicyRoot, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _main(cli, "--check") == ExitCode.LINT_FINDINGS
    assert sorted(p.name for p in cli.path.iterdir()) == ["policy.toml"]
    assert "--check: 2 files would change; nothing was written" in capsys.readouterr().out
    assert _main(cli) == 0
    capsys.readouterr()
    assert _main(cli, "--check") == 0
    assert capsys.readouterr().out.rstrip().endswith("nothing to change")
    assert _main(cli, "--check", spec=f"{SHOP}:TOOLS_PLUS_ONE") == ExitCode.LINT_FINDINGS
    assert "+[tools.tag_order]" in capsys.readouterr().out


def test_dry_run_shows_the_change_and_writes_nothing(
    cli: PolicyRoot, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _main(cli, "--dry-run") == 0
    out = capsys.readouterr().out
    assert '+@id("tools.refund") @reason_code("policy_match")' in out
    assert "--dry-run: 2 files would change; nothing was written" in out
    assert sorted(p.name for p in cli.path.iterdir()) == ["policy.toml"]


def test_a_held_change_is_pending_and_a_lowering_fails_closed(
    cli: PolicyRoot, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _main(cli) == 0
    assert _main(cli, "--check", spec=f"{SHOP}:LOWERED") == ExitCode.LINT_FINDINGS
    assert _main(cli, spec=f"{SHOP}:LOWERED") == ExitCode.FAIL_CLOSED
    out = capsys.readouterr().out
    assert "refused refund: money, customer data -> read, customer data lowers risk" in out
    assert "(declaration_unsigned)" in out
    assert out.rstrip().endswith("wrote 0 files; 1 held (see above)")
    assert _main(cli, spec=f"{SHOP}:UNDECLARED") == ExitCode.LINT_FINDINGS  # held: a finding
    assert "held drop_customer_table: has no declaration now" in capsys.readouterr().out


def test_a_tool_an_owner_rule_names_as_tool_is_held_by_the_command_and_found_by_check(
    cli: PolicyRoot, capsys: pytest.CaptureFixture[str]
) -> None:
    _owner_rule(cli, _TOOL_RULES["scope =="])
    assert _main(cli) == ExitCode.LINT_FINDINGS
    out = capsys.readouterr().out
    assert "held lookup_order: is not declared in tools.toml: rule deny.lookup_order (owner.cedar:2:1)" in out
    assert out.rstrip().endswith("wrote 2 files; 1 held (see above)")
    assert _main(cli, "--check") == ExitCode.LINT_FINDINGS
    assert main(["check", "--policy", str(cli.path)]) == 0  # lookup_order is not declared, so it is clean
    with (cli.path / "tools.toml").open("a", encoding="utf-8") as f:  # declared by hand
        f.write('\n[tools.lookup_order]\naction_class = "read"\n')
    capsys.readouterr()
    assert main(["check", "--policy", str(cli.path)]) == ExitCode.LINT_FINDINGS
    assert "owner.cedar:2:1: finding policy_findings: rule deny.lookup_order names" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("argv", "code"),
    [
        (["policy", "init"], "tools_unresolved"),
        (["policy", "init", "--from-tools", "nope"], "tools_unresolved"),
        (["policy", "init", "--from-tools", "gen_absent:TOOLS"], "tools_unresolved"),
        (["policy", "init", "--from-tools", f"{SHOP}:NOT_A_LIST"], "tools_unresolved"),
        (["policy", "init", "--from-tools", f"{SHOP}:TOOLS", "--posture", "lax"], "config_invalid"),
    ],
)
def test_usage_errors_exit_2_and_write_nothing(
    cli: PolicyRoot, capsys: pytest.CaptureFixture[str], argv: list[str], code: str
) -> None:
    assert main([*argv, "--policy", str(cli.path)]) == ExitCode.USAGE
    err = capsys.readouterr().err
    assert "Nothing" in err
    assert sorted(p.name for p in cli.path.iterdir()) == ["policy.toml"]
    assert reason(code).exit is ExitCode.USAGE
