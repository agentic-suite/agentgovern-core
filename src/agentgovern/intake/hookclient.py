"""The hook process: one frame to the daemon, print the answer (2.5, IN-12, IN-14; design/intake.md §9.1).

Run as ``<python> -I -m agentgovern.intake.hookclient claude_code <guard|record> [options]``.

This module imports the standard library and the pydantic-free home modules only (``clock``,
``errors``, ``layout``, ``service.socket``, ``intake.spool``, ``intake.claude_code.events``), never
pydantic or an ``agentgovern`` model (Q7); a test asserts it. Options baked into the command by
``init`` (the client never reads config, which would load pydantic):

``--store PATH``           the store (default: the nearest ``.agentgovern/`` from the project directory)
``--deadline-ms N``        how long to wait for the daemon (default 100, ``[capture] hook_deadline_ms``)
``--spool-max-bytes N``    the spool bound (default 64 MiB, ``[capture] spool_max_bytes``)

Guard mode waits for the daemon's answer, prints it and exits with the exit code it gives. Record mode
sends the frame, waits only for the daemon's ack (so a refused frame is spooled, not lost), prints
nothing and exits 0: it never answers a blocking event (IN-12). On any failure the frame is spooled and
a guard-mode hook prints a static deny held here (no daemon needed) and exits 0. The client never
prints an allow: a daemon answer that is not a deny or empty is refused and treated as a failure (Q3).

Frame (``phase`` is ``pre`` for PreToolUse, ``post`` for PostToolUse and PostToolUseFailure, else
``event``)::

    {"v": 1, "id": <hex>, "phase": ..., "payload": {
        "adapter": "claude_code", "adapter_version": ..., "mode": "guard"|"record",
        "observed_at": <int ms>, "raw": <the hook's stdin object>, "spooled": false}}
"""

from __future__ import annotations

import json
import os
import secrets
import socket
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

from agentgovern._version import __version__
from agentgovern.canonical import sorted_json
from agentgovern.clock import SystemClock
from agentgovern.errors import AgentgovernError
from agentgovern.intake.claude_code.events import spec_for
from agentgovern.intake.spool import spool_frame, unreachable_verdict
from agentgovern.layout import resolve_store
from agentgovern.service import socket as svc

__all__ = ["DEFAULT_DEADLINE_MS", "DEFAULT_SPOOL_MAX_BYTES", "STATIC_DENY", "main"]

#: ``[capture] hook_deadline_ms`` and ``[capture] spool_max_bytes`` defaults; a test pins them to config.
DEFAULT_DEADLINE_MS = 100
DEFAULT_SPOOL_MAX_BYTES = 67_108_864
MAX_STDIN = svc.MAX_FRAME
ADAPTER = "claude_code"

#: What a guard hook prints when it cannot get an answer. Held here so no daemon is needed.
STATIC_DENY = sorted_json(
    {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": (
                "agentgovern refused this action (engine_unavailable). The hook could not get a decision "
                "in time. Check that the agentgovern daemon is running (agentgovern doctor), then retry. "
                "retryable=true"
            ),
        }
    }
)


class _Fail(Exception):  # noqa: N818 - a control-flow signal, not an error to catch elsewhere
    """A hook failure: the reason code, where it happened and a short non-secret detail."""

    def __init__(
        self, reason: str, stage: str, detail: str | None = None, *, timed_out: bool = False
    ) -> None:
        super().__init__(reason)
        self.reason = reason
        self.stage = stage
        self.detail = detail
        self.timed_out = timed_out


class _Options:
    def __init__(self, argv: Sequence[str]) -> None:
        self.adapter = ""
        self.mode = "guard"  # an unreadable command line fails closed
        self.store: Path | None = None
        self.deadline_ms = DEFAULT_DEADLINE_MS
        self.spool_max_bytes = DEFAULT_SPOOL_MAX_BYTES
        self.valid = False
        args = list(argv)
        unknown = False
        try:
            self.adapter, mode = args[0], args[1]
            self.mode = "record" if mode == "record" else "guard"
            rest = args[2:]
            for flag, value in zip(rest[::2], rest[1::2], strict=True):
                if flag == "--store":
                    self.store = Path(value)
                elif flag == "--deadline-ms":
                    self.deadline_ms = _positive(value)
                elif flag == "--spool-max-bytes":
                    self.spool_max_bytes = _positive(value)
                else:
                    unknown = True  # keep reading: a later --store must still be honored
            self.valid = self.adapter == ADAPTER and mode in {"guard", "record"} and not unknown
        except (IndexError, ValueError):
            self.valid = False


def _positive(text: str) -> int:
    value = int(text)
    if value <= 0:
        raise ValueError(text)
    return value


def _phase(event: object) -> str:
    spec = spec_for(event)
    return spec.frame_phase if spec is not None else "event"


