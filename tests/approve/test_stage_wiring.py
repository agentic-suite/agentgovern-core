"""6.17 and 6.8 The daemon and the library wire the approval stage (design/approve.md §5.8, §17, I10).

The daemon serves an ``ask`` raised through the pipeline, answers the ``ask`` socket phase and the
``resolve`` and ``consume`` frames from the one store. The library, with no daemon holding the ledger lock,
opens the same stage and runs it on its worker.
"""

from __future__ import annotations

import shutil
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import agentgovern
from agentgovern import sdk
from agentgovern.approve.flood import DELIVERED_TYPE
from agentgovern.approve.intake import REQUESTED_TYPE
from agentgovern.config import ApprovalRouting
from agentgovern.decision import Outcome
from agentgovern.layout import ensure_store
from tests.intake.hook_support import Daemon, FixedDecider
from tests.test_sdk import make_action

pytestmark = pytest.mark.req("IN-60", "AP-5", "AP-95")

ROSTER = (
    '[approval.roster.owners]\nmembers = ["alice"]\n'
    '[approval.class.irreversible]\nttl = 300\nroster = "owners"\n'
)
NOW_MS = 1_800_000_000_000


@pytest.fixture
def rt(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A short runtime directory, so the daemon's socket path fits AF_UNIX."""
    d = Path(tempfile.mkdtemp(dir="/tmp", prefix="ag"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(d))
    yield d
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def clean() -> Iterator[None]:
    sdk.configure()
    yield
    sdk.configure()


def configured_store(tmp_path: Path) -> Path:
    store = tmp_path / "store"
    ensure_store(store)
    config = store / "config.toml"
    config.write_text(ROSTER)
    config.chmod(0o600)
    return store


def frame(op: str, **body: Any) -> dict[str, Any]:
    return {"library": {"op": op, "observed_at": NOW_MS, **body}}


def library_body(call_id: str = "c1") -> dict[str, Any]:
    action = make_action(call_id=call_id)
    return {"ctx": action.ctx.model_dump(mode="json"), "action": action.model_dump(mode="json")}


# ---------------------------------------------------------------- the daemon


def test_the_daemon_raises_a_request_and_answers_for_it_from_the_one_store(
    rt: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)  # no project store above the cwd: the store's own config is the one read
    store = configured_store(tmp_path)
    body = (
        library_body()
    )  # one call: its run and session are part of the identity an approval binds to (Q4 (c))
    with Daemon(store, decider=FixedDecider(Outcome.ASK)) as d:
        decided = d.send("pre", frame("evaluate", **body))
        decision = decided["payload"]["decision"]
        assert (decision["outcome"], decision["reason_code"]) == ("deny", "human_approval_required")
        rid = decision["ask_id"]
        assert rid.startswith("req_")

        read = d.send("pre", frame("resolve", request_id=rid, read="status"))
        assert read["payload"]["resolution"]["status"] == "pending"
        listed = d.send("ask", {"op": "pending"})
        assert [row["request_id"] for row in listed["payload"]["requests"]] == [rid]

        used = d.send("pre", frame("consume", request_id=rid, **body))
        got = used["payload"]
        assert (got["outcome"], got["reason_code"]) == ("deny", "deny_request_pending")
        time.sleep(0.6)  # the consumer thread runs every 250 ms: the terminal's delivery is due
    records = d.records()
    types = [r["type"] for r in records]
    assert types.count(REQUESTED_TYPE) == 1
    assert types.count(DELIVERED_TYPE) == 1


def test_the_daemon_without_a_roster_raises_the_request_for_the_store_owner(
    rt: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    store = tmp_path / "store"
    ensure_store(store)
    with Daemon(store, decider=FixedDecider(Outcome.ASK)) as d:
        decision = d.send("pre", frame("evaluate", **library_body()))["payload"]["decision"]
    # the default roster is the store owner (AP-79), so somebody can answer: the request is raised
    assert (decision["outcome"], decision["reason_code"]) == ("deny", "human_approval_required")
    assert decision["ask_id"].startswith("req_")


def test_the_daemon_stops_with_the_stage_threads_joined(
    rt: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading  # noqa: PLC0415 - next to its only use

    monkeypatch.chdir(tmp_path)
    store = configured_store(tmp_path)
    with Daemon(store, decider=FixedDecider(Outcome.ASK)):
        pass
    assert [t.name for t in threading.enumerate() if t.name.startswith("agentgovern-approve-")] == []


# ---------------------------------------------------------------- the library (no daemon)


def test_the_library_opens_the_same_stage_and_raises_a_request(
    tmp_path: Path, clean: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    store = configured_store(tmp_path)
    sdk.configure(store=store, decider=FixedDecider(Outcome.ASK))
    action = make_action()  # one call: another make_action() is another run, so another identity (Q4 (c))
    asked = agentgovern.ask(action)
    assert asked.has_request
    assert asked.resolution.status == "pending"
    again = agentgovern.ask(action)
    assert again.request_id == asked.request_id  # the same ask is the same request (IN-63)
    cancelled = asked.cancel()
    assert cancelled.status == "cancelled"


def test_the_library_without_a_roster_raises_the_request_for_the_store_owner(
    tmp_path: Path, clean: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    store = tmp_path / "store"
    ensure_store(store)
    sdk.configure(store=store, decider=FixedDecider(Outcome.ASK))
    asked = agentgovern.ask(make_action())
    assert (asked.has_request, asked.resolution.status) == (True, "pending")  # the store owner can answer


# ---------------------------------------------------------------- a stage that cannot open (§19, I1)


def _never_read() -> ApprovalRouting:
    raise AssertionError("the stage never opened, so its routing is never read")


def _refuse_to_open(*_a: Any, **_k: Any) -> Any:
    from agentgovern.errors import AgentgovernError  # noqa: PLC0415

    raise AgentgovernError(
        "approval_store_unavailable",
        what="The approval store could not be opened",
        now="Nothing was asked",
        next_step="Run agentgovern doctor",
    )


def test_a_daemon_whose_stage_cannot_open_denies_an_ask_with_approval_store_unavailable(
    rt: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agentgovern.service import daemon as daemon_module  # noqa: PLC0415

    monkeypatch.chdir(tmp_path)
    store = configured_store(tmp_path)
    monkeypatch.setattr(daemon_module, "open_stage", _refuse_to_open)
    with Daemon(store, decider=FixedDecider(Outcome.ASK)) as d:
        decision = d.send("pre", frame("evaluate", **library_body()))["payload"]["decision"]
        read = d.send("pre", frame("resolve", request_id="req_0000000000000000", read="status"))
    assert (decision["outcome"], decision["reason_code"]) == ("deny", "approval_store_unavailable")
    assert read["ok"] is False
    assert read["error"]["reason"] == "approval_store_unavailable"


def test_a_stage_that_cannot_open_makes_the_ledger_degraded(tmp_path: Path) -> None:
    from agentgovern.clock import SystemClock, TimeGuard  # noqa: PLC0415
    from agentgovern.config import Config  # noqa: PLC0415
    from agentgovern.record.ledger.writer import open_ledger  # noqa: PLC0415
    from agentgovern.service import daemon as daemon_module  # noqa: PLC0415

    store = configured_store(tmp_path)
    guard = TimeGuard(SystemClock())
    with open_ledger(store, Config(), guard=guard) as ledger, pytest.MonkeyPatch.context() as patch:
        patch.setattr(daemon_module, "open_stage", _refuse_to_open)
        assert ledger.health.state == "recording"
        assert daemon_module._open_stage(store, Config(), ledger, guard, _never_read) is None
        assert (ledger.health.state, ledger.health.reason) == ("degraded", "approval_store_unavailable")


def test_a_library_whose_stage_cannot_open_denies_an_ask_with_approval_store_unavailable(
    tmp_path: Path, clean: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agentgovern.approve import stage as stage_module  # noqa: PLC0415

    monkeypatch.chdir(tmp_path)
    store = configured_store(tmp_path)
    monkeypatch.setattr(stage_module, "open_stage", _refuse_to_open)
    sdk.configure(store=store, decider=FixedDecider(Outcome.ASK))
    asked = agentgovern.ask(make_action())
    assert (asked.has_request, asked.resolution.outcome) == (False, "deny")
    assert asked.resolution.reason_code == "approval_store_unavailable"


# ---------------------------------------------------------------- ask(expires_in) on the one path (§10.2, Q3)


def _requested_events(store: Path) -> list[dict[str, Any]]:
    import json  # noqa: PLC0415

    sdk.configure(store=store)  # close the engine: the lines are on disk before it returns
    lines: list[dict[str, Any]] = []
    for file in sorted((store / "ledger").rglob("*.jsonl")):
        lines += [json.loads(x) for x in file.read_text().splitlines() if x.strip()]
    return [r["payload"] for r in lines if r["type"] == REQUESTED_TYPE]


def _seconds_left(expires_at: str) -> float:
    from datetime import UTC, datetime  # noqa: PLC0415

    return (datetime.fromisoformat(expires_at) - datetime.now(UTC)).total_seconds()


def test_the_library_ask_applies_the_callers_deadline_to_the_request_evaluate_raised(
    tmp_path: Path, clean: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Q3: ``ask(expires_in=...)`` is the deadline of the request, though ``evaluate`` raised it first."""
    monkeypatch.chdir(tmp_path)
    store = configured_store(tmp_path)  # the class's own deadline is 300 s
    sdk.configure(store=store, decider=FixedDecider(Outcome.ASK))
    asked = agentgovern.ask(make_action(), expires_in=200)
    assert asked.has_request
    assert asked.expires_at is not None
    assert 180 < _seconds_left(asked.expires_at) <= 200
    (event,) = _requested_events(store)
    assert event["clamp"] is None  # 200 s is inside the class floor (120) and ceiling (300)


@pytest.mark.usefixtures("clean")
@pytest.mark.parametrize(("wanted", "bound", "kept"), [(1, "floor", 120), (100_000, "ceiling", 300)])
def test_the_library_ask_clamps_the_callers_deadline_and_records_the_clamp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wanted: int, bound: str, kept: int
) -> None:
    monkeypatch.chdir(tmp_path)
    store = configured_store(tmp_path)
    sdk.configure(store=store, decider=FixedDecider(Outcome.ASK))
    asked = agentgovern.ask(make_action(), expires_in=wanted)
    assert asked.expires_at is not None
    (event,) = _requested_events(store)
    clamp = event["clamp"]
    assert clamp is not None
    assert (clamp["bound"], clamp["requested_s"], clamp["applied_s"]) == (bound, wanted, kept)
    assert kept - 5 < _seconds_left(asked.expires_at) <= kept
