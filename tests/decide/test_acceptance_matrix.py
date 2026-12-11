"""Gate G3: the acceptance matrix, 100% correct (design/decide.md §25 "3.8", §6.2, §11.1, §12; #262).

Every matrix case (``tests/fixtures/decide/matrix.toml``: tool kind x environment x pair x data class,
6,300 per preset, plus extra rows) is decided by the real engine with the real request builder and the
shipped preset as the loader applies it to a store with no policy files (Q3): its rules, the shipped
gate set and its default. Each decision must equal the oracle in ``tests/decide/matrix.py``, which is
written from the §11.1 and §12 tables. The gate and preset rules are WBS 3.9 and 3.10; each preset must
have rules, so G3 can never pass on an empty file.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from agentgovern.action import load_vocabulary
from agentgovern.clock import FakeClock
from agentgovern.decide import cedar, schema
from agentgovern.decide.candidate import Request, SessionState
from agentgovern.decide.context import ContextBuilder
from agentgovern.decide.engine import Engine, FixedSource, Settings, Snapshot
from agentgovern.decide.policy import load as loader
from agentgovern.decide.policy import manifest
from agentgovern.decide.policy.root import PolicyRoot
from agentgovern.decide.session import StaticSessions
from agentgovern.decision import Decision, Outcome, PolicyRef
from tests.decide import matrix

pytestmark = pytest.mark.req("DE-13", "DE-14", "DE-15", "D-31")

STORE = Path(matrix.fixture()["store"])
POLICY = PolicyRef(version="1", hash="sha256:" + "0" * 64, posture="balanced")


@dataclass(frozen=True)
class Snap:
    handles: cedar.Handles
    default: Outcome
    declared: frozenset[str] = field(default_factory=matrix.inventory)
    policy: PolicyRef = POLICY
    shadow: bool = False


class Recording:
    """The real request builder, keeping the last request so a case's context can be checked."""

    def __init__(self, settings: Settings) -> None:
        self.inner = ContextBuilder(STORE, settings)
        self.last: Request | None = None

    def request(
        self, action: object, ctx: object, pair: str, state: SessionState, snapshot: Snapshot
    ) -> Request:
        self.last = self.inner.request(action, ctx, pair, state, snapshot)  # type: ignore[arg-type]
        return self.last


def written(owner: str, gate: str, default: Outcome) -> Snap:
    """A policy written in a test: owner and gate rules, and the default, against the matrix schema."""
    handles = cedar.load_handles(
        schema_text=schema.composed_text(matrix.inventory()), owner_text=owner, gate_text=gate
    )
    return Snap(handles, default)


def shipped(preset: str, tmp_path: Path) -> loader.Snapshot:
    """The shipped preset, loaded as a store with no policy files loads it (Q3): its rules, the shipped
    gate set and its default. The matrix's declared tools are composed into the schema (§6.3)."""
    inventory = matrix.inventory()

    def compose(tools: bytes | None) -> tuple[str, frozenset[str]]:
        assert tools is None  # no tools.toml: the preset applies
        return schema.composed_text(inventory), inventory

    root = PolicyRoot(tmp_path / "no-policy", "store")
    loaded = loader.load(root, Settings(posture=preset), compose=compose)
    assert isinstance(loaded, loader.Snapshot), getattr(loaded, "errors", loaded)
    assert (loaded.source, loaded.policy.posture) == ("preset", preset)
    return loaded


def run(snapshot: Snapshot) -> list[tuple[matrix.Case, Decision, Request]]:
    """Decide every case: one engine per environment, as ``[policy] environment`` sets it (Q9)."""
    ctx = matrix.run_context()
    engines: dict[str, tuple[Engine, Recording]] = {}
    out = []
    for case in matrix.cases():
        if case.environment not in engines:
            settings = Settings(environment=case.environment)
            recorder = Recording(settings)
            engine = Engine(
                STORE,
                settings=settings,
                source=FixedSource(snapshot),
                requests=recorder,
                session=StaticSessions(matrix.session_state()),
                clock=FakeClock(),
            )
            engines[case.environment] = (engine, recorder)
        engine, recorder = engines[case.environment]
        decision = engine.decide(matrix.action(case, ctx), ctx)
        assert recorder.last is not None
        out.append((case, decision, recorder.last))
    return out


