"""``agentgovern policy init --from-tools`` (design/decide.md §14, §25 "3.22"; BX-3, Q12, Q20, Q28, D-84).

Acceptance (WBS 3.22): the command writes the inventory of the declared tools and their classes
(``tools.toml``, which the loader composes into the schema), a rule with a reason code for every
declared tool, and shadow mode on; the policy loads and ``check`` is clean; a re-run after adding a tool
adds only that tool's entry and rule, shows the diff of added and reclassified tools without changing
an existing rule, and names every tool still ``unknown``.
"""

from __future__ import annotations

import re
import sys
import textwrap
from collections.abc import Iterator
from pathlib import Path

import pytest

from agentgovern.cli import main
from agentgovern.config import parse_toml
from agentgovern.decide import generate
from agentgovern.decide.engine import Settings
from agentgovern.decide.generate import Entry, rule_id, rule_text
from agentgovern.decide.policy.annotations import ID_PATTERN
from agentgovern.decide.policy.check import run_check
from agentgovern.decide.policy.load import Snapshot, load
from agentgovern.decide.policy.root import POLICY_PATH_ENV, PolicyRoot
from agentgovern.decide.policy.tools import declared_tools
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
DECLARED = ("drop_customer_table", "lookup_order", "refund", "send_receipt")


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
    assert sorted(entries) == ["drop_customer_table", "lookup_order", "refund", "send_receipt", "summarize"]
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
