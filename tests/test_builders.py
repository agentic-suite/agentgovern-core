"""Action and context builders (2.23, BX-2, D-65): config to RunContext, tool call to Action."""

from __future__ import annotations

import subprocess
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from langchain_core.tools import tool as lc_tool

import agentgovern
from agentgovern import builders
from agentgovern.context import RunContext, valid_traceparent
from agentgovern.decide.engine import default_decider
from agentgovern.decision import Outcome
from agentgovern.errors import AgentgovernError
from agentgovern.tool import govern_tools
from tests.decide.preset_support import assert_preset

pytestmark = pytest.mark.req("BX-2")

TP = "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"


@agentgovern.tool(action_class="irreversible", data_class="customer", action="payment.refund")
def refund(order_id: str) -> str:
    return order_id


def _from(cfg: dict[str, Any] | None, **kw: Any) -> RunContext:
    return builders.context_from_config(cfg, agent="bot", **kw)


def _ulid_to_int(text: str) -> int:
    alphabet = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
    value = 0
    for ch in text:
        value = value * 32 + alphabet.index(ch)
    return value


def test_thread_id_is_session_verbatim() -> None:
    ctx = _from({"configurable": {"thread_id": "Thread 42"}})
    assert ctx.session_id == "Thread 42"
    assert ctx.harness.name == "langgraph"
    assert "session_source" not in ctx.labels
    assert ctx.parent_run_id is None


def test_missing_thread_id_generates_session() -> None:
    a, b = _from(None), _from({})
    assert a.labels["session_source"] == "generated"
    assert a.session_id != b.session_id


def test_run_id_is_same_bits_as_ulid() -> None:
    u = uuid.uuid4()
    ctx = _from({"run_id": u, "configurable": {"thread_id": "t"}})
    assert _ulid_to_int(ctx.run_id) == u.int
    assert _from({"run_id": str(u), "configurable": {"thread_id": "t"}}).run_id == ctx.run_id


def test_non_uuid_run_id_gets_derived_id() -> None:
    cfg = {"run_id": "not-a-uuid", "configurable": {"thread_id": "t"}}
    assert _from(cfg).run_id == _from(cfg).run_id


def test_checkpoint_ns_levels_are_children() -> None:
    def at(ns: str) -> RunContext:
        return _from({"configurable": {"thread_id": "t", "checkpoint_ns": ns}})

    root, child, grand = at(""), at("sub:aaa"), at("sub:aaa|inner:bbb")
    assert root.parent_run_id is None
    assert child.parent_run_id == root.run_id
    assert grand.parent_run_id == child.run_id
    assert {root.session_id, child.session_id, grand.session_id} == {"t"}


def test_checkpoint_ns_top_level_key_with_generated_session() -> None:
    ctx = _from({"checkpoint_ns": "x:1"})
    assert ctx.parent_run_id is not None
    assert ctx.labels["session_source"] == "generated"


def test_end_user_version_and_traceparent() -> None:
    ctx = _from({"configurable": {"thread_id": "t"}}, version="2.1", end_user="u-9", traceparent=TP)
    assert ctx.labels["agent_version"] == "2.1"
    assert ctx.labels["end_user"] == "u-9"
    assert ctx.traceparent == TP


def test_invalid_traceparent_dropped() -> None:
    assert builders.context(agent="bot", session_id="s", traceparent="junk").traceparent is None


def test_invalid_agent_name_rejected() -> None:
    with pytest.raises(AgentgovernError):
        builders.context(agent="bad name!", session_id="s")


def _fake_otel(monkeypatch: pytest.MonkeyPatch, span: Any) -> None:
    fake = SimpleNamespace(get_current_span=lambda: SimpleNamespace(get_span_context=lambda: span))
    monkeypatch.setitem(sys.modules, "opentelemetry.trace", fake)


def test_otel_span_wins_over_argument(monkeypatch: pytest.MonkeyPatch) -> None:
    trace_id = int("0af7651916cd43dd8448eb211c80319c", 16)
    _fake_otel(
        monkeypatch,
        SimpleNamespace(is_valid=True, trace_id=trace_id, span_id=0xB7AD6B7169203331, trace_flags=1),
    )
    other = "00-11111111111111111111111111111111-2222222222222222-01"
    ctx = builders.context(agent="bot", session_id="s", traceparent=other)
    assert ctx.traceparent == TP
    assert valid_traceparent(ctx.traceparent)


