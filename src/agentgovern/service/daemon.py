"""Daemon entry points: ``main`` serves ``ping``; ``serve`` is the hook intake daemon (2.3, IN-8, X-6).

``serve`` is the one writer of the store's ledger. At start it recovers pending transactions, opens a
coverage window and records the capture settings; it then serves hook frames until stopped (SIGTERM or
SIGINT), drains the hook spool every 5 s, and on a clean stop closes the window.
"""

from __future__ import annotations

import functools
import threading
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from agentgovern.clock import Clock, SystemClock, TimeGuard
from agentgovern.config import Config
from agentgovern.decide.engine import Decider, default_decider
from agentgovern.doctor import HIGH_WATER_FILE
from agentgovern.intake.pipeline import FALLBACK_TYPES, Pipeline
from agentgovern.intake.registry import AdapterRegistry, load_adapters
from agentgovern.intake.server import IntakeService
from agentgovern.intake.sessions import SessionTracker
from agentgovern.record.ledger.dedup import keyed_digest, local_key, open_intake
from agentgovern.record.ledger.state import StateRecorder
from agentgovern.record.ledger.transaction import Participant, recover_transactions
from agentgovern.record.ledger.writer import open_ledger
from agentgovern.registry import AgentRegistry
from agentgovern.service.socket import Server, handle_request, install_stop_signals, run_service, socket_path

#: The capture settings the daemon records at start (``config-changed`` once per real change, RE-13).
_RECORDED = ("enforce", "privacy", "sample_per_10000")


def main(stop: threading.Event | None = None) -> int:
    """Serve ``ping`` until SIGTERM/SIGINT (or ``stop``); the socket is removed on exit."""
    return run_service("daemon", stop)


def _adapters(
    given: AdapterRegistry | None,
    factory: Callable[[Config, Callable[[str], str]], AdapterRegistry] | None,
    config: Config,
    key: bytes,
) -> AdapterRegistry:
    """The adapters to serve: the ones passed in, else ``factory(config, keyed_digest)``, else entry points.

    A factory lets the caller build an adapter with the store's settings (``privacy``, ``capture_prompts``
    and a store-keyed digest function) instead of its defaults.
    """
    if given is not None:
        return given
    if factory is not None:
        return factory(config, lambda text: keyed_digest(key, text))
    return configured_adapters(config, lambda text: keyed_digest(key, text))


def configured_adapters(config: Config, digest: Callable[[str], str]) -> AdapterRegistry:
    """The registered adapters, with Claude Code built from the store's capture settings.

    The entry-point instance records metadata only and writes no digest (Q23), so the daemon replaces it
    with one that follows ``[capture] privacy`` and ``capture_prompts`` and digests under the store key.
    """
    from agentgovern.intake.claude_code.adapter import ADAPTER_NAME, ClaudeCodeAdapter  # noqa: PLC0415

    registered = load_adapters()
    adapters = {name: registered.get(name) for name in registered.names()}
    if ADAPTER_NAME in adapters:
        adapters[ADAPTER_NAME] = ClaudeCodeAdapter(
            privacy=config.capture.privacy,
            capture_prompts=config.capture.capture_prompts,
            keyed_digest=digest,
        )
    return AdapterRegistry(adapters)


def serve(  # noqa: PLR0913 - one keyword per collaborator a test or the CLI may inject
    store: Path,
    config: Config,
    stop: threading.Event | None = None,
    *,
    adapters: AdapterRegistry | None = None,
    adapters_for: Callable[[Config, Callable[[str], str]], AdapterRegistry] | None = None,
    decider: Decider | None = None,
    participants: Sequence[Participant] = (),
    env: Mapping[str, str] | None = None,
    clock: Clock | None = None,
    config_digest: str | None = None,
    queue_size: int | None = None,
    home: Path | None = None,
) -> int:
    """Run the hook intake daemon on ``store`` until ``stop`` or SIGTERM/SIGINT. Returns 0."""
    event = stop if stop is not None else threading.Event()
    wall = clock if clock is not None else SystemClock()
    guard = TimeGuard(wall, store / HIGH_WATER_FILE)
    ledger = open_ledger(store, config, guard=guard)
    recorder = StateRecorder(ledger, wall)
    intake = None
    server = None
    accept = None
    restore = install_stop_signals(event)
    try:
        for participant in participants:  # before the first append, lock held (M1 carry-over)
            recover_transactions(ledger, participant)
        intake = open_intake(store, config, ledger, guard=guard, fallback_types=FALLBACK_TYPES)
        pipeline = Pipeline(
            ledger=ledger,
            intake=intake,
            adapters=_adapters(adapters, adapters_for, config, local_key(ledger)[0]),
            decider=decider if decider is not None else default_decider(store),
            tracker=SessionTracker(AgentRegistry(store, wall), wall),
            capture=config.capture,
            guard=guard,
            home=home,
        )
        service = IntakeService(
            pipeline,
            store,
            abandoned_after_seconds=config.capture.abandoned_after_seconds,
            clock=wall,
            spool_max_bytes=config.capture.spool_max_bytes,
            hook_deadline_ms=config.capture.hook_deadline_ms,
            **({} if queue_size is None else {"queue_size": queue_size}),
        )
        server = Server(
            socket_path("daemon", None if env is None else dict(env)),
            functools.partial(handle_request, phases=service.phases()),
        )
        server.start()
        recorder.open_window(config_digest=config_digest)
        for key in _RECORDED:
            recorder.emit("config-changed", f"capture.{key}", None, getattr(config.capture, key))
        recorder.flush(force=True)
        accepting = threading.Thread(target=server.serve_forever, args=(event,), daemon=True)
        accept = accepting
        accepting.start()
        worker_stop = threading.Event()

        def _stop_worker() -> None:
            event.wait()
            accepting.join()  # stop taking frames first, then finish the queue
            worker_stop.set()

        threading.Thread(target=_stop_worker, daemon=True).start()
        service.run(worker_stop)
        recorder.close_window(config_digest=config_digest)  # a clean stop only
    finally:
        restore()
        event.set()
        if accept is not None:
            accept.join()
        if server is not None:
            server.close()
        recorder.close()
        if intake is not None:
            intake.close()
        ledger.close()
    return 0
