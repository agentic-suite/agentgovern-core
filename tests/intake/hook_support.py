"""A fake hook adapter and a pipeline rig for the daemon intake tests (2.3).

The real Claude Code adapter is item 2.5. ``FakeHook`` speaks the same frame ``raw`` shape (common hook
fields plus ``tool_name``, ``tool_input``, ``tool_use_id``) so the daemon is tested against the contract
only: ``classify`` builds the Action with ``action.normalize`` and ``answer`` renders a harness-style deny.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agentgovern.action import Action, Principal, Producer, ProducerKind, RawCall, Result, normalize
from agentgovern.clock import FakeClock, SystemClock, TimeGuard
from agentgovern.config import Config
from agentgovern.context import HarnessName, RunContext
from agentgovern.decide import failure
from agentgovern.decide.engine import Decider, Engine, FixedSource, Settings, Unavailable
from agentgovern.decision import Criticality, Decision, Outcome
from agentgovern.intake.contract import (
    AdapterManifest,
    HookAnswer,
    Inbound,
    Lifecycle,
    ToolCall,
    Unknown,
)
from agentgovern.intake.pipeline import FALLBACK_TYPES, Pipeline
from agentgovern.intake.registry import AdapterRegistry
from agentgovern.intake.sessions import SessionTracker
from agentgovern.layout import ensure_store
from agentgovern.record.ledger.dedup import Intake, open_intake
from agentgovern.record.ledger.writer import Ledger, open_ledger
from agentgovern.registry import AgentRegistry
from agentgovern.service import daemon
from agentgovern.service import socket as svc

START = datetime(2026, 12, 3, 12, 0, 0, tzinfo=UTC)
TABLE = {"Bash": "@shell", "Read": "fs.read", "Write": "fs.write"}
PRODUCER = Producer(kind=ProducerKind.HOOK, name="fake_hook", version="0.0.1")
GUARD = frozenset({"guard:PreToolUse", "record:PostToolUse", "record:SessionStart"})


class FakeHook:
    """Builds ToolCall / Lifecycle / Unknown from a Claude-Code-shaped ``raw``."""

    manifest = AdapterManifest(
        name="fake_hook",
        harness=HarnessName.CLAUDE_CODE,
        kind="hook",
        version="0.0.1",
        tested_versions=">=1",
        capabilities=GUARD,
    )

    def __init__(self) -> None:
        self.seen_args_digest: list[str] = []

    def classify(self, raw: bytes, ctx: RunContext) -> Inbound:  # noqa: PLR0911 - one branch per event
        obj: dict[str, Any] = json.loads(raw)
        event = obj["hook_event_name"]
        if event == "Boom":
            raise RuntimeError("secret-token-in-message")
        if event in {"PreToolUse", "PostToolUse", "PostToolUseFailure", "PermissionDenied"}:
            return self._tool(obj, ctx, event)
        if event == "SessionStart":
            return Lifecycle("session.started", {"source": obj.get("source", "startup")}, event)
        if event == "SessionEnd":
            return Lifecycle(
                "session.ended", {"reason": "completed", "harness_reason": obj.get("reason")}, event
            )
        if event == "SubagentStart":
            return Lifecycle(
                "subagent.started", {"subagent_id": obj["agent_id"], "subagent_type": "x"}, event
            )
        if event == "Stop":
            return Lifecycle("harness-event", {"harness": "claude_code", "event": "turn_end"}, event)
        if event == "UserPromptSubmit":
            return Lifecycle(
                "prompt.submitted", {"length": len(obj["prompt"]), "content": obj["prompt"]}, event
            )
        return Unknown(reason=f"event {event} is not handled", surface=event)

    def _tool(self, obj: dict[str, Any], ctx: RunContext, event: str) -> ToolCall:
        action = normalize(
            RawCall(
                source="hook",
                tool=obj["tool_name"],
                arguments=obj.get("tool_input", {}),
                id=f"act-{obj.get('tool_use_id', 'none')}",
                principal=Principal(agent_id=ctx.agent_id),
                ctx=ctx,
                producer=PRODUCER,
                harness_table=TABLE,
            )
        )
        self.seen_args_digest.append(action.args_digest)
        if event in {"PostToolUse", "PostToolUseFailure"}:
            ok = event == "PostToolUse"
            result = Result(ok=ok, error=None if ok else "failed", content=obj.get("tool_response"))
            action = action.model_copy(update={"result": result})
        if event == "PostToolUse" and obj.get("no_result"):
            action = action.model_copy(update={"result": None})
        return ToolCall(action, event, obj.get("tool_use_id"))

    def to_action(self, raw: bytes, ctx: RunContext) -> Action:  # pragma: no cover - not used by the daemon
        raise NotImplementedError

    def answer(self, decision: Decision, surface: str) -> HookAnswer:
        if decision.outcome is Outcome.ALLOW:
            return HookAnswer(stdout="")
        return HookAnswer(stdout=json.dumps({"deny": decision.reason_code, "surface": surface}))


def no_policy() -> Engine:
    """The engine with no valid policy: every call is denied ``policy_unavailable`` (DE-11)."""
    return Engine(
        settings=Settings(), source=FixedSource(Unavailable(failure.unavailable_policy("balanced")))
    )


class FixedDecider:
    """Returns one outcome, or raises."""

    def __init__(self, outcome: Outcome | None = Outcome.ALLOW) -> None:
        self.outcome = outcome
        self.calls = 0

    def decide(self, action: object, ctx: object) -> Decision:
        self.calls += 1
        if self.outcome is None:
            raise RuntimeError("engine blew up")
        return Decision(
            outcome=self.outcome,
            reason_code="policy_match",
            criticality=Criticality.LOW,
            explanation="fixed",
        )


def raw_event(event: str, session: str = "s1", **extra: Any) -> dict[str, Any]:
    return {"hook_event_name": event, "session_id": session, "cwd": "/work/p", **extra}


def tool_raw(
    n: int = 1,
    event: str = "PreToolUse",
    session: str = "s1",
    **extra: Any,
) -> dict[str, Any]:
    base = {"tool_name": "Read", "tool_input": {"file_path": f"/work/p/f{n}.txt"}, "tool_use_id": f"tu-{n}"}
    return raw_event(event, session, **{**base, **extra})


def payload(raw: dict[str, Any], mode: str = "guard", at: int = 1_764_000_000_000) -> dict[str, Any]:
    return {
        "adapter": "fake_hook",
        "adapter_version": "0.0.1",
        "mode": mode,
        "observed_at": at,
        "raw": raw,
        "spooled": False,
    }


class Rig:
    """One store with the ledger, dedup index, session tracker and pipeline, on a fake clock."""

    def __init__(
        self,
        store: Path,
        config: Config | None = None,
        decider: Decider | None = None,
        clock: FakeClock | None = None,
    ) -> None:
        self.store = store
        self.config = config or Config()
        self.clock = clock or FakeClock(START)
        self.guard = TimeGuard(self.clock)
        self.hook = FakeHook()
        self.decider = decider or FixedDecider()
        ensure_store(store)
        self.ledger: Ledger = open_ledger(store, self.config, guard=self.guard)
        self.intake: Intake = open_intake(
            store, self.config, self.ledger, guard=self.guard, fallback_types=FALLBACK_TYPES
        )
        self.tracker = SessionTracker(AgentRegistry(store, self.clock), self.clock)
        self.pipeline = Pipeline(
            ledger=self.ledger,
            intake=self.intake,
            adapters=AdapterRegistry({"fake_hook": self.hook}),
            decider=self.decider,
            tracker=self.tracker,
            capture=self.config.capture,
            guard=self.guard,
            home=store / "home",
        )

    def close(self) -> None:
        self.intake.close()
        self.ledger.close()

    def records(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in self.ledger.sink.read()]

    def of_type(self, suffix: str) -> list[dict[str, Any]]:
        return [r for r in self.records() if r["type"].endswith(suffix)]


@contextmanager
def rig(store: Path, **kw: Any) -> Iterator[Rig]:
    r = Rig(store, **kw)
    try:
        yield r
    finally:
        r.close()


def wait_for(cond: Callable[[], bool], timeout: float = 10.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return
        time.sleep(0.01)
    raise AssertionError("condition not met in time")


class Daemon:
    def __init__(self, store: Path, **kw: Any) -> None:
        self.store = store
        ensure_store(store)
        self.stop = threading.Event()
        self.error: list[BaseException] = []
        self.code: list[int] = []
        kw.setdefault("adapters", AdapterRegistry({"fake_hook": FakeHook()}))
        self.thread = threading.Thread(target=self._run, args=(kw,))
        self.sock = svc.runtime_dir_path() / "daemon.sock"

    def _run(self, kw: dict[str, Any]) -> None:
        try:
            self.code.append(daemon.serve(self.store, Config(), self.stop, **kw))
        except BaseException as exc:
            self.error.append(exc)

    def __enter__(self) -> Daemon:
        self.thread.start()
        wait_for(lambda: self.error != [] or self._up())
        if self.error:
            raise self.error[0]
        return self

    def _up(self) -> bool:
        try:
            return bool(self.send("ping", {})["ok"])
        except OSError:
            return False

    def send(self, phase: str, body: dict[str, Any], rid: str = "1") -> dict[str, Any]:
        return svc.request(self.sock, {"v": 1, "id": rid, "phase": phase, "ctx": None, "payload": body})

    def __exit__(self, *exc: object) -> None:
        self.stop.set()
        self.thread.join(timeout=20)
        assert not self.thread.is_alive()

    def records(self) -> list[dict[str, Any]]:
        with open_ledger(self.store, Config(), guard=TimeGuard(SystemClock())) as ledger:
            return [json.loads(x) for x in ledger.sink.read()]
