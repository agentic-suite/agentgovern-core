"""2.8 Hook errors (IN-13; design/intake.md §9.2, §21, Q9).

Every injected hook fault yields exactly one ``hook-error`` and, in guard mode, a deny. Inputs are
SYNTHETIC (see ``synthetic.py``).
"""

from __future__ import annotations

import io
import json
import socket
import struct
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from agentgovern.errors import reason
from agentgovern.intake import hookclient
from agentgovern.record.events.definitions_intake import HookErrorV2
from agentgovern.service import socket as svc
from tests.intake.claude_code import synthetic as syn
from tests.intake.claude_code.support import Daemon, hook_errors, spooled

pytestmark = pytest.mark.req("IN-13")

CANARY = "CANARY-9f3a-do-not-leak"
OK_REPLY = {"answer": "", "exit": 0}
ALL_REASONS = {
    "daemon_unreachable",
    "daemon_timeout",
    "frame_too_large",
    "stdin_invalid",
    "intake_adapter_failed",
    "spool_failed",
}


def call(env: dict[str, str], store: Path, mode: str, data: bytes, *extra: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = hookclient.main(
        ["claude_code", mode, "--store", str(store), *extra],
        stdin=io.BytesIO(data),
        stdout=out,
        stderr=err,
        env=env,
    )
    return code, out.getvalue(), err.getvalue()


def tool_input(**extra: Any) -> bytes:
    return json.dumps(syn.pre_tool("Bash", {"command": f"echo {CANARY}"}, **extra)).encode()


def all_errors(store: Path, daemon: Daemon | None) -> list[dict[str, Any]]:
    """Every hook-error written anywhere: spooled for the daemon, or handed to it directly."""
    return hook_errors(store) + (daemon.errors if daemon else [])


def serve_raw(env: dict[str, str], respond: Callable[[socket.socket], None]) -> None:
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(svc.socket_path("daemon", env)))
    listener.listen(1)

    def serve() -> None:
        conn, _ = listener.accept()
        with conn, listener:
            svc.read_frame(conn)
            respond(conn)

    threading.Thread(target=serve, daemon=True).start()


def junk_reply(conn: socket.socket) -> None:
    conn.sendall(struct.pack(">I", 8) + b"not json")


# ---------------------------------------------------------------- one hook-error per fault


FAULTS = [
    # id, input, extra args, daemon behaviour, expected reason, expected stage
    ("unreachable", tool_input(), (), "down", "daemon_unreachable", "connect"),
    ("timeout", tool_input(), ("--deadline-ms", "50"), "slow", "daemon_timeout", "reply"),
    ("bad-reply", tool_input(), (), "junk", "intake_adapter_failed", "reply"),
    ("not-json", b"{nope", (), "up", "stdin_invalid", "stdin"),
    ("not-object", b'["x"]', (), "up", "stdin_invalid", "stdin"),
    ("not-utf8", b"\xff\xfe", (), "up", "stdin_invalid", "stdin"),
    ("oversize", b"{" + b" " * (hookclient.MAX_STDIN + 1), (), "up", "frame_too_large", "stdin"),
    ("refused", tool_input(), (), "refuse", "intake_adapter_failed", "reply"),
    ("allow-answer", tool_input(), (), "allow", "intake_adapter_failed", "reply"),
]  # fmt: skip


#: Record mode reads only the daemon's ack, so a refused, junk or allow reply is not a fault there.
_CASES = [
    pytest.param(f, m, id=f"{f[0]}-{m}")
    for f in FAULTS
    for m in ("guard", "record")
    if not (m == "record" and f[3] in {"refuse", "allow", "junk"})
]


