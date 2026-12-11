"""The Python SDK conformance pack: evaluate, ask, trace_agent and spans (2.11, IN-30, design §13)."""

from __future__ import annotations

import asyncio
import inspect
import json
import subprocess
import sys
import textwrap
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import agentgovern
from agentgovern import builders, sdk
from agentgovern.action import Action, Principal, Producer, ProducerKind, RawCall, normalize
from agentgovern.decision import Outcome
from agentgovern.errors import AgentgovernError
from agentgovern.intake import library
from agentgovern.layout import ensure_store
from tests.decide.preset_support import assert_preset
from tests.intake.hook_support import FixedDecider

pytestmark = pytest.mark.req("IN-30")

PRODUCER = Producer(kind=ProducerKind.SDK, name="agentgovern", version="0.0.1")

ROSTER = (
    '[approval.roster.owners]\nmembers = ["alice"]\n'
    '[approval.class.irreversible]\nttl = 300\nroster = "owners"\n'
)


def with_roster(path: Path) -> Path:
    """A store whose config names who can answer an approval request (IN-65: no roster, no request)."""
    ensure_store(path)
    config = path / "config.toml"
    config.write_text(ROSTER)
    config.chmod(0o600)
    return path


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Path]:
    path = tmp_path / "store"
    sdk.configure(store=path, decider=FixedDecider(Outcome.ALLOW))
    yield path
    sdk.configure()  # closes the engine and frees the writer lock


def make_action(ctx: Any = None, call_id: str = "c1", **arguments: Any) -> Action:
    ctx = ctx or builders.context(agent="a", session_id="s1")
    return normalize(
        RawCall(
            source="sdk",
            tool="Read",
            arguments=arguments or {"file_path": "/work/f.txt"},
            id=call_id,
            principal=Principal(agent_id=ctx.agent_id),
            ctx=ctx,
            producer=PRODUCER,
            harness_table={"Read": "fs.read"},
        )
    )


def records(path: Path) -> list[dict[str, Any]]:
    sdk.configure(store=path)  # close the engine: the lines are on disk before it returns
    lines: list[dict[str, Any]] = []
    for file in sorted((path / "ledger").rglob("*.jsonl")):
        lines += [json.loads(x) for x in file.read_text().splitlines() if x.strip()]
    return [
        r
        for r in lines
        if r["type"].startswith("agentgovern.") and not r["type"].startswith("agentgovern.ledger.")
    ]


def kinds(rows: list[dict[str, Any]]) -> list[str]:
    return [r["type"].removeprefix("agentgovern.").removesuffix(".v1") for r in rows]


# ---- evaluate ---------------------------------------------------------------------------------


def test_evaluate_decides_and_records_the_decision(store: Path) -> None:
    decision = agentgovern.evaluate(make_action())
    assert decision.outcome is Outcome.ALLOW
    rows = records(store)
    assert kinds(rows) == ["decision.evaluated"]
    assert rows[0]["payload"]["enforced_by"] == "none"
    assert rows[0]["ctx"]["session_id"] == "s1"


def test_the_default_decider_of_an_empty_store_decides_with_the_posture_preset(tmp_path: Path) -> None:
    sdk.configure(store=tmp_path / "store")
    try:
        decision = agentgovern.evaluate(make_action())
    finally:
        rows = records(tmp_path / "store")
    assert_preset(decision, Outcome.ALLOW)  # the balanced preset allows a read
    loaded, decided = rows  # the preset's load, then one decision record (design/decide.md §20)
    assert (loaded["type"], loaded["payload"]["source"]) == ("agentgovern.policy-loaded.v1", "preset")
    assert decided["payload"]["decision"]["policy"]["hash"] == loaded["payload"]["policy"]["hash"]


def test_evaluate_uses_the_trace_context_over_the_action_context(store: Path) -> None:
    with agentgovern.trace_agent("triage", "1.2", session_id="traced") as run:
        agentgovern.evaluate(make_action())
    assert run.ctx is not None
    rows = [r for r in records(store) if r["type"].endswith("decision.evaluated.v1")]
    assert rows[0]["ctx"]["session_id"] == "traced"
    assert rows[0]["ctx"]["run_id"] == run.ctx.run_id


def test_an_error_in_the_decider_is_a_deny(tmp_path: Path) -> None:
    sdk.configure(store=tmp_path / "s", decider=FixedDecider(None))
    try:
        decision = agentgovern.evaluate(make_action())
    finally:
        sdk.configure()
    assert (decision.outcome, decision.reason_code) == (Outcome.DENY, "engine_unavailable")


def test_an_unusable_store_is_a_deny_with_audit_sink_error(tmp_path: Path) -> None:
    blocked = tmp_path / "blocked"
    blocked.write_text("a file, not a directory")
    sdk.configure(store=blocked, decider=FixedDecider(Outcome.ALLOW))
    try:
        decision = agentgovern.evaluate(make_action())
    finally:
        sdk.configure()
    assert (decision.outcome, decision.reason_code) == (Outcome.DENY, "audit_sink_error")


