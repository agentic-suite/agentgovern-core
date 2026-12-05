"""Deciding one call with the shipped gate set and a loaded policy (tests for 3.9, 3.10, 3.11).

A policy is loaded by the real loader (so the shipped ``gate.cedar`` is phase B), and each call is
decided by the real engine with the real request builder. Calls are written like the acceptance matrix
rows (``tests/decide/matrix.py``): a tool kind, a pair, an environment and a data class. The environment
is ``[policy] environment`` (Q9), so each one gets its own engine.
"""

from __future__ import annotations

from pathlib import Path

from agentgovern.clock import FakeClock
from agentgovern.decide import cedar
from agentgovern.decide.candidate import Request, RuleKind
from agentgovern.decide.context import ContextBuilder
from agentgovern.decide.engine import Engine, FixedSource, Settings
from agentgovern.decide.policy.load import Failed, Snapshot, load
from agentgovern.decide.policy.root import PolicyRoot
from agentgovern.decide.session import StaticSessions
from agentgovern.decision import Decision
from tests.decide import matrix

STORE = Path(matrix.fixture()["store"])
PROJECT = matrix.fixture()["project"]
#: A target inside the project, inside the store, and outside both.
IN_PROJECT = f"{PROJECT}/src/app.py"
IN_STORE = f"{STORE}/policy/rules.cedar"
OUTSIDE = "/etc/hosts"

MANIFEST = 'version = "1"\nschema = "agentgovern.cedar-schema.v1"\ndefault = "{default}"\n'


def write_policy(root: Path, rules: str, *, default: str = "deny", manifest: str | None = None) -> Path:
    """A policy root with ``policy.toml`` and one ``rules.cedar``."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "policy.toml").write_text(manifest or MANIFEST.format(default=default), encoding="utf-8")
    (root / "rules.cedar").write_text(rules, encoding="utf-8")
    return root


def loaded(root: Path, settings: Settings | None = None, *, kind: str = "env") -> Snapshot:
    """The snapshot of ``root``; the test fails with the load errors when it does not load."""
    result = load(PolicyRoot(root, "env" if kind == "env" else "store"), settings or Settings())
    assert not isinstance(result, Failed), result.errors
    return result


def preset(posture: str, tmp_path: Path) -> Snapshot:
    """The snapshot a store with no policy files decides with: the ``posture`` preset (Q3)."""
    return loaded(tmp_path / "no-policy", Settings(posture=posture), kind="store")


def call(  # noqa: PLR0913 - one keyword per matrix dimension
    pair: str,
    *,
    kind: str = "harness",
    env: str = "dev",
    data_class: str = "internal",
    action_class: str | None = None,
    human_gate: str = "default",
    target: str | None = None,
) -> matrix.Case:
    """A matrix-shaped call. ``action_class`` defaults to what the matrix gives the kind and pair."""
    case = matrix._case(kind, pair, env, data_class, gate=human_gate)
    scope = case.path_scope
    if target is not None:
        scope = "store" if target.startswith(str(STORE)) else "project" if target.startswith(PROJECT) else "?"
    return matrix.Case(
        kind=kind,
        pair=pair,
        environment=env,
        data_class=data_class,
        action_class=case.action_class if action_class is None else action_class,
        human_gate=human_gate,
        target=case.target if target is None else target,
        path_scope=scope,
    )


def engine(snapshot: Snapshot, env: str, *, store: Path = STORE) -> tuple[Engine, ContextBuilder]:
    settings = Settings(environment=env)
    builder = ContextBuilder(store, settings)
    decider = Engine(
        store,
        settings=settings,
        source=FixedSource(snapshot),
        requests=builder,
        session=StaticSessions(matrix.session_state()),
        clock=FakeClock(),
    )
    return decider, builder


def decide(snapshot: Snapshot, case: matrix.Case) -> Decision:
    decider, _ = engine(snapshot, case.environment)
    ctx = matrix.run_context()
    return decider.decide(matrix.action(case, ctx), ctx)


def request(snapshot: Snapshot, case: matrix.Case) -> Request:
    _, builder = engine(snapshot, case.environment)
    ctx = matrix.run_context()
    return builder.request(matrix.action(case, ctx), ctx, case.pair, matrix.session_state(), snapshot)


def gate_matches(snapshot: Snapshot, case: matrix.Case) -> dict[str, str]:
    """Every gate rule the call matches (phase B), each with the outcome it gives."""
    found = cedar.evaluate(snapshot.handles, request(snapshot, case), default=snapshot.default)
    return {c.rule: c.outcome.value for c in found if c.kind is RuleKind.GATE}
