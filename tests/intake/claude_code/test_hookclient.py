"""2.5 hook client (IN-12, IN-14; design/intake.md §9.1). Inputs are SYNTHETIC (see ``synthetic.py``)."""

from __future__ import annotations

import io
import json
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from agentgovern.config import Capture
from agentgovern.intake import hookclient
from agentgovern.layout import ensure_store
from agentgovern.service import socket as svc
from tests.intake.claude_code import synthetic as syn

pytestmark = pytest.mark.req("IN-12", "IN-14")

DENY_REPLY = {
    "answer": json.dumps(
        {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny"}}
    ),
    "exit": 0,
}


class Daemon:
    """A fake daemon: records the frames it gets and answers with ``reply``."""

    def __init__(self, env: dict[str, str]) -> None:
        self.frames: list[dict[str, Any]] = []
        self.reply: Callable[[dict[str, Any]], dict[str, Any]] = lambda f: {
            "v": 1,
            "id": f["id"],
            "ok": True,
            "payload": {"ack": True, "seq": 1},
        }
        self.delay = 0.0
        self.server = svc.Server(svc.socket_path("daemon", env), self._handle)
        self.server.start()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self.server.serve_forever, args=(self._stop,), daemon=True)
        self._thread.start()

    def _handle(self, raw: bytes) -> dict[str, Any]:
        frame = json.loads(raw)
        self.frames.append(frame)
        if self.delay:
            threading.Event().wait(self.delay)
        return self.reply(frame)

    def close(self) -> None:
        self._stop.set()
        self._thread.join()
        self.server.close()


@pytest.fixture
def env() -> Iterator[dict[str, str]]:
    d = Path(tempfile.mkdtemp(dir="/tmp", prefix="ag"))
    yield {"XDG_RUNTIME_DIR": str(d)}
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def daemon(env: dict[str, str]) -> Iterator[Daemon]:
    d = Daemon(env)
    yield d
    d.close()


@pytest.fixture
def store(tmp_path: Path) -> Path:
    path = tmp_path / ".agentgovern"
    ensure_store(path)
    return path


def run(
    env: dict[str, str],
    store: Path,
    mode: str,
    obj: dict[str, Any] | bytes,
    *extra: str,
) -> tuple[int, str, str]:
    stdin = io.BytesIO(obj if isinstance(obj, bytes) else json.dumps(obj).encode())
    out, err = io.StringIO(), io.StringIO()
    code = hookclient.main(
        ["claude_code", mode, "--store", str(store), *extra], stdin=stdin, stdout=out, stderr=err, env=env
    )
    return code, out.getvalue(), err.getvalue()


def spooled(store: Path) -> list[dict[str, Any]]:
    d = store / "spool" / "hook"
    return [json.loads(p.read_bytes()) for p in sorted(d.glob("*.frame"))] if d.is_dir() else []


# ---------------------------------------------------------------- the module itself


def test_hookclient_imports_no_pydantic_and_no_agentgovern_models() -> None:
    code = (
        "import sys, agentgovern.intake.hookclient;"
        "bad = [m for m in sys.modules if m == 'pydantic' or m.startswith('pydantic.')"
        " or m in {'agentgovern.action','agentgovern.context','agentgovern.decision','agentgovern.config',"
        "'agentgovern._model','agentgovern.intake.contract','agentgovern.install'}];"
        "print(bad); sys.exit(1 if bad else 0)"
    )
    done = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stdout + done.stderr


def test_defaults_match_the_config_defaults() -> None:
    cap = Capture()
    assert cap.hook_deadline_ms == hookclient.DEFAULT_DEADLINE_MS
    assert cap.spool_max_bytes == hookclient.DEFAULT_SPOOL_MAX_BYTES


