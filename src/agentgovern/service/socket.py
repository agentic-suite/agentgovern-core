"""Runtime directory, owner-only AF_UNIX server, framing and client (design base 3.1, 3.2).

Protection, in order: directory 0700, socket 0600 (bound under a restrictive umask and verified),
peer uid equal to the server uid on every accepted connection, stale sockets removed only after a
failed connect proves nobody listens.
"""

from __future__ import annotations

import contextlib
import json
import os
import signal
import socket as _socket
import stat
import struct
import sys
import threading
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

from agentgovern import layout
from agentgovern.canonical import sorted_json
from agentgovern.clock import SystemClock
from agentgovern.errors import AgentgovernError
from agentgovern.layout import is_safe_identifier, make_private_dir

MAX_FRAME = 1024 * 1024
PROTOCOL_VERSION = 1
#: ``reload`` is the daemon's control phase: read the policy again now (design/decide.md §9.5, Q13).
PHASES = frozenset({"pre", "post", "event", "ask", "ping", "reload"})
REASON_PROTOCOL = "socket_protocol_error"
REASON_TOO_LARGE = "socket_frame_too_large"
_MAX_PATH = 100  # macOS caps AF_UNIX paths at 104 bytes including the terminator
_CONN_TIMEOUT = 5.0
_CONN_DEADLINE = 10.0  # total time allowed to read one frame (drip-feed defence)
MAX_CONNECTIONS = 32
MAX_DEPTH = 64
_CLOCK = SystemClock()
_ACCEPT_POLL = 0.1
#: The peer uid of the connection the current thread is serving (design/approve.md §14.4). A handler that
#: must know who is asking reads it with :func:`current_peer_uid`; it is ``None`` outside a served connection.
_PEER = threading.local()

Handler = Callable[[dict[str, Any]], dict[str, Any]]
#: Answers one validated request of a phase other than ``ping`` (the request object in, the reply out).
PhaseHandler = Callable[[dict[str, Any]], dict[str, Any]]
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
    if not os.path.lexists(path):
        try:
            make_private_dir(path)
        except AgentgovernError as exc:
            if not os.path.lexists(path):  # lost a race to another process: that is fine
                raise ServiceError(f"cannot create runtime directory {path}") from exc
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
    valid = name in ("daemon", "credentials") or (name.startswith("sup-") and is_safe_identifier(name[4:]))
    if not valid:
        raise ServiceError(f"invalid socket name: {name!r}")
    path = runtime_dir(env) / f"{name}.sock"
    if len(os.fsencode(path)) > _MAX_PATH:
        raise ServiceError(f"socket path too long for AF_UNIX: {path}")
    return path


def supervisor_socket_name(run_id: str) -> str:
    """Socket name for a run id; rejects ids outside ``^[a-zA-Z0-9_-]+$``."""
    if not is_safe_identifier(run_id):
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


def current_peer_uid() -> int | None:
    """The uid of the peer of the connection this thread is serving, or ``None`` when it serves none.

    Set by :class:`Server` after its own peer check passed. A handler that acts for a person (the ``ask``
    phase, §14.4) checks it again and fails closed on ``None``, so a handler called any other way refuses.
    """
    uid = getattr(_PEER, "uid", None)
    return uid if isinstance(uid, int) else None


@contextlib.contextmanager
def peer_context(uid: int) -> Iterator[None]:
    """Run a handler as if ``uid`` were the peer (the server does; tests do to name a peer)."""
    before = getattr(_PEER, "uid", None)
    _PEER.uid = uid
    try:
        yield
    finally:
        _PEER.uid = before


# --- framing ---------------------------------------------------------------------------------


def encode_body(obj: dict[str, Any]) -> bytes:
    return sorted_json(obj).encode("utf-8")


def encode_frame(obj: dict[str, Any]) -> bytes:
    body = encode_body(obj)
    if len(body) > MAX_FRAME:
        raise ServiceError("frame too large")
    return struct.pack(">I", len(body)) + body


def _read_exact(conn: _socket.socket, n: int, deadline: float | None = None) -> bytes | None:
    buf = bytearray()
    while len(buf) < n:
        if deadline is not None:
            remaining = (deadline - _CLOCK.monotonic_ns()) / 1e9
            if remaining <= 0:
                raise TimeoutError("frame read deadline exceeded")
            conn.settimeout(min(_CONN_TIMEOUT, remaining))
        chunk = conn.recv(n - len(buf))
        if not chunk:
            return None
        buf.extend(chunk)
    return bytes(buf)