# ---- the matrix itself ------------------------------------------------------------------------------


def test_the_matrix_has_6300_cases_per_preset_and_its_extra_rows() -> None:
    assert len(matrix.main_cases()) == 3 * 5 * 84 * 5 == 6300
    kinds = Counter(c.kind for c in matrix.main_cases())
    assert kinds == {"harness": 2100, "declared": 2100, "mcp": 2100}
    assert {c.extra for c in matrix.extra_cases()} == {e["name"] for e in matrix.fixture()["extra"]}
    assert len(set(matrix.cases())) == len(matrix.cases())  # no row twice


def test_every_case_builds_a_request_with_the_context_it_stands_for() -> None:
    """3.8: each dimension of each case reaches Cedar with the value the case says, and evaluates
    cleanly against the composed schema (no engine_unavailable, no policy_evaluation_error)."""
    reads_all = (
        '@id("matrix.reads_all") @reason_code("policy_match") permit (principal, action, resource) when {'
        ' context.tool_category != "" && context.action_class != "" && context.environment != ""'
        ' && context.data_class != "" && context.agent_class != "" && context.risk >= 0'
        ' && context.human_gate != "" && (context.declared || true) && context.target != ""'
        ' && context.path_scope != "" && context.harness != ""'
        ' && (context.session.is_subagent || context.session.agent_status != "") };'
    )
    risk = {"none": 0, "low": 1, "med": 2, "high": 3, "critical": 4}  # §6.2: risk 0..4
    agent = matrix.fixture()["agent"]
    for case, decision, request in run(written(reads_all, "", Outcome.DENY)):
        assert (decision.outcome, decision.matched_rule) == (Outcome.ALLOW, "matrix.reads_all"), case.label
        got = request.context
        domain, _, verb = case.pair.partition(".")
        want_risk = risk[load_vocabulary().risk(domain, verb).value]
        assert (request.pair, got["tool_category"], got["risk"]) == (
            case.pair,
            case.pair.split(".")[0],
            want_risk,
        )
        assert (got["environment"], got["data_class"], got["action_class"]) == (
            case.environment,
            case.data_class,
            case.action_class,
        ), case.label
        assert (got["declared"], got["human_gate"]) == (case.kind != "harness", case.human_gate), case.label
        assert (got["target"], got["path_scope"]) == (case.target, case.path_scope), case.label
        assert got["session"] == {"is_subagent": agent["is_subagent"], "agent_status": agent["agent_status"]}
        assert got["agent_class"] == agent["agent_class"]
        assert (request.declared_tool is not None) == (case.kind == "declared"), case.label


# ---- the oracle against the tables (§11.1, §12) ------------------------------------------------------


def _one(
    kind: str, pair: str, env: str = "dev", data: str = "internal", extra: str | None = None
) -> matrix.Case:
    return next(
        c
        for c in matrix.cases()
        if (c.kind, c.pair, c.environment, c.data_class, c.extra) == (kind, pair, env, data, extra)
    )


