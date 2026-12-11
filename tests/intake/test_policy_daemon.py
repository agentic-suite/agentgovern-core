"""The daemon writes the policy events and reloads on ``agentgovern reload`` and SIGHUP (decide.md §9.5, Q13).

The daemon's pipeline is the writer: what its policy loader queues reaches the ledger before the decision
that used the policy. ``agentgovern reload`` sends the ``reload`` phase over the daemon socket; SIGHUP queues
the same reload on the daemon's worker. Both read the policy even when its stat fingerprint did not move.
"""

from __future__ import annotations

import json
import os
import signal
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import agentgovern
from agentgovern import cli, sdk
from agentgovern.config import Config
from agentgovern.decide import engine as engine_mod
from agentgovern.decide.engine import Settings, default_decider
from agentgovern.decide.policy.load import PolicyLoader
from agentgovern.errors import AgentgovernError, ExitCode
from agentgovern.intake import pipeline as pipeline_mod
from agentgovern.intake.langgraph.recorder import LedgerRecorder
from agentgovern.intake.pipeline import Pipeline
from agentgovern.intake.registry import AdapterRegistry
from agentgovern.layout import ensure_store
from agentgovern.record.events.registry import default_registry
from agentgovern.record.verify import verify_dir
from agentgovern.service import daemon
from agentgovern.service import socket as svc
from tests.decide.signing_support import content_only  # noqa: F401 - a fixture: these tests write unsigned policy
from tests.intake.hook_support import Daemon, FakeHook, FixedDecider, payload, rig, tool_raw, wait_for
from tests.intake.test_policy_events import (
    ALLOW_READS,
    BREAK,
    CHANGED,
    LOADED,
    check_events,
    check_used,
    decisions,
    edit,
    edit_unseen,
    engine_for,
    policy_records,
    policy_store,
    sequence,
)
from tests.test_sdk import make_action

pytestmark = [pytest.mark.req("DE-11", "DE-12", "IN-8"), pytest.mark.usefixtures("content_only")]


@pytest.fixture
def fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    """No engine cached in this process: each daemon below opens its store's engine as a new process would."""
    monkeypatch.setattr(engine_mod, "_ENGINES", {})


@pytest.fixture
def clean() -> Iterator[None]:
    sdk.configure()
    yield
    sdk.configure()


def started(tmp_path: Path) -> tuple[Path, Daemon]:
    store = policy_store(tmp_path)
    return store, Daemon(store)


def pre(d: Daemon, n: int) -> dict[str, Any]:
    reply = d.send("pre", payload(tool_raw(n)))
    assert reply["ok"] is True, reply
    return reply


def loader_of(store: Path) -> PolicyLoader:
    source = default_decider(store).policy_source()
    assert isinstance(source, PolicyLoader)
    return source


# ---- events over the socket ---------------------------------------------------------------------


def test_daemon_an_edit_between_two_decisions_writes_one_change(
    rt: Path, tmp_path: Path, fresh: None
) -> None:
    store, d = started(tmp_path)
    with d:
        pre(d, 1)
        edit(store, ALLOW_READS)
        pre(d, 2)
    records = d.records()
    assert sequence(records) == [
        "policy-loaded",
        "decision:allow",
        "policy-loaded",
        "policy-changed",
        "decision:deny",
    ]
    (changed,) = [r for r in records if r["type"] == CHANGED]
    assert (changed["payload"]["reviewed"], changed["payload"]["review"]) == (False, "unsigned")
    check_events(records)
    check_used(records)


def test_daemon_a_malformed_edit_writes_one_failure_and_denies(rt: Path, tmp_path: Path, fresh: None) -> None:
    store, d = started(tmp_path)
    with d:
        pre(d, 1)
        edit(store, BREAK)
        answers = [json.loads(pre(d, n)["payload"]["answer"]) for n in (2, 3)]
    assert [a["deny"] for a in answers] == ["policy_unavailable", "policy_unavailable"]
    records = d.records()
    assert sequence(records) == [
        "policy-loaded",
        "decision:allow",
        "policy-load-failed",
        "decision:deny",
        "decision:deny",
    ]
    check_events(records)