def read_frame(conn: _socket.socket, deadline: float | None = None) -> bytes | None:
    """Read one frame body. None on EOF; ServiceError(REASON_TOO_LARGE) before reading an oversize body.

    ``deadline`` is an absolute monotonic instant in ns (``SystemClock``); passing it makes the
    whole frame (not each ``recv``) time out with ``TimeoutError``.
    """
    head = _read_exact(conn, 4, deadline)
    if head is None:
        return None
    (length,) = struct.unpack(">I", head)
    if length > MAX_FRAME:
        raise ServiceError(REASON_TOO_LARGE)
    return _read_exact(conn, length, deadline) if length else b""


def error_reply(req_id: object, reason: str, message: str) -> dict[str, Any]:
    return {
        "v": PROTOCOL_VERSION,
        "id": req_id if isinstance(req_id, str) else None,
        "ok": False,
        "error": {"reason": reason, "message": message},
    }


def _too_deep(raw: bytes) -> bool:
    """True when the JSON text nests arrays/objects deeper than ``MAX_DEPTH`` (string-aware scan)."""
    depth = 0
    in_str = escaped = False
    for byte in raw:
        if in_str:
            if escaped:
                escaped = False
            elif byte == 0x5C:  # backslash
                escaped = True
            elif byte == 0x22:
                in_str = False
        elif byte == 0x22:
            in_str = True
        elif byte in (0x5B, 0x7B):  # [ {
            depth += 1
            if depth > MAX_DEPTH:
                return True
        elif byte in (0x5D, 0x7D):  # ] }
            depth -= 1
    return False


def _parse(raw: bytes) -> tuple[object, str | None]:
    """Decode a body; the second item is a problem description when it cannot be decoded."""
    if _too_deep(raw):
        return None, "body is nested too deeply"
    try:
        return json.loads(raw), None
    except (ValueError, RecursionError):  # UnicodeDecodeError is a ValueError
        return None, "body is not valid JSON"


def handle_request(raw: bytes, phases: Mapping[str, PhaseHandler] | None = None) -> dict[str, Any]:
    """Validate one request; ``ping`` is answered here, any other phase by ``phases`` (daemon intake).

    A phase with no handler gets an ok:false reply. Total: any malformed input yields a
    ``socket_protocol_error`` reply, never an exception.
    """
    obj, problem = _parse(raw)
    if problem is not None or not isinstance(obj, dict):
        return error_reply(None, REASON_PROTOCOL, problem or "body is not an object")
    req_id = obj.get("id")
    version = obj.get("v")
    if type(version) is not int or version != PROTOCOL_VERSION:  # bool is an int: reject it
        return error_reply(req_id, REASON_PROTOCOL, "unsupported protocol version")
    phase = obj.get("phase")
    if not isinstance(phase, str) or phase not in PHASES:
        return error_reply(req_id, REASON_PROTOCOL, "unknown phase")
    if phase != "ping":
        handler = (phases or {}).get(phase)
        if handler is None:
            return error_reply(req_id, REASON_PROTOCOL, "phase not implemented in this release")
        return handler(obj)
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
        self._active = 0
        self._lock = threading.Lock()

    @property
    def active(self) -> int:
        """Connections currently being served."""
        return self._active

    def start(self) -> None:
        _probe_stale(self.path)
        sock = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
        old = layout.hold_umask(0o177)
        try:
            sock.bind(os.fspath(self.path))
        except OSError:
            sock.close()
            raise
        finally:
            layout.release_umask(old)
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
            with self._lock:
                full = self._active >= MAX_CONNECTIONS
                if not full:
                    self._active += 1
            if full:
                conn.close()  # over the cap: refuse by closing; the client sees EOF
                continue
            threading.Thread(target=self._serve_conn, args=(conn,), daemon=True).start()

    def close(self) -> None:
        if self._sock is not None:
            self._sock.close()
            self._sock = None
        with contextlib.suppress(OSError):
            os.unlink(self.path)

    def _serve_conn(self, conn: _socket.socket) -> None:
        try:
            self._serve_conn_inner(conn)
        finally:
            with self._lock:
                self._active -= 1

    def _serve_conn_inner(self, conn: _socket.socket) -> None:
        with conn:
            try:
                peer = self._peer_uid(conn)
                if peer != self._uid:
                    self.rejected += 1
                    return
                conn.settimeout(_CONN_TIMEOUT)
                while True:
                    raw = read_frame(conn, _CLOCK.monotonic_ns() + int(_CONN_DEADLINE * 1e9))
                    if raw is None:
                        return
                    try:
                        with peer_context(peer):
                            reply = self._handler(raw)
                    except Exception:  # the connection thread must never die unhandled
                        reply = error_reply(None, REASON_PROTOCOL, "request could not be handled")
                    conn.sendall(encode_frame(reply))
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
