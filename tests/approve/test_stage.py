"""6.17 and 6.8 The approval stage is opened one way and works (design/approve.md §5.8, §10.3, §17).

``open_stage`` is the one construction the daemon and the library share (I10). These tests open it over a real
store, ledger and ``FakeClock`` and drive it with ``pump`` (the library's way of running it).
"""

from __future__ import annotations

import inspect
import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from agentgovern import layout
from agentgovern.approve import stage as stage_module
from agentgovern.approve.answer import Arrival
from agentgovern.approve.channels.base import Authenticated
from agentgovern.approve.channels.terminal import TerminalChannel
from agentgovern.approve.flood import DELIVERED_TYPE
from agentgovern.approve.guard import confirmation_phrase
from agentgovern.approve.lifecycle import EXPIRED_TYPE
from agentgovern.approve.scheduler import WARNED_TYPE
from agentgovern.approve.stage import JOB_LOST_TYPE, AnswerEntry, ApprovalStage, open_stage
from agentgovern.clock import FakeClock, TimeGuard
from agentgovern.config import Config, store_approval_routing, store_owner
from agentgovern.errors import AgentgovernError
from agentgovern.record.ledger.writer import Ledger
from tests.approve.intake_support import flood_ask, make_routing
from tests.approve.store.support import START, open_ledger
from tests.approve.support import make_decision

pytestmark = pytest.mark.req("AP-5", "AP-95")


@dataclass
class Staged:
    root: Path
    clock: FakeClock
    ledger: Ledger
    stage: ApprovalStage

    def records(self, type_: str) -> list[dict[str, Any]]:
        found = [json.loads(line) for line in self.ledger.sink.read()]
        return [r for r in found if r["type"] == type_]

    def ask(self, n: int = 1) -> str:
        action, ctx = flood_ask(n)
        return self.stage.intake.raise_request(action, ctx, make_decision()).request_id

    def close(self) -> None:
        self.stage.close()
        self.ledger.close()


def open_staged(root: Path, clock: FakeClock | None = None, **kw: Any) -> Staged:
    layout.ensure_store(root)
    clk = clock if clock is not None else FakeClock(START)
    guard = TimeGuard(clk)
    ledger = open_ledger(root, guard)
    routing = kw.pop("routing", None) or make_routing()
    stage = open_stage(root, Config(), ledger=ledger, guard=guard, routing=lambda: routing, **kw)
    return Staged(root, clk, ledger, stage)


@pytest.fixture
def staged(tmp_path: Path) -> Iterator[Staged]:
    made = open_staged(tmp_path / "store")
    yield made
    made.close()


# ---------------------------------------------------------------- delivery (§17.4)


def test_a_raised_request_is_delivered_once_to_the_terminal(staged: Staged) -> None:
    rid = staged.ask()
    staged.stage.pump()
    staged.stage.pump()  # nothing more is owed
    (event,) = staged.records(DELIVERED_TYPE)
    assert event["payload"] == {
        "request_id": rid,
        "kind": "deliver",
        "channel": "terminal",
        "tier": 1,
        "attempt": 1,
        "wake_up": False,
    }
    assert "claim" not in json.dumps(event)  # the terminal is pull: it opens its own claim


def test_a_restart_does_not_deliver_what_the_ledger_says_was_delivered(tmp_path: Path) -> None:
    first = open_staged(tmp_path / "store")
    first.ask()
    first.stage.pump()
    first.close()
    again = open_staged(tmp_path / "store", first.clock)
    again.stage.pump()
    assert len(again.records(DELIVERED_TYPE)) == 1
    again.close()


def test_a_restart_rebuilds_the_job_a_lost_queue_owed(tmp_path: Path) -> None:
    first = open_staged(tmp_path / "store")
    rid = first.ask()
    first.close()  # the in-process queue, and the delivery job in it, are gone
    again = open_staged(tmp_path / "store", first.clock)
    again.stage.pump()
    (event,) = again.records(DELIVERED_TYPE)
    assert event["payload"]["request_id"] == rid
    again.close()


# ---------------------------------------------------------------- the scheduler (§10.3)


def test_a_pump_expires_a_request_past_its_deadline(staged: Staged) -> None:
    rid = staged.ask()
    staged.stage.pump()
    staged.clock.advance(timedelta(seconds=301))
    staged.stage.pump()
    assert [r["payload"]["request_id"] for r in staged.records(EXPIRED_TYPE)] == [rid]
    record = staged.stage.store.read(rid)
    assert record is not None
    assert record.state.value == "expired"


