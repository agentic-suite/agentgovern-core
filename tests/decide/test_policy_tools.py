"""The declared-tool inventory in ``tools.toml`` and the composed schema (design/decide.md §6.3, Q12).

The loader composes the ``DeclaredTool`` enum from ``tools.toml`` with T1's ``schema.composed_text``,
so Cedar refuses a rule that names a tool not in the inventory, and the hash covers the composed text.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from agentgovern.canonical import bytes_digest
from agentgovern.decide import context, schema
from agentgovern.decide.engine import Settings
from agentgovern.decide.policy.load import Failed, Snapshot, load
from agentgovern.decide.policy.root import PolicyRoot
from agentgovern.decide.policy.tools import ToolsError, compose, declared_sources, declared_tools
from tests.decide.test_context import STATE, harness_action

pytestmark = pytest.mark.req("DE-11", "BX-3")

GOOD = Path(__file__).resolve().parents[1] / "fixtures" / "decide" / "policy" / "good"
INVENTORY = """\
[tools.refund]
action_class = "money"
data_class = "financial"

[tools.lookup_order]
action_class = "read"

[tools.mystery]
action_class = "unknown"
"""
REFUND_RULE = """
@id("tools.refund") @reason_code("policy_match")
permit (principal, action, resource == Agentgovern::DeclaredTool::"refund");
"""


def _root(tmp_path: Path, tools: str | None = INVENTORY, extra: str = "") -> PolicyRoot:
    root = tmp_path / "policy"
    shutil.copytree(GOOD, root)
    if tools is not None:
        (root / "tools.toml").write_text(tools, encoding="utf-8")
    if extra:
        (root / "declared.cedar").write_text(extra, encoding="utf-8")
    return PolicyRoot(root, "env")


def test_declared_names_skip_unknown_tools() -> None:
    assert declared_tools(INVENTORY.encode()) == frozenset({"refund", "lookup_order"})
    assert declared_tools(b"") == frozenset()


def test_each_declared_tool_keeps_its_source_and_an_entry_without_one_is_the_owners_code() -> None:
    """M3-CR-CTX-2: the request builder matches a call's declaration source against these."""
    text = INVENTORY + '\n[tools.send_receipt]\naction_class = "write"\nsource = "mcp_annotation"\n'
    text += '\n[tools.odd]\naction_class = "read"\nsource = 3\n'
    assert declared_sources(text.encode()) == {
        "refund": "builder",
        "lookup_order": "builder",
        "send_receipt": "mcp_annotation",
        "odd": "",  # not text: no call's declaration has it
    }


def test_the_snapshot_holds_the_inventory_sources(tmp_path: Path) -> None:
    snap = load(_root(tmp_path), Settings())
    assert isinstance(snap, Snapshot), getattr(snap, "errors", snap)
    assert dict(snap.declared_sources) == {"refund": "builder", "lookup_order": "builder"}


def test_compose_uses_the_schema_module() -> None:
    text, names = compose(INVENTORY.encode())
    assert text == schema.composed_text(names)
    assert 'entity DeclaredTool enum ["lookup_order", "refund"];' in text
    assert compose(None) == (schema.base_text(), frozenset())


def test_a_declared_tool_loads_and_is_in_the_snapshot(tmp_path: Path) -> None:
    snap = load(_root(tmp_path, extra=REFUND_RULE), Settings())
    assert isinstance(snap, Snapshot), getattr(snap, "errors", snap)
    assert snap.declared == frozenset({"refund", "lookup_order"})
    assert snap.schema_digest == bytes_digest(schema.composed_text(snap.declared).encode())
    assert snap.rules["tools.refund"].file == "declared.cedar"


def test_a_rule_naming_an_undeclared_tool_is_refused_at_its_place(tmp_path: Path) -> None:
    rule = REFUND_RULE.replace('"refund"', '"refnud"')
    failed = load(_root(tmp_path, extra=rule), Settings())
    assert isinstance(failed, Failed)
    (err,) = failed.errors
    assert (err.file, err.line, err.column, err.code) == (
        "declared.cedar",
        3,
        67,
        "policy_invalid",
    )  # at "refnud"
    assert "refnud" in err.message


def test_a_new_declared_tool_changes_the_hash(tmp_path: Path) -> None:
    root = _root(tmp_path)
    first = load(root, Settings())
    (root.path / "tools.toml").write_text(INVENTORY.replace('"unknown"', '"read"'), encoding="utf-8")
    second = load(root, Settings())
    assert isinstance(first, Snapshot)
    assert isinstance(second, Snapshot)
    assert first.schema_digest != second.schema_digest
    assert first.policy.hash != second.policy.hash


@pytest.mark.parametrize(
    ("text", "line", "column", "message"),
    [
        ('[tools.refund]\naction_class = "money\n', 2, 22, "Illegal character"),
        ('tools = ["refund"]\n', None, None, "tools must be a table of tools by name"),
        ('[tools]\nrefund = "money"\n', None, None, "tools.refund must be a table"),
    ],
)
def test_a_bad_inventory_is_refused_at_its_place(
    tmp_path: Path, text: str, line: int | None, column: int | None, message: str
) -> None:
    with pytest.raises(ToolsError):
        declared_tools(text.encode())
    failed = load(_root(tmp_path, tools=text), Settings())
    assert isinstance(failed, Failed)
    (err,) = failed.errors
    assert (err.file, err.line, err.column, err.code) == ("tools.toml", line, column, "policy_invalid")
    assert message in err.message


def test_an_inventory_that_is_not_utf8_is_refused(tmp_path: Path) -> None:
    root = _root(tmp_path, tools=None)
    (root.path / "tools.toml").write_bytes(b"[tools.\xff]\n")
    failed = load(root, Settings())
    assert isinstance(failed, Failed)
    assert failed.errors[0].message == "tools.toml is not UTF-8 text"


def test_the_request_builder_protects_the_snapshot_policy_root(tmp_path: Path) -> None:
    snap = load(_root(tmp_path, tools=None), Settings())
    assert isinstance(snap, Snapshot)
    assert snap.policy_root == tmp_path / "policy"
    builder = context.ContextBuilder(tmp_path / "store", Settings())  # no root from the environment
    inside = harness_action(target=str(tmp_path / "policy" / "rules.cedar"))
    outside = harness_action(target=str(tmp_path / "elsewhere" / "rules.cedar"))
    assert builder.request(inside, inside.ctx, "fs.write", STATE, snap).context["path_scope"] == "store"
    assert builder.request(outside, outside.ctx, "fs.write", STATE, snap).context["path_scope"] != "store"
