"""Daemon entry points: ``main`` serves ``ping``; ``serve`` is the hook intake daemon (2.3, IN-8, X-6).

``serve`` is the one writer of the store's ledger. At start it recovers pending transactions, opens a
coverage window and records the capture settings; it then serves hook frames until stopped (SIGTERM or
SIGINT), drains the hook spool every 5 s, and on a clean stop writes the policy events still queued and
closes the window.

**Policy reload (design/decide.md §9.5, Q13).** The daemon decides with its store's engine and writes
the events of that engine's policy loader. ``agentgovern reload`` (:func:`cmd_reload`) sends the
``reload`` phase over the daemon socket; SIGHUP queues the same reload. Either reads the policy again on
the worker, whatever its stat fingerprint says, and writes the events at once; the reply says which
policy is in force, or where it fails to load. Reload reads policy files only in 0.1.0: when the config's
``[policy]`` or ``[vocabulary]`` no longer has the digest of the settings in force, the command says a
restart applies it and exits 4.

**The approval stage (design/approve.md §5.8, §17, I10).** After the ledger's transactions are recovered the
daemon opens the stage with :func:`agentgovern.approve.stage.open_stage`, the same construction the library
uses: the SQLite approval store under the store directory, its own crash recovery, the bus, the intake the
pipeline raises requests through, the answer pipeline, the scheduler with the escalation hook and the bus
consumer. The scheduler and the consumer run on their own threads while the worker serves frames; the worker
takes the store's commit lock around the ledger writes it makes, as the stage's threads do. A stage that
cannot open (a store that fails, a routing that does not load) is logged and the daemon serves without it:
every ask is then only denied, never allowed (§19).
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import os
import secrets
import signal
import threading
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from agentgovern.approve.contract import ApprovalRecord
from agentgovern.approve.stage import ApprovalStage, open_stage, unavailable
from agentgovern.clock import Clock, SystemClock, TimeGuard
from agentgovern.config import ApprovalRouting, Config, Tier, store_approval_routing
from agentgovern.decide.engine import Decider, Settings, default_decider, load_settings
from agentgovern.doctor import HIGH_WATER_FILE
from agentgovern.errors import REASON_CODES, AgentgovernError, ExitCode
from agentgovern.intake.pipeline import FALLBACK_TYPES, RELOAD_PHASE, Pipeline, PolicyOpener
from agentgovern.intake.registry import AdapterRegistry, load_adapters
from agentgovern.intake.server import IntakeService
from agentgovern.intake.sessions import SessionTracker
from agentgovern.log import get_logger
from agentgovern.record.ledger.dedup import keyed_digest, local_key, open_intake
from agentgovern.record.ledger.state import StateRecorder
from agentgovern.record.ledger.transaction import Participant, recover_transactions
from agentgovern.record.ledger.writer import Ledger, open_ledger
from agentgovern.registry import AgentRegistry
from agentgovern.service.socket import (
    PROTOCOL_VERSION,
    PhaseHandler,
    Server,
    ServiceError,
    handle_request,
    install_stop_signals,
    request,
    run_service,
    socket_path,
)

#: The capture settings the daemon records at start (``config-changed`` once per real change, RE-13).
_RECORDED = ("enforce", "privacy", "sample_per_10000")
#: How long ``agentgovern reload`` waits for the daemon: a policy read is well under a second.
_RELOAD_TIMEOUT = 15.0
_log = get_logger("service.daemon")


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


def serve(  # noqa: PLR0913, PLR0915 - one keyword per collaborator a test or the CLI may inject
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
    ask: PhaseHandler | None = None,
    routing: Callable[[], ApprovalRouting] | None = None,
) -> int:
    """Run the hook intake daemon on ``store`` until ``stop`` or SIGTERM/SIGINT. Returns 0.

    ``routing`` reads the trusted approval routing (rosters, channels, ladders) each time it is called; the
    default reads the layers of ``store``'s config the way ``store_approval_routing`` says. ``ask`` replaces
    the ``ask`` socket phase the approval stage would serve.
    """
    event = stop if stop is not None else threading.Event()
    wall = clock if clock is not None else SystemClock()
    guard = TimeGuard(wall, store / HIGH_WATER_FILE)
    ledger = open_ledger(store, config, guard=guard)
    recorder = StateRecorder(ledger, wall)
    intake = None
    server = None
    accept = None
    stage: ApprovalStage | None = None
    restore = install_stop_signals(event)
    reloads: list[IntakeService] = []  # the service SIGHUP reaches, once it exists
    restore_hup = install_reload_signal(lambda: _reload_on_worker(reloads))
    try:
        for participant in participants:  # before the first append, lock held (M1 carry-over)
            recover_transactions(ledger, participant)
        read_routing = _routing_reader(store, env, routing)
        stage = _open_stage(store, config, ledger, guard, read_routing)  # recovers its own transactions too
        intake = open_intake(store, config, ledger, guard=guard, fallback_types=FALLBACK_TYPES)
        chosen, policy, settings = _decider(store, decider)
        pipeline = Pipeline(
            ledger=ledger,
            intake=intake,
            adapters=_adapters(adapters, adapters_for, config, local_key(ledger)[0]),
            decider=chosen,
            tracker=SessionTracker(AgentRegistry(store, wall), wall),
            capture=config.capture,
            guard=guard,
            home=home,
            policy=policy,
            config_settings=settings,
            approvals=None if stage is None else stage.intake,
            approvals_unavailable=stage is None,
        )
        service = IntakeService(
            pipeline,
            store,
            abandoned_after_seconds=config.capture.abandoned_after_seconds,
            clock=wall,
            spool_max_bytes=config.capture.spool_max_bytes,
            hook_deadline_ms=config.capture.hook_deadline_ms,
            ask=ask
            if ask is not None or stage is None
            else stage.ask_service(tiers_for=_ladder_of(read_routing)).handle,
            lock=None if stage is None else stage.lock,
            **({} if queue_size is None else {"queue_size": queue_size}),
        )
        reloads.append(service)
        phases = {**service.phases(), RELOAD_PHASE: service.submit}  # the reload runs on the worker
        server = Server(
            socket_path("daemon", None if env is None else dict(env)),
            functools.partial(handle_request, phases=phases),
        )
        server.start()
        recorder.open_window(config_digest=config_digest)
        for key in _RECORDED:
            recorder.emit("config-changed", f"capture.{key}", None, getattr(config.capture, key))
        recorder.flush(force=True)
        accepting = threading.Thread(target=server.serve_forever, args=(event,), daemon=True)
        accept = accepting
        accepting.start()
        if stage is not None:
            stage.start()  # the scheduler and the consumer run beside the worker until the stop below
        worker_stop = threading.Event()

        def _stop_worker() -> None:
            event.wait()
            accepting.join()  # stop taking frames first, then finish the queue
            worker_stop.set()

        threading.Thread(target=_stop_worker, daemon=True).start()
        service.run(worker_stop)
        if stage is not None:
            stage.stop()  # nothing else appends to the ledger from here
        pipeline.flush_policy_events()  # a load with no decision after it (decide §20)
        recorder.close_window(config_digest=config_digest)  # a clean stop only
    finally:
        restore_hup()
        restore()
        event.set()
        if accept is not None:
            accept.join()
        if server is not None:
            server.close()
        recorder.close()
        if stage is not None:
            stage.close()
        if intake is not None:
            intake.close()
        ledger.close()
    return 0


def _routing_reader(
    store: Path, env: Mapping[str, str] | None, routing: Callable[[], ApprovalRouting] | None
) -> Callable[[], ApprovalRouting]:
    """The trusted approval routing, read afresh each call: the one given, or the store's config layers."""
    if routing is not None:
        return routing
    return functools.partial(
        store_approval_routing,
        store,
        cwd=Path.cwd(),
        home=Path.home(),
        env=dict(os.environ if env is None else env),
    )