def test_a_warning_is_recorded_and_delivered_on_the_pump(staged: Staged) -> None:
    rid = staged.ask()
    staged.stage.pump()
    staged.clock.advance(timedelta(seconds=250))  # the class warns 60 s before 300
    staged.stage.pump()
    assert [r["payload"]["request_id"] for r in staged.records(WARNED_TYPE)] == [rid]
    kinds = sorted(r["payload"]["kind"] for r in staged.records(DELIVERED_TYPE))
    assert kinds == ["deliver", "warn"]


def test_a_stage_that_is_pumped_before_any_ask_does_nothing(staged: Staged) -> None:
    staged.stage.pump()
    assert staged.records(DELIVERED_TYPE) == []


# ---------------------------------------------------------------- the answer path (§12.3, §14.4)


def test_the_answer_entry_runs_the_pipeline_for_a_channel_principal(staged: Staged) -> None:
    rid = staged.ask()
    record = staged.stage.store.read(rid)
    assert record is not None
    channel = TerminalChannel()
    principal = Authenticated("alice", channel.name, channel.assurance, "T1", "/dev/ttys001")
    arrival = Arrival(channel=channel.name, principal="alice", peer_uid_ok=True, tty=True)
    claim = staged.stage.answers.open(rid, arrival)
    body = {
        "request_id": rid,
        "claim": claim.wire(),
        "action_identity": record.action_identity,
        "value": "approve",
        "confirmation": confirmation_phrase(record),
    }
    resolution = AnswerEntry(staged.stage.answers, staged.stage.store)(body, claim.wire(), principal)
    assert (resolution.status, resolution.answered_by) == ("approved", "alice")


def test_the_answer_entry_raises_the_pipelines_refusal(staged: Staged) -> None:
    rid = staged.ask()
    record = staged.stage.store.read(rid)
    assert record is not None
    channel = TerminalChannel()
    principal = Authenticated("mallory", channel.name, channel.assurance, "T1", "/dev/ttys001")
    arrival = Arrival(channel=channel.name, principal="alice", peer_uid_ok=True, tty=True)
    claim = staged.stage.answers.open(rid, arrival)
    body = {
        "request_id": rid,
        "claim": claim.wire(),
        "action_identity": record.action_identity,
        "value": "approve",
        "confirmation": confirmation_phrase(record),
    }
    with pytest.raises(AgentgovernError):  # mallory is not on the roster
        AnswerEntry(staged.stage.answers, staged.stage.store)(body, claim.wire(), principal)
    assert staged.stage.store.read(rid).state.value == "pending"  # type: ignore[union-attr]


def test_the_ask_service_of_the_stage_raises_a_producers_request(staged: Staged) -> None:
    from agentgovern.approve.contract import validate_request  # noqa: PLC0415 - next to its only use
    from agentgovern.approve.lifecycle import action_identity, request_action  # noqa: PLC0415
    from tests.approve.support import good_request  # noqa: PLC0415

    service = staged.stage.ask_service(uid=0)
    assert service is not None
    body = good_request()
    body["action_identity"] = action_identity(
        request_action(validate_request(body).request, body["arguments"])
    )  # the identity is the stage's computation (§9.1): a producer's own value must equal it
    record = staged.stage.intake.submit(body)
    assert record.state.value == "pending"
    assert staged.stage.store.get(record.request_id) is not None


# ---------------------------------------------------------------- lost jobs are events (§17.3)


@pytest.mark.parametrize(
    ("cause", "wanted"),
    [
        ("queue_overflow", "overflow"),
        ("unreadable_job_file", "unreadable"),
        ("publish_failed", "publish_failed"),
        ("request_unknown", "request_unknown"),
    ],
)
def test_a_lost_job_is_an_event(staged: Staged, cause: str, wanted: str) -> None:
    lost = stage_module._losses([staged.stage.store])
    lost("deliver", "req_" + "a" * 16, cause)
    (event,) = staged.records(JOB_LOST_TYPE)
    assert event["payload"]["cause"] == wanted
    assert event["payload"]["kind"] == "deliver"
    assert event["payload"]["request_id"] == "req_" + "a" * 16