def test_runs_as_a_module_and_denies_without_a_daemon(tmp_path: Path) -> None:
    runtime = Path(tempfile.mkdtemp(dir="/tmp", prefix="ag"))
    try:
        done = subprocess.run(
            [sys.executable, "-I", "-m", "agentgovern.intake.hookclient", "claude_code", "guard",
             "--store", str(tmp_path / ".agentgovern")],
            input=json.dumps(syn.EVENTS["PreToolUse"]).encode(),
            capture_output=True,
            env={"XDG_RUNTIME_DIR": str(runtime), "PATH": "/usr/bin"},
            check=False,
        )  # fmt: skip
    finally:
        shutil.rmtree(runtime, ignore_errors=True)
    assert done.returncode == 0
    assert done.stdout.decode() == hookclient.STATIC_DENY


# ---------------------------------------------------------------- guard mode


def test_guard_prints_the_daemon_answer_and_its_exit_code(
    env: dict[str, str], daemon: Daemon, store: Path
) -> None:
    daemon.reply = lambda f: {"v": 1, "id": f["id"], "ok": True, "payload": DENY_REPLY}
    code, out, _ = run(env, store, "guard", syn.EVENTS["PreToolUse"])
    assert (code, out) == (0, DENY_REPLY["answer"])
    frame = daemon.frames[0]
    assert frame["phase"] == "pre"
    payload = frame["payload"]
    assert payload["adapter"] == "claude_code"
    assert payload["mode"] == "guard"
    assert payload["spooled"] is False
    assert payload["raw"] == syn.EVENTS["PreToolUse"]
    assert isinstance(payload["observed_at"], int)
    assert spooled(store) == []


def test_guard_allow_is_empty_output(env: dict[str, str], daemon: Daemon, store: Path) -> None:
    daemon.reply = lambda f: {"v": 1, "id": f["id"], "ok": True, "payload": {"answer": "", "exit": 0}}
    assert run(env, store, "guard", syn.EVENTS["PreToolUse"]) == (0, "", "")


def test_exit_two_from_the_daemon_is_passed_through(env: dict[str, str], daemon: Daemon, store: Path) -> None:
    daemon.reply = lambda f: {"v": 1, "id": f["id"], "ok": True, "payload": {**DENY_REPLY, "exit": 2}}
    assert run(env, store, "guard", syn.EVENTS["PreToolUse"])[0] == 2


@pytest.mark.parametrize(
    "payload",
    [
        {"answer": json.dumps({"hookSpecificOutput": {"permissionDecision": "allow"}}), "exit": 0},
        {"answer": json.dumps({"hookSpecificOutput": {"permissionDecision": "ask"}}), "exit": 0},
        {"answer": "plain text", "exit": 0},
        {"answer": "[]", "exit": 0},
        {"answer": "", "exit": 1},
        {"answer": "", "exit": True},
        {"answer": 5, "exit": 0},
        {"exit": 0},
        "nope",
    ],
)
def test_guard_never_prints_an_allow_or_a_malformed_answer(
    env: dict[str, str], daemon: Daemon, store: Path, payload: object
) -> None:
    daemon.reply = lambda f: {"v": 1, "id": f["id"], "ok": True, "payload": payload}
    code, out, _ = run(env, store, "guard", syn.EVENTS["PreToolUse"])
    assert (code, out) == (0, hookclient.STATIC_DENY)
    assert len(spooled(store)) == 1


def test_guard_denies_when_the_daemon_refuses(env: dict[str, str], daemon: Daemon, store: Path) -> None:
    daemon.reply = lambda f: svc.error_reply(f["id"], "busy", "queue full")
    assert run(env, store, "guard", syn.EVENTS["PreToolUse"])[1] == hookclient.STATIC_DENY


def test_guard_denies_and_spools_when_no_daemon_runs(env: dict[str, str], store: Path) -> None:
    code, out, err = run(env, store, "guard", syn.EVENTS["PreToolUse"])
    assert (code, out, err) == (0, hookclient.STATIC_DENY, "")
    (frame,) = spooled(store)
    assert frame["payload"]["spooled"] is True
    assert frame["payload"]["raw"] == syn.EVENTS["PreToolUse"]
    assert json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_static_deny_is_a_deny_and_never_an_allow() -> None:
    body = json.loads(hookclient.STATIC_DENY)["hookSpecificOutput"]
    assert body["permissionDecision"] == "deny"
    assert body["hookEventName"] == "PreToolUse"