class NewerDaemon:
    """An engine whose writer answers with a reason code this version's registry does not know."""

    def call(self, op: str, **body: Any) -> dict[str, Any]:
        raise library.LibraryError("reason_from_a_newer_daemon")


def test_a_failure_with_an_unknown_reason_code_is_still_a_deny_that_keeps_the_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sdk, "_engine", NewerDaemon)
    decision = agentgovern.evaluate(make_action())
    assert (decision.outcome, decision.reason_code) == (Outcome.DENY, "reason_from_a_newer_daemon")
    assert decision.explanation == "The call was refused."  # no registry summary to show
    with pytest.raises(agentgovern.Refused) as refused:
        agentgovern.enforce(make_action())
    assert refused.value.refusal.code == "reason_from_a_newer_daemon"


def test_a_value_that_is_not_an_action_is_a_deny(store: Path) -> None:
    decision = agentgovern.evaluate({"tool": "x"})  # type: ignore[arg-type]
    assert decision.outcome is Outcome.DENY


def test_an_ask_outcome_is_never_an_allow_and_raises_a_request_when_someone_can_answer(
    tmp_path: Path,
) -> None:
    sdk.configure(store=with_roster(tmp_path / "s"), decider=FixedDecider(Outcome.ASK))
    try:
        decision = agentgovern.evaluate(make_action())
    finally:
        sdk.configure()
    assert (decision.outcome, decision.reason_code) == (Outcome.DENY, "human_approval_required")
    assert (decision.ask_id or "").startswith("req_")  # the refusal names the request a person can answer


def test_an_ask_outcome_with_no_roster_is_answered_by_the_store_owner(tmp_path: Path) -> None:
    """The default roster is the store owner (AP-79): an ask is raised, not denied for want of an approver."""
    sdk.configure(store=tmp_path / "s", decider=FixedDecider(Outcome.ASK))  # no roster configured
    try:
        decision = agentgovern.evaluate(make_action())
    finally:
        sdk.configure()
    assert (decision.outcome, decision.reason_code) == (Outcome.DENY, "human_approval_required")
    assert (decision.ask_id or "").startswith("req_")


def test_the_async_twin_gives_the_same_answer(store: Path) -> None:
    assert asyncio.run(agentgovern.aevaluate(make_action())).outcome is Outcome.ALLOW


# ---- ask --------------------------------------------------------------------------------------


def test_ask_on_an_unusable_store_resolves_deny_with_audit_sink_error(tmp_path: Path) -> None:
    blocked = tmp_path / "blocked"
    blocked.write_text("x")
    sdk.configure(store=blocked)
    try:
        resolved = agentgovern.ask(make_action()).wait_sync()
    finally:
        sdk.configure()
    assert (resolved.outcome, resolved.reason_code) == ("deny", "audit_sink_error")


def test_ask_refuses_a_value_that_is_not_an_action_like_evaluate(store: Path) -> None:
    not_an_action: Any = {"tool": "x"}
    request = agentgovern.ask(not_an_action, expires_in=60)
    resolved = request.wait_sync()
    assert (resolved.outcome, resolved.reason_code) == ("deny", "intake_adapter_failed")
    assert resolved.reason_code == agentgovern.evaluate(not_an_action).reason_code  # docs/guides/library.md
    assert (request.request_id, request.action_id, request.expires_in) == ("unrecorded", "", 60)
    assert records(store) == []  # nothing was decided, so nothing was recorded


def test_ask_rejects_a_bad_expiry(store: Path) -> None:
    with pytest.raises(ValueError, match="expires_in"):
        agentgovern.ask(make_action(), expires_in=0)


# The approval path itself (a request, wait, cancel, the policy-deny rule) is tested in
# tests/approve/test_sdk_ask.py against the approval frames; the end-to-end run is the LangGraph and
# Claude Code approve legs (tests/approve/test_langgraph_approve.py, test_claude_code_approve.py).


# ---- trace_agent and spans --------------------------------------------------------------------


def test_trace_agent_writes_a_run_and_spans_name_their_parent(store: Path) -> None:
    with (
        agentgovern.trace_agent("triage", "1.2"),
        agentgovern.span("plan", "outline") as outer,
        agentgovern.span("tool", "lookup") as inner,
    ):
        pass
    rows = records(store)
    assert kinds(rows) == ["run.started", "step", "step", "run.ended"]
    assert rows[0]["payload"]["name"] == "triage"
    assert rows[0]["payload"]["version"] == "1.2"
    inner_row, outer_row = rows[1]["payload"], rows[2]["payload"]
    assert inner_row["span_id"] == inner.span_id
    assert inner_row["parent_span_id"] == outer.span_id
    assert "parent_span_id" not in outer_row
    assert (inner_row["step_type"], inner_row["status"]) == ("tool", "ok")
    assert inner_row["duration_ms"] >= 0
    assert rows[3]["payload"]["status"] == "ok"
    assert len({r["ctx"]["run_id"] for r in rows}) == 1


