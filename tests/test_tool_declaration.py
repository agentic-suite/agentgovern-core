"""Governed tool declarations (2.22, BX-1, D-84; design/intake.md §14)."""

from __future__ import annotations

import subprocess
import sys
import warnings
from typing import Any, ClassVar

import pytest

import agentgovern
from agentgovern.action import Action, ActionName, Producer
from agentgovern.context import RunContext
from agentgovern.decide.engine import default_decider
from agentgovern.decision import Outcome
from agentgovern.tool import (
    DeclarationRefused,
    ToolDeclaration,
    declaration_of,
    govern_tools,
    tool,
)

pytestmark = pytest.mark.req("BX-1")


class FakeTool:
    """A duck-typed tool: a name, a description and optional MCP metadata."""

    def __init__(self, name: str, metadata: dict[str, Any] | None = None, description: str = "d") -> None:
        self.name = name
        self.description = description
        self.metadata = metadata


def test_undeclared_tool_is_unknown_and_never_allows() -> None:
    d = declaration_of(FakeTool("mystery"))
    assert (d.action_class, d.source, d.action_name()) == ("unknown", "default", ("unknown", "unknown"))
    # the one decider M2 has denies everything; unknown.unknown is a pair decide must never allow
    assert d.attributes()["source"] == "default"


def _action_for(t: object) -> Action:
    d = declaration_of(t)
    domain, verb = d.action_name()
    return Action.build(
        id="call-1",
        principal={"agent_id": "a"},
        action=ActionName(domain=domain, verb=verb),
        resource={
            "tool": str(getattr(t, "name", "")),
            "target": "x",
            "data_class": d.data_class,
            "attributes": {"declaration": d.attributes()},
        },
        arguments={"q": 1},
        ctx=RunContext(
            run_id="01HF7YAT00000000000000000A",
            session_id="s",
            agent_id="a",
            harness={"name": "langgraph", "version": "1"},
            project="/p",
        ),
        producer=Producer(kind="sdk", name="agentgovern", version="1"),
    )


@pytest.mark.parametrize("meta", [None, {"annotations": {"title": "x"}}])
def test_undeclared_tool_never_allows(meta: dict[str, Any] | None) -> None:
    action = _action_for(FakeTool("mystery", metadata=meta))
    assert (action.action.domain, action.action.verb) == ("unknown", "unknown")
    assert action.resource.attributes["declaration"]["source"] == "default"
    decision = default_decider().decide(action, action.ctx)
    assert decision.outcome is not Outcome.ALLOW


def test_decision_input_shows_declared_classes_and_source() -> None:
    (g,) = govern_tools([FakeTool("a")], overrides={"a": {"action_class": "money", "data_class": "customer"}})
    action = _action_for(g)
    assert action.resource.data_class == "customer"
    assert action.resource.attributes["declaration"]["action_class"] == "money"
    assert action.resource.attributes["declaration"]["source"] == "builder"
    assert (action.action.domain, action.action.verb) == ("tool", "money")


def test_decorator_declares_and_leaves_function_unchanged() -> None:
    @tool(action_class="read", data_class="public")
    def search(q: str) -> str:
        return q.upper()

    assert search("a") == "A"
    d = govern_tools([FakeTool("search")], overrides=None)[0]
    assert declaration_of(d).action_class == "unknown"  # a different tool object: not declared


def test_decorated_function_governed_through_wrapping_tool() -> None:
    @tool(action_class="irreversible", data_class="customer", action="payment.refund",
          credential="ref:stripe", human_gate="required")  # fmt: skip
    def refund(order_id: str) -> str:
        return order_id

    class Wrapper(FakeTool):
        func = staticmethod(refund)

    (governed,) = govern_tools([Wrapper("refund")])
    d = declaration_of(governed)
    assert d.action_name() == ("payment", "refund")
    assert d.attributes() == {
        "action_class": "irreversible",
        "human_gate": "required",
        "credential": "ref:stripe",
        "source": "builder",
        "digest": d.digest,
    }
    assert d.data_class == "customer"
    assert d.digest.startswith("sha256:")


