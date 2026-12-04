"""Soak: 10,000 frames a minute, no loss, flat memory (2.3, IN-8, X-6, design/intake.md §7.5).

The fast variant runs in every test run. The full soak (10 minutes at 10,000 frames a minute, 100,000
frames) is marked ``soak`` and runs only when ``AGENTGOVERN_SOAK=1``; add ``AGENTGOVERN_SOAK_PACED=1`` to
send at the real 10,000-a-minute rate instead of as fast as the daemon answers.

Loss is ledger count plus spool = frames sent. Each client behaves like the hook: a frame the daemon
refuses is spooled, and a share of frames is spooled up front (the daemon was "down"), then drained.
"""

from __future__ import annotations

import os
import resource
import socket
import sys
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from agentgovern.canonical import sorted_json
from agentgovern.intake.spool import spool_frame
from agentgovern.service import socket as svc
from tests.intake.hook_support import Daemon, FixedDecider, payload, raw_event, tool_raw, wait_for

pytestmark = pytest.mark.req("IN-8", "X-6")

PER_MINUTE = 10_000
CLIENTS = 4
SPOOL_EVERY = 10  # one frame in ten goes to the spool instead of the socket
RSS_GROWTH_LIMIT = 40 * 1024 * 1024  # bytes, between 20% of the frames and the end


def rss_bytes() -> int:
    """High-water resident set size; it only rises, so flat means nothing grew."""
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak if sys.platform == "darwin" else peak * 1024


def make_frames(n_calls: int) -> list[tuple[str, dict[str, Any]]]:
    """``(phase, payload)`` pairs: a guard pre and a post per call, and a lifecycle event every 10th."""
    frames: list[tuple[str, dict[str, Any]]] = []
    for i in range(n_calls):
        at = 1_764_000_000_000 + i
        frames.append(("pre", payload(tool_raw(i), "record", at)))
        frames.append(("post", payload(tool_raw(i, event="PostToolUse"), "record", at)))
        if i % 10 == 0:
            frames.append(("event", payload(raw_event("Stop", session=f"s{i}"), "record", at)))
    return frames


class Client(threading.Thread):
    """One hook-like client: a persistent connection, spooling what it cannot deliver."""

    def __init__(
        self, store: Path, sock: Path, frames: list[tuple[int, str, dict[str, Any]]], gap: float
    ) -> None:
        super().__init__()
        self.store, self.sock, self.frames, self.gap = store, sock, frames, gap
        self.sent = Counter[str]()
        self.error: BaseException | None = None

    def run(self) -> None:
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
                conn.settimeout(30)
                conn.connect(os.fspath(self.sock))
                due = time.monotonic()
                for index, phase, body in self.frames:
                    if self.gap:
                        due += self.gap
                        time.sleep(max(0.0, due - time.monotonic()))
                    request = {"v": 1, "id": str(index), "phase": phase, "ctx": None, "payload": body}
                    if index % SPOOL_EVERY == 0 or not self._deliver(conn, request):
                        self._spool(request)
                    self.sent[phase] += 1
        except BaseException as exc:
            self.error = exc

    def _deliver(self, conn: socket.socket, request: dict[str, Any]) -> bool:
        conn.sendall(svc.encode_frame(request))
        raw = svc.read_frame(conn)
        return raw is not None and b'"ok":true' in raw

    def _spool(self, request: dict[str, Any]) -> None:
        body = sorted_json(request).encode()
        spool_frame(
            self.store, observed_at_ms=request["payload"]["observed_at"], body=body, max_bytes=1 << 30
        )


def run_soak(tmp_path: Path, rt: Path, calls: int, *, paced: bool) -> dict[str, Any]:
    frames = make_frames(calls)
    total = len(frames)
    lanes: list[list[tuple[int, str, dict[str, Any]]]] = [[] for _ in range(CLIENTS)]
    for index, (phase, body) in enumerate(frames):
        lanes[index % CLIENTS].append((index, phase, body))
    gap = CLIENTS * 60.0 / PER_MINUTE if paced else 0.0
    store = tmp_path / "store"
    with Daemon(store, decider=FixedDecider()) as d:
        clients = [Client(store, d.sock, lane, gap) for lane in lanes]
        started = time.monotonic()
        for c in clients:
            c.start()
        wait_for(
            lambda: sum(c.sent.total() for c in clients) >= total // 5 or any(c.error for c in clients), 600
        )
        baseline = rss_bytes()
        for c in clients:
            c.join(timeout=3600)
        elapsed = time.monotonic() - started
        for c in clients:
            assert c.error is None, c.error
        spool = store / "spool" / "hook"
        wait_for(lambda: not list(spool.glob("*.frame")), 120)
        grown = rss_bytes() - baseline
    counted = Counter(r["type"].removeprefix("agentgovern.") for r in d.records())
    return {
        "total": total,
        "per_minute": total / elapsed * 60,
        "grown": grown,
        "pre": counted["decision.evaluated.v1"] + counted["denied.v1"],
        "post": counted["tool.result.v1"],
        "event": counted["harness-event.v1"],
        "errors": counted["hook-error.v2"],
        "left": len(list(spool.glob("*.frame"))),
        "want": Counter(phase for phase, _ in frames),
    }


def check(result: dict[str, Any]) -> None:
    want = result["want"]
    assert result["errors"] == 0
    assert result["left"] == 0
    assert (result["pre"], result["post"], result["event"]) == (want["pre"], want["post"], want["event"])
    assert (
        result["pre"] + result["post"] + result["event"] == result["total"]
    )  # nothing lost, nothing doubled
    assert result["grown"] < RSS_GROWTH_LIMIT


def _pace_is_meaningful() -> bool:
    """The clients and the daemon share one process here, so on a shared CI runner, or under a coverage
    tracer, the pace measures the runner and the GIL rather than intake. The 10k/min evidence is the
    paced 10-minute soak below; this fast run checks the pace only on a developer machine."""
    import coverage  # noqa: PLC0415

    return not os.environ.get("CI") and coverage.Coverage.current() is None


def test_fast_soak_loses_nothing_and_keeps_pace(rt: Path, tmp_path: Path) -> None:
    result = run_soak(tmp_path, rt, 1500, paced=False)
    check(result)
    if _pace_is_meaningful():
        assert result["per_minute"] >= PER_MINUTE, result["per_minute"]


@pytest.mark.soak
@pytest.mark.skipif(
    os.environ.get("AGENTGOVERN_SOAK") != "1", reason="set AGENTGOVERN_SOAK=1 to run the 10-minute soak"
)
def test_full_soak_ten_minutes_at_ten_thousand_a_minute(rt: Path, tmp_path: Path) -> None:
    paced = os.environ.get("AGENTGOVERN_SOAK_PACED") == "1"
    # 10 minutes x 10,000 a minute = 100,000 frames; make_frames sends 2.1 frames per call
    result = run_soak(tmp_path, rt, 47_620, paced=paced)
    check(result)
    assert result["total"] >= PER_MINUTE * 10
    assert result["per_minute"] >= PER_MINUTE * 0.95