def _ladder_of(read: Callable[[], ApprovalRouting]) -> Callable[[ApprovalRecord], Sequence[Tier]]:
    """``tiers_for`` of the ``ask`` service: the ladder of a record's class, empty when the class is unknown
    (the card then shows minutes, never a guess, AP-42)."""

    def tiers_for(record: ApprovalRecord) -> Sequence[Tier]:
        klass = read().classes.get(record.class_)
        return () if klass is None else klass.tiers

    return tiers_for


def _open_stage(
    store: Path,
    config: Config,
    ledger: Ledger,
    guard: TimeGuard,
    read: Callable[[], ApprovalRouting],
) -> ApprovalStage | None:
    """The approval stage over ``store``, or ``None`` when it cannot open (logged; asks are then denied)."""
    try:
        return open_stage(store, config, ledger=ledger, guard=guard, routing=read)
    except (AgentgovernError, OSError, ValueError) as exc:
        _log.error("the approval stage could not open", extra={"cause": unavailable(exc)})
        ledger.degrade("approval_store_unavailable", "the approval stage could not open; asks are denied")
        return None


def _decider(
    store: Path, given: Decider | None
) -> tuple[Decider, PolicyOpener | None, Callable[[], Settings] | None]:
    """The decider to serve, the policy source whose events the daemon writes, and how a reload reads
    the config's ``[policy]`` and ``[vocabulary]`` now: the store's engine, its loader and the engine's
    own settings reader, unless a decider was injected (it reads no policy files)."""
    if given is not None:
        return given, None, None
    engine = default_decider(store)
    return engine, engine.policy_source, functools.partial(load_settings, engine.store or store, os.environ)