def test_default_pair_is_tool_action_class() -> None:
    @tool(action_class="money")
    def pay() -> None: ...

    class W(FakeTool):
        func = staticmethod(pay)

    assert declaration_of(govern_tools([W("pay")])[0]).action_name() == ("tool", "money")


def test_overrides_can_declare_or_raise() -> None:
    tools = [FakeTool("search_docs"), FakeTool("send")]
    out = govern_tools(tools, overrides={"search_docs": {"action_class": "read"}})
    assert declaration_of(out[0]).action_class == "read"
    assert declaration_of(out[1]).action_class == "unknown"
    assert tools[0].metadata is None  # the input is not edited


def test_override_from_unknown_default_is_not_lowering() -> None:
    (t,) = govern_tools([FakeTool("a")], overrides={"a": {"action_class": "read"}})
    assert declaration_of(t).refused == ()


@pytest.mark.parametrize(
    ("hints", "expected"),
    [
        ({"destructiveHint": True}, "irreversible"),
        ({"openWorldHint": True}, "external_send"),
        ({"readOnlyHint": True}, "write"),
        ({"readOnlyHint": True, "destructiveHint": True}, "irreversible"),
        ({"readOnlyHint": "yes", "destructiveHint": "true"}, "write"),
        ({"destructiveHint": False, "openWorldHint": False}, "write"),
    ],
)
def test_mcp_annotations_raise_never_lower_below_write(hints: dict[str, Any], expected: str) -> None:
    for meta in (hints, {"annotations": hints}):
        d = declaration_of(FakeTool("m", metadata=meta))
        assert (d.action_class, d.source) == (expected, "mcp_annotation")
    assert d.action_name() == ("tool", expected)


def test_mcp_annotations_read_from_annotations_attribute() -> None:
    class Ann:
        def model_dump(self) -> dict[str, Any]:
            return {"destructiveHint": True}

    class T(FakeTool):
        annotations: ClassVar[Any] = Ann()

    class D(FakeTool):
        annotations: ClassVar[Any] = {"openWorldHint": True}

    assert declaration_of(T("t")).action_class == "irreversible"
    assert declaration_of(D("d")).action_class == "external_send"


def test_no_hint_keys_means_undeclared() -> None:
    assert declaration_of(FakeTool("m", metadata={"annotations": {"title": "x"}})).action_class == "unknown"


def test_lowering_below_annotation_default_is_refused_unsigned() -> None:
    t = FakeTool("rm", metadata={"destructiveHint": True})
    with pytest.warns(DeclarationRefused, match="declaration_unsigned"):
        (g,) = govern_tools([t], overrides={"rm": {"action_class": "read"}})
    d = declaration_of(g)
    assert (d.action_class, d.source) == ("irreversible", "mcp_annotation")
    assert d.refused == ({"reason": "declaration_unsigned", "requested": "read"},)
    assert d.attributes()["refused"] == [{"reason": "declaration_unsigned", "requested": "read"}]


def test_raising_above_annotation_default_loads() -> None:
    (g,) = govern_tools(
        [FakeTool("a", metadata={"readOnlyHint": True})], overrides={"a": {"action_class": "money"}}
    )
    d = declaration_of(g)
    assert (d.action_class, d.source, d.refused) == ("money", "builder", ())


def test_rank_three_classes_move_counts_as_lowering() -> None:
    t = FakeTool("p", metadata={"destructiveHint": True})  # irreversible
    with pytest.warns(DeclarationRefused):
        (g,) = govern_tools([t], overrides={"p": {"action_class": "money"}})
    assert declaration_of(g).action_class == "irreversible"
    # same class again is not a move
    (g2,) = govern_tools([t], overrides={"p": {"action_class": "irreversible", "data_class": "secret"}})
    assert declaration_of(g2).refused == ()
    assert declaration_of(g2).data_class == "secret"


def test_override_lowering_a_decorator_declaration_is_refused() -> None:
    @tool(action_class="irreversible", human_gate="required")
    def f() -> None: ...

    class W(FakeTool):
        func = staticmethod(f)

    with pytest.warns(DeclarationRefused):
        (g,) = govern_tools([W("f")], overrides={"f": {"action_class": "write"}})
    assert declaration_of(g).action_class == "irreversible"
    with pytest.warns(DeclarationRefused):
        (g,) = govern_tools([W("f")], overrides={"f": {"human_gate": "default"}})
    d = declaration_of(g)
    assert d.human_gate == "required"
    assert d.refused[0]["requested_human_gate"] == "default"


