"""The bus conformance suite (6.23, AP-95, AP-44, design/approve.md §17.5, PRD 15 §4).

The suite runs on both shipped drivers and must fail a deliberately broken one.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from agentgovern.clock import FakeClock
from agentgovern.layout import ensure_store
from agentgovern.testing.conformance.approvals import (
    BUS_DRIVERS,
    INPROC,
    SPOOL,
    T0,
    Report,
    run_bus_suite,
)
from tests.approve.bus.broken_bus import BROKEN

pytestmark = pytest.mark.req("AP-95")

ALL_CASES = {
    "bus.publish-consume-ack",
    "bus.not-before",
    "bus.at-least-once-after-kill",
    "bus.redelivered-job-is-noop",
    "bus.lost-job-is-event",
    "bus.second-owner-refuses",
    "bus.fsync-before-visible",
}


def _failed(report: Report) -> set[str]:
    return {f.case for f in report.findings}


def test_the_shipped_drivers_are_inproc_and_spool() -> None:
    assert set(BUS_DRIVERS) == {"inproc", "spool"}


def test_the_spool_driver_passes_every_case(tmp_path: Path) -> None:
    report = run_bus_suite(SPOOL, tmp_path)
    assert report.passed, report.render()
    assert report.cases == len(ALL_CASES)
    assert report.skipped == {}


def test_the_inproc_driver_passes_and_skips_only_what_cannot_apply(tmp_path: Path) -> None:
    report = run_bus_suite(INPROC, tmp_path)
    assert report.passed, report.render()
    assert set(report.skipped) == {
        "bus.at-least-once-after-kill",
        "bus.second-owner-refuses",
        "bus.fsync-before-visible",
    }
    assert report.cases == len(ALL_CASES) - 3


def test_the_broken_sample_driver_fails(tmp_path: Path) -> None:
    """IN-82 style: a driver with these defects must not pass."""
    report = run_bus_suite(BROKEN, tmp_path)
    assert not report.passed
    assert _failed(report) == ALL_CASES - {"bus.not-before"}, report.render()


def test_the_suite_runs_without_a_work_dir() -> None:
    assert run_bus_suite(INPROC).passed


def test_a_driver_that_raises_is_a_finding_not_a_crash(tmp_path: Path) -> None:
    def explode(*_args: object) -> object:
        raise RuntimeError("boom")

    report = run_bus_suite(replace(INPROC, make=explode), tmp_path)  # type: ignore[arg-type]
    assert not report.passed
    assert any("RuntimeError" in f.message for f in report.findings)


def test_the_child_entry_point_rejects_bad_usage() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "agentgovern.testing.conformance.approvals", "nope"],
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)},
        check=False,
        timeout=60,
    )
    assert proc.returncode == 2
    assert "usage" in proc.stderr


def test_a_killed_owner_leaves_its_jobs_for_the_next_one(tmp_path: Path) -> None:
    """AP-95 at-least-once, spelled out: SIGKILL a real owner, then start another on the same spool."""
    store = tmp_path / "store"
    ensure_store(store)
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "agentgovern.testing.conformance.approvals",
            "child",
            "agentgovern.testing.conformance.approvals:SPOOL",
            str(store),
        ],
        stdout=subprocess.PIPE,
        text=True,
        env={**os.environ, "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)},
    )
    try:
        assert proc.stdout is not None
        assert proc.stdout.readline().strip() == "READY"
        proc.send_signal(signal.SIGKILL)
        assert proc.wait(timeout=10) == -signal.SIGKILL
    finally:
        proc.kill()
        proc.stdout.close() if proc.stdout else None
    bus = SPOOL.make(store, FakeClock(T0), lambda *_: None)
    assert len(list(bus.consume())) == 3
    bus.close()