def _safe_answer(payload: object) -> tuple[str, int]:
    """The daemon's answer, only if it is empty or a ``deny``; anything else is refused (Q3)."""
    if not isinstance(payload, dict):
        raise _Fail("intake_adapter_failed", "reply", "reply payload is not an object")
    answer, code = payload.get("answer"), payload.get("exit")
    if not isinstance(answer, str) or type(code) is not int or code not in (0, 2):
        raise _Fail("intake_adapter_failed", "reply", "reply has no valid answer")
    if answer:
        try:
            body = json.loads(answer)
            decision = body["hookSpecificOutput"]["permissionDecision"]
        except (ValueError, KeyError, TypeError):
            decision = None
        if decision != "deny":
            raise _Fail("intake_adapter_failed", "reply", "reply answer is not a deny")
    return answer, code


def _exchange(path: Path, frame: Mapping[str, Any], deadline_ms: int) -> dict[str, Any]:
    """Send one frame and read the reply, all inside one ``deadline_ms`` that starts before connect."""
    clock = SystemClock()
    end = clock.monotonic_ns() + deadline_ms * 1_000_000

    def left() -> float:  # what is left of the one deadline; never zero (a zero timeout means non-blocking)
        return max((end - clock.monotonic_ns()) / 1e9, 0.001)

    try:
        data = svc.encode_frame(dict(frame))
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(left())
            conn.connect(os.fspath(path))
            conn.settimeout(left())
            conn.sendall(data)
            raw = svc.read_frame(conn, end)
    except svc.ServiceError as exc:
        if str(exc) == "frame too large":
            raise _Fail("frame_too_large", "send") from exc
        raise _Fail("daemon_unreachable", "send", "service error") from exc
    except TimeoutError as exc:
        raise _Fail("daemon_timeout", "reply", timed_out=True) from exc
    except OSError as exc:
        raise _Fail("daemon_unreachable", "connect", type(exc).__name__) from exc
    if raw is None:
        raise _Fail("daemon_unreachable", "reply", "connection closed without a reply")
    try:
        reply = json.loads(raw)
    except ValueError as exc:
        raise _Fail("intake_adapter_failed", "reply", "reply is not JSON") from exc
    if not isinstance(reply, dict):
        raise _Fail("intake_adapter_failed", "reply", "reply is not an object")
    return reply


def _read_stdin(stdin: IO[bytes]) -> dict[str, Any]:
    data = stdin.read(MAX_STDIN + 1)
    if len(data) > MAX_STDIN:
        raise _Fail("frame_too_large", "stdin")
    try:
        obj = json.loads(data)
    except ValueError as exc:  # UnicodeDecodeError is a ValueError
        raise _Fail("stdin_invalid", "stdin") from exc
    if not isinstance(obj, dict):
        raise _Fail("stdin_invalid", "stdin", "input is not an object")
    return obj


def _store(opts: _Options, raw: Mapping[str, Any] | None, env: Mapping[str, str]) -> Path:
    cwd = (raw or {}).get("cwd")
    project = env.get("CLAUDE_PROJECT_DIR") or (cwd if isinstance(cwd, str) else "") or os.getcwd()
    return resolve_store(flag=opts.store, env=env, cwd=Path(project), home=Path.home()).path


def _frame(opts: _Options, raw: Mapping[str, Any], observed_at_ms: int) -> dict[str, Any]:
    return {
        "v": svc.PROTOCOL_VERSION,
        "id": secrets.token_hex(10),
        "phase": _phase(raw.get("hook_event_name")),
        "payload": {
            "adapter": ADAPTER,
            "adapter_version": __version__,
            "mode": opts.mode,
            "observed_at": observed_at_ms,
            "raw": dict(raw),
            "spooled": False,
        },
    }


@dataclass
class _State:
    """What a run knows so far, so a failure at any step can still be reported once."""

    opts: _Options
    env: Mapping[str, str]
    err: IO[str]
    observed_at_ms: int
    raw: dict[str, Any] | None = None
    frame: dict[str, Any] | None = None
    store: Path | None = None

    def store_path(self) -> Path:
        if self.store is None:
            self.store = _store(self.opts, self.raw, self.env)
        return self.store

    def event(self) -> str | None:
        name = (self.raw or {}).get("hook_event_name")
        return name[:64] if isinstance(name, str) else None


def _spool_body(state: _State, frame: Mapping[str, Any]) -> str | None:
    """Spool one frame body. Returns the reason code when it could not be written, else ``None``."""
    try:
        spool_frame(
            state.store_path(),
            observed_at_ms=state.observed_at_ms,
            body=svc.encode_body(dict(frame)),
            max_bytes=state.opts.spool_max_bytes,
        )
    except AgentgovernError as exc:
        return exc.reason
    return None


def _error_frame(state: _State, fail: _Fail, detail: str | None) -> dict[str, Any]:
    """The ``hook-error`` frame (``hook-error.v2``, IN-13): the reason, where and a non-secret detail."""
    error = {
        "reason": fail.reason,
        "harness": ADAPTER,
        "event": state.event(),
        "mode": state.opts.mode,
        "stage": fail.stage,
        "detail": detail,
    }
    return {
        "v": svc.PROTOCOL_VERSION,
        "id": secrets.token_hex(10),
        "phase": "event",
        "payload": {
            "adapter": ADAPTER,
            "adapter_version": __version__,
            "mode": state.opts.mode,
            "observed_at": state.observed_at_ms,
            "hook_error": {k: v for k, v in error.items() if v is not None},
            "spooled": True,
        },
    }