# ---- forced policy reload (design/decide.md §9.5, Q13) ------------------------------------------


def install_reload_signal(reload: Callable[[], None]) -> Callable[[], None]:
    """Run ``reload`` at SIGHUP (main thread only); return a function that puts the old handler back.

    The handler only starts a thread: the reload waits for the daemon's worker, and the worker may be the
    very thread the signal interrupted.
    """
    hup = getattr(signal, "SIGHUP", None)
    if hup is None or threading.current_thread() is not threading.main_thread():
        return lambda: None

    def _hup(_signum: int, _frame: object) -> None:
        threading.Thread(target=reload, name="agentgovern-reload", daemon=True).start()

    old = signal.signal(hup, _hup)

    def _restore() -> None:
        signal.signal(hup, signal.SIG_DFL if old is None else old)

    return _restore


def _reload_on_worker(services: Sequence[IntakeService]) -> None:
    """SIGHUP: the reload ``agentgovern reload`` asks for, queued on the worker; no one reads the reply."""
    if not services:
        return  # the signal came before the service existed: the first decision reads the policy anyway
    # a signal thread has no caller: on an error, the next reload or decision reads the files
    with contextlib.suppress(Exception):
        services[0].submit({"v": PROTOCOL_VERSION, "id": "sighup", "phase": RELOAD_PHASE, "payload": {}})


def cmd_reload(args: argparse.Namespace) -> int:
    """``agentgovern reload``: the running daemon reads its policy again now (decide §9.5, Q13).

    The files are read whatever their stat fingerprint says, and the policy events are written at once.
    A policy that does not load is printed the way ``agentgovern check`` prints it, and fails closed.
    """
    try:
        path = socket_path("daemon")
    except ServiceError as exc:
        raise AgentgovernError(
            "daemon_unreachable",
            what=f"The daemon socket cannot be used ({exc})",
            now="Nothing was reloaded",
            next_step="Run agentgovern doctor to see what is wrong with the runtime directory",
        ) from exc
    if args.dry_run:
        print(f"would ask the daemon on {path} to read its policy again; nothing was sent")
        return ExitCode.OK
    frame = {"v": PROTOCOL_VERSION, "id": secrets.token_hex(10), "phase": RELOAD_PHASE, "payload": {}}
    try:
        reply = request(path, frame, _RELOAD_TIMEOUT)
    except (OSError, ServiceError, ValueError) as exc:
        raise AgentgovernError(
            "daemon_unreachable",
            what=f"No daemon answered on {path}",
            now="Nothing was reloaded",
            next_step="Start the daemon; a library process reads a changed policy at its next decision",
        ) from exc
    body = reply.get("payload")
    if reply.get("ok") is not True or not isinstance(body, dict):
        raise _refused(reply)
    return _show_reload(body)


def _registered(code: object, fallback: str) -> str:
    """``code`` when it is a registered reason with its own exit code, else ``fallback``."""
    known = REASON_CODES.get(code) if isinstance(code, str) else None
    return code if isinstance(code, str) and known is not None and known.exit is not None else fallback


