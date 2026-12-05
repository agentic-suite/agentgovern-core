"""Decide latency benchmark, gate G4 (WBS 3.19, #273; design/decide.md §18; DE-8, X-6).

Usage: python scripts/bench_decide.py [--iterations N] [--warmup N] [--policy fixture|balanced]
                                      [--out FILE] [--seed S] [...]

Writes ``tests/results/bench/decide-<os>-<arch>-py<ver>.json`` (``agentgovern.results.v1``) and exits
1 when gate G4 fails: the p99 of a whole decision is 100 ms or more. Exit 2 when the run cannot measure
what it claims to (the policy did not load, or a decision failed closed). Only the CI job's results
file counts for G4; a laptop run says something about that laptop only.

What runs, in one process, against a store made in a temporary directory:

* **Workload.** The 3.8 acceptance-matrix calls (``tests/fixtures/decide/matrix.toml``), shuffled with
  the seed. Harness calls go through the normalizer with a harness tool table; declared tools and MCP
  tools through ``action_from_tool_call`` with their declaration or their annotations.
* **Policy.** :func:`policy_source`, the real loader over ``<store>/policy``. With ``--policy fixture``
  (the default until the preset and gate rules are written, WBS 3.9 and 3.10) that root holds
  ``tests/fixtures/bench/policy`` and a ``tools.toml`` of the declared tools; with ``--policy balanced``
  it is empty, so the shipped balanced preset applies (design/decide.md §9.1, Q3).
* **Session.** The store's registry, with the matrix agent registered, read once per decision.
* **Timed.** ``--warmup`` decisions, then ``--iterations`` timed ones: ``normalize`` (call to Action),
  ``decide`` (``Engine.decide``) and ``total`` (both: PRD 12 §3 excludes nothing, so this is G4). A
  second pass over the same calls times each §18.1 part: ``snapshot_check`` (the loader's stat
  fingerprint), ``session_read`` and ``context_build`` through the engine's own seams, then ``cedar``
  (both phases, per pair) and ``combine_shape_explain``, re-run on that decision's requests right
  after it. Then ``decide_84_pairs`` (one Action carrying every vocabulary pair), ``cold_load`` (a new
  loader and engine: the policy load and the first decision) and ``import_decide`` (the decide modules
  and the binding, imported in a new interpreter).

Percentiles are nearest-rank; values are milliseconds rounded up to 0.0001 ms, so a published number
never understates what was measured. The file records the OS, CPU architecture, Python and dependency
versions only: no host name, user name or path.
"""

from __future__ import annotations

import argparse
import gc
import os
import platform
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import ROUND_CEILING, Decimal
from importlib import metadata
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Literal

from agentgovern._version import __version__
from agentgovern.action import (
    Action,
    ActionName,
    Principal,
    Producer,
    ProducerKind,
    RawCall,
    load_vocabulary,
    normalize,
)
from agentgovern.builders import action_from_tool_call
from agentgovern.clock import SystemClock
from agentgovern.context import RunContext
from agentgovern.decide import cedar, context, session
from agentgovern.decide.candidate import Candidate, Request, SessionState
from agentgovern.decide.combine import combine
from agentgovern.decide.engine import (
    Engine,
    PolicySource,
    RequestBuilder,
    SessionReader,
    Settings,
    Unavailable,
)
from agentgovern.decide.engine import Snapshot as EngineSnapshot
from agentgovern.decide.policy import load
from agentgovern.decide.shape import shape
from agentgovern.decision import Decision, Outcome
from agentgovern.registry import AgentRegistry
from agentgovern.results import Baseline, Cost, Metric, Results, to_text
from agentgovern.tool import tool as declare