def _report(state: _State, fail: _Fail) -> None:
    """Write exactly one ``hook-error`` for a failure (IN-13, §9.2).

    The original frame is spooled first, with the deny the hook gave (§8), unless it was too large to
    send. The error is then delivered once: straight to the daemon when the input never became a frame
    (the daemon is probably up), otherwise spooled. A spool that cannot take it is one line on stderr.
    """
    detail = fail.detail
    reported = fail
    if state.frame is not None and fail.reason != "frame_too_large":
        verdict = unreachable_verdict(state.opts.mode, timed_out=fail.timed_out)
        payload = {**state.frame["payload"], "spooled": True}
        if verdict.deny:
            payload["hook_answer"] = {"stdout": STATIC_DENY, "exit": 0, "deny_reason": verdict.deny_reason}
        failed = _spool_body(state, {**state.frame, "payload": payload})
        if failed is not None:
            # The frame is lost, so that is the reason on record; the original reason goes in the detail.
            more = f"; {detail}" if detail else ""
            detail = f"{fail.reason}; frame not spooled ({failed}){more}"
            reported = _Fail("spool_failed", fail.stage, detail, timed_out=fail.timed_out)
    error = _error_frame(state, reported, detail)
    if fail.reason in _SEND_DIRECT and _send_error(state, error):
        return
    failed = _spool_body(state, error)
    if failed is not None and fail.reason not in _SEND_DIRECT and _send_error(state, error):
        return  # the spool is unusable but the daemon is up: it can still take the error
    if failed is not None:
        state.err.write(f"agentgovern: hook error not recorded ({fail.reason}; {failed})\n")


def _send_error(state: _State, error: Mapping[str, Any]) -> bool:
    """One attempt to hand the ``hook-error`` to the daemon. ``True`` only when it acknowledged."""
    try:
        reply = _exchange(svc.socket_path("daemon", dict(state.env)), error, state.opts.deadline_ms)
    except (_Fail, svc.ServiceError):
        return False
    return reply.get("ok") is True


#: Failures where no frame was built, so the daemon is probably reachable: try it before the spool.
_SEND_DIRECT = frozenset({"stdin_invalid", "frame_too_large"})


def _finish(opts: _Options, out: IO[str]) -> int:
    """Guard mode prints the static deny; record mode prints nothing (IN-14). Always exit 0."""
    if unreachable_verdict(opts.mode).deny:
        out.write(STATIC_DENY)
        out.flush()
    return 0


def _attempt(state: _State, stdin: IO[bytes], out: IO[str]) -> int:
    """The hook's work. Raises ``_Fail`` on any failure; returns the exit code otherwise."""
    opts = state.opts
    if not opts.valid:
        raise _Fail("stdin_invalid", "argv", "bad command line")
    state.raw = _read_stdin(stdin)
    state.frame = _frame(opts, state.raw, state.observed_at_ms)
    try:
        path = svc.socket_path("daemon", dict(state.env))
    except svc.ServiceError as exc:  # the runtime directory is unusable: the daemon cannot be reached
        raise _Fail("daemon_unreachable", "connect", "runtime directory unusable") from exc
    reply = _exchange(path, state.frame, opts.deadline_ms)
    if opts.mode == "record":
        if reply.get("ok") is not True:
            raise _Fail("daemon_unreachable", "reply", "the daemon refused the frame")
        return 0
    if reply.get("ok") is not True:  # busy, audit_sink_error, ...: never an allow
        raise _Fail("intake_adapter_failed", "reply", "the daemon gave no decision")
    answer, code = _safe_answer(reply.get("payload"))
    out.write(answer)
    out.flush()
    return code


def main(
    argv: Sequence[str] | None = None,
    *,
    stdin: IO[bytes] | None = None,
    stdout: IO[str] | None = None,
    stderr: IO[str] | None = None,
    env: Mapping[str, str] | None = None,
) -> int:
    """Run one hook and return the process exit code. Never raises.

    Any failure writes exactly one ``hook-error`` (IN-13); in guard mode it also prints the static deny.
    """
    out = sys.stdout if stdout is None else stdout
    err = sys.stderr if stderr is None else stderr
    opts = _Options(sys.argv[1:] if argv is None else argv)
    try:
        state = _State(
            opts, os.environ if env is None else env, err, int(SystemClock().now().timestamp() * 1000)
        )
        try:
            return _attempt(state, sys.stdin.buffer if stdin is None else stdin, out)
        except _Fail as fail:
            _report(state, fail)
        except Exception as exc:  # a bug in the client is still a hook failure: report it, then deny
            _report(state, _Fail("intake_adapter_failed", "client", type(exc).__name__))
    except Exception:  # the hook process must always end in a deny (guard) or silence (record)
        err.write("agentgovern: hook client failed\n")
    return _finish(opts, out)


if __name__ == "__main__":
    raise SystemExit(main())