def test_a_loss_the_schema_has_no_cause_for_is_only_logged(staged: Staged) -> None:
    lost = stage_module._losses([staged.stage.store])
    lost("deliver", "req_" + "a" * 16, "something_else")
    assert staged.records(JOB_LOST_TYPE) == []


# ---------------------------------------------------------------- one construction (I10)


def test_the_daemon_and_the_library_open_the_stage_through_the_one_function() -> None:
    from agentgovern.intake import library  # noqa: PLC0415
    from agentgovern.service import daemon  # noqa: PLC0415

    for module in (daemon, library):
        source = inspect.getsource(module)
        assert "open_stage(" in source, module.__name__
        for part in ("ApprovalIntake(", "Scheduler(", "Consumer(", "AnswerPipeline(", "make_escalate_hook("):
            assert part not in source, f"{module.__name__} builds {part} itself"


# ---------------------------------------------------------------- whose config names the approvers (Q7)


def routing_of(store: Path, tmp_path: Path, *, trusted: bool) -> Any:
    return store_approval_routing(
        store, cwd=tmp_path, home=tmp_path / "home", env={}, trusted_store=trusted, system=None
    )


ROSTER = (
    '[approval.roster.owners]\nmembers = ["alice"]\n'
    '[approval.class.irreversible]\nttl = 300\nroster = "owners"\n'
)


@contextmanager
def store_with_config(tmp_path: Path) -> Iterator[Path]:
    store = tmp_path / "store"
    layout.ensure_store(store)
    config = store / "config.toml"
    config.write_text(ROSTER)
    config.chmod(0o600)
    yield store


def test_a_store_the_user_chose_names_the_approvers(tmp_path: Path) -> None:
    with store_with_config(tmp_path) as store:
        routing = routing_of(store, tmp_path, trusted=True)
    assert routing.classes["irreversible"].tiers[0].members == ("alice",)


def test_a_project_store_never_names_the_approvers(tmp_path: Path) -> None:
    with store_with_config(tmp_path) as store:
        routing = routing_of(store, tmp_path, trusted=False)
    # the project store's roster is not read; the class gets the default, the store owner (AP-79)
    assert routing.classes["irreversible"].tiers[0].members == (store_owner(),)
    assert dict(routing.rosters) == {}


# ------------------------------------------------------------- a ladder needs a store that can escalate (K21)


class NoEscalationStore:
    """A store with every method of the real one but ``advance_tier``: it cannot move a tier."""

    def __init__(self, real: Any) -> None:
        self._real = real

    def __getattr__(self, name: str) -> Any:
        if name == "advance_tier":
            raise AttributeError(name)
        return getattr(self._real, name)


def ladder_routing() -> Any:
    from dataclasses import replace  # noqa: PLC0415

    from agentgovern.config import Tier  # noqa: PLC0415

    base = make_routing()
    tiers = (
        Tier(1, 0, "owners", ("alice",), ("terminal",)),
        Tier(2, 120, "owners", ("alice",), ("terminal",)),
    )
    classes = {name: replace(klass, tiers=tiers) for name, klass in base.classes.items()}
    return replace(base, classes=classes)


def open_over_a_store_that_cannot_escalate(
    root: Path, routing: Any, monkeypatch: pytest.MonkeyPatch
) -> ApprovalStage:
    real_load = stage_module.load_store  # type: ignore[attr-defined]
    monkeypatch.setattr(stage_module, "load_store", lambda *a, **k: NoEscalationStore(real_load(*a, **k)))
    layout.ensure_store(root)
    guard = TimeGuard(FakeClock(START))
    ledger = open_ledger(root, guard)
    try:
        return open_stage(root, Config(), ledger=ledger, guard=guard, routing=lambda: routing)
    finally:
        ledger.close()


def test_a_ladder_over_a_store_that_cannot_escalate_refuses_to_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """K21: the stage does not run with a ladder it cannot climb; it does not drop the escalation silently."""
    with pytest.raises(AgentgovernError) as refused:
        open_over_a_store_that_cannot_escalate(tmp_path / "store", ladder_routing(), monkeypatch)
    assert refused.value.reason == "approval_store_unavailable"


def test_no_ladder_over_a_store_that_cannot_escalate_opens_without_escalation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened = open_over_a_store_that_cannot_escalate(tmp_path / "store", make_routing(), monkeypatch)
    try:
        assert opened.scheduler._escalate is None
    finally:
        opened.close()