@pytest.mark.parametrize("data", [b"not json", b"[1,2]", b"\xff"])
def test_guard_denies_bad_stdin(env: dict[str, str], daemon: Daemon, store: Path, data: bytes) -> None:
    assert run(env, store, "guard", data)[1] == hookclient.STATIC_DENY
    assert daemon.frames == []


def test_guard_denies_oversize_stdin_without_sending(
    env: dict[str, str], daemon: Daemon, store: Path
) -> None:
    big = syn.pre_tool("Write", {"content": "x" * (hookclient.MAX_STDIN + 10)})
    assert run(env, store, "guard", big)[1] == hookclient.STATIC_DENY
    assert daemon.frames == []
    assert spooled(store) == []


BAD_ARGV = [
    [],
    ["claude_code"],
    ["other", "guard"],
    ["claude_code", "guard", "--bad", "1"],
    ["claude_code", "guard", "--deadline-ms", "0"],
    ["claude_code", "guard", "--deadline-ms"],
    ["claude_code", "nonsense"],
]


@pytest.mark.parametrize("argv", BAD_ARGV)
def test_bad_command_line_fails_closed(env: dict[str, str], daemon: Daemon, argv: list[str]) -> None:
    out = io.StringIO()
    code = hookclient.main(argv, stdin=io.BytesIO(b"{}"), stdout=out, stderr=io.StringIO(), env=env)
    assert (code, out.getvalue()) == (0, hookclient.STATIC_DENY)
    assert daemon.frames == []


def test_unexpected_exception_still_denies(
    env: dict[str, str], store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_: object, **__: object) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(hookclient, "_run", boom)
    code, out, err = run(env, store, "guard", syn.EVENTS["PreToolUse"])
    assert (code, out) == (0, hookclient.STATIC_DENY)
    assert "hook client failed" in err
    code, out, _ = run(env, store, "record", syn.EVENTS["PreToolUse"])
    assert (code, out) == (0, "")


def test_spool_failure_is_one_line_on_stderr_and_still_denies(env: dict[str, str], tmp_path: Path) -> None:
    blocked = tmp_path / "file"
    blocked.write_text("x")
    code, out, err = run(env, blocked / "store", "guard", syn.EVENTS["PreToolUse"])
    assert (code, out) == (0, hookclient.STATIC_DENY)
    assert err.count("\n") == 1
    assert "not spooled" in err


# ---------------------------------------------------------------- record mode


@pytest.mark.parametrize("name", list(syn.EVENTS))
def test_record_never_answers_any_event(env: dict[str, str], daemon: Daemon, store: Path, name: str) -> None:
    daemon.reply = lambda f: {"v": 1, "id": f["id"], "ok": True, "payload": DENY_REPLY}
    assert run(env, store, "record", syn.EVENTS[name]) == (0, "", "")
    assert daemon.frames[0]["payload"]["mode"] == "record"


@pytest.mark.parametrize(
    ("event", "phase"),
    [("PreToolUse", "pre"), ("PostToolUse", "post"), ("PostToolUseFailure", "post"),
     ("PermissionDenied", "event"), ("SessionStart", "event"), ("Bogus", "event")],
)  # fmt: skip
def test_frame_phase(env: dict[str, str], daemon: Daemon, store: Path, event: str, phase: str) -> None:
    obj = syn.EVENTS.get(event, syn.common(event))
    run(env, store, "record", obj)
    assert daemon.frames[0]["phase"] == phase


def test_record_spools_when_the_daemon_is_down_and_stays_silent(env: dict[str, str], store: Path) -> None:
    assert run(env, store, "record", syn.EVENTS["PostToolUse"]) == (0, "", "")
    assert len(spooled(store)) == 1


def test_record_spools_a_refused_frame(env: dict[str, str], daemon: Daemon, store: Path) -> None:
    daemon.reply = lambda f: svc.error_reply(f["id"], "busy", "queue full")
    assert run(env, store, "record", syn.EVENTS["PostToolUse"]) == (0, "", "")
    assert len(spooled(store)) == 1