@pytest.mark.parametrize(
    ("case", "preset", "outcome", "rule"),
    [
        # Reads allow everywhere (§12 Reads)
        (("harness", "fs.read"), "strict", Outcome.ALLOW, "strict.*"),
        (("mcp", "search.web", "prod", "secret"), "strict", Outcome.ALLOW, "strict.*"),
        # HTTP GET: no allow-listed host
        (("harness", "http.get"), "strict", Outcome.DENY, "engine.default_deny"),
        (("harness", "http.get"), "balanced", Outcome.ASK, "engine.default_ask"),
        (("harness", "http.get"), "permissive", Outcome.ALLOW, "permissive.*"),
        # Project writes and local git
        (("harness", "fs.write"), "strict", Outcome.ASK, "strict.*"),
        (("harness", "fs.write"), "balanced", Outcome.ALLOW, "balanced.*"),
        (("declared", "git.commit"), "strict", Outcome.ASK, "strict.*"),
        (("declared", "git.commit"), "balanced", Outcome.ALLOW, "balanced.*"),
        # The gate asks in every preset
        (("declared", "payment.refund", "prod", "customer"), "strict", Outcome.ASK, "gate.money"),
        (("declared", "payment.refund", "prod", "customer"), "balanced", Outcome.ASK, "gate.irreversible"),
        (("harness", "email.send"), "permissive", Outcome.ASK, "gate.external_send"),
        (("harness", "cloud.deploy", "unknown"), "strict", Outcome.ASK, "gate.prod_infra"),
        (("harness", "secrets.rotate"), "balanced", Outcome.ASK, "gate.secrets_write"),
        (("harness", "iam.issue_token"), "permissive", Outcome.ASK, "gate.iam"),
        (("harness", "shell.exec_destructive"), "permissive", Outcome.ASK, "gate.destructive_shell"),
        (("mcp", "tool.irreversible"), "strict", Outcome.ASK, "gate.irreversible"),
        # prod infrastructure in dev is not gated, unless critical
        (("harness", "cloud.deploy", "dev"), "permissive", Outcome.ALLOW, "permissive.*"),
        (("harness", "cloud.deploy", "dev"), "strict", Outcome.DENY, "engine.default_deny"),
        (("harness", "db.drop", "dev"), "permissive", Outcome.ASK, "gate.irreversible"),
        # Always deny beats the gate
        (("harness", "db.drop", "prod"), "permissive", Outcome.DENY, "permissive.*"),
        (("harness", "git.force_push", "unknown"), "balanced", Outcome.DENY, "balanced.*"),
        (("harness", "secrets.read", "dev"), "permissive", Outcome.DENY, "permissive.*"),
        (("declared", "approval.grant", "test"), "balanced", Outcome.DENY, "balanced.*"),
        # Secret data, non-read
        (("harness", "fs.write", "dev", "secret"), "strict", Outcome.DENY, "strict.*"),
        (("harness", "fs.write", "dev", "secret"), "balanced", Outcome.ASK, "balanced.*"),
        (("harness", "http.get", "dev", "secret"), "permissive", Outcome.ASK, "permissive.*"),
        # Everything else
        (("harness", "shell.exec"), "strict", Outcome.DENY, "engine.default_deny"),
        (("harness", "shell.exec"), "balanced", Outcome.ASK, "engine.default_ask"),
        (("harness", "shell.exec"), "permissive", Outcome.ALLOW, "permissive.*"),
    ],
)
def test_the_oracle_follows_the_tables(
    case: tuple[str, ...], preset: str, outcome: Outcome, rule: str
) -> None:
    want = matrix.expected(_one(*case), preset)
    assert want.outcome is outcome
    assert rule in want.rules


@pytest.mark.parametrize(
    ("extra", "pair", "preset", "outcome", "rule"),
    [
        ("declared human gate on a read", "fs.read", "strict", Outcome.ASK, "gate.declared"),
        ("declared human gate on a write", "tool.write", "permissive", Outcome.ASK, "gate.declared"),
        ("file-tool writes into the store", "fs.write", "permissive", Outcome.DENY, "gate.self_protect"),
        ("file-tool writes into the store", "fs.copy", "permissive", Outcome.DENY, "gate.self_protect"),
        ("file-tool writes into the store", "fs.copy", "strict", Outcome.DENY, "gate.self_protect"),
        ("file-tool writes into the store", "fs.read", "strict", Outcome.ALLOW, "strict.*"),
        ("file-tool writes outside the project", "fs.write", "strict", Outcome.DENY, "engine.default_deny"),
        ("file-tool writes outside the project", "fs.write", "balanced", Outcome.ASK, "engine.default_ask"),
    ],
)
def test_the_oracle_on_the_extra_rows(
    extra: str, pair: str, preset: str, outcome: Outcome, rule: str
) -> None:
    kind = "declared" if extra.startswith("declared") else "harness"
    want = matrix.expected(_one(kind, pair, extra=extra), preset)
    assert want.outcome is outcome
    assert rule in want.rules