def test_otel_invalid_span_falls_back_to_argument(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_otel(monkeypatch, SimpleNamespace(is_valid=False))
    assert builders.context(agent="bot", session_id="s", traceparent=TP).traceparent == TP


def test_otel_absent_or_broken_is_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "opentelemetry.trace", None)  # the import fails
    assert builders.context(agent="bot", session_id="s", traceparent=TP).traceparent == TP


def test_action_uses_declaration() -> None:
    ctx = builders.context(agent="bot", session_id="s", end_user="u-1")
    call = {"name": "refund", "args": {"order_id": "o1"}, "id": "call_7", "type": "tool_call"}
    action = builders.action_from_tool_call(call, tool=refund, ctx=ctx)
    assert action.id == "call_7"
    assert (action.action.domain, action.action.verb) == ("payment", "refund")
    assert action.resource.data_class == "customer"
    decl = action.resource.attributes["declaration"]
    assert decl["action_class"] == "irreversible"
    assert decl["source"] == "builder"
    assert action.principal.on_behalf_of == "u-1"
    assert action.principal.agent_id == "bot"
    assert action.ctx == ctx
    assert action.producer.kind == "sdk"


def test_action_without_action_name_is_tool_class() -> None:
    @agentgovern.tool(action_class="write")
    def note(text: str) -> str:
        return text

    ctx = builders.context(agent="bot", session_id="s")
    action = builders.action_from_tool_call(
        {"name": "note", "args": {"text": "x"}, "id": "c"}, tool=note, ctx=ctx
    )
    assert (action.action.domain, action.action.verb) == ("tool", "write")


def test_undeclared_or_missing_tool_is_unknown() -> None:
    ctx = builders.context(agent="bot", session_id="s")
    for tool in (None, object()):
        action = builders.action_from_tool_call({"name": "mystery", "args": {}}, tool=tool, ctx=ctx)
        assert (action.action.domain, action.action.verb) == ("unknown", "unknown")
        assert action.id  # generated when the call has no id
    assert "declaration" not in builders.action_from_tool_call({"name": "m"}, ctx=ctx).resource.attributes


def test_odd_call_shapes_fail_closed() -> None:
    ctx = builders.context(agent="bot", session_id="s")
    action = builders.action_from_tool_call({"args": "not a mapping"}, tool=refund, ctx=ctx)
    assert action.arguments == {}
    assert action.resource.attributes["raw_tool"] == ""


def test_langchain_tool_declared_through_govern_tools() -> None:
    @lc_tool
    def search_docs(query: str) -> str:
        """Search."""
        return query

    (governed,) = govern_tools([search_docs], overrides={"search_docs": {"action_class": "read"}})
    ctx = _from({"configurable": {"thread_id": "t-1"}})
    call = {"name": "search_docs", "args": {"query": "q"}, "id": "c1"}
    action = builders.action_from_tool_call(call, tool=governed, ctx=ctx)
    assert (action.action.domain, action.action.verb) == ("tool", "read")
    assert action.ctx.session_id == "t-1"


def test_custom_loop_guarded_call_in_five_lines(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("AGENTGOVERN_HOME", str(tmp_path / "store"))  # an empty store, not the user's
    monkeypatch.delenv("AGENTGOVERN_POLICY_PATH", raising=False)
    # D-65: the four lines below are the whole guarded call (no hand-built agentgovern object).
    ctx = agentgovern.context(agent="my-agent", version="1", session_id="s-1")
    call = {"name": "refund", "args": {"order_id": "o1"}, "id": "c1"}
    action = agentgovern.action_from_tool_call(call, tool=refund, ctx=ctx)
    decision = default_decider().decide(action, ctx)
    assert_preset(decision, Outcome.ASK)  # an empty store: the balanced preset asks for a refund
    assert action.ctx.session_id == "s-1"


def test_public_names_resolve_lazily() -> None:
    assert agentgovern.action_from_tool_call is builders.action_from_tool_call
    assert agentgovern.context_from_config is builders.context_from_config
    assert agentgovern.context(agent="a", session_id="s").session_id == "s"


def test_import_agentgovern_is_light() -> None:
    code = (
        "import sys, agentgovern; agentgovern.context_from_config; "
        "print([m for m in ('langchain_core', 'langgraph', 'opentelemetry') if m in sys.modules])"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


def test_context_is_the_same_object_on_first_and_later_access() -> None:
    """``agentgovern.context`` is the callable module on every access, not a function on the first."""
    code = (
        "import agentgovern; first = agentgovern.context; "
        "import agentgovern.context as m; second = agentgovern.context; "
        "print(first is m, second is m, first(agent='a').harness.name.value, hasattr(first, 'RunContext'))"
    )
    out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "True True raw True"