if TYPE_CHECKING:
    from tests.decide.matrix import Case

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_POLICY = ROOT / "tests" / "fixtures" / "bench" / "policy"
RESULTS_DIR = Path("tests") / "results" / "bench"
EXPERIMENT = "decide-latency"
PERCENTILES = (50, 95, 99)
#: The p99 budget of each measured part, in ms (design/decide.md §18.1). ``total`` is gate G4.
BUDGET_MS: dict[str, Decimal] = {
    "snapshot_check": Decimal("0.5"),
    "session_read": Decimal(2),
    "context_build": Decimal("0.5"),
    "cedar": Decimal("0.5"),
    "combine_shape_explain": Decimal("0.5"),
    "decide": Decimal(5),
    "decide_84_pairs": Decimal(50),
    "total": Decimal(100),
}
G4_METRIC = "total_p99"
#: Distributions whose versions the results file records.
DISTRIBUTIONS = ("agentgovern-core", "cedarpy", "pydantic", "pydantic-core", "cryptography", "packaging")
#: Reason codes of a decision the policy did not make: a run that measured them measured a failure.
NOT_A_POLICY_DECISION = frozenset(
    {
        "engine_unavailable",
        "policy_unavailable",
        "policy_evaluation_error",
        "session_store_unavailable",
        "unknown_action",
    }
)
TIMEOUT = "evaluation_timeout"
CALL_ID = "bench-call"
_MS_STEP = Decimal("0.0001")
_TAG_UNSAFE = re.compile(r"[^a-z0-9_.]+")
_HOOK = Producer(kind=ProducerKind.HOOK, name="bench", version=__version__)
#: MCP annotations that give each class the matrix uses for MCP tools (design/intake.md Q17).
_MCP_HINTS: dict[str, dict[str, bool]] = {
    "irreversible": {"destructiveHint": True},
    "external_send": {"openWorldHint": True},
    "write": {"destructiveHint": False, "openWorldHint": False},
}
_IMPORT_PROBE = (
    "import time\n"
    "start = time.perf_counter_ns()\n"
    "import cedarpy, agentgovern.decide.engine, agentgovern.decide.cedar, agentgovern.decide.context\n"
    "import agentgovern.decide.session, agentgovern.decide.policy.load\n"
    "print(time.perf_counter_ns() - start)\n"
)


class BenchError(RuntimeError):
    """The run cannot measure what it claims to: no policy loaded, or a decision failed closed."""


# ---- maths ----------------------------------------------------------------------------------------