def test_store_defaults_to_the_project_store(env: dict[str, str], tmp_path: Path) -> None:
    project = tmp_path / "proj"
    (project / ".agentgovern").mkdir(parents=True)
    obj = syn.EVENTS["PostToolUse"] | {"cwd": str(project)}
    out = io.StringIO()
    stdin = io.BytesIO(json.dumps(obj).encode())
    hookclient.main(["claude_code", "record"], stdin=stdin, stdout=out, stderr=io.StringIO(), env=env)
    assert len(spooled(project / ".agentgovern")) == 1
    other = tmp_path / "other"
    (other / ".agentgovern").mkdir(parents=True)
    hookclient.main(
        ["claude_code", "record"], stdin=io.BytesIO(json.dumps(syn.EVENTS["PostToolUse"]).encode()),
        stdout=out, stderr=io.StringIO(), env={**env, "CLAUDE_PROJECT_DIR": str(other)},
    )  # fmt: skip
    assert len(spooled(other / ".agentgovern")) == 1


# ---------------------------------------------------------------- daemon misbehaviour


def raw_server(env: dict[str, str], respond: Callable[[socket.socket], None]) -> threading.Thread:
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(svc.socket_path("daemon", env)))
    listener.listen(1)

    def serve() -> None:
        conn, _ = listener.accept()
        with conn, listener:
            svc.read_frame(conn)
            respond(conn)

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    return thread


def send_raw(body: bytes) -> Callable[[socket.socket], None]:
    return lambda conn: conn.sendall(struct.pack(">I", len(body)) + body)


@pytest.mark.parametrize(
    "respond",
    [send_raw(b"not json"), send_raw(b"[1]"), lambda conn: conn.close()],
    ids=["not-json", "not-object", "closed"],
)
def test_guard_denies_a_broken_reply(
    env: dict[str, str], store: Path, respond: Callable[[socket.socket], None]
) -> None:
    thread = raw_server(env, respond)
    code, out, _ = run(env, store, "guard", syn.EVENTS["PreToolUse"])
    thread.join()
    assert (code, out) == (0, hookclient.STATIC_DENY)
    assert len(spooled(store)) == 1


def test_guard_denies_when_the_daemon_is_slow(env: dict[str, str], daemon: Daemon, store: Path) -> None:
    daemon.delay = 0.5
    code, out, _ = run(env, store, "guard", syn.EVENTS["PreToolUse"], "--deadline-ms", "50")
    assert (code, out) == (0, hookclient.STATIC_DENY)
    assert len(spooled(store)) == 1


def test_a_frame_over_the_socket_cap_is_denied_and_not_spooled(
    env: dict[str, str], daemon: Daemon, store: Path
) -> None:
    near_cap = syn.pre_tool("Write", {"content": "x" * (hookclient.MAX_STDIN - 300)})
    assert len(json.dumps(near_cap)) < hookclient.MAX_STDIN
    code, out, _ = run(env, store, "guard", near_cap)
    assert (code, out) == (0, hookclient.STATIC_DENY)
    assert daemon.frames == []
    assert spooled(store) == []


def test_an_unusable_runtime_directory_denies_and_spools(env: dict[str, str], store: Path) -> None:
    Path(env["XDG_RUNTIME_DIR"]).chmod(0o777)  # the runtime dir must be 0700
    Path(env["XDG_RUNTIME_DIR"], "agentgovern").mkdir()
    Path(env["XDG_RUNTIME_DIR"], "agentgovern").chmod(0o777)
    code, out, _ = run(env, store, "guard", syn.EVENTS["PreToolUse"])
    assert (code, out) == (0, hookclient.STATIC_DENY)
    assert len(spooled(store)) == 1


def test_the_spool_bound_option_is_honored(env: dict[str, str], store: Path) -> None:
    code, out, err = run(env, store, "record", syn.EVENTS["PostToolUse"], "--spool-max-bytes", "10")
    assert (code, out) == (0, "")
    assert "not spooled" in err
