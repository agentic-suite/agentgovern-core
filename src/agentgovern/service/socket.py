"""Runtime directory, owner-only AF_UNIX server, framing and client (design base 3.1, 3.2).

Protection, in order: directory 0700, socket 0600 (bound under a restrictive umask and verified),
peer uid equal to the server uid on every accepted connection, stale sockets removed only after a
failed connect proves nobody listens.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import signal
import socket as _socket
import stat
import struct
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from agentgovern.canonical import sorted_json

MAX_FRAME = 1024 * 1024
PROTOCOL_VERSION = 1
PHASES = frozenset({"pre", "post", "event", "ask", "ping"})
REASON_PROTOCOL = "socket_protocol_error"
REASON_TOO_LARGE = "socket_frame_too_large"
_RUN_ID = re.compile(r"^[a-zA-Z0-9_-]+$")
_MAX_PATH = 100  # macOS caps AF_UNIX paths at 104 bytes including the terminator
_CONN_TIMEOUT = 5.0
_ACCEPT_POLL = 0.1

Handler = Callable[[dict[str, Any]], dict[str, Any]]
PeerUid = Callable[["_socket.socket"], int]


class ServiceError(Exception):
    """A socket or runtime-directory safety check failed (fail closed)."""


# --- runtime directory and paths -------------------------------------------------------------


def runtime_dir_path(env: dict[str, str] | None = None) -> Path:
    """Where the per-user runtime directory is. Pure: creates and checks nothing (``doctor``)."""
    environ = os.environ if env is None else env
    xdg = environ.get("XDG_RUNTIME_DIR")
    tmp = Path(environ.get("TMPDIR") or "/tmp")  # noqa: S108
    return Path(xdg) / "agentgovern" if xdg else tmp / f"agentgovern-{os.getuid()}"


def runtime_dir(env: dict[str, str] | None = None) -> Path:
    """Return the per-user runtime directory, creating it 0700 and verifying owner and mode."""
    uid = os.getuid()
    path = runtime_dir_path(env)
    try:
        os.mkdir(path, 0o700)
    except FileExistsError:
        pass
    except OSError as exc:
        raise ServiceError(f"cannot create runtime directory {path}: {exc.strerror}") from exc
    st = os.lstat(path)
    if not stat.S_ISDIR(st.st_mode):
        raise ServiceError(f"runtime path is not a directory: {path}")
    if st.st_uid != uid:
        raise ServiceError(f"runtime directory {path} is owned by uid {st.st_uid}, not {uid}")
    if stat.S_IMODE(st.st_mode) & 0o077:
        raise ServiceError(f"runtime directory {path} has loose mode {stat.S_IMODE(st.st_mode):04o}")
    return path


def socket_path(name: str, env: dict[str, str] | None = None) -> Path:
    """Path for ``daemon``, ``credentials`` or ``sup-<run_id>`` under the runtime directory."""
    valid = name in ("daemon", "credentials") or (name.startswith("sup-") and _RUN_ID.fullmatch(name[4:]))
    if not valid:
        raise ServiceError(f"invalid socket name: {name!r}")
    path = runtime_dir(env) / f"{name}.sock"
    if len(os.fsencode(path)) > _MAX_PATH:
        raise ServiceError(f"socket path too long for AF_UNIX: {path}")
    return path


def supervisor_socket_name(run_id: str) -> str:
    """Socket name for a run id; rejects ids outside ``^[a-zA-Z0-9_-]+$``."""
    if not _RUN_ID.fullmatch(run_id):
        raise ServiceError(f"invalid run_id: {run_id!r}")
    return f"sup-{run_id}"


# --- peer credentials ------------------------------------------------------------------------


def peer_uid(conn: _socket.socket) -> int:
    """Uid of the process on the other end of a connected AF_UNIX socket.

    Linux: ``SO_PEERCRED`` (struct ucred: pid, uid, gid). macOS: ``LOCAL_PEERCRED`` at level
    ``SOL_LOCAL`` (struct xucred: version, uid, ...), the ``getpeereid`` mechanism.
    """
    if sys.platform == "darwin":
        sol_local, local_peercred, xucred_size = 0, 0x001, 76
        raw = conn.getsockopt(sol_local, local_peercred, xucred_size)
        return int(struct.unpack_from("II", raw)[1])
    # Linux branch; macOS CI cannot reach it, Linux CI covers it (the platform branch above is the other).
    raw = conn.getsockopt(_socket.SOL_SOCKET, _socket.SO_PEERCRED, struct.calcsize("3i"))  # pragma: no cover
    return int(struct.unpack("3i", raw)[1])  # pragma: no cover


# --- framing ---------------------------------------------------------------------------------


def encode_body(obj: dict[str, Any]) -> bytes:
    return sorted_json(obj).encode("utf-8")


def encode_frame(obj: dict[str, Any]) -> bytes:
    body = encode_body(obj)
    if len(body) > MAX_FRAME:
        raise ServiceError("frame too large")
    return struct.pack(">I", len(body)) + body


def _read_exact(conn: _socket.socket, n: int) -> bytes | None:
    buf = bytearray()
    while len(buf) < n:
        chunk = conn.recv(n - len(buf))
        if not chunk:
            return None
        buf.extend(chunk)
    return bytes(buf)


def read_frame(conn: _socket.socket) -> bytes | None:
    """Read one frame body. None on EOF; ServiceError(REASON_TOO_LARGE) before reading an oversize body."""
    head = _read_exact(conn, 4)
    if head is None:
        return None
    (length,) = struct.unpack(">I", head)
    if length > MAX_FRAME:
        raise ServiceError(REASON_TOO_LARGE)
    return _read_exact(conn, length) if length else b""


def error_reply(req_id: object, reason: str, message: str) -> dict[str, Any]:
    return {
        "v": PROTOCOL_VERSION,
        "id": req_id if isinstance(req_id, str) else None,
        "ok": False,
        "error": {"reason": reason, "message": message},
    }


def handle_request(raw: bytes) -> dict[str, Any]:
    """M0 protocol: ``ping`` only; unknown version or phase gets an ok:false reply."""
    try:
        obj = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return error_reply(None, REASON_PROTOCOL, "body is not valid JSON")
    if not isinstance(obj, dict):
        return error_reply(None, REASON_PROTOCOL, "body is not an object")
    req_id = obj.get("id")
    if obj.get("v") != PROTOCOL_VERSION:
        return error_reply(req_id, REASON_PROTOCOL, "unsupported protocol version")
    phase = obj.get("phase")
    if phase not in PHASES:
        return error_reply(req_id, REASON_PROTOCOL, "unknown phase")
    if phase != "ping":
        return error_reply(req_id, REASON_PROTOCOL, "phase not implemented in this release")
    return {"v": PROTOCOL_VERSION, "id": req_id, "ok": True, "payload": {"pong": True}}


# --- server ----------------------------------------------------------------------------------


def _probe_stale(path: Path) -> None:
    """Remove a stale socket only after a failed connect proves nobody listens."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return
    if not stat.S_ISSOCK(st.st_mode):
        raise ServiceError(f"{path} exists and is not a socket")
    probe = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
    try:
        probe.settimeout(1.0)
        try:
            probe.connect(os.fspath(path))
        except (ConnectionRefusedError, FileNotFoundError):
            with contextlib.suppress(FileNotFoundError):
                os.unlink(path)
            return
        except OSError as exc:
            raise ServiceError(f"cannot prove {path} is stale: {exc}") from exc
        raise ServiceError(f"another process is listening on {path}")
    finally:
        probe.close()


