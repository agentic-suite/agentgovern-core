"""The hook intake daemon over a real socket (2.3, IN-8, X-6, design/intake.md §7, base §3)."""

from __future__ import annotations

import json
import os
import signal
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from agentgovern.canonical import sorted_json
from agentgovern.config import Config
from agentgovern.decide.engine import NoPolicyDecider
from agentgovern.errors import AgentgovernError
from agentgovern.intake.pipeline import FALLBACK_TYPES
from agentgovern.intake.registry import AdapterRegistry
from agentgovern.intake.spool import spool_frame
from agentgovern.layout import ensure_store
from agentgovern.record.events.registry import default_registry
from agentgovern.service import daemon
from agentgovern.service import socket as svc
from tests.intake.hook_support import Daemon, FakeHook, FixedDecider, payload, raw_event, tool_raw, wait_for
from tests.tx_participant import FilePart

pytestmark = pytest.mark.req("IN-8", "X-6")


def types(records: list[dict[str, Any]]) -> list[str]:
    return [r["type"].removeprefix("agentgovern.").removesuffix(".v1").removesuffix(".v2") for r in records]


def test_a_guard_frame_is_decided_recorded_and_answered(rt: Path, tmp_path: Path) -> None:
    with Daemon(tmp_path / "s", decider=NoPolicyDecider()) as d:
        reply = d.send("pre", payload(tool_raw()))
        assert reply["ok"] is True
        assert json.loads(reply["payload"]["answer"])["deny"] == "policy_unavailable"
        seq = reply["payload"]["decision_ref"]["seq"]
        post = d.send("post", payload(tool_raw(event="PostToolUse"), mode="record"))
        assert post["payload"]["ack"] is True
        assert post["payload"]["seq"] > seq
        assert d.send("ask", payload(tool_raw()))["error"]["reason"] == "socket_protocol_error"
    records = d.records()
    assert records[seq]["type"] == "agentgovern.denied.v1"


def test_the_window_and_capture_settings_are_recorded_and_closed_on_a_clean_stop(
    rt: Path, tmp_path: Path
) -> None:
    with Daemon(tmp_path / "s", config_digest="sha256:" + "0" * 64, decider=FixedDecider()) as d:
        d.send("pre", payload(tool_raw()))
    seq = types(d.records())
    assert seq[0] == "ledger.genesis"
    assert (
        seq.index("coverage-window-open")
        < seq.index("decision.evaluated")
        < seq.index("coverage-window-close")
    )
    changed = [r for r in d.records() if r["type"].startswith("agentgovern.config-changed")]
    assert {c["payload"]["key"] for c in changed} == {
        "capture.enforce",
        "capture.privacy",
        "capture.sample_per_10000",
    }
    assert d.code == [0]
    assert not d.sock.exists()


def test_a_restart_reopens_the_window_and_does_not_repeat_unchanged_settings(
    rt: Path, tmp_path: Path
) -> None:
    store = tmp_path / "s"
    with Daemon(store):
        pass
    with Daemon(store) as d:
        pass
    seq = types(d.records())
    assert seq.count("coverage-window-open") == 2
    assert seq.count("coverage-window-close") == 2
    assert seq.count("config-changed") == 3


def test_pending_transactions_are_recovered_before_the_first_append(rt: Path, tmp_path: Path) -> None:
    part = FilePart(tmp_path / "part")
    part.prepare("tx1", ("agentgovern.test.event.v1", "never-committed"))
    with Daemon(tmp_path / "s", participants=[part]):
        pass
    assert part.states() == {"never-committed": "aborted"}


