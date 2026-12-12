"""Library mode: decide and record in this process, with no daemon (WBS 2.25, BX-11; design/intake.md §13.3).

:class:`Library` is the one ledger-backed engine behind ``agentgovern.evaluate`` and the LangGraph
recorder. It sends *library frames* to :class:`~agentgovern.intake.pipeline.Pipeline`, the same path the
daemon runs for hook frames, so there is no second copy of limits, redaction, decide or record.

Where the frame goes (Q14):

1. If no daemon holds the store, this process opens the ledger as its single writer and runs the
   pipeline on one worker thread (the dedup index and the writer belong to the thread that opened them).
2. If the writer lock is held, the frame goes to the daemon over its socket.
3. If neither works the call fails: :class:`LibraryError` with ``audit_sink_error``. Callers turn that
   into a deny; nothing here ever allows.

The worker is a plain daemon thread, not a ``ThreadPoolExecutor``: the executor refuses new work once
the interpreter starts shutting down, and the SDK must still be able to write at exit.

**Policy events (design/decide.md §20).** When this process holds the writer, its pipeline writes the
events of the store's policy loader (the loader of ``default_decider(store)``, which the SDK and the
LangGraph guard share), seeds it from the ledger when it opens, and writes what is still queued at
close. With an injected decider there is no policy loader and no policy event. When the daemon holds
the writer, the daemon writes the events of its own loader, which reads the files before it records a
decision this process sent. There is no forced reload here: a library process reads a changed policy
at its next decision (Q13); ``agentgovern reload`` reaches the daemon.

Importing this module loads no ledger, pipeline or service code. They load on the first call.
"""

from __future__ import annotations

import functools
import os
import queue
import secrets
import threading
from collections.abc import Callable, Mapping
from concurrent.futures import Future
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeVar

from agentgovern.clock import SystemClock
from agentgovern.errors import AgentgovernError

if TYPE_CHECKING:
    from agentgovern.action import Action
    from agentgovern.approve.stage import ApprovalStage
    from agentgovern.context import RunContext
    from agentgovern.decide.engine import Decider, PolicySource
    from agentgovern.decision import Decision
    from agentgovern.intake.pipeline import Pipeline
    from agentgovern.record.ledger.dedup import Intake
    from agentgovern.record.ledger.writer import Ledger

__all__ = ["Library", "LibraryError", "acquire", "release", "release_all"]

T = TypeVar("T")

_CLOCK = SystemClock()
_REMOTE_TIMEOUT = 5.0
_LOCKED = "ledger_locked"
_NOT_OWNED = "store_not_owned"


class LibraryError(Exception):
    """A frame could not be taken or recorded. ``reason`` is a registered reason code."""

    def __init__(self, reason: str, message: str = "") -> None:
        super().__init__(message or reason)
        self.reason = reason


class _Worker:
    """One daemon thread that runs submitted callables in order."""

    def __init__(self, name: str) -> None:
        self._jobs: queue.SimpleQueue[tuple[Callable[[], Any], Future[Any]] | None] = queue.SimpleQueue()
        self._thread = threading.Thread(target=self._loop, name=name, daemon=True)
        self._stopped = False
        self._thread.start()

    def _loop(self) -> None:
        while (job := self._jobs.get()) is not None:
            fn, future = job
            if not future.set_running_or_notify_cancel():
                continue
            try:
                future.set_result(fn())
            except BaseException as exc:  # handed to the caller
                future.set_exception(exc)

    @property
    def stopped(self) -> bool:
        return self._stopped

    def run(self, fn: Callable[[], T]) -> T:
        if threading.current_thread() is self._thread:
            return fn()
        if self._stopped:
            raise RuntimeError("the library engine is closed")
        future: Future[T] = Future()
        self._jobs.put((fn, future))
        return future.result()

    def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        self._jobs.put(None)
        if threading.current_thread() is not self._thread:
            self._thread.join()


class _Current:
    """The Decider the pipeline holds: it asks whichever decider the engine has now."""

    def __init__(self, engine: Library) -> None:
        self._engine = engine

    def decide(self, action: Action, ctx: RunContext) -> Decision:
        from agentgovern.decide.engine import default_decider  # noqa: PLC0415

        chosen = self._engine.decider
        decider = chosen if chosen is not None else default_decider(self._engine.store_path)
        return decider.decide(action, ctx)

    def policy(self) -> PolicySource | None:
        """The policy source whose events the pipeline writes: the store engine's, unless a decider was
        injected (it reads no policy files)."""
        from agentgovern.decide.engine import default_decider  # noqa: PLC0415

        store = self._engine.store_path
        if self._engine.decider is not None or store is None:
            return None
        return default_decider(store).policy_source()


