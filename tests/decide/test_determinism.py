"""Determinism (design/decide.md §7, §25 "3.4"; DE-4; WBS 3.4, #258).

10,000 seeded fixtures (``tests/fixtures/decide/determinism.toml``) are decided in two fresh processes
with different ``PYTHONHASHSEED`` values, through the real policy loader, the real request builder and
the real Cedar binding. The canonical bytes of every Decision must be equal between the processes, and
their digest must equal the one recorded with the pins it was made under (§10.2).

* The fixtures cover pairs x environments x data classes x declarations x agent states x segment lists
  x targets, on two policy roots (default deny, default ask) and four sets of ``[policy]`` and
  ``[vocabulary]`` settings. They come from the fault matrix's SHA-256 generator, so they are the same
  on every Python version and platform.
* While deciding, each process blocks every source of randomness and the network, and checks that no
  model client was imported (D-5). The second process runs with its wall and monotonic clocks moved
  400 days ahead: the engine reads time only from its fake clock (§7), so the bytes cannot change.
* CI runs the suite on Python 3.11, 3.12 and 3.13 on Linux and macOS, so the recorded digest is checked
  on each of them.

Recording: ``AGENTGOVERN_RECORD_DETERMINISM=1 uv run pytest tests/decide/test_determinism.py`` writes the
current pins and digest under ``[recorded]``. Do it only when a pin changed, and name the pin.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import secrets
import socket
import subprocess
import sys
import time
import tomllib
import uuid
from collections import Counter
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest

from agentgovern.action import Action, ActionName, Producer, load_vocabulary
from agentgovern.canonical import canonical_bytes, digest
from agentgovern.clock import FakeClock
from agentgovern.context import RunContext
from agentgovern.decide import cedar
from agentgovern.decide.candidate import SessionState
from agentgovern.decide.engine import Engine, Settings
from agentgovern.decide.policy import load as load_mod
from agentgovern.decide.policy.digest import pins
from agentgovern.decide.policy.root import POLICY_PATH_ENV, PolicyRoot
from agentgovern.decision import Criticality, Decision
from agentgovern.tool import ToolDeclaration
from tests.decide.signing_support import content_only  # noqa: F401 - a fixture: these tests write unsigned policy
from tests.decide.test_fault_matrix import Seeded

pytestmark = [pytest.mark.req("DE-4"), pytest.mark.usefixtures("content_only")]

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "tests" / "fixtures" / "decide" / "determinism.toml"
DOC: dict[str, Any] = tomllib.loads(FIXTURE.read_text(encoding="utf-8"))
SEED: str = DOC["seed"]
COUNT: int = DOC["count"]
RECORD_ENV = "AGENTGOVERN_RECORD_DETERMINISM"
RECORDED_HEADER = "[recorded]\n"

PROJECT = "/work/p"
#: The store the engines decide for. Nothing is read from it: the policy comes from
#: ``AGENTGOVERN_POLICY_PATH`` and session state from :class:`AgentStates`; it only gives ``path_scope``.
STORE = Path("/work/p/.agentgovern")
RUN_ID = "01HF7YAT000000000000000000"
PARENT_RUN_ID = "01HF7YAT000000000000000001"

#: Session state by agent id, as the registry would give it (§6.4).
AGENTS: dict[str, tuple[str, str]] = {
    "agent-new": ("probation", "unknown"),
    "agent-ops": ("classified", "ops"),
    "agent-support": ("classified", "support"),
    "agent-retired": ("retired", "unknown"),
    "agent-unregistered": ("unknown", "unknown"),
}
PAIRS = tuple(f"{d}.{v}" for d, v in load_vocabulary().pairs())
ODD_SEGMENTS: tuple[object, ...] = ("unknown.unknown", "zz.top", "nodot", 7)
TOOLS = ("Bash", "Read", "Write", "WebFetch", "refund", "lookup", "wipe", "mcp__docs__search")
TARGETS = (
    f"{PROJECT}/src/app.py",  # project
    "src/lib/util.py",  # project, relative
    f"{STORE}/registry/registry.db",  # store
    "/etc/hosts",  # outside
    "~/notes.txt",  # unknown
    "secret:api-key[redacted]",  # store: a placeholder of a class that may hide any path
    "api.example.com",  # none
    "metrics.internal",  # none, matched by deny.internal_hosts
    "make",  # none
    "",  # no target
)
ENVIRONMENTS = ("dev", "test", "staging", "prod", "qa")
DATA_CLASSES = ("public", "internal", "customer", "secret", "unknown", "pii")
ACTION_CLASSES = ("read", "write", "external_send", "irreversible", "money")
HARNESSES = ("claude_code", "langgraph", "raw", "codex_cli")
#: Packages a model client would load; none may be imported while deciding (D-5).
MODEL_PACKAGES = ("anthropic", "openai", "litellm", "langchain_openai", "langchain_anthropic", "transformers")
#: How far the second process moves its wall and monotonic clocks: about 400 days.
CLOCK_SHIFT_S = 400 * 86400


# ---- the fixtures ---------------------------------------------------------------------------------------


def settings_list() -> list[Settings]:
    return [
        Settings(
            posture="balanced",
            on_error="ask" if e["on_error"] == "ask" else "deny",
            environment=e["environment"],
            disabled_domains=frozenset(e.get("disabled_domains", ())),
            risk={pair: Criticality(level) for pair, level in sorted(e.get("risk", {}).items())},
        )
        for e in DOC["engine"]
    ]


def write_roots(base: Path) -> list[Path]:
    """One policy root per ``[[policy.root]]``: the shared files and its own ``policy.toml``."""
    roots = []
    for spec in DOC["policy"]["root"]:
        root = base / spec["name"]
        root.mkdir(parents=True)
        for name, text in {**DOC["policy"]["files"], "policy.toml": spec["policy.toml"]}.items():
            (root / name).write_text(text, encoding="utf-8")
        roots.append(root)
    return roots


def gate_bytes() -> bytes:
    """The fixture's gate set, used in place of the shipped one so the digest does not follow it."""
    gate: str = DOC["policy"]["gate"]
    return gate.encode("utf-8")