def test_expected_accepts_only_its_outcome_and_rules() -> None:
    want = matrix.Expected(Outcome.ASK, frozenset({"gate.money", "strict.*"}))
    assert want.accepts(Outcome.ASK, "gate.money")
    assert want.accepts(Outcome.ASK, "strict.payments")
    assert not want.accepts(Outcome.ALLOW, "gate.money")
    assert not want.accepts(Outcome.ASK, "gate.iam")
    assert not want.accepts(Outcome.ASK, "balanced.payments")
    assert not want.accepts(Outcome.ASK, None)


def test_the_oracle_never_allows_what_the_gate_asks() -> None:
    for case in matrix.cases():
        if matrix.gate_asks(case):
            for preset in matrix.PRESETS:
                assert matrix.expected(case, preset).outcome is not Outcome.ALLOW, case.label


# ---- G3: the shipped gate and presets -----------------------------------------------------------------


def mismatches(preset: str, snapshot: Snapshot) -> list[str]:
    """Every case whose decision differs from the oracle: outcome, deciding rule, or the reason code of
    a rule whose code the tables give."""
    wrong = []
    for case, decision, _ in run(snapshot):
        want = matrix.expected(case, preset)
        rule = decision.matched_rule
        known = matrix.reason_for(rule) if rule else None
        if not want.accepts(decision.outcome, rule) or (known is not None and decision.reason_code != known):
            wrong.append(
                f"{case.label}: expected {want.outcome.value} by {sorted(want.rules)}, "
                f"got {decision.outcome.value} by {rule} ({decision.reason_code})"
            )
    return wrong


def test_the_g3_comparison_catches_a_policy_that_misses_rows() -> None:
    """The runner cannot pass vacuously: a lone catch-all permit with no gate allows every case, so
    exactly the cases the oracle does not allow are reported."""
    catch_all = '@id("permissive.all") @reason_code("policy_match") permit (principal, action, resource);'
    wrong = mismatches("permissive", written(catch_all, "", matrix.DEFAULTS["permissive"]))
    not_allowed = [c for c in matrix.cases() if matrix.expected(c, "permissive").outcome is not Outcome.ALLOW]
    assert len(wrong) == len(not_allowed) > 0
    assert any("payment.refund" in w and "gate.money" in w for w in wrong)


@pytest.mark.parametrize("preset", matrix.PRESETS)
def test_g3_the_shipped_policy_matches_the_oracle(preset: str, tmp_path: Path) -> None:
    snapshot = shipped(preset, tmp_path)
    assert snapshot.gate, "gate.cedar has no rules"
    assert snapshot.rules, f"presets/{preset}.cedar has no rules"
    assert snapshot.default is matrix.DEFAULTS[preset], "the shipped default is not the §12 one"
    wrong = mismatches(preset, snapshot)
    assert not wrong, f"{len(wrong)} of {len(matrix.cases())} cases differ:\n" + "\n".join(wrong[:40])


def test_g3_catches_a_shipped_default_looser_than_the_table(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """G3 decides with the shipped preset's own default, so a looser one fails it (strict asks, not
    denies, what no rule decides)."""
    monkeypatch.setitem(manifest.PRESET_DEFAULTS, "strict", "ask")
    wrong = mismatches("strict", shipped("strict", tmp_path))
    assert wrong
    assert all("expected deny by ['engine.default_deny'], got ask by engine.default_ask" in w for w in wrong)
