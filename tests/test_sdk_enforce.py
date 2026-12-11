"""The custom-loop API: ``enforce``, ``aenforce`` and ``Refused`` (3.23, BX-4, Q22; design/decide.md §15.3).

``enforce`` decides like ``evaluate`` and raises :class:`agentgovern.Refused` unless the outcome is
``allow`` or ``redact``. ``evaluate`` keeps returning a Decision and never raises.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import agentgovern
from agentgovern import builders, sdk
from agentgovern.action import Action, Principal, Producer, ProducerKind, RawCall, normalize
from agentgovern.context import RunContext
from agentgovern.decide import refusal as rf
from agentgovern.decision import Criticality, Decision, Outcome
from agentgovern.layout import ensure_store
from tests.intake.hook_support import FixedDecider

pytestmark = pytest.mark.req("BX-4", "EN-1", "IN-30")

PRODUCER = Producer(kind=ProducerKind.SDK, name="agentgovern", version="0.0.1")
TABLE = {"Read": "fs.read", "Write": "fs.write"}
CANARY = "CANARYenforce91"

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


class WritesDenied:
    """A policy in miniature: ``fs.write`` is denied by a rule, every other action is allowed."""

    def decide(self, action: Action, ctx: RunContext) -> Decision:
        if (action.action.domain, action.action.verb) == ("fs", "write"):
            return Decision(
                outcome=Outcome.DENY,
                reason_code="policy_match",
                criticality=Criticality.HIGH,
                explanation="Denied by rule deny.writes for fs.write.",
                matched_rule="deny.writes",
            )
        return Decision(
            outcome=Outcome.ALLOW, reason_code="policy_match", criticality=Criticality.LOW, explanation="ok"
        )


def make_action(tool: str = "Read", call_id: str = "c1", **arguments: Any) -> Action:
    ctx = builders.context(agent="a", session_id="s1")
    return normalize(
        RawCall(
            source="sdk",
            tool=tool,
            arguments=arguments or {"file_path": "/work/f.txt"},
            id=call_id,
            principal=Principal(agent_id=ctx.agent_id),
            ctx=ctx,
            producer=PRODUCER,
            harness_table=TABLE,
        )
    )


@pytest.fixture
def configured(tmp_path: Path) -> Iterator[Any]:
    def use(decider: Any) -> Path:
        store = tmp_path / "store"
        sdk.configure(store=store, decider=decider)
        return store

    yield use
    sdk.configure()  # closes the engine and frees the writer lock


def records(store: Path) -> list[dict[str, Any]]:
    sdk.configure(store=store)
    lines: list[dict[str, Any]] = []
    for file in sorted((store / "ledger").rglob("*.jsonl")):
        lines += [json.loads(x) for x in file.read_text().splitlines() if x.strip()]
    return [r for r in lines if r["type"] in {"agentgovern.decision.evaluated.v1", "agentgovern.denied.v1"}]


# ---- enforce ----------------------------------------------------------------------------------


@pytest.mark.parametrize("outcome", [Outcome.ALLOW, Outcome.REDACT])
def test_enforce_returns_the_decision_when_the_call_may_run(configured: Any, outcome: Outcome) -> None:
    configured(FixedDecider(outcome))
    decision = agentgovern.enforce(make_action())
    assert decision.outcome is outcome


def test_enforce_raises_refused_with_the_decision_and_the_refusal(configured: Any) -> None:
    store = configured(WritesDenied())
    with pytest.raises(agentgovern.Refused) as caught:
        agentgovern.enforce(make_action("Write", file_path=f"/work/{CANARY}.txt", content=CANARY))
    exc = caught.value
    assert (exc.decision.outcome, exc.decision.reason_code) == (Outcome.DENY, "policy_match")
    assert exc.decision.matched_rule == "deny.writes"  # the operator keeps the details
    assert exc.refusal == rf.refusal_for(exc.decision)
    assert str(exc) == rf.render_text(exc.refusal)
    assert "deny.writes" not in str(exc)  # the agent never sees the rule id (Q21)
    assert CANARY not in str(exc) + exc.refusal.model_dump_json()  # nor argument text (BX-4)
    assert [r["type"] for r in records(store)] == ["agentgovern.denied.v1"]  # recorded before it raised


@pytest.mark.parametrize(
    ("decider", "code", "retryable"),
    [
        (FixedDecider(Outcome.ASK), "human_approval_required", False),  # no roster: the store owner answers
        (FixedDecider(Outcome.STOP), "policy_match", False),
        (FixedDecider(None), "engine_unavailable", True),
    ],
)
def test_every_refusal_is_one_typed_exception(
    configured: Any, decider: Any, code: str, retryable: bool
) -> None:
    configured(decider)
    with pytest.raises(agentgovern.Refused) as caught:
        agentgovern.enforce(make_action())
    assert (caught.value.refusal.code, caught.value.refusal.retryable) == (code, retryable)


def test_an_ask_a_person_can_answer_is_refused_human_approval_required_and_names_the_request(
    tmp_path: Path,
) -> None:
    sdk.configure(store=with_roster(tmp_path / "store"), decider=FixedDecider(Outcome.ASK))
    try:
        with pytest.raises(agentgovern.Refused) as caught:
            agentgovern.enforce(make_action())
    finally:
        sdk.configure()
    refusal = caught.value
    assert (refusal.refusal.code, refusal.refusal.retryable) == ("human_approval_required", False)
    assert (refusal.decision.ask_id or "").startswith("req_")


def test_a_failure_to_record_is_refused_not_raised_as_another_error(tmp_path: Path) -> None:
    blocked = tmp_path / "blocked"
    blocked.write_text("a file, not a directory")
    sdk.configure(store=blocked, decider=FixedDecider(Outcome.ALLOW))
    try:
        with pytest.raises(agentgovern.Refused) as caught:
            agentgovern.enforce(make_action())
    finally:
        sdk.configure()
    assert caught.value.refusal.code == "audit_sink_error"


def test_a_value_that_is_not_an_action_is_refused(configured: Any) -> None:
    configured(FixedDecider(Outcome.ALLOW))
    with pytest.raises(agentgovern.Refused) as caught:
        agentgovern.enforce({"tool": "x"})  # type: ignore[arg-type]
    assert caught.value.refusal.code == "intake_adapter_failed"


def test_evaluate_still_returns_a_deny_and_never_raises(configured: Any) -> None:
    configured(WritesDenied())
    assert agentgovern.evaluate(make_action("Write")).outcome is Outcome.DENY


def test_a_retried_call_records_the_allow_that_lets_the_tool_run(configured: Any) -> None:
    """M3-CR-REF-7: the refusal says ``retryable=true``; the loop retries the same Action, as told. The
    allow it then gets is recorded, not dropped as a duplicate of the first deny."""
    decider = FixedDecider(None)  # the engine fails once: engine_unavailable
    store = configured(decider)
    action = make_action()
    with pytest.raises(agentgovern.Refused) as caught:
        agentgovern.enforce(action)
    assert caught.value.refusal.retryable
    decider.outcome = Outcome.ALLOW
    assert agentgovern.enforce(action).outcome is Outcome.ALLOW
    got = [(r["type"], r["payload"]["decision"]["outcome"]) for r in records(store)]
    assert got == [("agentgovern.denied.v1", "deny"), ("agentgovern.decision.evaluated.v1", "allow")]


# ---- 3.23: a custom loop replans around a refusal ------------------------------------------------


def test_a_custom_loop_reads_the_refusal_and_takes_a_permitted_action(configured: Any) -> None:
    """The loop hands ``str(exc)`` to the model as the tool result; the model reads ``retryable=false``
    and reads the file instead of writing it. No exception leaves the loop."""
    configured(WritesDenied())
    write, read = make_action("Write", "c1", file_path="/work/out.txt"), make_action("Read", "c2")

    def model(last: str | None) -> Action | None:
        """A scripted model: write; if refused and not retryable, read instead; then stop."""
        if last is None:
            return write
        if last.startswith("agentgovern refused this action") and last.endswith("retryable=false"):
            return read
        return None

    transcript: list[str] = []
    last: str | None = None
    while (action := model(last)) is not None:
        try:
            agentgovern.enforce(action)
            last = f"ran {action.action.domain}.{action.action.verb}"
        except agentgovern.Refused as exc:
            last = str(exc)  # the tool result the model reads
        transcript.append(last)
    assert transcript[0].startswith("agentgovern refused this action (policy_match).")
    assert transcript[1:] == ["ran fs.read"]


# ---- aenforce ---------------------------------------------------------------------------------


def test_aenforce_is_the_async_twin(configured: Any) -> None:
    configured(WritesDenied())
    assert asyncio.run(agentgovern.aenforce(make_action())).outcome is Outcome.ALLOW
    with pytest.raises(agentgovern.Refused):
        asyncio.run(agentgovern.aenforce(make_action("Write")))


# ---- the public surface (Q22, D-78) --------------------------------------------------------------


def test_the_names_are_public_and_lazy() -> None:
    assert agentgovern.enforce is sdk.enforce
    assert agentgovern.aenforce is sdk.aenforce
    assert agentgovern.Refused is rf.Refused
    assert issubclass(agentgovern.Refused, Exception)
    assert inspect.iscoroutinefunction(sdk.aenforce)
    assert not inspect.iscoroutinefunction(sdk.enforce)


def test_importing_agentgovern_or_refused_stays_light() -> None:
    code = (
        "import sys, agentgovern;"
        "a = [m for m in ('agentgovern.sdk', 'agentgovern.decide.refusal') if m in sys.modules];"
        "agentgovern.Refused;"
        "heavy = ('agentgovern.sdk', 'agentgovern.intake', 'cedarpy', 'langgraph');"
        "b = [m for m in heavy if m in sys.modules];"
        "print(a, b); sys.exit(1 if a or b else 0)"
    )
    done = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stdout + done.stderr