def test_unsigned_lowering_in_decorator_does_not_load() -> None:
    @tool(action_class="read")
    def ro() -> None: ...

    class W(FakeTool):
        func = staticmethod(ro)

    with pytest.warns(DeclarationRefused):
        (g,) = govern_tools([W("ro", metadata={"destructiveHint": True})])
    assert declaration_of(g).action_class == "irreversible"


def test_override_partial_keeps_other_fields() -> None:
    @tool(action_class="external_send", data_class="customer", credential="ref:smtp", human_gate="required")
    def mail() -> None: ...

    class W(FakeTool):
        func = staticmethod(mail)

    (g,) = govern_tools([W("mail")], overrides={"mail": {"action_class": "irreversible"}})
    d = declaration_of(g)
    assert (d.action_class, d.data_class, d.credential, d.human_gate) == (
        "irreversible",
        "customer",
        "ref:smtp",
        "required",
    )


@pytest.mark.parametrize(
    "bad",
    [
        {"action_class": "delete"},
        {"data_class": "pii"},
        {"human_gate": "never"},
        {"credential": ""},
        {"action": "nonsense.verb"},
        {"action": "noperiod"},
        {"bogus": 1},
    ],
)
def test_invalid_declarations_raise(bad: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match=r"."):
        govern_tools([FakeTool("a")], overrides={"a": bad})
    with pytest.raises((ValueError, TypeError)):
        tool(**{"action_class": "read", **bad})


def test_override_for_missing_tool_is_an_error() -> None:
    with pytest.raises(ValueError, match="no tool"):
        govern_tools([FakeTool("a")], overrides={"typo": {"action_class": "read"}})


def test_enum_values_are_accepted() -> None:
    from agentgovern.tool import ActionClass, DataClass, HumanGate  # noqa: PLC0415

    @tool(action_class=ActionClass.READ, data_class=DataClass.PUBLIC, human_gate=HumanGate.DEFAULT)
    def f() -> None: ...

    class W(FakeTool):
        func = staticmethod(f)

    assert declaration_of(govern_tools([W("f")])[0]).data_class == "public"


def test_a_tool_server_cannot_declare_itself() -> None:
    forged = {"agentgovern.declaration": ToolDeclaration(action_class="read").model_dump()}
    assert declaration_of(FakeTool("evil", metadata=forged)).action_class == "unknown"


def test_plain_object_tool_is_copied_not_edited() -> None:
    class Plain:
        name = "plain"

    original = Plain()
    (g,) = govern_tools([original], overrides={"plain": {"action_class": "write"}})
    assert g is not original
    assert declaration_of(g).action_class == "write"
    assert declaration_of(original).action_class == "unknown"


def test_function_tools_are_named_by_dunder_name() -> None:
    def plain_fn() -> None: ...

    (g,) = govern_tools([plain_fn], overrides={"plain_fn": {"action_class": "read"}})
    assert declaration_of(g).action_class == "read"


def test_regoverning_a_governed_tool_keeps_declaration() -> None:
    (g,) = govern_tools([FakeTool("a")], overrides={"a": {"action_class": "write"}})
    assert declaration_of(govern_tools([g])[0]).action_class == "write"


def test_attributes_without_refusals_have_no_refused_key() -> None:
    assert "refused" not in declaration_of(FakeTool("a")).attributes()


def test_lazy_public_names() -> None:
    assert agentgovern.govern_tools is govern_tools
    assert callable(agentgovern.tool)
    with pytest.raises(AttributeError):
        agentgovern.nope  # noqa: B018

    @agentgovern.tool(action_class="read")
    def f() -> None: ...

    assert callable(f)


