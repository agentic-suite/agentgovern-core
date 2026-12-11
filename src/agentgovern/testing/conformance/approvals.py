"""Approval conformance suites (6.5, 6.23; design/approve.md §8.6 and §17.5, PRD 15 §4).

``agentgovern conformance approvals`` runs the suites in this module. Each suite is one section with its
own driver description and runner, and all share :class:`Report`:

* **bus** (6.23, below): :func:`run_bus_suite` checks one :class:`BusDriver`.
* **store** (6.5, below the bus section): :func:`run_store_suite` checks one :class:`StoreDriver` against
  the store contract of §8.6; it reuses :class:`Report`, :class:`Finding` and :func:`_guard`.

The bus contract (PRD 15 §4): a redelivered job against a resolved request is a no-op; a lost job is an
event; a second spool owner refuses to start. §17.5 adds at-least-once delivery after a kill and fsync
before a job is visible. A driver that cannot do something by design (an in-process queue does not survive
a kill) is listed under ``skipped`` with the reason, never silently passed.

A child process is used for the kill case: it publishes, consumes one job without acking, prints
``READY`` and waits for ``SIGKILL``. A driver is named to the child by ``module:attribute``.

The store contract (PRD 15 §4): idempotent create, compare-and-set status, atomic single-use claims,
gapless seq, durable commit before ack and exactly-once timer recovery. A kill (``SIGKILL`` of a child) after
``prepare`` and before the ledger append must recover to deny, and after the append to finalised. A driver
that declares ``multi_writer`` is checked across two instances, and a driver that fails any case is refused
at load (:func:`agentgovern.approve.store.load_store`).
"""

from __future__ import annotations

import importlib
import os
import random
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any
from unittest import mock

from agentgovern.approve.bus import Bus, Job, LossFn, consume_once, new_job
from agentgovern.approve.bus.inproc import InProcBus
from agentgovern.approve.bus.spool import SpoolBus
from agentgovern.approve.contract import Answer, Request, validate_request
from agentgovern.approve.lifecycle import DECIDED_TYPE
from agentgovern.approve.store import ApprovalStore, Event, StoreDriver, check_capabilities
from agentgovern.approve.store.sqlite import SQLITE
from agentgovern.clock import Clock, FakeClock, TimeGuard
from agentgovern.context import new_ulid
from agentgovern.errors import AgentgovernError, ExitCode
from agentgovern.layout import ensure_dir, ensure_store
from agentgovern.record.events.registry import default_registry
from agentgovern.record.ledger.jsonl import JsonlSink
from agentgovern.record.ledger.transaction import Key, recover_transactions
from agentgovern.record.ledger.writer import Ledger

__all__ = [
    "BUS_DRIVERS",
    "INPROC",
    "SPOOL",
    "STORE_DRIVERS",
    "BusDriver",
    "Finding",
    "Report",
    "run_bus_suite",
    "run_store_suite",
]

T0 = datetime(2026, 1, 1, tzinfo=UTC)
#: The ``Job`` ids the kill child publishes, so the parent can name them after the kill.
_KILL_JOBS = ("jobkill1", "jobkill2", "jobkill3")


@dataclass(frozen=True)
class Finding:
    case: str
    message: str

    def __str__(self) -> str:
        return f"[{self.case}] {self.message}"


@dataclass
class Report:
    suite: str
    subject: str
    cases: int = 0
    findings: list[Finding] = field(default_factory=list)
    #: ``case -> reason`` for a case that does not apply to this driver by design.
    skipped: dict[str, str] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return not self.findings

    def render(self) -> str:
        head = (
            f"{self.suite} {self.subject}: {self.cases} cases, "
            f"{len(self.skipped)} skipped, {len(self.findings)} findings"
        )
        skipped = [f"  skipped [{case}]: {why}" for case, why in sorted(self.skipped.items())]
        return "\n".join([head, *skipped, *(f"  {f}" for f in self.findings)])


class CheckFailedError(AssertionError):
    """A conformance check failed. Not an ``assert`` statement, so ``python -O`` cannot disable it."""


def _check(condition: object, message: str) -> None:
    if not condition:
        raise CheckFailedError(message)


class _Skip(Exception):  # noqa: N818 - control flow, not an error
    """The case does not apply to this driver."""