def test_an_exception_ends_the_run_and_the_span_as_error_and_propagates(store: Path) -> None:
    with (
        pytest.raises(RuntimeError, match="boom"),
        agentgovern.trace_agent("a"),
        agentgovern.span("tool", "t"),
    ):
        raise RuntimeError("boom")
    rows = records(store)
    assert [r["payload"].get("status") for r in rows] == [None, "error", "error"]


def test_a_nested_run_is_a_child_run_in_the_same_session(store: Path) -> None:
    with agentgovern.trace_agent("outer") as outer, agentgovern.trace_agent("inner") as inner:
        pass
    assert outer.ctx is not None
    assert inner.ctx is not None
    assert inner.ctx.parent_run_id == outer.ctx.run_id
    assert inner.ctx.session_id == outer.ctx.session_id


def test_decorators_work_for_sync_and_async_functions(store: Path) -> None:
    @agentgovern.trace_agent("agent")
    def sync_run() -> str:
        return agentgovern.span("memory", "recall")(lambda: "ok")()

    @agentgovern.span("retrieval", "search")
    async def search() -> str:
        return "hits"

    assert sync_run() == "ok"
    assert sync_run.__name__ == "sync_run"
    assert asyncio.run(search()) == "hits"
    assert inspect.iscoroutinefunction(search)
    types = [r["payload"].get("step_type") for r in records(store) if r["type"].endswith("step.v1")]
    assert types == ["memory", "retrieval"]


def test_async_context_managers(store: Path) -> None:
    async def go() -> None:
        async with agentgovern.trace_agent("a"), agentgovern.span("approval", "gate"):
            await asyncio.sleep(0)

    asyncio.run(go())
    assert kinds(records(store)) == ["run.started", "step", "run.ended"]


def test_a_span_without_a_run_uses_the_default_agent(store: Path) -> None:
    with agentgovern.span("plan", "p"):
        pass
    rows = records(store)
    assert kinds(rows) == ["step"]
    assert rows[0]["ctx"]["session_id"]


def test_bad_names_are_programming_errors(store: Path) -> None:
    with pytest.raises(ValueError, match="kind"):
        agentgovern.span("nope", "x")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="name"):
        agentgovern.span("tool", " ")
    with pytest.raises(ValueError, match="name"):
        agentgovern.trace_agent("")


def test_a_run_that_cannot_be_recorded_does_not_start(tmp_path: Path) -> None:
    blocked = tmp_path / "blocked"
    blocked.write_text("x")
    sdk.configure(store=blocked)
    try:
        with pytest.raises(AgentgovernError) as err, agentgovern.trace_agent("a"):
            pytest.fail("the body must not run")
    finally:
        sdk.configure()
    assert err.value.reason == "audit_sink_error"


# ---- process exit loses no span ---------------------------------------------------------------


def test_process_exit_closes_open_runs_and_spans_as_interrupted(tmp_path: Path) -> None:
    store = tmp_path / "store"
    script = textwrap.dedent(
        """
        import agentgovern
        run = agentgovern.trace_agent("agent").__enter__()
        a = agentgovern.span("plan", "outer"); a.__enter__()
        b = agentgovern.span("tool", "inner"); b.__enter__()
        # the process ends here with all three open
        """
    )
    done = subprocess.run(
        [sys.executable, "-c", script],
        env={"AGENTGOVERN_HOME": str(store), "PATH": "/usr/bin:/bin", "HOME": str(tmp_path)},
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    rows = records(store)
    assert kinds(rows) == ["run.started", "step", "step", "run.ended"]
    assert [r["payload"]["status"] for r in rows[1:]] == ["interrupted"] * 3
    assert [r["payload"]["name"] for r in rows[1:3]] == ["inner", "outer"]


# ---- the public surface -----------------------------------------------------------------------


def test_public_names_load_lazily_and_stop_is_not_one_of_them() -> None:
    for name in ("evaluate", "aevaluate", "ask", "aask", "trace_agent", "span"):
        assert callable(getattr(agentgovern, name))
    with pytest.raises(AttributeError):
        agentgovern.stop  # noqa: B018 - 0.1.1 (IN-30)


def test_every_sync_name_has_an_async_twin() -> None:
    assert inspect.iscoroutinefunction(sdk.aevaluate)
    assert inspect.iscoroutinefunction(sdk.aask)
    assert not inspect.iscoroutinefunction(sdk.evaluate)


def test_no_function_returns_a_secret(store: Path) -> None:
    secret = "sk-ant-api03-" + "A" * 40
    action = make_action(api_key=secret, file_path="/work/f.txt")
    decision = agentgovern.evaluate(action)
    request = agentgovern.ask(action)
    shown = decision.model_dump_json() + request.model_dump_json()
    assert secret not in shown
    assert secret not in json.dumps(records(store))