def test_spooled_frames_are_drained_at_start(rt: Path, tmp_path: Path) -> None:
    store = tmp_path / "s"
    ensure_store(store)
    body = {
        "v": 1,
        "id": "x",
        "phase": "pre",
        "ctx": None,
        "payload": payload(tool_raw(), at=1_764_000_000_000),
    }
    spool_frame(store, observed_at_ms=1_764_000_000_000, body=sorted_json(body).encode(), max_bytes=1 << 20)
    with Daemon(store) as d:
        wait_for(lambda: not list((store / "spool" / "hook").glob("*.frame")))
    decisions = [
        r
        for r in d.records()
        if r["type"].endswith("decision.evaluated.v1") or r["type"].endswith("denied.v1")
    ]
    assert len(decisions) == 1
    assert decisions[0]["payload"]["recovered"] is True


def test_a_second_daemon_on_the_same_store_is_refused(rt: Path, tmp_path: Path) -> None:
    with Daemon(tmp_path / "s") as d:
        with pytest.raises(AgentgovernError) as err:
            daemon.serve(d.store, Config(), threading.Event(), adapters=AdapterRegistry({}))
        assert err.value.reason == "ledger_locked"
        assert d._up()


def test_without_adapters_every_hook_frame_is_refused_and_ping_still_works(rt: Path, tmp_path: Path) -> None:
    store = tmp_path / "s"
    ensure_store(store)
    stop = threading.Event()
    t = threading.Thread(target=daemon.serve, args=(store, Config(), stop))
    t.start()
    sock = svc.runtime_dir_path() / "daemon.sock"
    try:
        wait_for(sock.exists)
        wait_for(lambda: _ping(sock))
        reply = svc.request(
            sock, {"v": 1, "id": "1", "phase": "pre", "ctx": None, "payload": payload(tool_raw())}
        )
        assert reply["error"]["reason"] == "adapter_unknown"
    finally:
        stop.set()
        t.join(timeout=20)


def _ping(sock: Path) -> bool:
    try:
        return bool(svc.request(sock, {"v": 1, "id": "p", "phase": "ping", "ctx": None, "payload": {}})["ok"])
    except OSError:
        return False


def test_sigterm_stops_the_daemon_cleanly(rt: Path, tmp_path: Path) -> None:
    store = tmp_path / "s"
    ensure_store(store)
    sock = rt / "agentgovern" / "daemon.sock"

    def later() -> None:
        wait_for(lambda: _ping(sock))
        os.kill(os.getpid(), signal.SIGTERM)

    threading.Thread(target=later, daemon=True).start()
    before = signal.getsignal(signal.SIGTERM)
    assert daemon.serve(store, Config(), adapters=AdapterRegistry({})) == 0
    assert signal.getsignal(signal.SIGTERM) == before
    assert not sock.exists()


def test_a_small_queue_is_accepted(rt: Path, tmp_path: Path) -> None:
    with Daemon(tmp_path / "s", queue_size=2) as d:
        assert d.send("pre", payload(tool_raw(), mode="record"))["ok"] is True


def test_fallback_types_are_registered_event_types() -> None:
    registry = default_registry()
    assert all(registry.is_registered(t) for t in FALLBACK_TYPES)


def test_a_lifecycle_frame_over_the_socket(rt: Path, tmp_path: Path) -> None:
    with Daemon(tmp_path / "s") as d:
        assert d.send("event", payload(raw_event("SessionStart"), mode="record"))["ok"] is True
    assert "session.started" in types(d.records())


def test_an_adapter_factory_gets_the_config_and_a_store_keyed_digest(rt: Path, tmp_path: Path) -> None:
    seen: list[str] = []

    def factory(config: Config, digest_fn: Callable[[str], str]) -> AdapterRegistry:
        seen.append(digest_fn("x"))
        seen.append(config.capture.privacy)
        return AdapterRegistry({"fake_hook": FakeHook()})

    store = tmp_path / "s"
    ensure_store(store)
    stop = threading.Event()
    t = threading.Thread(target=daemon.serve, args=(store, Config(), stop), kwargs={"adapters_for": factory})
    t.start()
    try:
        wait_for(lambda: bool(seen))
    finally:
        stop.set()
        t.join(timeout=20)
    assert seen[0].startswith("hmac-sha256:")
    assert seen[1] == "metadata-only"