@dataclass(frozen=True)
class BusDriver:
    """What the bus suite needs to know about one driver."""

    name: str
    #: A fresh bus over ``directory`` (a store for a filesystem driver), reporting losses to ``on_loss``.
    make: Callable[[Path, Clock, LossFn], Bus]
    #: Make exactly one job lost the way this driver loses jobs; return its ``(kind, request_id)``.
    cause_loss: Callable[[Bus, Path], tuple[str, str]]
    #: Jobs survive the owner being killed (§17.2: the in-process queue is rebuilt from the store).
    durable: bool
    #: At most one live owner per ``directory``.
    exclusive: bool


# -- the shipped drivers ------------------------------------------------------------------------------


_INPROC_CAPACITY = 4


def _make_inproc(_directory: Path, clock: Clock, on_loss: LossFn) -> Bus:
    return InProcBus(clock, on_loss, capacity=_INPROC_CAPACITY)


def _lose_inproc(bus: Bus, _directory: Path) -> tuple[str, str]:
    """The suite has queued one healthy job; ``capacity`` more overflow the queue by exactly one."""
    clock = FakeClock(T0)
    for index in range(_INPROC_CAPACITY):
        bus.publish(new_job(clock, kind="deliver", request_id=f"req_over{index}", tier=0, channel="terminal"))
    return "deliver", f"req_over{_INPROC_CAPACITY - 1}"


def _make_spool(directory: Path, clock: Clock, on_loss: LossFn) -> Bus:
    return SpoolBus(directory, clock, on_loss)


def _lose_spool(_bus: Bus, directory: Path) -> tuple[str, str]:
    (directory / "spool" / "jobs" / "01JLOST.deliver.req_lost.job").write_bytes(b"{torn")
    return "deliver", "req_lost"


INPROC = BusDriver("inproc", _make_inproc, _lose_inproc, durable=False, exclusive=False)
SPOOL = BusDriver("spool", _make_spool, _lose_spool, durable=True, exclusive=True)
BUS_DRIVERS: dict[str, BusDriver] = {"inproc": INPROC, "spool": SPOOL}


# -- helpers ------------------------------------------------------------------------------------------


def _job(clock: Clock, request_id: str = "req_a", not_before: datetime | None = None) -> Job:
    return new_job(
        clock, kind="deliver", request_id=request_id, tier=0, channel="terminal", not_before=not_before
    )


def _fresh(root: Path, name: str) -> Path:
    directory = root / name
    ensure_store(directory)
    return directory


def _ids(bus: Bus) -> list[str]:
    return sorted(job.job_id for job in bus.consume())


def _no_loss(kind: str, request_id: str, cause: str) -> None:
    raise CheckFailedError(f"unexpected loss: {kind} {request_id} {cause}")


# -- cases ----------------------------------------------------------------------------------------------


def _case_publish_consume_ack(driver: BusDriver, root: Path) -> None:
    """Publish, consume, redeliver while unacked, ack, and nothing comes back."""
    clock = FakeClock(T0)
    bus = driver.make(_fresh(root, "basic"), clock, _no_loss)
    one, two = _job(clock, "req_a"), _job(clock, "req_b")
    bus.publish(one)
    bus.publish(two)
    expected = sorted([one.job_id, two.job_id])
    _check(_ids(bus) == expected, "published jobs were not consumed")
    _check(_ids(bus) == expected, "an unacked job was not delivered again (at-least-once)")
    bus.ack(one)
    _check(_ids(bus) == [two.job_id], "an acked job came back, or an unacked one went missing")
    bus.ack(two)
    bus.ack(two)
    _check(_ids(bus) == [], "jobs remain after every job was acked")
    bus.close()


def _case_not_before(driver: BusDriver, root: Path) -> None:
    """A job is not consumed before its ``not_before`` and is after."""
    clock = FakeClock(T0)
    bus = driver.make(_fresh(root, "notbefore"), clock, _no_loss)
    job = _job(clock, not_before=T0 + timedelta(seconds=5))
    bus.publish(job)
    _check(_ids(bus) == [], "a job was consumed before its not_before")
    clock.advance(5)
    _check(_ids(bus) == [job.job_id], "a due job was not consumed")
    bus.close()


def _case_redelivered_is_noop(driver: BusDriver, root: Path) -> None:
    """A redelivered job against a resolved request is a logged no-op and is acked (AP-95)."""
    clock = FakeClock(T0)
    losses: list[tuple[str, str, str]] = []
    bus = driver.make(_fresh(root, "noop"), clock, lambda k, r, c: losses.append((k, r, c)))
    job = _job(clock)
    bus.publish(job)
    _check(_ids(bus) == [job.job_id], "the job was not delivered")
    handled: list[Job] = []
    noops: list[str] = []
    results = consume_once(
        bus,
        handled.append,
        state_of=lambda _rid: "approved",
        already_delivered=lambda _key: False,
        on_loss=lambda k, r, c: losses.append((k, r, c)),
        on_noop=lambda _job, why: noops.append(why),
    )
    _check([r.job.job_id for r in results] == [job.job_id], "the redelivered job was not consumed again")
    _check(handled == [], "a job for a resolved request was handled")
    _check(noops == ["terminal:approved"], "the no-op was not logged")
    _check(_ids(bus) == [], "the no-op job was not acked")
    _check(losses == [], "a no-op was reported as a loss")
    bus.close()