class AgentStates:
    """Session state from :data:`AGENTS`; a run with a parent is a subagent (§6.2)."""

    def read(self, action: Action, ctx: RunContext) -> SessionState:
        status, agent_class = AGENTS[ctx.agent_id]
        return SessionState(
            agent_status=status, agent_class=agent_class, is_subagent=ctx.parent_run_id is not None
        )


def build_engines(roots: list[Path]) -> list[Engine]:
    """An engine per (root, settings): the real loader, request builder and binding; the fake clock."""
    return [
        Engine(STORE, settings=s, session=AgentStates(), clock=FakeClock(), env={POLICY_PATH_ENV: str(root)})
        for root in roots
        for s in settings_list()
    ]


def _declaration(rng: Seeded) -> dict[str, Any] | None:
    kind = rng.below(10)
    if kind < 5:  # half the calls carry no declaration
        return None
    if kind == 9:  # a declaration from no known source is no declaration
        return {"source": "other", "action_class": "money", "human_gate": "required"}
    declared = ToolDeclaration(
        action_class=rng.pick(ACTION_CLASSES),
        human_gate=rng.pick(("default", "default", "required")),
        source=rng.pick(("builder", "mcp_annotation")),
    )
    return declared.attributes()


def _segments(rng: Seeded) -> list[object] | None:
    kind = rng.below(10)
    if kind < 5:  # half the calls are not shell commands
        return None
    segments: list[object] = [rng.pick(PAIRS) for _ in range(1 + rng.below(5))]
    if kind == 9:  # one segment that is not a known pair
        segments.insert(rng.below(len(segments) + 1), rng.pick(ODD_SEGMENTS))
    return segments


def _pair(rng: Seeded) -> str:
    roll = rng.below(100)
    if roll < 3:
        return "unknown.unknown"
    if roll < 5:  # a pair a later release may add, read back from a stored record
        return "zz.top"
    return rng.pick(PAIRS)


