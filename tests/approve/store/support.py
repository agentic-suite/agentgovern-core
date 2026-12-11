"""Builders for the store, lifecycle, binding and scheduler tests (6.5 to 6.8)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from agentgovern import layout
from agentgovern.approve.contract import Answer, Request, Trust, compute_trust, validate_request
from agentgovern.approve.store.sqlite import SqliteApprovalStore
from agentgovern.clock import FakeClock, TimeGuard
from agentgovern.record.events.registry import default_registry
from agentgovern.record.ledger.jsonl import JsonlSink
from agentgovern.record.ledger.writer import Ledger
from tests.approve.support import good_request

#: ``good_request`` expires at 2030-01-01T00:05:00: five minutes after this.
START = datetime(2030, 1, 1, tzinfo=UTC)
CHANNEL = "terminal"


@dataclass
class Env:
    root: Path
    clock: FakeClock
    guard: TimeGuard
    ledger: Ledger
    store: SqliteApprovalStore

    def reopen(self) -> Env:
        """Close the store and the ledger and open them again over the same files, as a restart does."""
        self.close()
        return open_env(self.root.parent, clock=self.clock, name=self.root.name)

    def close(self) -> None:
        self.store.close()
        self.ledger.close()

    def advance(self, seconds: float) -> None:
        self.clock.advance(timedelta(seconds=seconds))

    def records(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = [json.loads(line) for line in self.ledger.sink.read()]
        return out

    def types(self) -> list[str]:
        return [r["type"] for r in self.records()]


def open_ledger(root: Path, guard: TimeGuard) -> Ledger:
    return Ledger.open(
        layout.ensure_dir(root, "ledger"), sink=JsonlSink(), guard=guard, registry=default_registry()
    )


def open_env(tmp_path: Path, *, clock: FakeClock | None = None, name: str = "store") -> Env:
    root = tmp_path / name
    layout.ensure_store(root)
    clk = clock if clock is not None else FakeClock(START)
    guard = TimeGuard(clk)
    ledger = open_ledger(root, guard)
    return Env(root, clk, guard, ledger, SqliteApprovalStore(root, ledger, guard))


def make_request(identity: str | None = None, session: str = "s1", **over: Any) -> Request:
    """A valid request. A different ``identity`` is a different action."""
    body = good_request(**over)
    if identity is not None:
        body["action_identity"] = "sha256:" + identity.encode().hex().ljust(64, "0")[:64]
    body["ctx"] = {**body["ctx"], "session_id": session}
    return validate_request(body).request


def vouched_class(request: Request) -> dict[str, Trust]:
    """The trust of ``request`` as intake computes it, with its class vouched for by the decision stage (the
    guard holds a class that is not ``trusted`` to the strictest rules, IN-62, AP-25)."""
    return {**compute_trust(request), "class": Trust.TRUSTED}


def make_answer(
    claim_id: str = "cl_0123456789ab", principal: str = "alice", value: str = "approve", **over: Any
) -> Answer:
    base: dict[str, Any] = {
        "principal": principal,
        "value": value,
        "at": START.isoformat(),
        "channel": CHANNEL,
        "tier": 1,
        "claim_id": claim_id,
    }
    base.update(over)
    return Answer(**base)