def _refused(reply: Mapping[str, Any]) -> AgentgovernError:
    error = reply.get("error")
    error = error if isinstance(error, Mapping) else {}
    message = error.get("message")
    said = message if isinstance(message, str) else "no reason given"
    return AgentgovernError(
        _registered(error.get("reason"), "engine_unavailable"),
        what=f"The daemon did not reload its policy: {said}",
        now="Nothing more was done",
        next_step="Run agentgovern doctor, then agentgovern reload again",
    )


def _show_reload(body: Mapping[str, Any]) -> int:
    """Print what the daemon reports, one fact per line, the posture in force always; then fail closed
    when the policy does not load, when its events are not on record, or when the config's ``[policy]``
    or ``[vocabulary]`` is not what the daemon decides with (reload reads policy files only in 0.1.0)."""
    if body.get("reloaded") is not True:
        print("the daemon decides with no policy files; nothing was reloaded")
        return ExitCode.OK
    root = str(body.get("root") or "the policy root")
    loaded = body.get("loaded") is True
    for error in body.get("errors") or []:
        if not isinstance(error, Mapping):
            continue
        file, line = error.get("file"), error.get("line")
        where = root if file is None else f"{root}/{file}"
        if line is not None:
            where += f":{line}:{error.get('column') or 1}"
        print(f"{where}: error {error.get('code')}: {error.get('message')}")
    refused = body.get("refused")
    names = [str(t).removeprefix("agentgovern.").removesuffix(".v1") for t in body.get("events") or []]
    quiet = "the policy did not change" if loaded else "this failure is already recorded"
    if isinstance(refused, str):
        print(f"written: nothing; the ledger refused the policy events ({refused}), so they stay queued")
    else:
        print("written: " + (", ".join(names) if names else f"nothing; {quiet}"))
    policy = body.get("policy") or {}
    posture = str(policy.get("posture") or "unknown")
    print(f"posture in force: {posture}")
    if loaded:
        print(f"{root}: policy {policy.get('version')} ({policy.get('hash')}) is in force")
    config = body.get("config")
    if config in _CONFIG_LINES:
        print(f"config: {_CONFIG_LINES[config]}")
    if not loaded:
        code = _registered(body.get("code"), "policy_unavailable")
        raise AgentgovernError(
            code,
            what=f"The daemon read the policy in {root} again and it does not load",
            now=f"Every call is denied {code} until a good load",
            next_step="Fix the places named above; agentgovern check shows the same errors",
        )
    if isinstance(refused, str):
        raise AgentgovernError(
            _registered(refused, "audit_sink_error"),
            what="The daemon read the policy again but the ledger refused its policy events",
            now="They stay queued, and every decision is denied until the ledger takes them",
            next_step="Run agentgovern doctor to see why the ledger refuses writes",
        )
    if config in _CONFIG_LINES:
        raise _settings_not_in_force(config == "changed", posture)
    return ExitCode.OK


#: What ``agentgovern reload`` prints when the config's settings are not the ones in force.
_CONFIG_LINES = {
    "changed": (
        "the [policy] or [vocabulary] settings changed after the daemon started; a restart applies them"
    ),
    "unreadable": "the config cannot be read now; the daemon keeps the settings it started with",
}


def _settings_not_in_force(changed: bool, posture: str) -> AgentgovernError:
    """The config's ``[policy]`` or ``[vocabulary]`` is not what the daemon decides with (owner decisions
    2026-12-04 and 2026-12-05): refuse and say to restart, as ``config_ambiguous`` (the config file and
    the running daemon disagree) with that code's own exit, 2."""
    kept = (
        "The daemon read its policy files again and still decides with the settings it started with "
        f"(posture {posture})"
    )
    if changed:
        what = "The [policy] or [vocabulary] settings in the config changed after the daemon started"
        next_step = "Restart the daemon to apply them; agentgovern reload reads policy files only"
    else:
        what = (
            "The config cannot be read now, so the daemon cannot tell whether its [policy] or [vocabulary] "
            "settings changed"
        )
        next_step = "Fix the config (agentgovern doctor shows the error), then restart the daemon"
    return AgentgovernError("config_ambiguous", what=what, now=kept, next_step=next_step)