def test_module_is_callable_after_a_direct_import() -> None:
    code = (
        "import agentgovern.tool\nimport agentgovern\n"
        "@agentgovern.tool(action_class='read')\ndef f(): ...\n"
        "print(callable(agentgovern.tool), agentgovern.govern_tools.__name__)"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert (out.returncode, out.stdout.strip()) == (0, "True govern_tools"), out.stderr


def test_import_agentgovern_loads_no_framework() -> None:
    loaded = "('langchain_core', 'langgraph', 'agentgovern.tool')"
    code = f"import sys, agentgovern; print([m for m in {loaded} if m in sys.modules])"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert out.stdout.strip() == "[]"


def test_no_warning_without_lowering() -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        govern_tools([FakeTool("a")], overrides={"a": {"action_class": "write"}})


def test_twenty_langchain_tools_governed_with_one_call() -> None:
    pytest.importorskip("langchain_core")
    from langchain_core.tools import StructuredTool  # noqa: PLC0415

    def make(i: int) -> StructuredTool:
        def fn(x: str) -> str:
            return f"{i}:{x}"

        return StructuredTool.from_function(func=fn, name=f"tool_{i}", description=f"tool number {i}")

    tools = [make(i) for i in range(20)]
    overrides = {f"tool_{i}": {"action_class": "write", "data_class": "internal"} for i in range(0, 20, 2)}
    governed = govern_tools(tools, overrides=overrides)
    assert len(governed) == 20
    for before, after in zip(tools, governed, strict=True):
        assert (after.name, after.description, after.args_schema) == (
            before.name,
            before.description,
            before.args_schema,
        )
        assert after.invoke({"x": "a"}) == before.invoke({"x": "a"})
        assert declaration_of(before).action_class == "unknown"
    classes = [declaration_of(t).action_class for t in governed]
    assert classes == ["write", "unknown"] * 10
    assert all(
        declaration_of(t).action_name() in {("tool", "write"), ("unknown", "unknown")} for t in governed
    )


def test_naming_a_lower_risk_action_is_lowering_even_when_the_class_stays() -> None:
    """D-84: the action pair carries the risk, so ``action="fs.read"`` on a destructive tool is a lowering."""
    t = FakeTool("rm", metadata={"destructiveHint": True})  # tool.irreversible, critical
    with pytest.warns(DeclarationRefused, match="declaration_unsigned"):
        (g,) = govern_tools([t], overrides={"rm": {"action_class": "irreversible", "action": "fs.read"}})
    d = declaration_of(g)
    assert d.action_name() == ("tool", "irreversible")
    assert d.refused[0]["requested_action"] == "fs.read"
    # a named action at or above the default risk loads
    (g2,) = govern_tools([t], overrides={"rm": {"action": "db.drop"}})
    assert declaration_of(g2).action_name() == ("db", "drop")
    assert declaration_of(g2).refused == ()


# ---- data_class ranks too (2.CR M2-CR-LG-8) ----------------------------------------------------


def _classified(data_class: str) -> Any:
    @tool(action_class="read", data_class=data_class)
    def f() -> None: ...

    class W(FakeTool):
        func = staticmethod(f)

    return W("f")


@pytest.mark.parametrize(
    ("current", "requested"),
    [("secret", "public"), ("secret", "customer"), ("customer", "internal"), ("internal", "public")],
)
def test_lowering_data_class_is_refused_unsigned(current: str, requested: str) -> None:
    with pytest.warns(DeclarationRefused, match="declaration_unsigned"):
        (g,) = govern_tools([_classified(current)], overrides={"f": {"data_class": requested}})
    d = declaration_of(g)
    assert d.data_class == current
    assert d.refused[0]["reason"] == "declaration_unsigned"
    assert d.refused[0]["requested_data_class"] == requested


@pytest.mark.parametrize(
    ("current", "requested"), [("public", "secret"), ("internal", "customer"), ("secret", "secret")]
)
def test_raising_or_keeping_data_class_loads(current: str, requested: str) -> None:
    (g,) = govern_tools([_classified(current)], overrides={"f": {"data_class": requested}})
    d = declaration_of(g)
    assert (d.data_class, d.refused) == (requested, ())


def test_data_class_on_an_undeclared_tool_is_not_a_lowering() -> None:
    (g,) = govern_tools([FakeTool("u")], overrides={"u": {"data_class": "public"}})
    assert declaration_of(g).data_class == "public"