def _case_lost_job_event(driver: BusDriver, root: Path) -> None:
    """A lost job calls ``on_loss`` with its kind and request id, once, and the rest still flow (AP-95)."""
    clock = FakeClock(T0)
    losses: list[tuple[str, str, str]] = []
    directory = _fresh(root, "loss")
    bus = driver.make(directory, clock, lambda k, r, c: losses.append((k, r, c)))
    survivor = _job(clock, "req_ok")
    bus.publish(survivor)
    kind, request_id = driver.cause_loss(bus, directory)
    ids = _ids(bus)
    _ids(bus)
    _check([(k, r) for k, r, _c in losses] == [(kind, request_id)], f"expected one loss event, got {losses}")
    _check(losses[0][2], "the loss event has no cause")
    _check(survivor.job_id in ids, "a loss took a healthy job with it")
    bus.close()


def _case_second_owner_refuses(driver: BusDriver, root: Path) -> None:
    """A second owner of the same spool refuses to start; a new one can start after the first closes."""
    if not driver.exclusive:
        raise _Skip("an in-process queue has one owner by construction")
    clock = FakeClock(T0)
    directory = _fresh(root, "owner")
    first = driver.make(directory, clock, _no_loss)
    second: Bus | None = None
    try:
        try:
            second = driver.make(directory, clock, _no_loss)
        except Exception:
            refused = True
        else:
            refused = False
        _check(refused, "a second owner started on a spool that already has one")
    finally:
        if second is not None:
            second.close()
        first.close()
    driver.make(directory, clock, _no_loss).close()


def _case_fsync_before_visible(driver: BusDriver, root: Path) -> None:
    """The job file is fsynced before any reader can see it (§17.5)."""
    if not driver.durable:
        raise _Skip("an in-process queue writes nothing to disk")
    clock = FakeClock(T0)
    bus = driver.make(_fresh(root, "fsync"), clock, _no_loss)
    job = _job(clock)
    visible_at_fsync: list[bool] = []
    real_fsync = os.fsync

    def spy(fd: int) -> None:
        if stat.S_ISREG(os.fstat(fd).st_mode):
            visible_at_fsync.append(job.job_id in _ids(bus))
        real_fsync(fd)

    with mock.patch.object(os, "fsync", spy):
        bus.publish(job)
    _check(visible_at_fsync, "publish never fsynced a file")
    _check(not any(visible_at_fsync), "the job was visible to a reader before its file was fsynced")
    _check(_ids(bus) == [job.job_id], "the job is not visible after publish")
    bus.close()