@pytest.mark.parametrize(("fault", "mode"), _CASES)
def test_an_injected_fault_yields_exactly_one_hook_error_and_a_deny(
    env: dict[str, str], store: Path, fault: tuple[Any, ...], mode: str
) -> None:
    _, data, extra, daemon_mode, why, stage = fault
    daemon: Daemon | None = None
    if daemon_mode in {"up", "slow", "refuse", "allow"}:
        daemon = Daemon(env)
        if daemon_mode == "slow":
            daemon.delay = 1.0
        elif daemon_mode == "refuse":
            daemon.reply = lambda f: svc.error_reply(f["id"], "busy", "queue full")
        elif daemon_mode == "allow":
            body = {"hookSpecificOutput": {"permissionDecision": "allow"}}
            daemon.reply = lambda f: {
                "v": 1,
                "id": f["id"],
                "ok": True,
                "payload": {"answer": json.dumps(body), "exit": 0},
            }
        else:
            daemon.reply = lambda f: {"v": 1, "id": f["id"], "ok": True, "payload": OK_REPLY}
    elif daemon_mode == "junk":
        serve_raw(env, junk_reply)
    try:
        if mode == "record" and daemon_mode == "slow":
            extra = ()
        code, out, _ = call(env, store, mode, data, *extra)
        errors = all_errors(store, daemon)
    finally:
        if daemon:
            daemon.close()
    assert code == 0
    assert out == (hookclient.STATIC_DENY if mode == "guard" else "")
    (error,) = errors
    assert error["reason"] == why
    assert error["stage"] == stage
    assert error["harness"] == "claude_code"
    assert error["mode"] == mode
    assert CANARY not in json.dumps(error)


def test_hook_error_bodies_are_valid_hook_error_v2_records(env: dict[str, str], store: Path) -> None:
    daemon = Daemon(env)
    try:
        call(env, store, "guard", b"{nope")
        call(env, store, "guard", tool_input(), "--spool-max-bytes", "200000")
        errors = all_errors(store, daemon)
    finally:
        daemon.close()
    assert errors
    for error in errors:
        parsed = HookErrorV2.model_validate(error)
        assert parsed.reason in ALL_REASONS
        assert parsed.reject_id is None
        reason(parsed.reason)  # registered


def test_the_error_frame_is_an_event_frame_with_the_hook_clock(env: dict[str, str], store: Path) -> None:
    call(env, store, "guard", tool_input())
    frames = [json.loads(p.read_bytes()) for p in (store / "spool" / "hook").glob("*.frame")]
    (error_frame,) = [f for f in frames if "hook_error" in f["payload"]]
    assert error_frame["phase"] == "event"
    assert error_frame["payload"]["adapter"] == "claude_code"
    assert error_frame["payload"]["spooled"] is True
    (original,) = [f for f in frames if "hook_error" not in f["payload"]]
    assert error_frame["payload"]["observed_at"] == original["payload"]["observed_at"]
    assert error_frame["payload"]["hook_error"]["event"] == "PreToolUse"


def test_a_bad_command_line_reports_the_argv_stage(env: dict[str, str], store: Path) -> None:
    out, err = io.StringIO(), io.StringIO()
    code = hookclient.main(
        ["claude_code", "guard", "--nope", "1", "--store", str(store)],
        stdin=io.BytesIO(b"{}"),
        stdout=out,
        stderr=err,
        env=env,
    )
    assert (code, out.getvalue()) == (0, hookclient.STATIC_DENY)
    (error,) = hook_errors(store)
    assert (error["reason"], error["stage"]) == ("stdin_invalid", "argv")


def test_a_client_bug_is_one_hook_error_and_a_deny(
    env: dict[str, str], store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_: object, **__: object) -> None:
        raise ZeroDivisionError

    monkeypatch.setattr(hookclient, "_frame", boom)
    code, out, _ = call(env, store, "guard", tool_input())
    assert (code, out) == (0, hookclient.STATIC_DENY)
    (error,) = hook_errors(store)
    assert (error["reason"], error["stage"], error["detail"]) == (
        "intake_adapter_failed",
        "client",
        "ZeroDivisionError",
    )


def test_the_daemon_gets_the_error_directly_when_no_frame_was_built(env: dict[str, str], store: Path) -> None:
    daemon = Daemon(env)
    try:
        call(env, store, "guard", b"{nope")
        assert [e["reason"] for e in daemon.errors] == ["stdin_invalid"]
        assert hook_errors(store) == []  # delivered once, not also spooled
    finally:
        daemon.close()


def test_the_error_is_spooled_when_the_daemon_will_not_take_it(env: dict[str, str], store: Path) -> None:
    daemon = Daemon(env)
    daemon.reply = lambda f: svc.error_reply(f["id"], "busy", "queue full")
    try:
        call(env, store, "guard", b"{nope")
        assert [e["reason"] for e in hook_errors(store)] == ["stdin_invalid"]
    finally:
        daemon.close()