class Server:
    """Owner-only AF_UNIX server speaking the length-prefixed JSON protocol."""

    def __init__(
        self,
        path: Path,
        handler: Callable[[bytes], dict[str, Any]] = handle_request,
        *,
        uid: int | None = None,
        peer_uid_fn: PeerUid = peer_uid,
    ) -> None:
        self.path = path
        self._handler = handler
        self._uid = os.getuid() if uid is None else uid
        self._peer_uid = peer_uid_fn
        self._sock: _socket.socket | None = None
        self.rejected = 0

    def start(self) -> None:
        _probe_stale(self.path)
        sock = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
        old = os.umask(0o177)
        try:
            sock.bind(os.fspath(self.path))
        except OSError:
            sock.close()
            raise
        finally:
            os.umask(old)
        try:
            os.chmod(self.path, 0o600)
            st = os.lstat(self.path)
            if stat.S_IMODE(st.st_mode) != 0o600 or st.st_uid != os.getuid():
                raise ServiceError(f"socket {self.path} has wrong owner or mode")
            sock.listen(16)
            sock.settimeout(_ACCEPT_POLL)
        except BaseException:
            sock.close()
            with contextlib.suppress(OSError):
                os.unlink(self.path)
            raise
        self._sock = sock

    def serve_forever(self, stop: threading.Event) -> None:
        sock = self._sock
        if sock is None:
            raise ServiceError("server not started")
        while not stop.is_set():
            try:
                conn, _ = sock.accept()
            except TimeoutError:
                continue
            threading.Thread(target=self._serve_conn, args=(conn,), daemon=True).start()

    def close(self) -> None:
        if self._sock is not None:
            self._sock.close()
            self._sock = None
        with contextlib.suppress(OSError):
            os.unlink(self.path)

    def _serve_conn(self, conn: _socket.socket) -> None:
        with conn:
            try:
                if self._peer_uid(conn) != self._uid:
                    self.rejected += 1
                    return
                conn.settimeout(_CONN_TIMEOUT)
                while True:
                    raw = read_frame(conn)
                    if raw is None:
                        return
                    conn.sendall(encode_frame(self._handler(raw)))
            except (ServiceError, OSError):
                return  # oversize frame, bad peer or timeout: close without reading further


def run_service(name: str, stop: threading.Event | None = None, env: dict[str, str] | None = None) -> int:
    """Bind ``name``'s socket and serve until ``stop`` is set or SIGTERM/SIGINT arrives."""
    event = stop if stop is not None else threading.Event()
    server = Server(socket_path(name, env))
    server.start()
    restore = install_stop_signals(event)
    try:
        server.serve_forever(event)
    finally:
        restore()
        server.close()
    return 0


def install_stop_signals(event: threading.Event) -> Callable[[], None]:
    """Set ``event`` on SIGTERM/SIGINT (main thread only); return a function restoring the old handlers."""
    if threading.current_thread() is not threading.main_thread():
        return lambda: None

    def _stop(_signum: int, _frame: object) -> None:
        event.set()

    old = {s: signal.signal(s, _stop) for s in (signal.SIGTERM, signal.SIGINT)}

    def _restore() -> None:
        for s, h in old.items():
            signal.signal(s, h)

    return _restore


# --- client ----------------------------------------------------------------------------------


def request(path: Path, frame: dict[str, Any], timeout: float = 5.0) -> dict[str, Any]:
    """Send one frame and return the decoded reply."""
    with _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM) as conn:
        conn.settimeout(timeout)
        conn.connect(os.fspath(path))
        conn.sendall(encode_frame(frame))
        raw = read_frame(conn)
    if raw is None:
        raise ServiceError("connection closed without a reply")
    reply = json.loads(raw)
    if not isinstance(reply, dict):
        raise ServiceError("reply is not an object")
    return reply