def fixture(rng: Seeded, index: int, engines: int) -> tuple[int, Action]:
    """One fixture: the engine that decides it, and the action."""
    engine = rng.below(engines)
    pair = _pair(rng)
    attributes: dict[str, Any] = {}
    declaration = _declaration(rng)
    if declaration is not None:
        attributes["declaration"] = declaration
    segments = _segments(rng)
    if segments is not None:
        attributes["segments"] = segments
    agent = rng.pick(tuple(AGENTS))
    ctx = RunContext(
        run_id=RUN_ID,
        parent_run_id=PARENT_RUN_ID if rng.chance(25) else None,
        session_id="determinism",
        agent_id=agent,
        harness={"name": rng.pick(HARNESSES), "version": "1"},
        project=PROJECT,
    )
    action = Action.build(
        id=f"call-{index}",
        principal={"agent_id": agent},
        action=ActionName(domain="fs", verb="read"),
        resource={
            "tool": rng.pick(TOOLS),
            "target": rng.pick(TARGETS),
            "environment": "unknown" if rng.chance(50) else rng.pick(ENVIRONMENTS),
            "data_class": rng.pick(DATA_CLASSES),
            "attributes": attributes,
        },
        arguments={"n": index},
        ctx=ctx,
        producer=Producer(kind="sdk", name="determinism", version="1"),
    )
    domain, _, verb = pair.partition(".")
    named = ActionName.model_validate({"domain": domain, "verb": verb})  # as read from a stored record
    return engine, action.model_copy(update={"action": named})


def fixtures(count: int, engines: int) -> Iterator[tuple[int, Action]]:
    rng = Seeded(SEED)
    for index in range(count):
        yield fixture(rng, index, engines)


def decision_bytes(decision: Decision) -> bytes:
    return canonical_bytes(decision.model_dump(mode="json"))


# ---- the worker: one fresh process ----------------------------------------------------------------------

_RANDOM_AND_NETWORK: tuple[tuple[Any, str], ...] = (
    (os, "urandom"), (random, "random"), (random, "getrandbits"), (random, "randbytes"),
    (random.Random, "random"), (random.Random, "getrandbits"), (random.SystemRandom, "random"),
    (random.SystemRandom, "getrandbits"), (secrets, "token_bytes"), (uuid, "uuid1"), (uuid, "uuid4"),
    (socket, "socket"), (socket, "create_connection"), (socket, "getaddrinfo"),
)  # fmt: skip
_CLOCKS = ("time", "time_ns", "monotonic", "monotonic_ns", "perf_counter", "perf_counter_ns")


def _guard(blocked: list[str], shift_s: int) -> list[tuple[Any, str, Any]]:
    """Make every source of randomness and the network record the call and raise, and move the clocks
    ``shift_s`` seconds ahead. Returns what to put back."""
    saved: list[tuple[Any, str, Any]] = []
    for owner, name in _RANDOM_AND_NETWORK:
        label = f"{getattr(owner, '__name__', owner)}.{name}"

        def refuse(*_: object, _label: str = label, **__: object) -> None:
            blocked.append(_label)
            raise RuntimeError(f"{_label} was called while deciding")

        saved.append((owner, name, getattr(owner, name)))
        setattr(owner, name, refuse)
    if shift_s:
        for name in _CLOCKS:
            real = getattr(time, name)
            step: float | int = shift_s * 1_000_000_000 if name.endswith("_ns") else shift_s
            saved.append((time, name, real))
            setattr(time, name, lambda _real=real, _step=step: _real() + _step)
    return saved