def percentile(samples: Sequence[int], q: int) -> int:
    """The nearest-rank ``q``-th percentile: the sample at rank ``ceil(q * n / 100)`` in sorted order."""
    if not 1 <= q <= 100:
        raise ValueError(f"percentile {q} is not between 1 and 100")
    if not samples:
        raise ValueError("no samples to take a percentile of")
    ordered = sorted(samples)
    rank = max(1, -(-q * len(ordered) // 100))
    return ordered[rank - 1]


def to_ms(ns: int) -> Decimal:
    """Nanoseconds as milliseconds, rounded up to 0.0001 ms."""
    return (Decimal(ns) / Decimal(1_000_000)).quantize(_MS_STEP, rounding=ROUND_CEILING)


def summarize(part: str, samples_ns: Sequence[int]) -> list[Metric]:
    """``<part>_p50``, ``_p95`` and ``_p99`` in ms, each with the sample count."""
    return [
        Metric(name=f"{part}_p{q}", value=to_ms(percentile(samples_ns, q)), unit="ms", n=len(samples_ns))
        for q in PERCENTILES
    ]


# ---- the budget and gate G4 -----------------------------------------------------------------------


def budget_baseline() -> Baseline:
    """The §18.1 budget as a comparison point: the p99 each part must stay under."""
    return Baseline(
        name="budget",
        metrics=[Metric(name=f"{part}_p99", value=ms, unit="ms", n=0) for part, ms in BUDGET_MS.items()],
    )


def _metric(results: Results, name: str) -> Metric | None:
    return next((m for m in results.metrics if m.name == name), None)


def g4(results: Results) -> tuple[bool, str]:
    """Gate G4: the whole decision's p99, as the results file shows it, is under 100 ms."""
    budget = BUDGET_MS["total"]
    found = _metric(results, G4_METRIC)
    if found is None:
        return False, f"FAIL G4: the results have no {G4_METRIC}"
    ok = found.value < budget
    verdict = "ok   G4" if ok else "FAIL G4"
    return ok, f"{verdict}: {G4_METRIC} {format(found.value, 'f')} ms (budget < {budget} ms, n={found.n})"


def over_budget(results: Results) -> list[str]:
    """Parts whose p99 is at or over its §18.1 budget. Shown, not gated: G4 is the gate."""
    out: list[str] = []
    for part, budget in BUDGET_MS.items():
        found = _metric(results, f"{part}_p99")
        if part != "total" and found is not None and found.value >= budget:
            out.append(f"{found.name} {format(found.value, 'f')} ms >= {budget} ms")
    return out


# ---- where the file goes, and the machine it ran on -----------------------------------------------


def platform_tag(system: str, machine: str, version: tuple[int, int]) -> str:
    """``<os>-<arch>-py<major>.<minor>``, lower case, for the results file name."""
    os_name, arch = (_TAG_UNSAFE.sub("_", s.strip().lower()) for s in (system, machine))
    return f"{os_name}-{arch}-py{version[0]}.{version[1]}"


def results_path(root: Path, tag: str) -> Path:
    return root / RESULTS_DIR / f"decide-{tag}.json"


def code_rev(env: Mapping[str, str]) -> str:
    """The commit measured: the CI commit, else ``git rev-parse HEAD`` (``-dirty`` with local edits)."""
    if env.get("GITHUB_SHA"):
        return env["GITHUB_SHA"]
    git = ["git", "-C", str(ROOT)]
    head = subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True, check=False)
    if head.returncode != 0:
        return "unknown"
    status = subprocess.run([*git, "status", "--porcelain"], capture_output=True, text=True, check=False)
    return head.stdout.strip() + ("-dirty" if status.stdout.strip() else "")


def _version(dist: str) -> str:
    try:
        return metadata.version(dist)
    except metadata.PackageNotFoundError:
        return "not installed"


def environment_line() -> str:
    """OS, CPU architecture, Python and dependency versions; nothing that names a host, user or path."""
    deps = ", ".join(f"{dist} {_version(dist)}" for dist in DISTRIBUTIONS)
    machine = f"{platform.system().lower()} {platform.machine().lower()}"
    return f"{machine}, {platform.python_implementation()} {platform.python_version()}; {deps}"


# ---- the workload ---------------------------------------------------------------------------------


def _matrix() -> ModuleType:
    """The 3.8 acceptance matrix (``tests/decide/matrix.py``): its cases, run context and agent."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from tests.decide import matrix  # noqa: PLC0415 - test helpers, reached through the repository root

    return matrix


@dataclass(frozen=True)
class Call:
    """One benchmark call: the engine environment it runs in and how it becomes an Action."""

    environment: str
    make: Callable[[], Action]


class _McpTool:
    """A tool as an MCP client hands it over: a name and the server's annotations."""

    def __init__(self, name: str, annotations: Mapping[str, bool]) -> None:
        self.name = name
        self.annotations = dict(annotations)


def _arguments(pair: str, target: str) -> dict[str, str]:
    """Arguments the normalizer reads the case's target from: a URL host or a file path."""
    if pair.startswith("http."):
        return {"url": f"https://{target}/"}
    if target.startswith("/"):
        return {"file_path": target}
    return {}


def _harness(case: Case, ctx: RunContext) -> Callable[[], Action]:
    """A harness tool: the normalizer with the harness's table, as the Claude Code adapter calls it."""
    table = {case.tool: case.pair}
    arguments = _arguments(case.pair, case.target)
    principal = Principal(agent_id=ctx.agent_id)

    def make() -> Action:
        raw = RawCall(
            source="hook",
            tool=case.tool,
            arguments=arguments,
            id=CALL_ID,
            principal=principal,
            ctx=ctx,
            producer=_HOOK,
            harness_table=table,
        )
        return normalize(raw)

    return make


def _declared(case: Case, ctx: RunContext) -> Callable[[], Action]:
    """A builder-declared tool, made an Action by ``action_from_tool_call``."""

    def handler() -> None:
        """The tool body; never called."""

    handler.__name__ = case.tool
    declared = declare(
        action_class=case.action_class,
        data_class=None if case.data_class == "unknown" else case.data_class,
        action=None if case.pair.startswith("tool.") else case.pair,
        human_gate=case.human_gate,
    )(handler)
    call = {"name": case.tool, "args": _arguments(case.pair, case.target), "id": CALL_ID}
    return lambda: action_from_tool_call(call, tool=declared, ctx=ctx)


def _mcp(case: Case, ctx: RunContext) -> Callable[[], Action]:
    """An MCP tool: its annotations give the class (never below write), so the pair is ``tool.<class>``."""
    remote = _McpTool(case.tool, _MCP_HINTS[case.action_class])
    call = {"name": case.tool, "args": _arguments(case.pair, case.target), "id": CALL_ID}
    return lambda: action_from_tool_call(call, tool=remote, ctx=ctx)


_MAKERS: dict[str, Callable[[Case, RunContext], Callable[[], Action]]] = {
    "harness": _harness,
    "declared": _declared,
    "mcp": _mcp,
}


def workload(matrix: ModuleType, ctx: RunContext, count: int, seed: int) -> list[Call]:
    """``count`` calls: the matrix cases shuffled with ``seed``, repeated in that order as needed."""
    cases = list(matrix.cases())
    random.Random(seed).shuffle(cases)  # noqa: S311 - a reproducible order, not a secret
    chosen = [cases[i % len(cases)] for i in range(count)]
    made: dict[object, Call] = {}
    for case in chosen:
        if case not in made:
            made[case] = Call(case.environment, _MAKERS[case.kind](case, ctx))
    return [made[case] for case in chosen]


def worst_line(ctx: RunContext) -> Action:
    """A shell action whose segments are every vocabulary pair: the §18.1 worst line (84 pairs)."""
    pairs = [f"{d}.{v}" for d, v in load_vocabulary().pairs()]
    return Action.build(
        id=CALL_ID,
        principal=Principal(agent_id=ctx.agent_id),
        action=ActionName(domain="shell", verb="exec"),
        resource={"tool": "Bash", "target": "sh", "attributes": {"segments": pairs}},
        arguments={},
        ctx=ctx,
        producer=_HOOK,
    )


# ---- the store and the policy ---------------------------------------------------------------------

PolicyChoice = Literal["fixture", "balanced"]


def _tools_toml(matrix: ModuleType) -> str:
    """The declared-tool inventory of the workload (design/decide.md §6.3), as ``tools.toml``."""
    classes = {c.tool: c.action_class for c in matrix.cases() if c.kind == "declared"}
    lines = ["# The declared tools of the benchmark calls, written by scripts/bench_decide.py."]
    for name in sorted(classes):
        lines += ["", f"[tools.{name}]", f'action_class = "{classes[name]}"']
    return "\n".join(lines) + "\n"


def prepare_store(store: Path, policy: PolicyChoice, matrix: ModuleType, ctx: RunContext) -> None:
    """The store: the matrix agent in its registry, and the policy root (empty for the preset)."""
    AgentRegistry(store).get_or_create(ctx.agent_id, harness=ctx.harness.name.value)
    if policy == "fixture":
        root = store / "policy"
        root.mkdir(mode=0o700)
        for source in sorted(FIXTURE_POLICY.iterdir()):
            if source.is_file():
                shutil.copyfile(source, root / source.name)
        (root / "tools.toml").write_text(_tools_toml(matrix), encoding="utf-8")


def policy_source(store: Path, settings: Settings) -> PolicySource:
    """The policy the benchmark decides with: the real loader of ``store`` (design/decide.md §9.5)."""
    return load.open_source(store, settings, {})


def _policy_line(policy: PolicyChoice, snapshot: load.Snapshot) -> str:
    """Which policy was measured: its version and hash, its rule counts and its default."""
    ref = snapshot.policy
    measured = (
        f"version {ref.version}, {ref.hash}, {len(snapshot.rules)} owner rules, "
        f"{len(snapshot.gate)} gate rules, default {snapshot.default.value}"
    )
    if policy == "balanced":
        return (
            f"latency with any other policy: the policy measured is the shipped balanced preset ({measured})"
        )
    return (
        "latency with the shipped balanced preset and gate set, whose rules are not written yet "
        f"(WBS 3.9, 3.10): the policy measured is tests/fixtures/bench/policy ({measured})"
    )


# ---- timing seams ---------------------------------------------------------------------------------


@dataclass
class Probe:
    """What the timed seams saw during one pass."""

    snapshot_check: list[int] = field(default_factory=list)
    session_read: list[int] = field(default_factory=list)
    context_build: list[int] = field(default_factory=list)
    snapshot: EngineSnapshot | None = None
    requests: list[Request] = field(default_factory=list)


class TimedSource:
    """The policy source, timed: one stat fingerprint check (and, if it changed, a load) per call."""

    def __init__(self, inner: PolicySource, probe: Probe) -> None:
        self._inner, self._probe = inner, probe

    def current(self) -> EngineSnapshot | Unavailable:
        start = time.perf_counter_ns()
        found = self._inner.current()
        self._probe.snapshot_check.append(time.perf_counter_ns() - start)
        self._probe.snapshot = None if isinstance(found, Unavailable) else found
        return found


class TimedSessions:
    def __init__(self, inner: SessionReader, probe: Probe) -> None:
        self._inner, self._probe = inner, probe

    def read(self, action: Action, ctx: RunContext) -> SessionState:
        start = time.perf_counter_ns()
        state = self._inner.read(action, ctx)
        self._probe.session_read.append(time.perf_counter_ns() - start)
        return state


class TimedRequests:
    def __init__(self, inner: RequestBuilder, probe: Probe) -> None:
        self._inner, self._probe = inner, probe

    def request(
        self, action: Action, ctx: RunContext, pair: str, state: SessionState, snapshot: EngineSnapshot
    ) -> Request:
        start = time.perf_counter_ns()
        built = self._inner.request(action, ctx, pair, state, snapshot)
        self._probe.context_build.append(time.perf_counter_ns() - start)
        self._probe.requests.append(built)
        return built


# ---- the run --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Plan:
    warmup: int = 1_000
    iterations: int = 10_000
    worst_warmup: int = 50
    worst_iterations: int = 500
    cold_runs: int = 20
    import_runs: int = 10
    seed: int = 7
    policy: PolicyChoice = "fixture"


@dataclass
class _Bench:
    store: Path
    ctx: RunContext
    source: PolicySource
    settings: dict[str, Settings]
    engines: dict[str, Engine]
    decisions: Counter[str] = field(default_factory=Counter)
    timeouts: int = 0

    def check(self, decision: Decision, count: bool = True) -> Decision:
        code = decision.reason_code
        if code in NOT_A_POLICY_DECISION:
            raise BenchError(f"a decision failed closed ({code}): the run would not measure the policy")
        if code == TIMEOUT:
            self.timeouts += 1
        if count:
            self.decisions[decision.outcome.value] += 1
        return decision


def _settings(environment: str) -> Settings:
    return Settings(posture="balanced", on_error="deny", environment=environment)


def _engine(store: Path, settings: Settings, source: PolicySource, probe: Probe | None = None) -> Engine:
    """An engine on the same seams the engine opens for itself, timed when ``probe`` is given."""
    clock = SystemClock()
    requests: RequestBuilder = context.open_builder(store, settings)
    sessions: SessionReader = session.open_reader(store, clock)
    if probe is not None:
        source = TimedSource(source, probe)
        requests = TimedRequests(requests, probe)
        sessions = TimedSessions(sessions, probe)
    return Engine(store, settings=settings, source=source, requests=requests, session=sessions, clock=clock)


def _timed_pass(bench: _Bench, calls: Sequence[Call]) -> dict[str, list[int]]:
    out: dict[str, list[int]] = {"normalize": [], "decide": [], "total": []}
    ctx = bench.ctx
    for call in calls:
        engine = bench.engines[call.environment]
        start = time.perf_counter_ns()
        action = call.make()
        made = time.perf_counter_ns()
        decision = engine.decide(action, ctx)
        done = time.perf_counter_ns()
        bench.check(decision)
        out["normalize"].append(made - start)
        out["decide"].append(done - made)
        out["total"].append(done - start)
    return out


def _parts_pass(bench: _Bench, calls: Sequence[Call]) -> dict[str, list[int]]:
    probe = Probe()
    engines = {env: _engine(bench.store, s, bench.source, probe) for env, s in bench.settings.items()}
    cedar_ns: list[int] = []
    shape_ns: list[int] = []
    ctx = bench.ctx
    for call in calls:
        probe.requests.clear()
        settings = bench.settings[call.environment]
        bench.check(engines[call.environment].decide(call.make(), ctx), count=False)
        snapshot = probe.snapshot
        if snapshot is None:
            raise BenchError("the policy did not load")
        candidates: list[Candidate] = []
        for request in probe.requests:
            start = time.perf_counter_ns()
            found = cedar.evaluate(
                snapshot.handles, request, default=snapshot.default, on_error=settings.on_error
            )
            cedar_ns.append(time.perf_counter_ns() - start)
            candidates.extend(found)
        start = time.perf_counter_ns()
        shape(combine(candidates), policy=snapshot.policy)
        shape_ns.append(time.perf_counter_ns() - start)
    return {
        "snapshot_check": probe.snapshot_check,
        "session_read": probe.session_read,
        "context_build": probe.context_build,
        "cedar": cedar_ns,
        "combine_shape_explain": shape_ns,
    }


def _worst_pass(bench: _Bench, plan: Plan) -> list[int]:
    engine = bench.engines["unknown"]
    action = worst_line(bench.ctx)
    for _ in range(plan.worst_warmup):
        bench.check(engine.decide(action, bench.ctx), count=False)
    out: list[int] = []
    for _ in range(plan.worst_iterations):
        start = time.perf_counter_ns()
        decision = engine.decide(action, bench.ctx)
        out.append(time.perf_counter_ns() - start)
        bench.check(decision, count=False)
    return out


def _cold_pass(bench: _Bench, plan: Plan, call: Call) -> list[int]:
    out: list[int] = []
    settings = bench.settings[call.environment]
    for _ in range(plan.cold_runs):
        action = call.make()
        start = time.perf_counter_ns()
        engine = _engine(bench.store, settings, policy_source(bench.store, settings))
        decision = engine.decide(action, bench.ctx)
        out.append(time.perf_counter_ns() - start)
        bench.check(decision, count=False)
    return out


def import_times(runs: int) -> list[int]:
    """Nanoseconds to import the decide modules and the binding, each in a new interpreter."""
    out: list[int] = []
    for _ in range(runs):
        done = subprocess.run(
            [sys.executable, "-c", _IMPORT_PROBE], capture_output=True, text=True, check=True, timeout=120
        )
        out.append(int(done.stdout.strip()))
    return out


def _does_not_prove(plan: Plan, policy_line: str) -> list[str]:
    return [
        f"latency on other hardware, operating systems or Pythons: measured on {environment_line()}",
        policy_line,
        "latency of other calls: the workload is the 3.8 acceptance-matrix calls "
        f"(tests/fixtures/decide/matrix.toml) in an order shuffled with seed {plan.seed}",
        "latency under concurrent load: decisions ran one at a time, in one process",
        "hook process start-up (published separately, design/intake.md Q6)",
        "end-to-end harness latency: the timed span is normalize plus Engine.decide; no harness, hook "
        "client, daemon socket, intake pipeline or ledger append is in it",
        "shell lines split by the dispatcher: each matrix call carries one pair, and decide_84_pairs times "
        "Engine.decide on an Action built with every pair as a segment",
        "a cold start in a new process: cold_load is a new policy load and first decision in a process "
        "that already imported the binding; import_decide is the import alone",
        "that the parts add up to the whole: each part is its own distribution, and cedar and "
        "combine_shape_explain are re-run on a decision's own requests right after it",
    ]


def run(plan: Plan, env: Mapping[str, str]) -> Results:
    """Run every pass of ``plan`` in a new store and return the results (not yet written)."""
    matrix = _matrix()
    ctx: RunContext = matrix.run_context()
    calls = workload(matrix, ctx, plan.warmup + plan.iterations, plan.seed)
    with tempfile.TemporaryDirectory(prefix="agentgovern-bench-") as tmp:
        store = Path(tmp) / "store"
        prepare_store(store, plan.policy, matrix, ctx)
        environments = sorted({c.environment for c in calls} | {"unknown"})
        settings = {e: _settings(e) for e in environments}
        source = policy_source(store, settings["unknown"])
        snapshot = source.current()
        if isinstance(snapshot, Unavailable):
            raise BenchError(f"the policy did not load ({snapshot.code})")
        if not isinstance(snapshot, load.Snapshot):
            raise BenchError("the policy source is not the policy loader")
        engines = {e: _engine(store, settings[e], source) for e in environments}
        bench = _Bench(store, ctx, source, settings, engines)

        for call in calls[: plan.warmup]:
            bench.check(engines[call.environment].decide(call.make(), ctx), count=False)
        measured = calls[plan.warmup :]
        gc.collect()
        samples = _timed_pass(bench, measured)
        gc.collect()
        samples |= _parts_pass(bench, measured)
        samples["decide_84_pairs"] = _worst_pass(bench, plan)
        samples["cold_load"] = _cold_pass(bench, plan, measured[0])
    samples["import_decide"] = import_times(plan.import_runs)

    metrics = [m for part, ns in samples.items() for m in summarize(part, ns)]
    n = plan.iterations
    metrics += [
        Metric(name=f"decisions_{o.value}", value=Decimal(bench.decisions[o.value]), unit="decisions", n=n)
        for o in (Outcome.ALLOW, Outcome.ASK, Outcome.DENY)
    ]
    checked = n * 2 + plan.worst_warmup + plan.worst_iterations + plan.cold_runs + plan.warmup
    metrics.append(
        Metric(name="evaluation_timeouts", value=Decimal(bench.timeouts), unit="decisions", n=checked)
    )
    return Results(
        experiment=EXPERIMENT,
        version=__version__,
        generated_at=SystemClock().now().strftime("%Y-%m-%dT%H:%M:%SZ"),
        code_rev=code_rev(env),
        seeds=[plan.seed],
        n=n,
        metrics=metrics,
        baselines=[budget_baseline()],
        cost=Cost(),
        does_not_prove=_does_not_prove(plan, _policy_line(plan.policy, snapshot)),
    )


# ---- command line ---------------------------------------------------------------------------------


def _percentiles(results: Results, part: str) -> str:
    shown = [_metric(results, f"{part}_p{q}") for q in PERCENTILES]
    return f"{part:<22} p50/p95/p99 " + " / ".join(format(m.value, "f") if m else "-" for m in shown)


def _report(results: Results) -> int:
    """Print the percentiles of every part and the G4 verdict; 0 when G4 passes, else 1."""
    for part, budget in BUDGET_MS.items():
        print(f"{_percentiles(results, part)} ms (budget p99 < {budget} ms)")
    for part in ("normalize", "cold_load", "import_decide"):
        print(f"{_percentiles(results, part)} ms")
    for line in over_budget(results):
        print(f"over budget (shown, not gated): {line}")
    ok, line = g4(results)
    print(line)
    return 0 if ok else 1


def _positive(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError(f"{value} is not a positive count")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Decide latency benchmark (WBS 3.19, gate G4).")
    defaults = Plan()
    for name in ("warmup", "iterations", "worst-warmup", "worst-iterations", "cold-runs", "import-runs"):
        attr = name.replace("-", "_")
        parser.add_argument(f"--{name}", type=_positive, default=getattr(defaults, attr))
    parser.add_argument("--seed", type=int, default=defaults.seed)
    parser.add_argument("--policy", choices=("fixture", "balanced"), default=defaults.policy)
    parser.add_argument(
        "--out", type=Path, help="results file (default: tests/results/bench/decide-<tag>.json)"
    )
    args = parser.parse_args(argv)
    plan = Plan(
        warmup=args.warmup,
        iterations=args.iterations,
        worst_warmup=args.worst_warmup,
        worst_iterations=args.worst_iterations,
        cold_runs=args.cold_runs,
        import_runs=args.import_runs,
        seed=args.seed,
        policy=args.policy,
    )
    try:
        results = run(plan, dict(os.environ))
    except BenchError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    tag = platform_tag(
        platform.system(), platform.machine(), (sys.version_info.major, sys.version_info.minor)
    )
    out: Path = args.out or results_path(ROOT, tag)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(to_text(results), encoding="utf-8")
    print(f"wrote {out.name}")
    return _report(results)


if __name__ == "__main__":
    raise SystemExit(main())
