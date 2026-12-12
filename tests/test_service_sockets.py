"""Process skeletons and owner-only sockets (0.11, design base section 3)."""

from __future__ import annotations

import contextlib
import os
import shutil
import signal
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from agentgovern.service import credentials, daemon, supervisor
from agentgovern.service import socket as svc

pytestmark = pytest.mark.req("X-1")


@pytest.fixture
def rt(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    d = Path(tempfile.mkdtemp(dir="/tmp", prefix="ag"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(d))
    yield d
    shutil.rmtree(d, ignore_errors=True)


def wait_for(cond: Callable[[], bool], timeout: float = 10.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return
        time.sleep(0.01)
    raise AssertionError("condition not met in time")


def ping(path: Path, rid: str = "01") -> dict[str, Any]:
    return svc.request(path, {"v": 1, "id": rid, "phase": "ping", "ctx": None, "payload": {}})


def ping_ok(path: Path) -> bool:
    try:
        return bool(ping(path)["ok"])
    except OSError:
        return False


@pytest.fixture
def server(rt: Path) -> Iterator[svc.Server]:
    srv = svc.Server(svc.socket_path("daemon"))
    srv.start()
    stop = threading.Event()
    t = threading.Thread(target=srv.serve_forever, args=(stop,), daemon=True)
    t.start()
    yield srv
    stop.set()
    t.join()
    srv.close()


def raw_conn(path: Path) -> socket.socket:
    c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    c.settimeout(5)
    c.connect(str(path))
    return c


# --- runtime dir and paths ---------------------------------------------------------------------


def test_runtime_dir_xdg_created_0700(rt: Path) -> None:
    d = svc.runtime_dir()
    assert d == rt / "agentgovern"
    assert stat.S_IMODE(d.stat().st_mode) == 0o700
    assert svc.runtime_dir() == d  # idempotent


def test_runtime_dir_tmpdir_fallback(monkeypatch: pytest.MonkeyPatch, rt: Path) -> None:
    monkeypatch.delenv("XDG_RUNTIME_DIR")
    monkeypatch.setenv("TMPDIR", str(rt))
    d = svc.runtime_dir()
    assert d == rt / f"agentgovern-{os.getuid()}"
    assert stat.S_IMODE(d.stat().st_mode) == 0o700


def test_runtime_dir_explicit_env_mapping(rt: Path) -> None:
    assert svc.runtime_dir({"TMPDIR": str(rt)}).name == f"agentgovern-{os.getuid()}"


def test_runtime_dir_default_tmp(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    monkeypatch.delenv("TMPDIR", raising=False)
    d = svc.runtime_dir()
    assert d == Path("/tmp") / f"agentgovern-{os.getuid()}"  # noqa: S108


def test_runtime_dir_loose_mode_refused(rt: Path) -> None:
    d = rt / "agentgovern"
    d.mkdir(mode=0o755)
    d.chmod(0o755)
    with pytest.raises(svc.ServiceError, match="loose mode"):
        svc.runtime_dir()


def test_runtime_dir_not_a_directory_refused(rt: Path) -> None:
    (rt / "agentgovern").write_text("x")
    with pytest.raises(svc.ServiceError, match="not a directory"):
        svc.runtime_dir()


def test_runtime_dir_symlink_refused(rt: Path) -> None:
    target = rt / "elsewhere"
    target.mkdir(mode=0o700)
    (rt / "agentgovern").symlink_to(target)
    with pytest.raises(svc.ServiceError, match="not a directory"):
        svc.runtime_dir()


def test_runtime_dir_other_owner_refused(rt: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    svc.runtime_dir()
    monkeypatch.setattr(os, "getuid", lambda: os.stat(rt).st_uid + 1)
    with pytest.raises(svc.ServiceError, match="owned by uid"):
        svc.runtime_dir()


def test_runtime_dir_uncreatable(monkeypatch: pytest.MonkeyPatch, rt: Path) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(rt / "missing" / "deeper"))
    with pytest.raises(svc.ServiceError, match="cannot create"):
        svc.runtime_dir()


def test_socket_path_names(rt: Path) -> None:
    base = rt / "agentgovern"
    assert svc.socket_path("daemon") == base / "daemon.sock"
    assert svc.socket_path("credentials") == base / "credentials.sock"
    assert svc.socket_path(svc.supervisor_socket_name("run_1-a")) == base / "sup-run_1-a.sock"


@pytest.mark.parametrize("bad", ["", "a/b", "..", "a b", "x.y", "a\n", "é"])
def test_invalid_run_id_rejected(bad: str) -> None:
    with pytest.raises(svc.ServiceError, match="invalid run_id"):
        svc.supervisor_socket_name(bad)


@pytest.mark.parametrize("bad", ["other", "sup-", "sup-a/b", "sup-../x", "daemon.sock"])
def test_invalid_socket_name_rejected(rt: Path, bad: str) -> None:
    with pytest.raises(svc.ServiceError, match="invalid socket name"):
        svc.socket_path(bad)


def test_socket_path_too_long(rt: Path) -> None:
    with pytest.raises(svc.ServiceError, match="too long"):
        svc.socket_path("sup-" + "a" * 120)


# --- server ------------------------------------------------------------------------------------


def test_socket_mode_0600_and_ping(server: svc.Server) -> None:
    assert stat.S_IMODE(server.path.stat().st_mode) == 0o600
    assert stat.S_ISSOCK(server.path.stat().st_mode)
    reply = ping(server.path, "abc")
    assert reply == {"v": 1, "id": "abc", "ok": True, "payload": {"pong": True}}


def test_multiple_frames_on_one_connection(server: svc.Server) -> None:
    with raw_conn(server.path) as c:
        for i in range(3):
            c.sendall(svc.encode_frame({"v": 1, "id": str(i), "phase": "ping", "ctx": None, "payload": {}}))
            raw = svc.read_frame(c)
            assert raw is not None
            assert b'"ok":true' in raw


def test_encode_is_canonical() -> None:
    frame = svc.encode_frame({"b": 1, "a": "é"})
    assert frame[4:] == '{"a":"é","b":1}'.encode()
    assert struct.unpack(">I", frame[:4])[0] == len(frame) - 4


def test_peer_uid_matches_own_uid(server: svc.Server) -> None:
    with raw_conn(server.path) as c:
        assert svc.peer_uid(c) == os.getuid()


def test_peer_uid_mismatch_rejected(rt: Path) -> None:
    srv = svc.Server(svc.socket_path("daemon"), peer_uid_fn=lambda _c: os.getuid() + 1)
    srv.start()
    stop = threading.Event()
    t = threading.Thread(target=srv.serve_forever, args=(stop,), daemon=True)
    t.start()
    try:
        with raw_conn(srv.path) as c:
            with contextlib.suppress(OSError):
                c.sendall(svc.encode_frame({"v": 1, "id": "1", "phase": "ping", "ctx": None, "payload": {}}))
            with contextlib.suppress(ConnectionResetError):
                assert svc.read_frame(c) is None
        wait_for(lambda: srv.rejected == 1)
    finally:
        stop.set()
        t.join()
        srv.close()


@pytest.mark.req("AP-79")
def test_ap79_a_second_os_user_cannot_reach_the_daemon(rt: Path) -> None:
    """Bob (the next uid) connects to alice's daemon: the peer check closes the connection unanswered (7.10).

    The daemon serves one store for one OS user, so a peer of any other uid is refused before a frame is
    read, and the owner's own connection still works.
    """
    alice, bob = os.getuid(), os.getuid() + 1
    peers = iter([bob, alice])
    srv = svc.Server(svc.socket_path("daemon"), uid=alice, peer_uid_fn=lambda _c: next(peers, alice))
    srv.start()
    stop = threading.Event()
    t = threading.Thread(target=srv.serve_forever, args=(stop,), daemon=True)
    t.start()
    try:
        with raw_conn(srv.path) as c:
            with contextlib.suppress(OSError):
                c.sendall(svc.encode_frame({"v": 1, "id": "1", "phase": "ping", "ctx": None, "payload": {}}))
            with contextlib.suppress(ConnectionResetError):
                assert svc.read_frame(c) is None
        wait_for(lambda: srv.rejected == 1)
        assert ping_ok(srv.path)
        assert srv.rejected == 1
    finally:
        stop.set()
        t.join()
        srv.close()


def test_expected_uid_injectable(rt: Path) -> None:
    srv = svc.Server(svc.socket_path("daemon"), uid=os.getuid() + 1)
    srv.start()
    stop = threading.Event()
    t = threading.Thread(target=srv.serve_forever, args=(stop,), daemon=True)
    t.start()
    try:
        with raw_conn(srv.path):
            pass
        wait_for(lambda: srv.rejected == 1)
    finally:
        stop.set()
        t.join()
        srv.close()


def test_oversize_frame_closes_without_reading_body(server: svc.Server) -> None:
    with raw_conn(server.path) as c:
        c.sendall(struct.pack(">I", svc.MAX_FRAME + 1))  # body never sent: server must not wait for it
        with contextlib.suppress(ConnectionResetError):
            assert c.recv(10) == b""
    assert ping_ok(server.path)  # server still healthy


def test_read_frame_oversize_raises_reason() -> None:
    a, b = socket.socketpair()
    with a, b:
        a.sendall(struct.pack(">I", svc.MAX_FRAME + 1))
        with pytest.raises(svc.ServiceError, match=svc.REASON_TOO_LARGE):
            svc.read_frame(b)


def test_empty_frame_is_a_protocol_error(server: svc.Server) -> None:
    with raw_conn(server.path) as c:
        c.sendall(struct.pack(">I", 0))
        raw = svc.read_frame(c)
    assert raw is not None
    assert b"socket_protocol_error" in raw


def test_encode_frame_oversize_refused() -> None:
    with pytest.raises(svc.ServiceError, match="too large"):
        svc.encode_frame({"x": "a" * svc.MAX_FRAME})


def test_truncated_frame_closes(server: svc.Server) -> None:
    with raw_conn(server.path) as c:
        c.sendall(struct.pack(">I", 10) + b"abc")
        c.shutdown(socket.SHUT_WR)
        assert c.recv(10) == b""
    assert ping_ok(server.path)


@pytest.mark.parametrize(
    "frame",
    [
        {"v": 2, "id": "x", "phase": "ping", "ctx": None, "payload": {}},
        {"v": 1, "id": "x", "phase": "bogus", "ctx": None, "payload": {}},
        {"id": "x", "phase": "ping"},
        {"v": 1, "id": "x", "phase": "pre", "ctx": None, "payload": {}},
    ],
)
def test_unknown_version_or_phase_error_reply(server: svc.Server, frame: dict[str, Any]) -> None:
    reply = svc.request(server.path, frame)
    assert reply["ok"] is False
    assert reply["id"] == "x"
    assert reply["error"]["reason"] == "socket_protocol_error"
    assert "payload" not in reply


@pytest.mark.parametrize("body", [b"not json", b"\xff\xfe", b"[1,2]"])
def test_malformed_body_error_reply(server: svc.Server, body: bytes) -> None:
    with raw_conn(server.path) as c:
        c.sendall(struct.pack(">I", len(body)) + body)
        raw = svc.read_frame(c)
    assert raw is not None
    assert b'"ok":false' in raw
    assert b"socket_protocol_error" in raw
    assert b'"id":null' in raw


@pytest.mark.parametrize(
    "body",
    [
        b'{"v":1,"id":"x","phase":[]}',
        b'{"v":1,"id":"x","phase":{}}',
        b'{"v":true,"id":"x","phase":"ping"}',
        b'{"v":1.0,"id":"x","phase":"ping"}',
        b"[" * 100000 + b"]" * 100000,
        b'{"a":' * 5000 + b"1" + b"}" * 5000,
    ],
)
def test_handle_request_is_total(body: bytes) -> None:
    """M0-CR-09: hostile bodies get a socket_protocol_error reply, never an exception."""
    reply = svc.handle_request(body)
    assert reply["ok"] is False
    assert reply["error"]["reason"] == "socket_protocol_error"


def test_handler_crash_still_replies_protocol_error(rt: Path) -> None:
    def boom(_raw: bytes) -> dict[str, Any]:
        raise RuntimeError("handler bug")

    srv = svc.Server(svc.socket_path("daemon"), boom)
    srv.start()
    stop = threading.Event()
    t = threading.Thread(target=srv.serve_forever, args=(stop,), daemon=True)
    t.start()
    try:
        reply = svc.request(srv.path, {"v": 1, "id": "x", "phase": "ping"})
        assert reply["error"]["reason"] == "socket_protocol_error"
    finally:
        stop.set()
        t.join()
        srv.close()


def test_deep_nesting_over_the_wire_gets_reply(server: svc.Server) -> None:
    body = b"[" * 100000 + b"]" * 100000
    with raw_conn(server.path) as c:
        c.sendall(struct.pack(">I", len(body)) + body)
        raw = svc.read_frame(c)
    assert raw is not None
    assert b"socket_protocol_error" in raw


def test_slow_client_gets_total_deadline(rt: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """M0-CR-23: a drip-feeding client is cut off by a per-connection total deadline."""
    monkeypatch.setattr(svc, "_CONN_DEADLINE", 0.6)
    srv = svc.Server(svc.socket_path("daemon"))
    srv.start()
    stop = threading.Event()
    t = threading.Thread(target=srv.serve_forever, args=(stop,), daemon=True)
    t.start()
    try:
        with raw_conn(srv.path) as c:
            c.sendall(struct.pack(">I", 100))
            start = time.monotonic()
            closed = False
            while time.monotonic() - start < 5:
                try:
                    c.sendall(b"a")
                except OSError:
                    closed = True
                    break
                time.sleep(0.2)
            assert closed or c.recv(10) == b""
            assert time.monotonic() - start < 3
    finally:
        stop.set()
        t.join()
        srv.close()


def test_concurrent_connections_are_bounded(rt: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """M0-CR-23: connections beyond the cap are closed; a freed slot is reusable."""
    monkeypatch.setattr(svc, "MAX_CONNECTIONS", 2)
    srv = svc.Server(svc.socket_path("daemon"))
    srv.start()
    stop = threading.Event()
    t = threading.Thread(target=srv.serve_forever, args=(stop,), daemon=True)
    t.start()
    try:
        a, b = raw_conn(srv.path), raw_conn(srv.path)
        wait_for(lambda: srv.active == 2)
        with raw_conn(srv.path) as extra, contextlib.suppress(ConnectionResetError):
            assert svc.read_frame(extra) is None
        a.close()
        wait_for(lambda: srv.active == 1)
        assert ping_ok(srv.path)
        b.close()
    finally:
        stop.set()
        t.join()
        srv.close()


def test_supervisor_signal_forward_tolerates_vanished_child(
    rt: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M0-CR-23: ProcessLookupError from killpg must not crash the supervisor."""

    def gone(_pid: int, _sig: int) -> None:
        raise ProcessLookupError

    monkeypatch.setattr(os, "killpg", gone)
    stop = threading.Event()
    stop.set()
    code = "import time; time.sleep(0.5)"
    assert supervisor.main("r9", [sys.executable, "-c", code], stop) == 0


# --- stale and live sockets --------------------------------------------------------------------


def test_stale_socket_is_removed_after_failed_connect(rt: Path) -> None:
    path = svc.socket_path("daemon")
    dead = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    dead.bind(str(path))
    dead.close()  # file stays, nobody listens
    assert path.exists()
    srv = svc.Server(path)
    srv.start()
    try:
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    finally:
        srv.close()
    assert not path.exists()


def test_live_socket_is_not_removed(server: svc.Server) -> None:
    other = svc.Server(server.path)
    with pytest.raises(svc.ServiceError, match="listening"):
        other.start()
    assert server.path.exists()
    assert ping_ok(server.path)


def test_non_socket_file_is_not_removed(rt: Path) -> None:
    path = svc.socket_path("daemon")
    path.write_text("precious")
    with pytest.raises(svc.ServiceError, match="not a socket"):
        svc.Server(path).start()
    assert path.read_text() == "precious"


def test_unprovable_stale_is_refused(rt: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = svc.socket_path("daemon")
    dead = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    dead.bind(str(path))
    dead.close()
    real = socket.socket.connect

    def boom(self: socket.socket, addr: Any) -> None:
        if self.family == socket.AF_UNIX:
            raise PermissionError("denied")
        real(self, addr)

    monkeypatch.setattr(socket.socket, "connect", boom)
    with pytest.raises(svc.ServiceError, match="cannot prove"):
        svc.Server(path).start()
    assert path.exists()


def test_bind_failure_propagates(rt: Path) -> None:
    path = rt / "agentgovern" / ("x" * 200)
    svc.runtime_dir()
    with pytest.raises(OSError):  # noqa: PT011
        svc.Server(path).start()


def test_wrong_mode_after_bind_is_refused(rt: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = svc.socket_path("daemon")
    monkeypatch.setattr(os, "chmod", lambda *_a, **_k: None)
    monkeypatch.setattr(os, "umask", lambda _m: 0o022)  # bind with a loose umask, chmod disabled
    srv = svc.Server(path)
    with pytest.raises(svc.ServiceError, match="wrong owner or mode"):
        srv.start()
    assert not path.exists()


def test_serve_before_start_refused(rt: Path) -> None:
    with pytest.raises(svc.ServiceError, match="not started"):
        svc.Server(svc.socket_path("daemon")).serve_forever(threading.Event())


def test_request_without_reply_raises(rt: Path) -> None:
    path = svc.socket_path("daemon")
    lst = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    lst.bind(str(path))
    lst.listen(1)

    def closer() -> None:
        conn, _ = lst.accept()
        svc.read_frame(conn)
        conn.close()

    t = threading.Thread(target=closer, daemon=True)
    t.start()
    try:
        with pytest.raises(svc.ServiceError, match="without a reply"):
            ping(path)
    finally:
        t.join()
        lst.close()


def test_request_non_object_reply_raises(rt: Path) -> None:
    path = svc.socket_path("daemon")
    lst = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    lst.bind(str(path))
    lst.listen(1)

    def answer() -> None:
        conn, _ = lst.accept()
        svc.read_frame(conn)
        conn.sendall(struct.pack(">I", 2) + b"[]")
        conn.close()

    t = threading.Thread(target=answer, daemon=True)
    t.start()
    try:
        with pytest.raises(svc.ServiceError, match="not an object"):
            ping(path)
    finally:
        t.join()
        lst.close()


# --- entry points, in process ------------------------------------------------------------------


@pytest.mark.parametrize(("mod", "name"), [(daemon, "daemon"), (credentials, "credentials")])
def test_service_main_serves_ping_and_cleans_up(rt: Path, mod: Any, name: str) -> None:
    stop = threading.Event()
    result: list[int] = []
    t = threading.Thread(target=lambda: result.append(mod.main(stop)))
    t.start()
    path = rt / "agentgovern" / f"{name}.sock"
    wait_for(lambda: ping_ok(path))
    stop.set()
    t.join(timeout=10)
    assert result == [0]
    assert not path.exists()


def test_daemon_main_stops_on_sigterm(rt: Path) -> None:
    path = rt / "agentgovern" / "daemon.sock"

    def later() -> None:
        wait_for(lambda: ping_ok(path))
        os.kill(os.getpid(), signal.SIGTERM)

    threading.Thread(target=later, daemon=True).start()
    before = signal.getsignal(signal.SIGTERM)
    assert daemon.main() == 0
    assert signal.getsignal(signal.SIGTERM) == before
    assert not path.exists()


def test_supervisor_main_returns_child_status(rt: Path) -> None:
    assert supervisor.main("r1", [sys.executable, "-c", "import sys; sys.exit(7)"]) == 7
    assert not (rt / "agentgovern" / "sup-r1.sock").exists()


def test_supervisor_reports_signal_death(rt: Path) -> None:
    code = "import os, signal; os.kill(os.getpid(), signal.SIGKILL)"
    assert supervisor.main("r2", [sys.executable, "-c", code]) == 128 + signal.SIGKILL


def test_supervisor_serves_ping_and_new_session(rt: Path, tmp_path: Path) -> None:
    pidfile = tmp_path / "pg"
    code = (
        "import os, time, pathlib\n"
        f"pathlib.Path({str(pidfile)!r}).write_text(f'{{os.getpgrp()}} {{os.getpid()}}')\n"
        "time.sleep(30)\n"
    )
    stop = threading.Event()
    result: list[int] = []
    t = threading.Thread(
        target=lambda: result.append(supervisor.main("r3", [sys.executable, "-c", code], stop))
    )
    t.start()
    sock = rt / "agentgovern" / "sup-r3.sock"
    wait_for(lambda: ping_ok(sock) and pidfile.exists() and pidfile.read_text() != "")
    pgid, pid = map(int, pidfile.read_text().split())
    assert pgid == pid != os.getpgrp()  # own process group, not ours
    stop.set()  # forwarded as SIGTERM to the child's group
    t.join(timeout=10)
    assert result == [128 + signal.SIGTERM]


def test_supervisor_invalid_run_id_rejected(rt: Path) -> None:
    with pytest.raises(svc.ServiceError, match="invalid run_id"):
        supervisor.main("../evil", [sys.executable, "-c", "pass"])


def test_supervisor_bad_command_cleans_socket(rt: Path) -> None:
    with pytest.raises(FileNotFoundError):
        supervisor.main("r4", ["/nonexistent/agentgovern-test-binary"])
    assert not (rt / "agentgovern" / "sup-r4.sock").exists()


# --- subprocess: supervisor survives daemon death ----------------------------------------------


def _spawn(code: str, env: dict[str, str]) -> subprocess.Popen[bytes]:
    return subprocess.Popen([sys.executable, "-c", code], env=env)


def test_supervisor_survives_daemon_kill(rt: Path) -> None:
    env = {**os.environ, "XDG_RUNTIME_DIR": str(rt)}
    base = rt / "agentgovern"
    d = _spawn("import sys; from agentgovern.service import daemon; sys.exit(daemon.main())", env)
    s = _spawn(
        "import sys; from agentgovern.service import supervisor; "
        "sys.exit(supervisor.main('live', [sys.executable, '-c', 'import time; time.sleep(60)']))",
        env,
    )
    try:
        wait_for(lambda: ping_ok(base / "daemon.sock") and ping_ok(base / "sup-live.sock"))
        d.kill()
        d.wait(timeout=10)
        assert s.poll() is None
        assert ping_ok(base / "sup-live.sock")
        assert not ping_ok(base / "daemon.sock")  # socket file may remain, but nobody answers
    finally:
        s.terminate()
        assert s.wait(timeout=10) == 128 + signal.SIGTERM
        if d.poll() is None:  # pragma: no cover - cleanup only
            d.kill()
    assert not (base / "sup-live.sock").exists()


def test_daemon_subprocess_sigterm_removes_socket(rt: Path) -> None:
    env = {**os.environ, "XDG_RUNTIME_DIR": str(rt)}
    path = rt / "agentgovern" / "daemon.sock"
    p = _spawn("import sys; from agentgovern.service import daemon; sys.exit(daemon.main())", env)
    try:
        wait_for(lambda: ping_ok(path))
        p.send_signal(signal.SIGTERM)
        assert p.wait(timeout=10) == 0
    finally:
        if p.poll() is None:  # pragma: no cover - cleanup only
            p.kill()
    assert not path.exists()