def worker(out: str, count: int, shift_s: int) -> None:
    """Decide ``count`` fixtures in this process and write what the tests compare to ``out`` (JSON)."""
    roots = write_roots(Path(out).with_suffix(""))
    load_mod._gate_bytes = gate_bytes
    load_mod.signing_gate = lambda store, env, home=None: None  # type: ignore[attr-defined,assignment,return-value]  # unsigned fixtures: content only (4.11)
    engines = build_engines(roots)
    cases = list(fixtures(count, len(engines)))  # built before the guards: only deciding is guarded
    cedar._binding()  # cedarpy is imported before the guards
    blocked: list[str] = []
    saved = _guard(blocked, shift_s)
    try:
        decisions = [engines[engine].decide(action, action.ctx) for engine, action in cases]
        clock = int(time.time())
    finally:
        for owner, name, original in reversed(saved):
            setattr(owner, name, original)
    hashes = [hashlib.sha256(decision_bytes(d)).hexdigest() for d in decisions]
    counts = Counter(f"outcome:{d.outcome.value}" for d in decisions)
    counts.update(f"code:{d.reason_code}" for d in decisions)
    result = {
        "count": len(decisions),
        "digest": "sha256:" + hashlib.sha256("".join(hashes).encode("ascii")).hexdigest(),
        "cases": [h[:16] for h in hashes],
        "counts": dict(sorted(counts.items())),
        "policy": sorted({d.policy.hash for d in decisions if d.policy is not None}),
        "key": pins_key(roots),
        "blocked": sorted(set(blocked)),
        "models": sorted(m for m in sys.modules if m.split(".")[0] in MODEL_PACKAGES),
        "hash": hash("agentgovern"),  # shows which PYTHONHASHSEED the process ran under
        "clock": clock,  # the wall clock the process saw while deciding
    }
    Path(out).write_text(json.dumps(result), encoding="utf-8")


def pins_key(roots: list[Path]) -> dict[str, Any]:
    """What a re-run must match for the digest to stay (DE-4, §10.2): the pins, the policy hashes of the
    roots (the fixture's files, its gate set and the composed schema), and the seed and count."""
    settings = settings_list()
    first = pins(settings[0])
    policy = sorted({load_mod.load(PolicyRoot(r, "env"), s).policy.hash for r in roots for s in settings})
    return {
        "agentgovern": first.agentgovern,
        "cedarpy": first.cedarpy,
        "cedar": first.cedar,
        "vocabulary": first.vocabulary,
        "config": digest(sorted(pins(s).config for s in settings)),
        "policy": digest(policy),
        "seed": SEED,
        "count": COUNT,
    }


# ---- the tests ------------------------------------------------------------------------------------------

_WORKER = (
    "import sys; from tests.decide.test_determinism import worker; "
    "worker(sys.argv[1], int(sys.argv[2]), int(sys.argv[3]))"
)
#: ``(PYTHONHASHSEED, clock shift)`` of each process.
_PROCESSES = (("0", 0), ("4242", CLOCK_SHIFT_S))


def _env(hash_seed: str) -> dict[str, str]:
    """This environment, less agentgovern's own variables and subprocess coverage."""
    keep = {
        k: v for k, v in os.environ.items() if not k.startswith(("AGENTGOVERN_", "COV_CORE_", "COVERAGE_"))
    }
    return {**keep, "PYTHONHASHSEED": hash_seed}