def test_the_spooled_frame_keeps_the_deny_and_the_error_is_separate(env: dict[str, str], store: Path) -> None:
    call(env, store, "guard", tool_input())
    (frame,) = spooled(store)
    assert frame["payload"]["hook_answer"]["deny_reason"] == "engine_unavailable"
    assert len(hook_errors(store)) == 1


# ---------------------------------------------------------------- the spool itself fails


def test_a_full_spool_still_records_the_error_and_says_the_frame_was_lost(
    env: dict[str, str], store: Path
) -> None:
    code, out, err = call(env, store, "guard", tool_input(), "--spool-max-bytes", "700")
    assert (code, out) == (0, hookclient.STATIC_DENY)
    assert err == ""
    assert spooled(store) == []
    (error,) = hook_errors(store)
    assert error["reason"] == "spool_failed"  # M2-CR-PIPE-8: the frame was lost, so that is the reason
    assert error["detail"].startswith("daemon_unreachable;")  # the original reason is kept in the detail
    assert "frame not spooled" in error["detail"]


def test_when_even_the_spool_fails_it_is_one_line_on_stderr_and_still_a_deny(
    env: dict[str, str], tmp_path: Path
) -> None:
    code, out, err = call(env, tmp_path / "missing" / "store", "guard", tool_input())
    assert (code, out) == (0, hookclient.STATIC_DENY)
    assert err.count("\n") == 1
    assert "hook error not recorded (daemon_unreachable; spool_failed)" in err


def test_when_the_spool_fails_the_error_still_goes_to_a_daemon_that_is_up(
    env: dict[str, str], tmp_path: Path
) -> None:
    daemon = Daemon(env)
    daemon.reply = lambda f: (
        {"v": 1, "id": f["id"], "ok": True, "payload": {"ack": True}}
        if "hook_error" in f["payload"]
        else svc.error_reply(f["id"], "engine_unavailable", "busy")
    )
    try:
        code, out, err = call(env, tmp_path / "missing" / "store", "guard", tool_input())
        assert (code, out, err) == (0, hookclient.STATIC_DENY, "")
        assert [e["reason"] for e in daemon.errors] == ["spool_failed"]
        assert daemon.errors[0]["detail"].startswith("intake_adapter_failed;")
    finally:
        daemon.close()


def test_record_mode_is_silent_even_when_nothing_can_be_recorded(env: dict[str, str], tmp_path: Path) -> None:
    code, out, err = call(env, tmp_path / "missing" / "store", "record", tool_input())
    assert (code, out) == (0, "")
    assert err.count("\n") == 1


def test_an_unusable_runtime_directory_is_a_hook_error(env: dict[str, str], store: Path) -> None:
    runtime = Path(env["XDG_RUNTIME_DIR"]) / "agentgovern"
    runtime.mkdir()
    runtime.chmod(0o777)
    code, out, _ = call(env, store, "guard", tool_input())
    assert (code, out) == (0, hookclient.STATIC_DENY)
    (error,) = hook_errors(store)
    assert (error["reason"], error["stage"]) == ("daemon_unreachable", "connect")


# ---------------------------------------------------------------- one deadline for the whole exchange


class _SlowSocket:
    """connect takes 70 ms; sendall blocks for its whole timeout, then times out."""

    timeout: float | None = None

    def __init__(self, *_: Any) -> None:
        pass

    def __enter__(self) -> _SlowSocket:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def settimeout(self, value: float | None) -> None:
        self.timeout = value

    def connect(self, _path: str) -> None:
        time.sleep(0.07)

    def sendall(self, _data: bytes) -> None:
        _SlowSocket.send_timeout = self.timeout
        raise TimeoutError

    send_timeout: float | None = None


def test_connect_and_send_share_one_deadline(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """M2-CR-PIPE-9: each step gets the time that is left, so the exchange never takes about 2x."""
    monkeypatch.setattr(socket, "socket", _SlowSocket)
    with pytest.raises(hookclient._Fail) as caught:
        hookclient._exchange(tmp_path / "daemon.sock", {"v": 1, "id": "x"}, 100)
    assert caught.value.reason == "daemon_timeout"
    # connect used at least 70 of the 100 ms, so send gets at most the 30 ms left (not a fresh 100 ms);
    # checked on the timeout handed to the socket, not on wall time, which CI runners overshoot
    assert _SlowSocket.send_timeout is not None
    assert _SlowSocket.send_timeout <= 0.031, _SlowSocket.send_timeout