def test_daemon_a_restart_with_a_changed_policy_writes_the_change_on_the_first_decision(
    rt: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = policy_store(tmp_path)
    monkeypatch.setattr(engine_mod, "_ENGINES", {})
    with Daemon(store) as d:
        pre(d, 1)
    edit(store, ALLOW_READS)  # changed while no daemon ran
    monkeypatch.setattr(engine_mod, "_ENGINES", {})  # a new process: a new engine and loader
    with Daemon(store) as d:
        pre(d, 2)
    records = d.records()
    assert sequence(records) == [
        "policy-loaded",
        "decision:allow",
        "policy-loaded",
        "policy-changed",
        "decision:deny",
    ]
    loaded = [r for r in records if r["type"] == LOADED]
    (changed,) = [r for r in records if r["type"] == CHANGED]
    assert changed["payload"]["from"]["hash"] == loaded[0]["payload"]["policy"]["hash"]
    assert changed["payload"]["to"]["hash"] == loaded[1]["payload"]["policy"]["hash"]
    report = verify_dir(store / "ledger", is_registered=default_registry().is_registered)
    assert report.exit_code == ExitCode.OK, report.to_json()


def test_daemon_a_clean_stop_writes_what_is_still_queued(rt: Path, tmp_path: Path, fresh: None) -> None:
    store, d = started(tmp_path)
    with d:
        loader_of(store).current()  # a load with no decision after it
    assert sequence(d.records()) == ["policy-loaded"]


# ---- reload: the socket phase -------------------------------------------------------------------


def test_the_reload_phase_reads_the_policy_when_the_fingerprint_did_not_move(
    rt: Path, tmp_path: Path, fresh: None
) -> None:
    store, d = started(tmp_path)
    with d:
        pre(d, 1)
        edit_unseen(store, ALLOW_READS)
        pre(d, 2)  # the fingerprint did not move: the old policy still decides
        reply = d.send("reload", {})
        pre(d, 3)
    assert reply["ok"] is True, reply
    body = reply["payload"]
    assert (body["reloaded"], body["loaded"], body["events"]) == (True, True, [LOADED, CHANGED])
    assert body["root"] == str(store / "policy")
    records = d.records()
    assert body["policy"]["hash"] == policy_records(records)[-1]["payload"]["to"]["hash"]
    assert sequence(records) == [
        "policy-loaded",
        "decision:allow",
        "decision:allow",
        "policy-loaded",
        "policy-changed",
        "decision:deny",
    ]
    check_used(records)


def test_a_service_with_no_reload_handler_refuses_the_phase() -> None:
    raw = json.dumps({"v": 1, "id": "r", "phase": "reload", "payload": {}}).encode()
    reply = svc.handle_request(raw)
    assert reply["error"]["reason"] == "socket_protocol_error"
    assert "not implemented" in reply["error"]["message"]


# ---- reload: SIGHUP -----------------------------------------------------------------------------


def test_sighup_reads_the_policy_when_the_fingerprint_did_not_move(
    rt: Path, tmp_path: Path, fresh: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = policy_store(tmp_path)
    ensure_store(store)
    sock = rt / "agentgovern" / "daemon.sock"
    problems: list[BaseException] = []

    def send(n: int) -> None:
        svc.request(sock, {"v": 1, "id": str(n), "phase": "pre", "payload": payload(tool_raw(n))})

    def later() -> None:
        try:
            wait_for(lambda: _ping(sock))
            send(1)
            loader = loader_of(store)
            held = loader.result
            assert held is not None
            edit_unseen(store, ALLOW_READS)
            send(2)  # the old policy: nothing told the daemon
            os.kill(os.getpid(), signal.SIGHUP)
            wait_for(lambda: loader.result is not None and loader.result.policy.hash != held.policy.hash)
            send(3)
        except BaseException as exc:  # reported below, after the daemon stopped
            problems.append(exc)
        finally:
            os.kill(os.getpid(), signal.SIGTERM)

    # a stand-in handler, so a daemon that did not install its own cannot end the test process
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    try:
        threading.Thread(target=later, daemon=True).start()
        assert daemon.serve(store, Config(), adapters=AdapterRegistry({"fake_hook": FakeHook()})) == 0
        assert signal.getsignal(signal.SIGHUP) == signal.SIG_IGN  # the daemon put the old handler back
    finally:
        signal.signal(signal.SIGHUP, signal.SIG_DFL)
    assert problems == []
    records = Daemon(store).records()
    assert sequence(records) == [
        "policy-loaded",
        "decision:allow",
        "decision:allow",
        "policy-loaded",
        "policy-changed",
        "decision:deny",
    ]
    check_used(records)


def _ping(sock: Path) -> bool:
    try:
        return bool(svc.request(sock, {"v": 1, "id": "p", "phase": "ping", "payload": {}})["ok"])
    except OSError:
        return False


# ---- agentgovern reload -------------------------------------------------------------------------


def test_agentgovern_reload_reaches_the_daemon(
    rt: Path, tmp_path: Path, fresh: None, capsys: pytest.CaptureFixture[str]
) -> None:
    store, d = started(tmp_path)
    with d:
        pre(d, 1)
        edit_unseen(store, ALLOW_READS)
        code = cli.main(["reload"])
        again = cli.main(["reload"])
        pre(d, 2)
    out = capsys.readouterr().out
    assert (code, again) == (ExitCode.OK, ExitCode.OK)
    to = policy_records(d.records())[-1]["payload"]["to"]
    assert f"policy {to['version']} ({to['hash']})" in out
    assert "written: policy-loaded, policy-changed" in out
    assert "written: nothing; the policy did not change" in out
    assert [x["payload"]["decision"]["outcome"] for x in decisions(d.records())] == ["allow", "deny"]


def test_agentgovern_reload_of_a_malformed_policy_names_the_place_and_fails_closed(
    rt: Path, tmp_path: Path, fresh: None, capsys: pytest.CaptureFixture[str]
) -> None:
    store, d = started(tmp_path)
    with d:
        pre(d, 1)
        edit_unseen(store, BREAK)
        code = cli.main(["reload"])
    captured = capsys.readouterr()
    assert code == ExitCode.FAIL_CLOSED
    assert f"{store / 'policy' / 'rules.cedar'}:9:" in captured.out
    assert "error policy_invalid" in captured.out
    assert "written: policy-load-failed" in captured.out
    assert "policy_unavailable" in captured.err
    assert sequence(d.records())[-1] == "policy-load-failed"


RELOADED = {
    "reloaded": True,
    "loaded": True,
    "root": "/p",
    "events": [],
    "policy": {"version": "1", "hash": "sha256:ab", "posture": "balanced", "packs": []},
}


def test_reload_whose_events_the_ledger_refused_fails_closed(capsys: pytest.CaptureFixture[str]) -> None:
    """M3-CR-T49-2: the policy loads but its events are not on record: not a success."""
    with pytest.raises(AgentgovernError) as raised:
        daemon._show_reload({**RELOADED, "refused": "store_full"})
    out = capsys.readouterr().out
    assert raised.value.reason == "store_full"
    assert raised.value.code == ExitCode.FAIL_CLOSED
    assert "written: nothing; the ledger refused the policy events (store_full)" in out
    assert "/p: policy 1 (sha256:ab) is in force" in out


def test_reload_prints_the_load_errors_when_the_events_were_refused(
    capsys: pytest.CaptureFixture[str],
) -> None:
    body = {
        **RELOADED,
        "loaded": False,
        "refused": "audit_sink_error",
        "code": "policy_unavailable",
        "errors": [
            {"code": "policy_invalid", "file": "rules.cedar", "line": 9, "column": 2, "message": "bad"},
            {"code": "policy_invalid", "file": None, "line": None, "column": None, "message": "3 more"},
        ],
    }
    with pytest.raises(AgentgovernError) as raised:
        daemon._show_reload(body)
    out = capsys.readouterr().out
    assert raised.value.reason == "policy_unavailable"  # every call is denied: that comes first
    assert "/p/rules.cedar:9:2: error policy_invalid: bad" in out
    assert "/p: error policy_invalid: 3 more" in out
    assert "written: nothing; the ledger refused the policy events (audit_sink_error)" in out


def test_agentgovern_reload_dry_run_sends_nothing(
    rt: Path, tmp_path: Path, fresh: None, capsys: pytest.CaptureFixture[str]
) -> None:
    store, d = started(tmp_path)
    with d:
        pre(d, 1)
        edit_unseen(store, ALLOW_READS)
        code = cli.main(["reload", "--dry-run"])
    assert code == ExitCode.OK
    assert "nothing was sent" in capsys.readouterr().out
    assert sequence(d.records()) == ["policy-loaded", "decision:allow"]


def test_agentgovern_reload_with_a_changed_policy_config_says_to_restart_and_fails_closed(
    rt: Path,
    tmp_path: Path,
    fresh: None,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M3-CR-T49-3, owner decision 2026-12-04: reload reads policy files only in 0.1.0; a changed
    ``[policy]`` or ``[vocabulary]`` needs a restart, and reload says so instead of exiting 0."""
    monkeypatch.chdir(tmp_path)  # no project store above the cwd: the store's config is the one read
    store = tmp_path / "store"
    ensure_store(store)
    config = store / "config.toml"
    config.write_text('[policy]\nposture = "permissive"\n')
    config.chmod(0o600)
    with Daemon(store) as d:
        pre(d, 1)
        same = cli.main(["reload"])
        first = capsys.readouterr()
        config.write_text('[policy]\nposture = "strict"\n')  # the owner tightens the posture
        changed = cli.main(["reload"])
        second = capsys.readouterr()
        pre(d, 2)
    assert same == ExitCode.OK, first.err
    assert "posture in force: permissive" in first.out
    assert changed == ExitCode.USAGE  # config_ambiguous's own exit (owner decision 2026-12-05)
    assert "posture in force: permissive" in second.out  # the running daemon's, not the file's
    assert "restart the daemon" in second.err.lower()
    assert "[policy] or [vocabulary]" in second.err
    assert len([s for s in second.err.strip().split(". ") if s]) == 3  # what, now, next (X-9)
    used = [x["payload"]["decision"]["policy"]["posture"] for x in decisions(d.records())]
    assert used == ["permissive", "permissive"]


def test_the_reload_reply_says_whether_the_config_settings_changed(tmp_path: Path) -> None:
    """The daemon compares a digest of the config's [policy] and [vocabulary] with its loader's settings."""
    store = policy_store(tmp_path)
    engine = engine_for(store)  # decides with Settings(): balanced, deny, unknown
    reads: list[Settings | Exception] = [Settings(), Settings(posture="strict"), RuntimeError("bad toml")]

    def now() -> Settings:
        read = reads.pop(0)
        if isinstance(read, Exception):
            raise read
        return read

    with rig(store, decider=engine) as r:
        r.pipeline = Pipeline(
            ledger=r.ledger,
            intake=r.intake,
            adapters=AdapterRegistry({"fake_hook": r.hook}),
            decider=engine,
            tracker=r.tracker,
            capture=r.config.capture,
            guard=r.guard,
            policy=engine.policy_source,
            config_settings=now,
        )
        states = [r.pipeline.handle("reload", {}).payload["config"] for _ in range(3)]
    assert states == ["same", "changed", "unreadable"]


@pytest.mark.parametrize(
    ("state", "said"),
    [("changed", "changed after the daemon started"), ("unreadable", "cannot be read now")],
)
def test_reload_with_config_settings_not_in_force_is_refused(
    capsys: pytest.CaptureFixture[str], state: str, said: str
) -> None:
    with pytest.raises(AgentgovernError) as raised:
        daemon._show_reload({**RELOADED, "config": state})
    out = capsys.readouterr().out
    assert (raised.value.reason, raised.value.code) == ("config_ambiguous", ExitCode.USAGE)
    assert said in raised.value.message
    assert "posture in force: balanced" in out
    assert "/p: policy 1 (sha256:ab) is in force" in out


def test_reload_of_a_failed_policy_also_names_a_changed_config(capsys: pytest.CaptureFixture[str]) -> None:
    body = {**RELOADED, "loaded": False, "code": "policy_unavailable", "errors": [], "config": "changed"}
    with pytest.raises(AgentgovernError) as raised:
        daemon._show_reload(body)
    out = capsys.readouterr().out
    assert raised.value.reason == "policy_unavailable"
    assert "posture in force: balanced" in out
    assert "config: the [policy] or [vocabulary] settings changed after the daemon started" in out


def test_reload_help_says_it_reloads_policy_only(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        cli.main(["reload", "--help"])
    assert "Reload policy in the running daemon." in capsys.readouterr().out


def test_agentgovern_reload_with_no_daemon_fails_closed(rt: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["reload"]) == ExitCode.FAIL_CLOSED
    err = capsys.readouterr().err
    assert "No daemon answered" in err
    assert "Nothing was reloaded" in err


def test_agentgovern_reload_on_a_daemon_that_could_not_read_its_ledger_fails_closed(
    rt: Path, tmp_path: Path, fresh: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """M3-CR-T49-4 through the socket: the daemon cannot read the last policy version, so it refuses to
    reload (and to decide) with ``audit_sink_error``; the command says so and exits 4."""

    def unreadable(_ledger: Any) -> Any:
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(pipeline_mod, "last_policy_version", unreadable)
    _, d = started(tmp_path)
    with d:
        code = cli.main(["reload"])
    err = capsys.readouterr().err
    assert code == ExitCode.FAIL_CLOSED
    assert "The daemon did not reload its policy: The last policy version could not be read" in err
    assert sequence(d.records()) == []


def test_agentgovern_reload_of_a_daemon_with_no_policy_files_changes_nothing(
    rt: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = tmp_path / "store"
    with Daemon(store, decider=FixedDecider()):
        code = cli.main(["reload"])
    assert code == ExitCode.OK
    assert "the daemon decides with no policy files; nothing was reloaded" in capsys.readouterr().out


def test_agentgovern_reload_with_an_unusable_socket_path_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / ("d" * 120)))  # too long for AF_UNIX
    assert cli.main(["reload"]) == ExitCode.FAIL_CLOSED
    err = capsys.readouterr().err
    assert "The daemon socket cannot be used" in err
    assert "Nothing was reloaded" in err


@pytest.mark.parametrize(
    ("reply", "reason", "said"),
    [
        ({"ok": False, "error": {"reason": "audit_sink_error", "message": "m"}}, "audit_sink_error", ": m"),
        ({"ok": False, "error": {"reason": "no_such_code", "message": "m"}}, "engine_unavailable", ": m"),
        ({"ok": False, "error": "text"}, "engine_unavailable", ": no reason given"),
        ({"ok": True, "payload": "text"}, "engine_unavailable", ": no reason given"),
    ],
)
def test_a_reload_reply_that_is_not_a_reload_fails_closed_with_a_registered_reason(
    rt: Path, monkeypatch: pytest.MonkeyPatch, reply: dict[str, Any], reason: str, said: str
) -> None:
    monkeypatch.setattr(daemon, "request", lambda *_args: reply)
    args = cli.build_parser().parse_args(["reload"])
    with pytest.raises(AgentgovernError) as raised:
        daemon.cmd_reload(args)
    assert raised.value.reason == reason
    assert raised.value.code == ExitCode.FAIL_CLOSED
    assert f"The daemon did not reload its policy{said}" in str(raised.value)


def test_a_reload_error_that_is_not_an_object_is_skipped(capsys: pytest.CaptureFixture[str]) -> None:
    body = {
        **RELOADED,
        "errors": ["junk", {"code": "policy_invalid", "file": None, "line": None, "message": "x"}],
    }
    assert daemon._show_reload(body) == ExitCode.OK
    out = capsys.readouterr().out
    assert "junk" not in out
    assert "/p: error policy_invalid: x" in out


def test_a_sighup_before_the_service_exists_or_on_a_stopped_worker_is_dropped() -> None:
    """The signal has no caller: before the service exists the first decision reads the policy anyway,
    and a worker that cannot take the reload leaves it to the next reload or decision."""

    frames: list[dict[str, Any]] = []

    class Stopped:
        def submit(self, frame: dict[str, Any]) -> Any:
            frames.append(frame)
            raise RuntimeError("the worker stopped")

    daemon._reload_on_worker([])
    stopped: Any = Stopped()
    daemon._reload_on_worker([stopped])
    assert [f["phase"] for f in frames] == ["reload"]


def test_a_daemon_that_fails_before_it_serves_releases_the_store(tmp_path: Path) -> None:
    """A failure before the intake opens (here a participant's pending changes cannot be read) puts the
    signal handlers back and closes the ledger, so the next start can take the store."""

    class Unreadable:
        def prepare(self, tx_id: str, /, *args: Any, **kwargs: Any) -> None: ...
        def finalize(self, tx_id: str) -> None: ...
        def abort(self, tx_id: str) -> None: ...

        def pending(self) -> Any:
            raise OSError(5, "Input/output error")

    store = policy_store(tmp_path)
    ensure_store(store)
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    try:
        with pytest.raises(OSError, match="Input/output error"):
            daemon.serve(store, Config(), participants=[Unreadable()])
        assert signal.getsignal(signal.SIGHUP) == signal.SIG_IGN
    finally:
        signal.signal(signal.SIGHUP, signal.SIG_DFL)
    assert Daemon(store).records() is not None  # the ledger lock was released


# ---- library mode with the daemon holding the store ---------------------------------------------


def test_library_frames_sent_to_the_daemon_are_preceded_by_the_daemons_events(
    rt: Path, tmp_path: Path, fresh: None, clean: None
) -> None:
    store, d = started(tmp_path)
    with d:
        sdk.configure(store=store)
        assert agentgovern.evaluate(make_action()).reason_code == "policy_match"  # the daemon decides
        edit(store, ALLOW_READS)
        elsewhere = engine_for(store)  # the guard's engine in its own process
        action = make_action(call_id="c2")
        recorder = LedgerRecorder.for_store(store)
        recorder.decision(
            action.ctx, action, elsewhere.decide(action, action.ctx), request_id=None, stage="pre"
        )
        recorder.close()
        assert d.send("reload", {})["payload"]["events"] == []  # the daemon already read the change
    records = d.records()
    assert sequence(records) == [
        "policy-loaded",
        "decision:allow",
        "policy-loaded",
        "policy-changed",
        "decision:deny",
    ]
    check_used(records)