@pytest.fixture(scope="module")
def runs(tmp_path_factory: pytest.TempPathFactory) -> list[dict[str, Any]]:
    """Both processes, run side by side."""
    tmp = tmp_path_factory.mktemp("determinism")
    started = []
    for n, (hash_seed, shift_s) in enumerate(_PROCESSES):
        out = tmp / f"run{n}.json"
        command = [sys.executable, "-c", _WORKER, str(out), str(COUNT), str(shift_s)]
        process = subprocess.Popen(  # this interpreter running this repository's worker
            command, cwd=REPO, env=_env(hash_seed), stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
        started.append((out, process))
    results = []
    for out, process in started:
        _, err = process.communicate(timeout=900)
        assert process.returncode == 0, err.decode("utf-8", "replace")[-4000:]
        results.append(json.loads(out.read_text(encoding="utf-8")))
    return results


def test_the_two_processes_differ_in_hash_seed_and_clock(runs: list[dict[str, Any]]) -> None:
    """Not vacuous: string hashes, and so set and dict order of strings, differ between the processes,
    and the second one saw a clock about 400 days ahead."""
    one, two = runs
    assert one["hash"] != two["hash"]
    assert two["clock"] - one["clock"] > CLOCK_SHIFT_S - 3600


def test_two_fresh_processes_decide_every_fixture_byte_for_byte_alike(runs: list[dict[str, Any]]) -> None:
    one, two = runs
    assert one["count"] == two["count"] == COUNT
    at = next((i for i, (a, b) in enumerate(zip(one["cases"], two["cases"], strict=True)) if a != b), None)
    assert at is None, f"fixture {at} was decided differently by the two processes {_PROCESSES}"
    assert one["digest"] == two["digest"]
    assert one["key"] == two["key"]


def test_deciding_uses_no_randomness_network_or_model(runs: list[dict[str, Any]]) -> None:
    for run in runs:
        assert run["blocked"] == []
        assert run["models"] == []


def test_every_decision_carries_the_policy_hash_of_the_key(runs: list[dict[str, Any]]) -> None:
    """The decisions were made on the policy the key names: every root under every setting."""
    run = runs[0]
    assert digest(run["policy"]) == run["key"]["policy"]


def test_the_fixtures_reach_every_kind_of_decision(runs: list[dict[str, Any]]) -> None:
    """Not vacuous: every outcome Cedar gives in 0.1.0 (Q19), both defaults, unknown actions, every reason
    code of the fixture's rules and a rule that fails at evaluation; never ``engine_unavailable``, which
    would mean the harness broke (a blocked call, a bad fixture)."""
    counts = runs[0]["counts"]
    for key in (
        "outcome:allow", "outcome:deny", "outcome:ask", "code:policy_match", "code:default_deny",
        "code:default_ask", "code:unknown_action", "code:policy_evaluation_error", "code:agent_probation",
        "code:irreversible_action", "code:human_gate_required",
    ):  # fmt: skip
        assert counts.get(key, 0) > 0, key
    assert "code:engine_unavailable" not in counts


def _record(key: Mapping[str, Any], value: str) -> None:
    text = FIXTURE.read_text(encoding="utf-8")
    head = text[: text.index(RECORDED_HEADER) + len(RECORDED_HEADER)]
    lines = [f"{name} = {json.dumps(item)}" for name, item in key.items()]
    FIXTURE.write_text(head + "\n".join([*lines, f"digest = {json.dumps(value)}"]) + "\n", encoding="utf-8")


def test_the_digest_is_the_one_recorded_under_the_same_pins(runs: list[dict[str, Any]]) -> None:
    """DE-4: a re-run gives identical decisions unless a pin changed."""
    key, got = runs[0]["key"], runs[0]["digest"]
    if os.environ.get(RECORD_ENV) == "1":
        _record(key, got)
        pytest.skip(f"recorded {got} in {FIXTURE.name}")
    recorded = dict(DOC["recorded"])
    want = recorded.pop("digest", None)
    changed = sorted(name for name in key.keys() | recorded.keys() if recorded.get(name) != key.get(name))
    if changed:
        pytest.fail(
            f"a pin changed ({', '.join(changed)}), so the decisions may change (DE-4). Review the change,"
            f" then record with {RECORD_ENV}=1 and name the pin in the commit."
        )
    assert got == want, "the decisions changed with no pin changed (DE-4)"


def test_order_and_fresh_engines_do_not_change_a_decision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In one process: new engines deciding in reverse order give the same bytes, so nothing a decision
    leaves behind (a loaded snapshot, a cache) changes a later one."""
    monkeypatch.setattr(load_mod, "_gate_bytes", gate_bytes)
    roots = write_roots(tmp_path)
    cases = list(fixtures(400, len(settings_list()) * len(roots)))
    forward_engines, reverse_engines = build_engines(roots), build_engines(roots)
    forward = [decision_bytes(forward_engines[e].decide(a, a.ctx)) for e, a in cases]
    reverse = [decision_bytes(reverse_engines[e].decide(a, a.ctx)) for e, a in reversed(cases)]
    assert forward == reverse[::-1]


def test_the_generator_gives_the_same_draws_everywhere() -> None:
    """The fixtures depend only on SHA-256: not on the ``random`` module, the platform or hash order."""
    rng = Seeded("agentgovern.decide.determinism.check")
    assert [rng.below(1000) for _ in range(8)] == _DRAWS


#: ``int.from_bytes(sha256(b"agentgovern.decide.determinism.check:<n>")[:8], "big") % 1000`` for n = 1..8.
_DRAWS = [88, 989, 642, 897, 580, 499, 376, 50]
