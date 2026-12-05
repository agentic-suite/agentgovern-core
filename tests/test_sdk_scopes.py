"""Runs and spans at their edges: the exit hook, a close that cannot be recorded, interruption (IN-30).

design/intake.md §13.1 and §13.2: an ``atexit`` hook ends open runs and spans as ``interrupted`` and frees
the ledger; ``trace_agent`` and ``span`` raise ``AgentgovernError`` when their record cannot be written, but
never while an error from the body is already on its way up.
"""

from __future__ import annotations

import asyncio
import contextvars
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

import agentgovern
from agentgovern import sdk
from agentgovern.clock import SystemClock, TimeGuard
from agentgovern.config import Config
from agentgovern.decision import Outcome
from agentgovern.errors import AgentgovernError
from agentgovern.record.ledger.writer import open_ledger
from tests.intake.hook_support import FixedDecider
from tests.test_sdk import kinds, records

pytestmark = pytest.mark.req("IN-30")

#: Each scope, and the record it has written by the time its body runs.
SCOPES: dict[str, tuple[Callable[[], Any], list[str]]] = {
    "run": (lambda: agentgovern.trace_agent("a"), ["run.started"]),
    "span": (lambda: agentgovern.span("tool", "t"), []),
}


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Path]:
    path = tmp_path / "store"
    sdk.configure(store=path, decider=FixedDecider(Outcome.ALLOW))
    yield path
    sdk.configure()  # closes the engine and frees the writer lock


@pytest.fixture
def unusable(tmp_path: Path) -> Path:
    """A store that cannot be opened: a file where its directory should be."""
    path = tmp_path / "blocked"
    path.write_text("a file, not a directory")
    return path


def statuses(rows: list[dict[str, Any]]) -> list[str | None]:
    return [r["payload"].get("status") for r in rows]


# ---- the exit hook, in this process -----------------------------------------------------------


def test_the_exit_hook_ends_open_scopes_as_interrupted_and_frees_the_writer(store: Path) -> None:
    with agentgovern.trace_agent("agent"), agentgovern.span("tool", "lookup"):
        sdk._at_exit()  # what the interpreter runs at exit, here while both are still open
        open_ledger(store, Config(), guard=TimeGuard(SystemClock())).close()  # the writer lock is free
        sdk._at_exit()  # nothing open and no engine: a second run does nothing
    rows = records(store)  # leaving the blocks found both ended already: no second record
    assert kinds(rows) == ["run.started", "step", "run.ended"]
    assert statuses(rows[1:]) == ["interrupted", "interrupted"]


def test_the_exit_hook_ends_a_run_opened_in_another_context(store: Path) -> None:
    worker = contextvars.Context()  # a thread or task that still holds a run when the process exits
    run = worker.run(lambda: agentgovern.trace_agent("worker").__enter__())
    step = worker.run(lambda: agentgovern.span("tool", "fetch").__enter__())
    sdk._at_exit()  # runs in this context, where the worker's context tokens cannot be reset
    rows = records(store)
    assert kinds(rows) == ["run.started", "step", "run.ended"]
    assert statuses(rows[1:]) == ["interrupted", "interrupted"]
    assert run.ctx is not None
    assert {r["ctx"]["run_id"] for r in rows} == {run.ctx.run_id}
    assert rows[1]["payload"]["span_id"] == step.span_id


# ---- interrupted, not error -------------------------------------------------------------------


def test_a_keyboard_interrupt_ends_the_run_and_span_as_interrupted_and_propagates(store: Path) -> None:
    with pytest.raises(KeyboardInterrupt), agentgovern.trace_agent("a"), agentgovern.span("tool", "t"):
        raise KeyboardInterrupt
    assert statuses(records(store)) == [None, "interrupted", "interrupted"]


def test_a_cancelled_task_ends_its_span_as_interrupted(store: Path) -> None:
    async def go() -> None:
        started = asyncio.Event()

        async def work() -> None:
            async with agentgovern.span("tool", "slow"):
                started.set()
                await asyncio.sleep(60)

        task = asyncio.create_task(work())
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())
    assert statuses(records(store)) == ["interrupted"]


# ---- a closing record that cannot be written --------------------------------------------------


@pytest.mark.parametrize(("make", "opened"), SCOPES.values(), ids=SCOPES.keys())
def test_a_close_that_cannot_be_recorded_does_not_hide_the_error_on_its_way_up(
    store: Path, unusable: Path, make: Callable[[], Any], opened: list[str]
) -> None:
    def body_fails_after_the_store_is_lost() -> None:
        with make():
            sdk.configure(store=unusable)  # the store is lost before the closing record
            raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        body_fails_after_the_store_is_lost()
    assert kinds(records(store)) == opened  # the end is absent from the ledger


@pytest.mark.parametrize(("make", "opened"), SCOPES.values(), ids=SCOPES.keys())
def test_a_close_that_cannot_be_recorded_raises_on_a_clean_exit(
    store: Path, unusable: Path, make: Callable[[], Any], opened: list[str]
) -> None:
    with pytest.raises(AgentgovernError) as err, make():
        sdk.configure(store=unusable)
    assert type(err.value) is AgentgovernError  # itself, not a subclass (design/intake.md §13.1)
    assert err.value.reason == "audit_sink_error"
    assert kinds(records(store)) == opened


# ---- outside any run --------------------------------------------------------------------------


def test_spans_outside_any_run_share_the_process_default_context(store: Path) -> None:
    with agentgovern.span("plan", "first"):
        pass
    with agentgovern.span("plan", "second"):
        pass
    first, second = records(store)
    assert (first["ctx"]["run_id"], first["ctx"]["session_id"]) == (
        second["ctx"]["run_id"],
        second["ctx"]["session_id"],
    )