def _case_at_least_once_after_kill(driver: BusDriver, root: Path) -> None:
    """Jobs published by an owner that is then killed with SIGKILL are all delivered to the next owner."""
    if not driver.durable:
        raise _Skip("an in-process queue is rebuilt from the store after a restart (§17.3)")
    directory = _fresh(root, "kill")
    ref = f"{driver.make.__module__}:{_driver_attr(driver)}"
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)}
    proc = subprocess.Popen(
        [sys.executable, "-m", __name__, "child", ref, str(directory)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    try:
        if proc.stdout is None:
            raise CheckFailedError("the child has no stdout")
        ready = proc.stdout.readline().strip()
        if ready != "READY":
            proc.kill()  # the stderr read below waits for the child to exit
            detail = proc.stderr.read() if proc.stderr else ""
            raise CheckFailedError(f"the child did not start: {detail}")
        proc.send_signal(signal.SIGKILL)
        proc.wait(timeout=10)
    finally:
        proc.kill()
        proc.wait(timeout=10)
        for pipe in (proc.stdout, proc.stderr):
            if pipe is not None:
                pipe.close()
    bus = driver.make(directory, FakeClock(T0), _no_loss)
    got = _ids(bus)
    _check(got == sorted(_KILL_JOBS), f"after a kill the next owner saw {got}, expected {sorted(_KILL_JOBS)}")
    bus.close()


def _driver_attr(driver: BusDriver) -> str:
    """The module attribute that holds ``driver``, so a child process can import it."""
    module = importlib.import_module(driver.make.__module__)
    for name, value in vars(module).items():
        if value is driver:
            return name
    raise LookupError(f"{driver.name}: define the driver as a module-level BusDriver next to its factory")


_CASES: tuple[tuple[str, Callable[[BusDriver, Path], None]], ...] = (
    ("bus.publish-consume-ack", _case_publish_consume_ack),
    ("bus.not-before", _case_not_before),
    ("bus.at-least-once-after-kill", _case_at_least_once_after_kill),
    ("bus.redelivered-job-is-noop", _case_redelivered_is_noop),
    ("bus.lost-job-is-event", _case_lost_job_event),
    ("bus.second-owner-refuses", _case_second_owner_refuses),
    ("bus.fsync-before-visible", _case_fsync_before_visible),
)


def _guard(report: Report, case: str, run: Callable[[], None]) -> None:
    """Run one case; a failed check or any error is a finding, a ``_Skip`` is recorded as skipped."""
    try:
        run()
    except _Skip as skip:
        report.skipped[case] = str(skip)
    except CheckFailedError as failure:
        report.cases += 1
        report.findings.append(Finding(case, str(failure) or "check failed"))
    except Exception as exc:
        report.cases += 1
        report.findings.append(Finding(case, f"raised {type(exc).__name__}: {exc}"))
    else:
        report.cases += 1


def run_bus_suite(driver: BusDriver, work_dir: Path | None = None) -> Report:
    """Check one bus driver against the bus contract (6.23). A report with any finding does not pass."""
    report = Report("bus", driver.name)
    if work_dir is None:
        with tempfile.TemporaryDirectory(prefix="agentgovern-bus-") as tmp:
            return _run(driver, Path(tmp), report)
    work_dir.mkdir(parents=True, exist_ok=True)
    return _run(driver, work_dir, report)


def _run(driver: BusDriver, root: Path, report: Report) -> Report:
    for case, check in _CASES:
        _guard(report, case, partial(check, driver, root))
    return report


# -- the bus kill child -------------------------------------------------------------------------------


def _child(ref: str, directory: Path) -> None:
    """Publish three jobs, consume one without acking, say READY, and wait to be killed."""
    module_name, _, attr = ref.partition(":")
    driver = getattr(importlib.import_module(module_name), attr)
    clock = FakeClock(T0)
    bus = driver.make(directory, clock, _no_loss)
    for index, job_id in enumerate(_KILL_JOBS, start=1):
        bus.publish(
            Job(
                job_id=job_id,
                kind="deliver",
                request_id=f"req_k{index}",
                tier=0,
                channel="terminal",
                attempt=1,
                not_before=T0,
            )
        )
    next(iter(bus.consume()))  # delivered to a consumer that dies before it acks
    sys.stdout.write("READY\n")
    sys.stdout.flush()
    time.sleep(60)


# -- the store suite (6.5, design §8.6) ---------------------------------------------------------------

#: The shipped store drivers by name.
STORE_DRIVERS: dict[str, StoreDriver] = {"sqlite": SQLITE}
_THREADS = 8
#: A request built by ``_request`` expires this long after ``T0``.
_TTL = 300


@dataclass
class _StoreEnv:
    root: Path
    clock: FakeClock
    guard: TimeGuard
    ledger: Ledger
    store: ApprovalStore

    def close(self) -> None:
        self.store.close()
        self.ledger.close()


def _open_ledger(root: Path, guard: TimeGuard) -> Ledger:
    return Ledger.open(ensure_dir(root, "ledger"), sink=JsonlSink(), guard=guard, registry=default_registry())


def _open_store(driver: StoreDriver, root: Path, clock: FakeClock | None = None) -> _StoreEnv:
    ensure_store(root)
    clk = clock if clock is not None else FakeClock(T0)
    guard = TimeGuard(clk)
    ledger = _open_ledger(root, guard)
    return _StoreEnv(root, clk, guard, ledger, driver.make(root, ledger, guard))


def _request(identity: str = "a", session: str = "s1") -> Request:
    """A valid request: the action is named by ``identity``, the deadline is ``_TTL`` seconds after ``T0``."""
    ctx = {
        "run_id": new_ulid(1_700_000_000_000, random.Random(1)),  # noqa: S311 - deterministic on purpose
        "session_id": session,
        "agent_id": "agent-a",
        "harness": {"name": "claude_code", "version": "1.2.3"},
        "project": "/work/p",
    }
    body: dict[str, Any] = {
        "schema": "approval-request/1.0",
        "action_identity": "sha256:" + identity.encode().hex().ljust(64, "0")[:64],
        "tool": "psql",
        "action": {"domain": "db", "verb": "drop"},
        "arguments": {"sql": "drop table t"},
        "ctx": ctx,
        "environment": "prod",
        "data_class": "customer",
        "class": "irreversible",
        "reason_code": "irreversible_action",
        "criticality": "high",
        "expires_at": (T0 + timedelta(seconds=_TTL)).isoformat(),
        "requested_by": {"kind": "hook", "name": "claude", "version": "1"},
    }
    return validate_request(body).request


def _answer(principal: str = "alice", value: str = "approve") -> Answer:
    return Answer(
        principal=principal,
        value=value,
        at=T0.isoformat(),
        channel="terminal",
        tier=1,
        claim_id="cl_000000000001",
    )


def _race(work: Callable[[int], Any], n: int = _THREADS) -> list[Any]:
    """Run ``work(i)`` on ``n`` threads released together; each result (or exception) in order."""
    out: list[Any] = [None] * n
    gate = threading.Barrier(n)

    def run(i: int) -> None:
        gate.wait()
        try:
            out[i] = work(i)
        except Exception as exc:
            out[i] = exc

    threads = [threading.Thread(target=run, args=(i,)) for i in range(n)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return out


def _no_errors(results: list[Any]) -> None:
    for item in results:
        if isinstance(item, Exception):
            raise CheckFailedError(f"a concurrent call raised {type(item).__name__}: {item}")


def _case_store_capabilities(driver: StoreDriver, root: Path) -> None:
    """The driver declares flags from the contract and is a single or a multi writer."""
    env = _open_store(driver, _fresh(root, "caps"))
    try:
        try:
            check_capabilities(driver.name, env.store.capabilities)
        except AgentgovernError as exc:
            raise CheckFailedError(exc.message) from exc
    finally:
        env.close()


def _case_create_idempotent(driver: StoreDriver, root: Path) -> None:
    """Concurrent identical creates yield one request, and a different session or action is another."""
    env = _open_store(driver, _fresh(root, "create"))
    try:
        ids = _race(lambda _i: env.store.create_or_get_by_identity(_request()).request_id)
        _no_errors(ids)
        _check(len(set(ids)) == 1, f"{len(set(ids))} requests were created for one action and session")
        _check(len(env.store.list_pending()) == 1, "the store lists more than one pending request")
        other = env.store.create_or_get_by_identity(_request(session="s2")).request_id
        _check(other != ids[0], "another session got the same request")
        other_action = env.store.create_or_get_by_identity(_request(identity="b")).request_id
        _check(other_action not in {ids[0], other}, "another action got an existing request")
    finally:
        env.close()


def _case_dedup_window(driver: StoreDriver, root: Path) -> None:
    """Q22: a request matches while ``now < expires_at`` in any state but approved-and-consumed."""
    env = _open_store(driver, _fresh(root, "window"))
    try:
        first = env.store.create_or_get_by_identity(_request())
        _check(env.store.cas_status(first.request_id, "pending", "denied"), "the first CAS lost")
        again = env.store.create_or_get_by_identity(_request())
        _check(again.request_id == first.request_id, "a denied request was not returned inside its window")
        env.clock.advance(_TTL + 1)
        later = env.store.create_or_get_by_identity(_request())
        _check(later.request_id != first.request_id, "a request outside its window was returned")
    finally:
        env.close()


def _case_dedup_consumed(driver: StoreDriver, root: Path) -> None:
    """Q22: an approved and consumed request is not returned for a new identical ask."""
    env = _open_store(driver, _fresh(root, "consumed"))
    try:
        rec = env.store.create_or_get_by_identity(_request())
        _check(env.store.cas_status(rec.request_id, "pending", "approved"), "the CAS lost")
        _check(
            env.store.create_or_get_by_identity(_request()).request_id == rec.request_id,
            "an approved request that is not consumed was not returned",
        )
        _check(env.store.consume(rec.request_id, rec.action_identity), "an approval was not consumed")
        after = env.store.create_or_get_by_identity(_request())
        _check(after.request_id != rec.request_id, "a consumed approval was returned for a new ask")
    finally:
        env.close()


def _case_cas_once(driver: StoreDriver, root: Path) -> None:
    """``cas_status`` from ``pending`` succeeds once among N threads; every other caller gets ``False``."""
    env = _open_store(driver, _fresh(root, "cas"))
    try:
        rid = env.store.create_or_get_by_identity(_request()).request_id
        wins = _race(lambda _i: env.store.cas_status(rid, "pending", "denied"))
        _no_errors(wins)
        _check(wins.count(True) == 1, f"{wins.count(True)} callers won the compare-and-set, expected 1")
        _check(wins.count(False) == _THREADS - 1, "a loser did not get False")
        got = env.store.read(rid)
        _check(got is not None and got.state.value == "denied", "the winner's state was not stored")
    finally:
        env.close()


def _case_multi_writer_cas(driver: StoreDriver, root: Path) -> None:
    """A driver that declares ``multi_writer`` keeps the CAS across two instances over the same files."""
    first = _open_store(driver, _fresh(root, "multi"))
    try:
        if "multi_writer" not in first.store.capabilities:
            raise _Skip("the driver does not declare multi_writer")
        second = driver.make(first.root, first.ledger, first.guard)
        try:
            rid = first.store.create_or_get_by_identity(_request()).request_id
            stores = [first.store, second]
            wins = _race(lambda i: stores[i % 2].cas_status(rid, "pending", "denied"))
            _no_errors(wins)
            _check(wins.count(True) == 1, f"{wins.count(True)} writers won a compare-and-set, expected 1")
        finally:
            second.close()
    finally:
        first.close()


def _case_claim_single_use(driver: StoreDriver, root: Path) -> None:
    """``consume_claim`` succeeds once among N threads and a second call is ``used``; a check never writes."""
    env = _open_store(driver, _fresh(root, "claim"))
    try:
        rid = env.store.create_or_get_by_identity(_request()).request_id
        claim = env.store.issue_claim(rid, "terminal", 1)
        for _ in range(2):
            _check(
                env.store.check_claim(claim.claim_id, claim.secret).ok, "a check did not accept a valid claim"
            )
        _check(env.store.check_claim(claim.claim_id, bytes(16)).status != "ok", "a wrong secret was accepted")
        got = _race(lambda _i: env.store.consume_claim(claim.claim_id, claim.secret).status)
        _no_errors(got)
        _check(got.count("ok") == 1, f"{got.count('ok')} callers consumed one claim, expected 1")
        _check(
            got.count("used") == _THREADS - 1, f"the others were told {sorted(set(got) - {'ok'})}, not used"
        )
        _check(
            env.store.check_claim(claim.claim_id, claim.secret).status == "used", "a used claim still checks"
        )
    finally:
        env.close()


def _case_consume_once(driver: StoreDriver, root: Path) -> None:
    """``consume`` is single use, needs the identity, and refuses an approval past its deadline."""
    env = _open_store(driver, _fresh(root, "consume"))
    try:
        rec = env.store.create_or_get_by_identity(_request())
        _check(env.store.cas_status(rec.request_id, "pending", "approved"), "the CAS lost")
        _check(not env.store.consume(rec.request_id, "sha256:" + "01" * 32), "another identity was consumed")
        wins = _race(lambda _i: env.store.consume(rec.request_id, rec.action_identity))
        _no_errors(wins)
        _check(wins.count(True) == 1, f"{wins.count(True)} callers consumed one approval, expected 1")
        late = env.store.create_or_get_by_identity(_request(identity="late"))
        _check(env.store.cas_status(late.request_id, "pending", "approved"), "the CAS lost")
        env.clock.advance(_TTL)
        _check(
            not env.store.consume(late.request_id, late.action_identity),
            "an approval was used after its deadline",
        )
    finally:
        env.close()


def _case_lazy_expiry(driver: StoreDriver, root: Path) -> None:
    """A read after the deadline returns ``expired`` with no scheduler running (§10.3)."""
    env = _open_store(driver, _fresh(root, "lazy"))
    try:
        rid = env.store.create_or_get_by_identity(_request()).request_id
        env.clock.advance(_TTL)
        got = env.store.get(rid)
        _check(
            got is not None and got.state.value == "expired",
            "a pending request past its deadline was not expired",
        )
        _check(
            got is not None
            and got.resolution is not None
            and got.resolution.reason_code == "human_approval_timeout",
            "the expired request has no timeout resolution",
        )
    finally:
        env.close()


def _case_event_seq_gapless(driver: StoreDriver, root: Path) -> None:
    """``append_event`` returns the ledger seq: unique and gapless under concurrent writers (Q17)."""
    env = _open_store(driver, _fresh(root, "events"))
    try:
        rec = env.store.create_or_get_by_identity(_request())
        ctx = rec.ctx.model_dump(mode="json")

        def write(i: int) -> list[int]:
            return [
                env.store.append_event(Event("agentgovern.approval.requested.v1", {"i": i, "n": n}, ctx))
                for n in range(4)
            ]

        results = _race(write)
        _no_errors(results)
        seqs = sorted(seq for got in results for seq in got)
        _check(seqs == list(range(seqs[0], seqs[0] + _THREADS * 4)), "event seqs have a gap or a repeat")
    finally:
        env.close()


def _case_timers_exactly_once(driver: StoreDriver, root: Path) -> None:
    """A reopened store keeps every timer, and an overdue timer fires exactly once (AP-5)."""
    env = _open_store(driver, _fresh(root, "timers"))
    try:
        warn = (T0 + timedelta(seconds=240)).isoformat()
        rid = env.store.create_or_get_by_identity(_request(), warn_at=warn).request_id
        reopened = driver.make(env.root, env.ledger, env.guard)
        try:
            late = T0 + timedelta(seconds=250)
            kinds = [d.kind for d in reopened.due(late) if d.request_id == rid]
            _check(kinds == ["warn"], f"a reopened store lists {kinds} for an overdue warning, expected one")
            wins = _race(lambda _i: reopened.mark_fired(rid, "warn"))
            _no_errors(wins)
            _check(wins.count(True) == 1, f"{wins.count(True)} callers fired one timer, expected 1")
        finally:
            reopened.close()
        again = driver.make(env.root, env.ledger, env.guard)
        try:
            _check(
                again.due(T0 + timedelta(seconds=250)) == [], "a fired timer is listed again after a restart"
            )
            _check(not again.mark_fired(rid, "warn"), "a fired timer fired a second time")
        finally:
            again.close()
    finally:
        env.close()


def _store_kill_case(driver: StoreDriver, root: Path, mode: str) -> tuple[str, Ledger, ApprovalStore]:
    """Run the child in ``mode``, let it die by SIGKILL, and reopen the store it left behind."""
    directory = _fresh(root, f"kill-{mode}")
    env_vars = {**os.environ, "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)}
    proc = subprocess.Popen(
        [sys.executable, "-m", __name__, "store-child", _driver_ref(driver), str(directory), mode],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env_vars,
    )
    try:
        if proc.stdout is None:
            raise CheckFailedError("the child has no stdout")
        line = proc.stdout.readline().strip()
        if not line.startswith("READY "):
            proc.kill()
            detail = proc.stderr.read() if proc.stderr else ""
            raise CheckFailedError(f"the child did not start: {detail[-300:]}")
        if mode == "acked":
            proc.send_signal(signal.SIGKILL)
        proc.wait(timeout=30)
    finally:
        proc.kill()
        proc.wait(timeout=10)
        for pipe in (proc.stdout, proc.stderr):
            if pipe is not None:
                pipe.close()
    _check(proc.returncode == -signal.SIGKILL, f"the child ended with {proc.returncode}, not by SIGKILL")
    guard = TimeGuard(FakeClock(T0))
    ledger = _open_ledger(directory, guard)
    return line.split()[1], ledger, driver.make(directory, ledger, guard)


def _case_kill_after_prepare(driver: StoreDriver, root: Path) -> None:
    """SIGKILL after ``prepare`` and before the ledger append: recovery resolves the request to deny."""
    rid, ledger, store = _store_kill_case(driver, root, "prepared")
    try:
        recover_transactions(ledger, store)
        got = store.read(rid)
        _check(
            got is not None and got.state.value == "denied", "a request killed after prepare was not denied"
        )
        _check(
            got is not None
            and got.resolution is not None
            and got.resolution.reason_code == "crash_recovered",
            "the denied request does not say crash_recovered",
        )
        _check(list(store.pending()) == [], "a prepared change is still pending after recovery")
    finally:
        store.close()
        ledger.close()


def _case_kill_after_append(driver: StoreDriver, root: Path) -> None:
    """SIGKILL after the ledger append and before ``finalize``: recovery finalises the answer."""
    rid, ledger, store = _store_kill_case(driver, root, "appended")
    try:
        recover_transactions(ledger, store)
        got = store.read(rid)
        _check(got is not None and got.state.value == "approved", "a committed answer was not finalised")
        _check(got is not None and [a.principal for a in got.answers] == ["alice"], "the answer was not kept")
        _check(list(store.pending()) == [], "a committed change is still pending after recovery")
    finally:
        store.close()
        ledger.close()


def _case_durable_before_ack(driver: StoreDriver, root: Path) -> None:
    """A request whose id was returned survives SIGKILL of the process that created it."""
    rid, ledger, store = _store_kill_case(driver, root, "acked")
    try:
        _check(store.read(rid) is not None, "an acknowledged request was lost in a kill")
    finally:
        store.close()
        ledger.close()


def _driver_ref(driver: StoreDriver) -> str:
    """``module:attribute`` of ``driver`` for the kill child."""
    if driver.ref:
        return driver.ref
    module = importlib.import_module(driver.make.__module__)
    for name, value in vars(module).items():
        if value is driver:
            return f"{driver.make.__module__}:{name}"
    raise LookupError(
        f"{driver.name}: set StoreDriver.ref or define the driver at module level next to its factory"
    )


_STORE_CASES: tuple[tuple[str, Callable[[StoreDriver, Path], None]], ...] = (
    ("store.capabilities-declared", _case_store_capabilities),
    ("store.create-idempotent", _case_create_idempotent),
    ("store.dedup-window", _case_dedup_window),
    ("store.dedup-consumed", _case_dedup_consumed),
    ("store.cas-once", _case_cas_once),
    ("store.multi-writer-cas", _case_multi_writer_cas),
    ("store.claim-single-use", _case_claim_single_use),
    ("store.consume-once", _case_consume_once),
    ("store.lazy-expiry", _case_lazy_expiry),
    ("store.event-seq-gapless", _case_event_seq_gapless),
    ("store.timers-exactly-once", _case_timers_exactly_once),
    ("store.kill-after-prepare-denies", _case_kill_after_prepare),
    ("store.kill-after-append-finalises", _case_kill_after_append),
    ("store.durable-before-ack", _case_durable_before_ack),
)


def run_store_suite(driver: StoreDriver, work_dir: Path | None = None) -> Report:
    """Check one store driver against the store contract (6.5). A report with any finding does not pass."""
    report = Report("store", driver.name)
    if work_dir is None:
        with tempfile.TemporaryDirectory(prefix="agentgovern-store-") as tmp:
            return _run_store(driver, Path(tmp), report)
    work_dir.mkdir(parents=True, exist_ok=True)
    return _run_store(driver, work_dir, report)


def _run_store(driver: StoreDriver, root: Path, report: Report) -> Report:
    for case, check in _STORE_CASES:
        _guard(report, case, partial(check, driver, root))
    return report


def _store_child(ref: str, directory: Path, mode: str) -> None:
    """The kill child: make a request, then die (``prepared``, ``appended``) or wait to be killed (``acked``).

    It prints ``READY <request_id>`` once the request is acknowledged.
    """
    module_name, _, attr = ref.partition(":")
    driver: StoreDriver = getattr(importlib.import_module(module_name), attr)
    env = _open_store(driver, directory)
    rid = env.store.create_or_get_by_identity(_request()).request_id
    sys.stdout.write(f"READY {rid}\n")
    sys.stdout.flush()
    if mode == "acked":
        time.sleep(60)
        return
    answer = _answer()
    key = (DECIDED_TYPE, "ans_0000000000000001")
    store = env.store if mode == "prepared" else _KillOnFinalize(env.store)
    record = env.store.read(rid)
    if record is None:
        raise SystemExit(ExitCode.USAGE)
    with env.ledger.transaction(store, key=key) as tx:
        tx.stage(rid, answer, key)
        if mode == "prepared":
            os.kill(os.getpid(), signal.SIGKILL)
        tx.append(
            DECIDED_TYPE,
            {"request_id": rid, "answer_id": key[1], "value": answer.value},
            ctx=record.ctx.model_dump(mode="json"),
        )


class _KillOnFinalize:
    """Delegates to a store and kills the process when the ledger tells it to finalize."""

    def __init__(self, inner: ApprovalStore) -> None:
        self._inner = inner

    def prepare(self, tx_id: str, /, request_id: str, answer: Answer, key: Key) -> None:
        self._inner.prepare(tx_id, request_id, answer, key)

    def finalize(self, tx_id: str) -> None:
        os.kill(os.getpid(), signal.SIGKILL)

    def abort(self, tx_id: str) -> None:
        self._inner.abort(tx_id)

    def pending(self) -> Iterator[tuple[str, Key]]:
        return self._inner.pending()


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "child":
        _child(sys.argv[2], Path(sys.argv[3]))
    elif len(sys.argv) == 5 and sys.argv[1] == "store-child":
        _store_child(sys.argv[2], Path(sys.argv[3]), sys.argv[4])
    else:
        sys.stderr.write(
            "usage: python -m agentgovern.testing.conformance.approvals "
            "child|store-child <module:driver> <dir> [mode]\n"
        )
        raise SystemExit(ExitCode.USAGE)
