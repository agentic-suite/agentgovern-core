"""Lightweight library mode: decide and record in process, no daemon, caps (2.25, BX-11, D-78, GB6)."""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import textwrap
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

import agentgovern
from agentgovern import sdk
from agentgovern.clock import SystemClock, TimeGuard
from agentgovern.config import Config
from agentgovern.decision import Outcome
from agentgovern.intake import library
from agentgovern.intake.langgraph.recorder import ExecState, LedgerRecorder
from agentgovern.layout import ensure_store
from agentgovern.record.ledger.writer import open_ledger
from tests.decide.preset_support import preset_pack
from tests.intake.hook_support import Daemon, FixedDecider
from tests.test_sdk import make_action

pytestmark = pytest.mark.req("BX-11")

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "check_library_caps.py"
#: What ``import agentgovern`` and an ``evaluate`` call must never load (design/intake.md §13.3).
HEAVY = ["agentgovern.cli", "agentgovern.doctor", "agentgovern.service.daemon", "agentgovern.langgraph"]
HEAVY_PREFIXES = (
    "agentgovern.intake.claude_code",
    "agentgovern.intake.langgraph",
    "langgraph",
    "langchain_core",
)


def run_python(code: str, tmp_path: Path, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", textwrap.dedent(code)],
        env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), **env},
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def loaded_heavy(out: str) -> list[str]:
    modules: list[str] = json.loads(out)
    return [m for m in modules if m in HEAVY or m.startswith(HEAVY_PREFIXES)]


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


# ---- evaluate with no daemon ever started -----------------------------------------------------


def test_evaluate_returns_a_decision_with_no_daemon_ever_started(tmp_path: Path) -> None:
    runtime = tmp_path / "run"
    runtime.mkdir(mode=0o700)
    store = tmp_path / "store"
    done = run_python(
        """
        import json, sys
        import agentgovern
        from agentgovern import builders
        from agentgovern.action import Principal, Producer, ProducerKind, RawCall, normalize

        ctx = builders.context(agent="a", session_id="s1")
        action = normalize(RawCall(
            source="sdk", tool="Read", arguments={"file_path": "/f"}, id="c1",
            principal=Principal(agent_id=ctx.agent_id), ctx=ctx,
            producer=Producer(kind=ProducerKind.SDK, name="agentgovern", version="0"),
            harness_table={"Read": "fs.read"},
        ))
        decision = agentgovern.evaluate(action)
        print(decision.outcome.value, decision.reason_code, *decision.policy.packs, file=sys.stderr)
        print(json.dumps(sorted(sys.modules)))
        """,
        tmp_path,
        AGENTGOVERN_HOME=str(store),
        XDG_RUNTIME_DIR=str(runtime),
    )
    assert done.returncode == 0, done.stderr
    outcome, reason, *packs = done.stderr.split()  # a real decision, from the one decider, with the preset
    assert (outcome, reason) == ("allow", "policy_match")  # the balanced preset allows a read
    assert any(p.startswith(preset_pack("balanced")) for p in packs)
    assert loaded_heavy(done.stdout) == []
    assert list(runtime.rglob("*.sock")) == []  # no daemon, and no socket made by the library
    assert any((store / "ledger").rglob("*.jsonl"))


def test_import_loads_none_of_the_heavy_modules(tmp_path: Path) -> None:
    done = run_python("import sys, json, agentgovern; print(json.dumps(sorted(sys.modules)))", tmp_path)
    assert loaded_heavy(done.stdout) == []
    assert "agentgovern.intake" not in done.stdout  # not even the intake package


