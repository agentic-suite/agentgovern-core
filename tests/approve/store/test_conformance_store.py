"""The store conformance suite and the load-time refusal (6.5, AP-1, AP-8, design §8.5 and §8.6, PRD 15 §4).

The suite runs on the shipped SQLite driver and must fail a deliberately broken one.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from agentgovern.approve.store import (
    CAPABILITIES,
    SHIPPED_DRIVERS,
    ApprovalStore,
    StoreDriver,
    StoreRequirements,
    check_capabilities,
    load_store,
)
from agentgovern.approve.store.sqlite import SQLITE, SqliteApprovalStore
from agentgovern.errors import AgentgovernError
from agentgovern.testing.conformance.approvals import STORE_DRIVERS, Report, run_store_suite
from tests.approve.store.broken_store import BROKEN
from tests.approve.store.support import open_env

pytestmark = pytest.mark.req("AP-1", "AP-8")

ALL_CASES = {
    "store.capabilities-declared",
    "store.create-idempotent",
    "store.dedup-window",
    "store.dedup-consumed",
    "store.cas-once",
    "store.multi-writer-cas",
    "store.claim-single-use",
    "store.consume-once",
    "store.lazy-expiry",
    "store.event-seq-gapless",
    "store.timers-exactly-once",
    "store.kill-after-prepare-denies",
    "store.kill-after-append-finalises",
    "store.durable-before-ack",
}


def failed(report: Report) -> set[str]:
    return {f.case for f in report.findings}


def test_the_shipped_driver_is_sqlite() -> None:
    assert set(STORE_DRIVERS) == {"sqlite"}
    assert {"sqlite"} == SHIPPED_DRIVERS
    assert STORE_DRIVERS["sqlite"] is SQLITE


def test_the_sqlite_driver_passes_every_case(tmp_path: Path) -> None:
    report = run_store_suite(SQLITE, tmp_path)
    assert report.passed, report.render()
    assert set(report.skipped) == {"store.multi-writer-cas"}  # it declares single_writer only
    assert report.cases == len(ALL_CASES) - 1
    assert report.suite == "store"


def test_the_suite_runs_without_a_work_dir() -> None:
    assert run_store_suite(SQLITE).passed


def test_a_multi_writer_sqlite_passes_the_cross_instance_case(tmp_path: Path) -> None:
    class Multi(SqliteApprovalStore):
        capabilities = frozenset({"single_writer", "multi_writer"})

        @classmethod
        def open(cls, store_root: Path, ledger: Any, guard: Any) -> Multi:
            return cls(store_root, ledger, guard)

    driver = StoreDriver("multi", Multi.open, ref="agentgovern.approve.store.sqlite:SQLITE")
    report = run_store_suite(driver, tmp_path)
    assert report.passed, report.render()
    assert report.skipped == {}


def test_the_broken_driver_fails_the_suite(tmp_path: Path) -> None:
    report = run_store_suite(BROKEN, tmp_path)
    assert not report.passed
    got = failed(report)
    assert {
        "store.create-idempotent",
        "store.cas-once",
        "store.multi-writer-cas",
        "store.claim-single-use",
    } <= got
    assert "store.kill-after-prepare-denies" not in got  # the defects are named, not smeared
    assert all(f.message for f in report.findings)


def test_a_driver_that_does_not_open_is_a_finding_not_a_crash(tmp_path: Path) -> None:
    def never(_root: Path, _ledger: Any, _guard: Any) -> ApprovalStore:
        raise OSError("no disk")

    report = run_store_suite(StoreDriver("never", never, ref="x:y"), tmp_path)
    assert not report.passed
    assert "store.create-idempotent" in failed(report)


# ---------------------------------------------------------------- the loader (6.5 acceptance)


def load(driver: StoreDriver, tmp_path: Path, **kw: Any) -> ApprovalStore:
    env = open_env(tmp_path / "ledger-home")
    env.store.close()
    return load_store(driver, env.root, ledger=env.ledger, guard=env.guard, **kw)


def test_a_failing_driver_is_refused_at_load(tmp_path: Path) -> None:
    with pytest.raises(AgentgovernError) as err:
        load(BROKEN, tmp_path)
    assert err.value.reason == "approval_store_unavailable"
    assert "conformance" in err.value.message
    assert "broken" in err.value.message


def test_a_driver_declaring_multi_writer_and_failing_the_cas_is_refused(tmp_path: Path) -> None:
    assert "multi_writer" in BROKEN.make.__self__.capabilities  # type: ignore[attr-defined]
    with pytest.raises(AgentgovernError, match="conformance"):
        load(BROKEN, tmp_path)


def test_the_shipped_driver_loads_without_running_the_suite(tmp_path: Path) -> None:
    store = load(SQLITE, tmp_path)
    try:
        assert store.capabilities == {"single_writer"}
    finally:
        store.close()


def test_conformance_can_be_forced_on_or_off(tmp_path: Path) -> None:
    store = load(SQLITE, tmp_path / "a", conformance=True)
    store.close()
    broken = load(BROKEN, tmp_path / "b", conformance=False)  # the caller took the check on itself
    broken.close()


def test_a_driver_that_cannot_open_is_unavailable(tmp_path: Path) -> None:
    def never(_root: Path, _ledger: Any, _guard: Any) -> ApprovalStore:
        raise OSError("no disk")

    with pytest.raises(AgentgovernError) as err:
        load(StoreDriver("never", never), tmp_path, conformance=False)
    assert err.value.reason == "approval_store_unavailable"
    assert "OSError" in err.value.message


def test_the_stage_can_ask_for_more_than_the_driver_declares(tmp_path: Path) -> None:
    with pytest.raises(AgentgovernError) as err:
        load(SQLITE, tmp_path, require=StoreRequirements(multi_writer=True))
    assert err.value.reason == "approval_store_unavailable"
    assert "multi_writer" in err.value.message


@pytest.mark.parametrize(
    ("flags", "problem"),
    [
        (frozenset(), "single_writer"),
        (frozenset({"cluster_safe"}), "single_writer"),
        (frozenset({"single_writer", "teleporting"}), "unknown flags: teleporting"),
    ],
)
def test_capability_flags_are_checked(flags: frozenset[str], problem: str) -> None:
    with pytest.raises(AgentgovernError, match=problem):
        check_capabilities("x", flags)


def test_the_flags_are_the_three_of_prd_15() -> None:
    assert {"single_writer", "multi_writer", "cluster_safe"} == CAPABILITIES
    check_capabilities("x", frozenset({"single_writer"}))
    check_capabilities("x", frozenset({"multi_writer"}))
    check_capabilities(
        "x", frozenset({"single_writer", "cluster_safe"}), StoreRequirements(cluster_safe=True)
    )