class Library:
    """Decides and records for one store, in process when it can, through the daemon when it must."""

    def __init__(
        self,
        store: Path | None = None,
        *,
        decider: Decider | None = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self._store = store
        #: The store this library opened (resolved on first local use); the default decider is its engine.
        self.store_path: Path | None = None
        self.decider = decider
        self._env = dict(os.environ if env is None else env)
        self._worker = _Worker("agentgovern-library")
        self._pipeline: Pipeline | None = None
        self._ledger: Ledger | None = None
        self._intake: Intake | None = None
        self._stage: ApprovalStage | None = None
        self._remote = False
        self._refs = 1

    # ---- the one call ----------------------------------------------------------------------

    def call(self, op: str, **body: Any) -> dict[str, Any]:  # noqa: ANN401 - op-specific JSON fields
        """Run one library operation and return the reply payload, or raise :class:`LibraryError`."""
        frame_body = {"op": op, "observed_at": int(_CLOCK.now().timestamp() * 1000), **body}
        try:
            return self._worker.run(lambda: self._dispatch(frame_body))
        except LibraryError:
            raise
        except Exception as exc:  # fail closed: the caller denies
            raise LibraryError("audit_sink_error", f"raised {type(exc).__name__}") from exc

    def _dispatch(self, frame_body: dict[str, Any]) -> dict[str, Any]:
        if not self._remote:
            try:
                pipeline = self._open()
            except AgentgovernError as err:
                if err.reason == _NOT_OWNED:  # AP-79: say whose store it is, not a generic sink failure
                    raise LibraryError(_NOT_OWNED, err.message) from err
                if err.reason != _LOCKED:
                    raise LibraryError("audit_sink_error", err.reason) from err
                self._remote = True  # another process (the daemon) is the writer
            except Exception as exc:
                raise LibraryError("audit_sink_error", f"raised {type(exc).__name__}") from exc
            else:
                reply = pipeline.handle("pre", {"library": frame_body})
                if self._stage is not None:
                    self._stage.pump()  # deadlines, warnings and deliveries move on this worker (§5.8)
                if not reply.ok:
                    raise LibraryError(reply.reason or "audit_sink_error", reply.message or "")
                return reply.payload
        try:
            return self._send(frame_body)
        except LibraryError:
            self._remote = False  # the daemon may be gone by the next call: try the ledger again
            raise

    def _send(self, frame_body: dict[str, Any]) -> dict[str, Any]:
        """The writer is another process: send the frame to the daemon (Q14)."""
        from agentgovern.service import socket as svc  # noqa: PLC0415 - only when the daemon holds the store

        try:
            path = svc.socket_path("daemon", self._env)
            frame = {
                "v": svc.PROTOCOL_VERSION,
                "id": secrets.token_hex(10),
                "phase": "pre",
                "payload": {"library": frame_body},
            }
            reply = svc.request(path, frame, _REMOTE_TIMEOUT)
        except Exception as exc:  # neither path works
            raise LibraryError("audit_sink_error", "the daemon holds the store and did not answer") from exc
        if reply.get("ok") is True and isinstance(reply.get("payload"), dict):
            return dict(reply["payload"])
        error = reply.get("error")
        code = error.get("reason") if isinstance(error, dict) else None
        raise LibraryError(code if isinstance(code, str) and code else "audit_sink_error")

    # ---- opening the store -----------------------------------------------------------------

    def _open(self) -> Pipeline:
        if self._pipeline is not None:
            return self._pipeline
        from agentgovern.approve.stage import open_stage, unavailable  # noqa: PLC0415
        from agentgovern.clock import TimeGuard  # noqa: PLC0415 - lazy: only when recording
        from agentgovern.config import load_default, store_approval_routing  # noqa: PLC0415
        from agentgovern.intake.pipeline import FALLBACK_TYPES, Pipeline  # noqa: PLC0415
        from agentgovern.intake.registry import AdapterRegistry  # noqa: PLC0415
        from agentgovern.intake.sessions import SessionTracker  # noqa: PLC0415
        from agentgovern.layout import ensure_store  # noqa: PLC0415
        from agentgovern.log import get_logger  # noqa: PLC0415
        from agentgovern.record.ledger.dedup import open_intake  # noqa: PLC0415
        from agentgovern.record.ledger.writer import open_ledger  # noqa: PLC0415
        from agentgovern.registry import AgentRegistry  # noqa: PLC0415

        cwd, home = Path.cwd(), Path.home()
        path = self._store_path(cwd, home)
        ensure_store(path)
        self.store_path = path
        config = load_default(cwd=cwd, home=home, env=self._env, flags={}, home_flag=path).config
        guard = TimeGuard(_CLOCK)
        ledger = open_ledger(path, config, guard=guard)
        try:
            # The approval stage is the same construction the daemon uses (design/approve.md §5.8, I10). It
            # opens first: its recovery finishes or aborts the answers a crash left prepared before the
            # ledger's intake is opened.
            try:
                stage: ApprovalStage | None = open_stage(
                    path,
                    config,
                    ledger=ledger,
                    guard=guard,
                    routing=functools.partial(
                        store_approval_routing,
                        path,
                        cwd=cwd,
                        home=home,
                        env=self._env,
                        trusted_store=self._trusted_store(cwd, home),
                    ),
                )
            except (AgentgovernError, OSError, ValueError) as exc:  # asks are denied without it (§19)
                get_logger("intake.library").error(
                    "the approval stage could not open", extra={"cause": unavailable(exc)}
                )
                ledger.degrade(
                    "approval_store_unavailable", "the approval stage could not open; asks are denied"
                )
                stage = None
            try:
                intake = open_intake(path, config, ledger, guard=guard, fallback_types=FALLBACK_TYPES)
                try:
                    current = _Current(self)
                    pipeline = Pipeline(
                        ledger=ledger,
                        intake=intake,
                        adapters=AdapterRegistry({}),
                        decider=current,
                        tracker=SessionTracker(AgentRegistry(path, _CLOCK), _CLOCK),
                        capture=config.capture,
                        guard=guard,
                        policy=current.policy,
                        approvals=None if stage is None else stage.intake,
                        approvals_unavailable=stage is None,
                    )
                except BaseException:
                    intake.close()
                    raise
            except BaseException:
                if stage is not None:
                    stage.close()
                raise
        except BaseException:
            ledger.close()
            raise
        self._ledger, self._intake, self._pipeline, self._stage = ledger, intake, pipeline, stage
        return pipeline

    def _trusted_store(self, cwd: Path, home: Path) -> bool:
        """False for a store found as the project's ``.agentgovern/``: an agent can write it, so its config
        is never the user layer that names approvers (design/approve.md §24 Q7)."""
        if self._store is not None:
            return True
        from agentgovern.layout import resolve_store  # noqa: PLC0415

        return resolve_store(flag=None, env=self._env, cwd=cwd, home=home).source != "project"

    def _store_path(self, cwd: Path, home: Path) -> Path:
        if self._store is not None:
            return self._store
        from agentgovern.layout import resolve_store  # noqa: PLC0415

        return resolve_store(flag=None, env=self._env, cwd=cwd, home=home).path

    # ---- life ------------------------------------------------------------------------------

    def close(self) -> None:
        """Release the ledger's writer lock and stop the worker. Safe to call twice."""

        def shut() -> None:
            if self._pipeline is not None:
                self._pipeline.flush_policy_events()  # what a load queued with no decision after it
            if self._stage is not None:
                self._stage.close()
            if self._intake is not None:
                self._intake.close()
            if self._ledger is not None:
                self._ledger.close()
            self._intake = self._ledger = self._pipeline = self._stage = None

        if self._worker.stopped:
            return
        try:
            self._worker.run(shut)
        finally:
            self._worker.stop()


# ---- one engine per store in this process ------------------------------------------------------
#
# Two users of one store in a process (the SDK and a LangGraph guard) must share the writer: a second
# open would find the lock held and send frames to a daemon that is not there.

_lock = threading.Lock()
_shared: dict[str, Library] = {}


def _key(store: Path | None) -> str:
    if store is not None:
        return str(store.absolute())
    return f"default:{os.environ.get('AGENTGOVERN_HOME') or ''}:{os.getcwd()}"


def acquire(store: Path | None = None, *, decider: Decider | None = None) -> Library:
    """The shared engine for ``store`` (the store the CLI would pick when ``None``). Pair with ``release``."""
    key = _key(store)
    with _lock:
        found = _shared.get(key)
        if found is not None:
            found._refs += 1
            if decider is not None:
                found.decider = decider  # the caller that decides names the decider (tests inject one)
            return found
        made = Library(store, decider=decider)
        _shared[key] = made
        return made


def release(library: Library) -> None:
    """Give up one reference; the last one closes the engine and frees the writer lock."""
    with _lock:
        library._refs -= 1
        if library._refs > 0:
            return
        for key, value in list(_shared.items()):
            if value is library:
                del _shared[key]
    library.close()


def release_all() -> None:
    """Close every engine now (process exit)."""
    with _lock:
        engines = list(_shared.values())
        _shared.clear()
    for engine in engines:
        engine.close()