def test_the_langgraph_extra_fails_with_an_install_hint(tmp_path: Path) -> None:
    done = run_python(
        """
        import sys
        from importlib.abc import MetaPathFinder

        class Block(MetaPathFinder):
            def find_spec(self, name, path=None, target=None):
                if name.split(".")[0] in {"langgraph", "langchain_core", "langchain"}:
                    raise ModuleNotFoundError(f"No module named {name!r}", name=name)

        sys.meta_path.insert(0, Block())
        try:
            import agentgovern.langgraph
        except ImportError as exc:
            print(exc)
        """,
        tmp_path,
    )
    assert "pip install 'agentgovern-core[langgraph]'" in done.stdout


# ---- the caps script --------------------------------------------------------------------------


def load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_library_caps", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_caps_script_passes_on_this_tree() -> None:
    done = subprocess.run(
        [sys.executable, str(SCRIPT), "--runs", "3"], capture_output=True, text=True, check=False, timeout=120
    )
    assert done.returncode == 0, done.stdout
    assert "base dependencies" in done.stdout


def test_the_base_dependency_count_is_transitive_and_under_the_cap() -> None:
    deps = load_script().base_dependencies()
    assert {"pydantic", "pydantic-core", "cryptography", "cffi", "typing-extensions"} <= deps
    assert "langgraph" not in deps  # extras are not base dependencies
    assert len(deps) < 15


@pytest.mark.parametrize(
    ("patch", "message"),
    [
        ({"import_ms": lambda: 250.0}, "FAIL import time"),
        ({"base_dependencies": lambda: {f"d{i}" for i in range(15)}}, "FAIL base dependencies"),
        ({"loaded_forbidden": lambda: ["langgraph"]}, "FAIL heavy modules"),
    ],
)
def test_the_caps_script_fails_when_a_cap_is_missed(
    patch: dict[str, Any], message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    module = load_script()
    for name, fake in patch.items():
        setattr(module, name, fake)
    assert module.main(["--runs", "2"]) == 1
    assert message in capsys.readouterr().out


# ---- who holds the store (Q14) ----------------------------------------------------------------


def test_the_daemon_holds_the_store_so_the_library_sends_frames_to_it(
    rt: Path, tmp_path: Path, clean: None
) -> None:
    with Daemon(tmp_path / "s", decider=FixedDecider(Outcome.ALLOW)) as d:
        sdk.configure(store=d.store)  # the library has its own (default, denying) decider; the daemon decides
        assert agentgovern.evaluate(make_action()).outcome is Outcome.ALLOW
        recorder = LedgerRecorder.for_store(d.store)
        action = make_action(call_id="c9")
        assert recorder.execution_state(action.ctx, "c9") is ExecState.NONE
        recorder.started(action.ctx, action, None)
        assert recorder.execution_state(action.ctx, "c9") is ExecState.STARTED
        # an approval frame reaches the daemon's own store: an id it does not hold reads unknown, a deny
        # (§6.2)
        unknown = recorder.resolution("req_0000000000000000")
        assert (unknown.status, unknown.reason_code) == ("unknown", "deny_request_unknown")
        recorder.close()
        with agentgovern.trace_agent("a"):
            pass
    types = [r["type"] for r in d.records()]
    assert types.count("agentgovern.decision.evaluated.v1") == 1
    assert "agentgovern.tool.started.v1" in types
    assert types.count("agentgovern.run.started.v1") == 1
    assert types.count("agentgovern.run.ended.v1") == 1


def test_neither_path_working_is_a_deny_with_audit_sink_error_and_it_recovers(
    rt: Path, tmp_path: Path, clean: None
) -> None:
    store = tmp_path / "store"
    ensure_store(store)
    held = open_ledger(store, Config(), guard=TimeGuard(SystemClock()))  # a writer, but no daemon socket
    sdk.configure(store=store, decider=FixedDecider(Outcome.ALLOW))
    try:
        refused = agentgovern.evaluate(make_action())
    finally:
        held.close()
    assert (refused.outcome, refused.reason_code) == (Outcome.DENY, "audit_sink_error")
    assert agentgovern.evaluate(make_action(call_id="c2")).outcome is Outcome.ALLOW  # the lock is free now


# ---- one ledger-backed recorder for the SDK and the LangGraph wrapper ------------------------------


def test_the_sdk_and_the_langgraph_recorder_share_one_engine_and_one_writer(
    tmp_path: Path, clean: None
) -> None:
    store = tmp_path / "store"
    sdk.configure(store=store, decider=FixedDecider(Outcome.ALLOW))
    action = make_action()
    assert agentgovern.evaluate(action).outcome is Outcome.ALLOW
    recorder = LedgerRecorder.for_store(store)  # a second user of the same store, same process
    assert recorder.execution_state(action.ctx, "c1") is ExecState.NONE
    recorder.started(action.ctx, action, None)
    assert recorder.execution_state(action.ctx, "c1") is ExecState.STARTED
    recorder.close()
    assert agentgovern.evaluate(make_action(call_id="c2")).outcome is Outcome.ALLOW  # still open for the SDK
    sdk.configure()
    held = open_ledger(
        store, Config(), guard=TimeGuard(SystemClock())
    )  # every user released: the lock is free
    held.close()


def test_a_recorder_alone_records_and_releases_the_lock_on_close(tmp_path: Path) -> None:
    store = tmp_path / "store"
    recorder = LedgerRecorder.for_store(store)
    action = make_action()
    recorder.started(action.ctx, action, None)
    recorder.close()
    open_ledger(store, Config(), guard=TimeGuard(SystemClock())).close()
    recorder.close()  # twice is safe


def test_engines_are_per_store_and_release_all_closes_them(tmp_path: Path) -> None:
    one, two = library.acquire(tmp_path / "a"), library.acquire(tmp_path / "b")
    assert one is not two
    assert library.acquire(tmp_path / "a") is one
    library.release_all()
    with pytest.raises(library.LibraryError):  # a closed engine's worker is stopped
        one.call("resolve", request_id="req_0000000000000000", read="status")


def test_no_library_op_returns_a_digest_under_the_store_key(tmp_path: Path) -> None:
    """A producer's ``args_digest`` is keyed so a guess at its arguments cannot be tested (AP-2, I9, 7.14);
    an op that hands out keyed digests of any value would test it for any caller (M7-CR-3)."""
    engine = library.acquire(tmp_path / "store")
    try:
        with pytest.raises(library.LibraryError) as refused:
            engine.call("keyed", value={"command": "rm -rf build"})
        assert refused.value.reason == "socket_protocol_error"
    finally:
        library.release_all()


# ---- the worker, the shared engine and daemon refusals (7.C) ---------------------------------------


def test_the_worker_runs_a_nested_call_inline_and_stops_once() -> None:
    worker = library._Worker("test-worker")
    assert worker.run(lambda: worker.run(lambda: 5)) == 5  # from its own thread: inline, never a deadlock
    worker.run(worker.stop)  # a stop from its own thread does not join itself
    worker.stop()  # and a second stop is a no-op
    assert worker.stopped
    with pytest.raises(RuntimeError, match="closed"):
        worker.run(lambda: 1)


def test_a_second_acquirer_that_names_a_decider_sets_it_and_close_is_safe_twice(tmp_path: Path) -> None:
    first = library.acquire(tmp_path / "store")
    decider = FixedDecider(Outcome.ALLOW)
    try:
        assert library.acquire(tmp_path / "store", decider=decider) is first
        assert first.decider is decider
    finally:
        library.release_all()
    first.close()  # already closed by release_all: nothing to do


def test_a_daemon_refusal_names_its_reason(rt: Path, tmp_path: Path, clean: None) -> None:
    with Daemon(tmp_path / "s", decider=FixedDecider(Outcome.ALLOW)) as d:
        engine = library.acquire(d.store)
        try:
            with pytest.raises(library.LibraryError) as refused:
                engine.call("no-such-op")
            assert refused.value.reason == "socket_protocol_error"
        finally:
            library.release_all()
