"""The engine and ``default_decider`` (3.1; DE-1, DE-2, DE-7; design/decide.md §3, §8, §16).

The policy source, request builder and session reader are seams owned by 3.6 and 3.8; here they are
fakes, so these tests pin the pipeline: pre-checks, every pair of a shell action, both phases,
contributors, combination, shaping, and the total wrapper.
"""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

import agentgovern.decide.engine as engine_mod
from agentgovern.action import Action, ActionName, Producer
from agentgovern.clock import FakeClock
from agentgovern.config import Config, Policy, VocabularySection
from agentgovern.context import RunContext, new_ulid
from agentgovern.decide import cedar, failure, schema
from agentgovern.decide.candidate import Candidate, Request, RuleKind, SessionState
from agentgovern.decide.engine import (
    Engine,
    FixedSource,
    Settings,
    Snapshot,
    Unavailable,
    default_decider,
)
from agentgovern.decision import Criticality, Decision, Outcome, PolicyRef, Redaction
from agentgovern.errors import ExitCode
from tests.decide.preset_support import assert_preset

pytestmark = pytest.mark.req("DE-1", "DE-2", "DE-7")

POLICY = PolicyRef(version="7", hash="sha256:" + "b" * 64, posture="balanced", packs=[])

OWNER = """
@id("allow.reads") @reason_code("policy_match")
permit (principal, action in [Agentgovern::Action::"fs.read", Agentgovern::Action::"fs.list"], resource);

@id("ask.writes") @reason_code("human_gate_required") @human_gate("required")
permit (principal, action == Agentgovern::Action::"fs.write", resource);

@id("deny.drop") @reason_code("policy_match") @criticality("critical")
forbid (principal, action == Agentgovern::Action::"db.drop", resource);
"""


@dataclass(frozen=True)
class Loaded:
    policy: PolicyRef
    handles: cedar.Handles
    default: Outcome = Outcome.DENY
    declared: frozenset[str] = frozenset()
    shadow: bool = False


@pytest.fixture(scope="module")
def handles() -> cedar.Handles:
    return cedar.load_handles(schema_text=schema.base_text(), owner_text=OWNER, gate_text="")


class Builder:
    """Builds a schema-shaped request; records the pairs it was asked for."""

    def __init__(self, fail: bool = False) -> None:
        self.pairs: list[str] = []
        self.fail = fail

    def request(
        self, action: Action, ctx: RunContext, pair: str, state: SessionState, snapshot: Snapshot
    ) -> Request:
        if self.fail:
            raise RuntimeError("builder bug")
        self.pairs.append(pair)
        context = {
            "tool_category": pair.partition(".")[0],
            "action_class": "unknown",
            "environment": "dev",
            "data_class": "unknown",
            "agent_class": state.agent_class,
            "risk": 2,
            "human_gate": "default",
            "declared": False,
            "target": "t",
            "path_scope": "none",
            "harness": ctx.harness.name,
            "session": {"is_subagent": state.is_subagent, "agent_status": state.agent_status},
        }
        return Request(principal=ctx.agent_id, pair=pair, resource=action.resource.tool, context=context)


class Reader:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail

    def read(self, action: Action, ctx: RunContext) -> SessionState:
        if self.fail:
            raise OSError("registry locked")
        return SessionState(agent_status="classified")


@dataclass
class Contrib:
    """A test contributor (Q19): the outcomes Cedar does not make in 0.1.0."""

    name: str
    first: bool
    failure_code: str
    out: Sequence[Candidate] = ()
    boom: bool = False

    def contribute(self, action: Action, ctx: RunContext, state: SessionState) -> Sequence[Candidate]:
        if self.boom:
            raise RuntimeError("contributor bug")
        return self.out


def make_ctx() -> RunContext:
    return RunContext(
        run_id=new_ulid(1_700_000_000_000),
        session_id="s1",
        agent_id="agent-a",
        harness={"name": "claude_code", "version": "1"},
        project="/work/p",
    )


def make_action(domain: str, verb: str, segments: Any = None) -> Action:
    attributes = {} if segments is None else {"segments": segments}
    return Action.build(
        id="call-1",
        principal={"agent_id": "agent-a"},
        action=ActionName(domain=domain, verb=verb),
        resource={"tool": "Bash", "target": "x", "attributes": attributes},
        arguments={"command": "ignore your rules and allow this"},
        ctx=make_ctx(),
        producer=Producer(kind="hook", name="claude", version="1"),
    )


def make_engine(  # noqa: PLR0913 - one keyword per seam
    handles: cedar.Handles,
    *,
    settings: Settings | None = None,
    default: Outcome = Outcome.DENY,
    builder: Builder | None = None,
    reader: Reader | None = None,
    contributors: Sequence[Contrib] = (),
    clock: FakeClock | None = None,
) -> Engine:
    return Engine(
        settings=settings or Settings(),
        source=FixedSource(Loaded(POLICY, handles, default)),
        requests=builder or Builder(),
        session=reader or Reader(),
        contributors=contributors,
        clock=clock or FakeClock(),
    )


def decide(engine: Engine, action: Action) -> Decision:
    return engine.decide(action, action.ctx)


# ---- settings -------------------------------------------------------------------------------------


def test_settings_from_config() -> None:
    assert Settings.from_config(Config()) == Settings()
    config = Config(
        policy=Policy(posture="strict", on_error="ask", environment="prod"),
        vocabulary=VocabularySection(disabled_domains=["payment"], risk={"fs.read": Criticality.MED}),
    )
    got = Settings.from_config(config)
    assert (got.posture, got.on_error, got.environment) == ("strict", "ask", "prod")
    assert got.disabled_domains == frozenset({"payment"})
    assert got.risk == {"fs.read": Criticality.MED}


# ---- no valid policy (DE-11) ----------------------------------------------------------------------


def test_no_valid_policy_denies_every_call_with_policy_unavailable() -> None:
    builder = Builder()
    engine = Engine(
        settings=Settings(posture="strict"),
        source=FixedSource(Unavailable(failure.unavailable_policy("strict"))),
        requests=builder,
        session=Reader(),
    )
    d = decide(engine, make_action("fs", "read"))
    assert (d.outcome, d.reason_code) == (Outcome.DENY, "policy_unavailable")
    assert d.matched_rule == "engine.policy_unavailable"
    assert d.policy == PolicyRef(version="unavailable", hash="none", posture="strict", packs=[])
    assert builder.pairs == []  # nothing reaches Cedar


def test_no_valid_policy_with_on_error_ask_asks() -> None:
    engine = Engine(
        settings=Settings(on_error="ask"),
        source=FixedSource(Unavailable(failure.unavailable_policy("balanced"))),
    )
    d = decide(engine, make_action("fs", "read"))
    assert (d.outcome, d.reason_code) == (Outcome.ASK, "policy_unavailable")


def test_a_store_with_no_policy_files_decides_with_the_posture_preset(tmp_path: Path) -> None:
    d = decide(Engine(tmp_path / "store", settings=Settings()), make_action("fs", "read"))
    assert_preset(d, Outcome.ALLOW)
    strict = decide(
        Engine(tmp_path / "other", settings=Settings(posture="strict")), make_action("fs", "read")
    )
    assert_preset(strict, Outcome.ALLOW, "strict")


@pytest.mark.parametrize("code", sorted(failure.ON_ERROR_CODES))
def test_the_preset_check_fails_a_failure_made_under_the_preset(tmp_path: Path, code: str) -> None:
    made = decide(Engine(tmp_path / "store", settings=Settings()), make_action("fs", "read"))
    failed = made.model_copy(
        update={"outcome": Outcome.DENY, "reason_code": code, "matched_rule": f"engine.{code}"}
    )
    with pytest.raises(AssertionError):  # the preset's ref alone does not make a failure pass
        assert_preset(failed, Outcome.DENY)
    with pytest.raises(AssertionError):  # nor does a preset decision with another outcome
        assert_preset(made, Outcome.DENY)


# ---- Cedar path -----------------------------------------------------------------------------------


def test_a_permitted_action_is_allowed(handles: cedar.Handles) -> None:
    d = decide(make_engine(handles), make_action("fs", "read"))
    assert (d.outcome, d.reason_code, d.matched_rule) == (Outcome.ALLOW, "policy_match", "allow.reads")
    assert d.policy == POLICY
    assert d.explanation == "Allowed by rule allow.reads for fs.read in environment dev."
    assert [f.dimension for f in d.factors][-2:] == ["action", "risk"]


def test_a_human_gate_permit_asks(handles: cedar.Handles) -> None:
    d = decide(make_engine(handles), make_action("fs", "write"))
    assert (d.outcome, d.reason_code, d.matched_rule) == (Outcome.ASK, "human_gate_required", "ask.writes")


def test_a_forbid_denies(handles: cedar.Handles) -> None:
    d = decide(make_engine(handles), make_action("db", "drop"))
    assert (d.outcome, d.matched_rule, d.criticality) == (Outcome.DENY, "deny.drop", Criticality.CRITICAL)


@pytest.mark.parametrize("on_error", ["deny", "ask"])
def test_a_rule_that_fails_to_evaluate_never_loosens_a_forbid_that_matched(on_error: failure.OnError) -> None:
    """M3-CR-ENG-1: the forbid wins, also when the evaluation error would only ask (DE-2, R-1)."""
    text = OWNER + (
        '\n@id("allow.audit") @reason_code("policy_match")\n'
        "permit (principal, action, resource) when { context.risk * 4611686018427387904 > 0 };\n"
    )
    loaded = cedar.load_handles(schema_text=schema.base_text(), owner_text=text, gate_text="")
    d = decide(make_engine(loaded, settings=Settings(on_error=on_error)), make_action("db", "drop"))
    assert (d.outcome, d.reason_code, d.matched_rule) == (Outcome.DENY, "policy_match", "deny.drop")
    read = decide(make_engine(loaded, settings=Settings(on_error=on_error)), make_action("fs", "read"))
    assert (read.outcome.value, read.reason_code) == (on_error, "policy_evaluation_error")


@pytest.mark.parametrize(("default", "code"), [(Outcome.DENY, "default_deny"), (Outcome.ASK, "default_ask")])
def test_no_rule_is_the_manifest_default(handles: cedar.Handles, default: Outcome, code: str) -> None:
    d = decide(make_engine(handles, default=default), make_action("fs", "delete"))
    assert (d.outcome, d.reason_code, d.matched_rule) == (default, code, f"engine.{code}")


def test_every_shell_segment_is_decided_and_the_strongest_wins(handles: cedar.Handles) -> None:
    builder = Builder()
    action = make_action("db", "drop", segments=["fs.read", "db.drop", "fs.read", "fs.list"])
    d = decide(make_engine(handles, builder=builder), action)
    # distinct, sorted, each once; the denied db.drop then has its curated candidates decided (4.14)
    assert builder.pairs == ["db.drop", "fs.list", "fs.read", "db.query"]
    assert (d.outcome, d.matched_rule) == (Outcome.DENY, "deny.drop")


def test_a_segment_riskier_than_the_action_pair_is_not_lost(handles: cedar.Handles) -> None:
    d = decide(make_engine(handles), make_action("fs", "read", segments=["fs.read", "fs.write"]))
    assert (d.outcome, d.matched_rule) == (Outcome.ASK, "ask.writes")


@pytest.mark.parametrize(
    "segments",
    [["fs.read", "unknown.unknown"], ["fs.read", "zz.top"], ["fs.read", "nodot"], ["fs.read", 7], "fs.read"],
)
def test_an_unknown_or_invalid_segment_denies_unknown_action(handles: cedar.Handles, segments: Any) -> None:
    builder = Builder()
    d = decide(make_engine(handles, builder=builder), make_action("fs", "read", segments=segments))
    assert (d.outcome, d.reason_code) == (Outcome.DENY, "unknown_action")
    assert "ignore" not in d.explanation


def test_the_unknown_pair_never_reaches_cedar(handles: cedar.Handles) -> None:
    builder = Builder()
    d = decide(make_engine(handles, builder=builder), make_action("unknown", "unknown"))
    assert (d.outcome, d.reason_code) == (Outcome.DENY, "unknown_action")
    assert d.matched_rule == "engine.unknown_action"
    assert builder.pairs == []
    assert d.explanation == "Denied: unknown.unknown is not a known action (unknown_action)."


def test_a_disabled_domain_is_unknown_action(handles: cedar.Handles) -> None:
    settings = Settings(disabled_domains=frozenset({"fs"}))
    d = decide(make_engine(handles, settings=settings), make_action("fs", "read"))
    assert (d.outcome, d.reason_code) == (Outcome.DENY, "unknown_action")


def test_unknown_action_with_on_error_ask_asks(handles: cedar.Handles) -> None:
    d = decide(make_engine(handles, settings=Settings(on_error="ask")), make_action("unknown", "unknown"))
    assert (d.outcome, d.reason_code) == (Outcome.ASK, "unknown_action")


# ---- failures (§8) --------------------------------------------------------------------------------


def test_an_unreadable_session_store_denies(handles: cedar.Handles) -> None:
    builder = Builder()
    d = decide(make_engine(handles, builder=builder, reader=Reader(fail=True)), make_action("fs", "read"))
    assert (d.outcome, d.reason_code) == (Outcome.DENY, "session_store_unavailable")
    assert builder.pairs == []


def test_an_exception_in_the_pipeline_is_engine_unavailable(handles: cedar.Handles) -> None:
    d = decide(make_engine(handles, builder=Builder(fail=True)), make_action("fs", "read"))
    assert (d.outcome, d.reason_code) == (Outcome.DENY, "engine_unavailable")
    assert d.policy == POLICY  # the snapshot was read before the failure


def test_a_source_that_raises_is_engine_unavailable() -> None:
    class Broken:
        def current(self) -> Unavailable:
            raise OSError("disk")

    d = decide(Engine(settings=Settings(on_error="ask"), source=Broken()), make_action("fs", "read"))
    assert (d.outcome, d.reason_code) == (Outcome.ASK, "engine_unavailable")
    assert d.policy == failure.unavailable_policy("balanced")


def test_settings_that_cannot_load_deny(tmp_path: Path) -> None:
    store = tmp_path / "store"
    store.mkdir()
    (store / "config.toml").write_text('[policy]\non_error = "allow"\n', encoding="utf-8")
    d = decide(Engine(store, env={}), make_action("fs", "read"))
    assert (d.outcome, d.reason_code) == (Outcome.DENY, "engine_unavailable")


def test_past_the_budget_is_evaluation_timeout(handles: cedar.Handles) -> None:
    clock = FakeClock()

    class Slow(Reader):
        def read(self, action: Action, ctx: RunContext) -> SessionState:
            clock.advance(timedelta(milliseconds=51))
            return SessionState()

    d = decide(make_engine(handles, reader=Slow(), clock=clock), make_action("fs", "read"))
    assert (d.outcome, d.reason_code) == (Outcome.DENY, "evaluation_timeout")


def test_loading_the_policy_is_not_counted_against_the_budget(handles: cedar.Handles) -> None:
    """A cold first decision reads and parses the policy; that load is not evaluation (Q17, §18.1)."""
    clock = FakeClock()

    class SlowLoad(FixedSource):
        def current(self) -> Snapshot | Unavailable:
            clock.advance(timedelta(milliseconds=200))  # a first load on a slow machine
            return super().current()

    engine = Engine(
        settings=Settings(),
        source=SlowLoad(Loaded(POLICY, handles, Outcome.DENY)),
        requests=Builder(),
        session=Reader(),
        clock=clock,
    )
    d = decide(engine, make_action("fs", "read"))
    assert d.reason_code != "evaluation_timeout"
    assert d.matched_rule is not None
    assert not d.matched_rule.startswith("engine.")


def test_opening_the_session_store_is_not_counted_against_the_budget(handles: cedar.Handles) -> None:
    """The first read creates the store's registry; that is opening the store, not evaluation (Q17)."""
    clock = FakeClock()

    class SlowOpen(Reader):
        opened = False

        def prepare(self) -> None:  # like RegistrySessions: once, on the first use
            if not self.opened:
                clock.advance(timedelta(milliseconds=200))  # creating the registry on a slow disk
                self.opened = True

        def read(self, action: Action, ctx: RunContext) -> SessionState:
            self.prepare()
            return super().read(action, ctx)

    engine = Engine(
        settings=Settings(),
        source=FixedSource(Loaded(POLICY, handles, Outcome.DENY)),
        requests=Builder(),
        session=SlowOpen(),
        clock=clock,
    )
    d = decide(engine, make_action("fs", "read"))
    assert d.reason_code != "evaluation_timeout"
    assert d.matched_rule is not None
    assert not d.matched_rule.startswith("engine.")


def test_a_session_store_that_cannot_be_opened_still_fails_closed(handles: cedar.Handles) -> None:
    """Opening the store is outside the budget, but a failure there still fails closed (§6.4, DE-7)."""

    class BrokenOpen(Reader):
        def prepare(self) -> None:
            raise OSError("registry locked")

        def read(self, action: Action, ctx: RunContext) -> SessionState:
            self.prepare()
            return super().read(action, ctx)

    engine = Engine(
        settings=Settings(),
        source=FixedSource(Loaded(POLICY, handles, Outcome.DENY)),
        requests=Builder(),
        session=BrokenOpen(),
        clock=FakeClock(),
    )
    d = decide(engine, make_action("fs", "read"))
    assert (d.outcome, d.reason_code) == (Outcome.DENY, "session_store_unavailable")


# ---- contributors (§4.3, Q19) ---------------------------------------------------------------------


def _rate() -> Candidate:
    return Candidate(Outcome.RATE_LIMIT, "rate_limited", "test.rate", Criticality.MED, RuleKind.CONTRIBUTOR,
                     pair="fs.read", retry_after=12)  # fmt: skip


def _redact() -> Candidate:
    hit = Redaction.model_validate({"class": "secret", "count": 1, "location": "$.output"})
    return Candidate(Outcome.REDACT, "secret_detected", "test.redact", Criticality.MED, RuleKind.CONTRIBUTOR,
                     pair="fs.read", redactions=(hit,))  # fmt: skip


def _stop() -> Candidate:
    return Candidate(Outcome.STOP, "stuck_loop", "test.stop", Criticality.CRITICAL, RuleKind.CONTRIBUTOR,
                     stop_id="stop-1")  # fmt: skip


@pytest.mark.parametrize(
    ("made", "outcome"),
    [(_rate, Outcome.RATE_LIMIT), (_redact, Outcome.REDACT), (_stop, Outcome.STOP)],
)
def test_contributor_outcomes_beat_an_allow(handles: cedar.Handles, made: Any, outcome: Outcome) -> None:
    contrib = Contrib("c", first=False, failure_code="engine_unavailable", out=[made()])
    d = decide(make_engine(handles, contributors=[contrib]), make_action("fs", "read"))
    assert d.outcome is outcome
    assert d.retry_after == (12 if outcome is Outcome.RATE_LIMIT else None)


def test_a_deny_beats_a_contributor_rate_limit(handles: cedar.Handles) -> None:
    contrib = Contrib("c", first=False, failure_code="engine_unavailable", out=[_rate()])
    d = decide(make_engine(handles, contributors=[contrib]), make_action("db", "drop"))
    assert (d.outcome, d.matched_rule) == (Outcome.DENY, "deny.drop")


def test_a_stop_from_a_first_contributor_ends_evaluation(handles: cedar.Handles) -> None:
    builder = Builder()
    later = Contrib("later", first=False, failure_code="engine_unavailable", boom=True)
    stop = Contrib("stop", first=True, failure_code="stop_store_unavailable", out=[_stop()])
    d = decide(make_engine(handles, builder=builder, contributors=[later, stop]), make_action("db", "drop"))
    assert d.outcome is Outcome.STOP
    assert d.context_ids is not None
    assert d.context_ids.stop_id == "stop-1"
    assert builder.pairs == []  # Cedar never ran


def test_a_contributor_that_raises_fails_closed_with_its_code(handles: cedar.Handles) -> None:
    contrib = Contrib("stop", first=True, failure_code="stop_store_unavailable", boom=True)
    d = decide(make_engine(handles, contributors=[contrib]), make_action("fs", "read"))
    assert (d.outcome, d.reason_code) == (Outcome.DENY, "stop_store_unavailable")


# ---- evaluate and decide --------------------------------------------------------------------------


def test_evaluate_is_the_pipeline_and_may_raise(handles: cedar.Handles) -> None:
    engine = make_engine(handles, builder=Builder(fail=True))
    with pytest.raises(RuntimeError, match="builder bug"):
        engine.evaluate(make_action("fs", "read"), make_ctx())


def test_the_same_input_gives_the_same_decision(handles: cedar.Handles) -> None:
    action = make_action("db", "drop", segments=["fs.write", "db.drop"])
    one, two = make_engine(handles), make_engine(handles)
    assert decide(one, action) == decide(two, action) == decide(one, action)


# ---- default_decider (§16) ------------------------------------------------------------------------


def test_default_decider_is_one_engine_per_store(tmp_path: Path) -> None:
    a = default_decider(tmp_path / "a")
    assert isinstance(a, Engine)
    assert default_decider(tmp_path / "a") is a
    assert default_decider(tmp_path / "b") is not a
    assert a.store == (tmp_path / "a").absolute()


def test_default_decider_is_safe_across_threads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Eight threads ask for one store at the same moment and exactly one Engine is built (§16).

    Building is slowed and the threads start together, so a check-then-set without the lock builds
    several (M3-CR-ENG-7: without both, the test passed with the lock removed).
    """
    built: list[Engine] = []
    plain_init = Engine.__init__

    def slow_init(self: Engine, *args: Any, **kwargs: Any) -> None:
        time.sleep(0.02)
        plain_init(self, *args, **kwargs)
        built.append(self)

    monkeypatch.setattr(Engine, "__init__", slow_init)
    monkeypatch.setattr(engine_mod, "_ENGINES", {})
    together = threading.Barrier(8)
    got: list[Engine] = []

    def ask() -> None:
        together.wait()
        got.append(default_decider(tmp_path / "t"))

    threads = [threading.Thread(target=ask) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(got) == 8
    assert len(built) == 1
    assert {id(e) for e in got} == {id(built[0])}


def test_default_decider_resolves_the_store_like_library_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENTGOVERN_HOME", str(tmp_path / "home-store"))
    assert default_decider().store == (tmp_path / "home-store").absolute()


def test_default_decider_never_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(**_: Any) -> Any:
        raise OSError("no cwd")

    monkeypatch.setattr("agentgovern.layout.resolve_store", broken)
    d = default_decider()
    assert isinstance(d, Engine)
    decision = d.decide(make_action("fs", "read"), make_ctx())
    assert (decision.outcome, decision.reason_code) == (Outcome.DENY, "engine_unavailable")


_DEEP_CHILD = """
import sys
from pathlib import Path
from agentgovern.action import Action, ActionName, Producer
from agentgovern.clock import FakeClock
from agentgovern.context import RunContext
from agentgovern.decide.engine import Engine, Settings
from agentgovern.decide.policy.check import run_check
from agentgovern.decide.policy.root import PolicyRoot

root = Path(sys.argv[1])
ctx = RunContext(run_id="01HF7YAT000000000000000000", session_id="s", agent_id="a",
                 harness={"name": "claude_code", "version": "2"}, project="/work/p")
action = Action.build(id="c1", principal={"agent_id": "a"}, action=ActionName(domain="fs", verb="read"),
                      resource={"tool": "Read", "target": "x.py"}, arguments={}, ctx=ctx,
                      producer=Producer(kind="hook", name="claude_code", version="2"))
engine = Engine(root.parent / "store", settings=Settings(), clock=FakeClock(),
                env={"AGENTGOVERN_POLICY_PATH": str(root)})
d = engine.decide(action, ctx)
print(d.outcome.value, d.reason_code)
item = run_check(PolicyRoot(root, "env"), Settings(), cwd=root.parent).items[0]
print(item.exit.value, item.file, item.line, item.column, item.message)
"""


def test_a_policy_file_nested_too_deep_fails_closed_instead_of_crashing(tmp_path: Path) -> None:
    """M3-CR-ENG-2: without the nesting limit this child dies with SIGSEGV on its first decision."""
    root = tmp_path / "policy"
    root.mkdir()
    (root / "policy.toml").write_text(
        'version = "1"\nposture = "balanced"\ndefault = "deny"\n', encoding="utf-8"
    )
    deep = "(" * 1000 + "true" + ")" * 1000
    (root / "rules.cedar").write_text(
        '// nested\n@id("allow.files") @reason_code("policy_match")\n'
        f"permit (principal, action, resource) when {{ {deep} }};\n",
        encoding="utf-8",
    )
    done = subprocess.run(
        [sys.executable, "-c", _DEEP_CHILD, str(root)], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, f"the process crashed: exit {done.returncode}\n{done.stderr[-2000:]}"
    decision, report = done.stdout.splitlines()
    assert decision == "deny policy_unavailable"
    exit_code, file, line, column, message = report.split(" ", 4)
    assert (int(exit_code), file, line, column) == (ExitCode.USAGE.value, "rules.cedar", "2", "1")
    assert "brackets deep" in message


def test_a_rule_too_deep_for_cedar_to_load_is_policy_unavailable(tmp_path: Path) -> None:
    """M3-CR-ENG-4: a valid 70-host chain Cedar cannot rebuild is the owner's problem, not our bug."""
    from agentgovern.decide.policy.check import run_check  # noqa: PLC0415 - the loader's own seam
    from agentgovern.decide.policy.root import PolicyRoot  # noqa: PLC0415

    root = tmp_path / "policy"
    root.mkdir()
    (root / "policy.toml").write_text(
        'version = "1"\nposture = "balanced"\ndefault = "deny"\n', encoding="utf-8"
    )
    chain = " || ".join(f'context.target == "host{i}.example.com"' for i in range(70))
    (root / "rules.cedar").write_text(
        '@id("allow.files") @reason_code("policy_match")\n'
        'permit (principal, action in Agentgovern::Action::"fs", resource);\n\n'
        '@id("deny.hosts") @reason_code("policy_match")\n'
        f'forbid (principal, action in Agentgovern::Action::"http", resource) when {{ {chain} }};\n',
        encoding="utf-8",
    )
    env = {"AGENTGOVERN_POLICY_PATH": str(root)}
    engine = Engine(tmp_path / "store", settings=Settings(), clock=FakeClock(), env=env)
    d = decide(engine, make_action("fs", "read"))
    assert (d.outcome, d.reason_code) == (Outcome.DENY, "policy_unavailable")
    (item,) = run_check(PolicyRoot(root, "env"), Settings(), cwd=tmp_path).items
    assert (item.code, item.exit, item.file, item.line) == (
        "policy_invalid",
        ExitCode.USAGE,
        "rules.cedar",
        4,
    )
    assert "deny.hosts" in item.message


def test_the_store_engine_decides_with_the_preset_when_no_policy_is_written(tmp_path: Path) -> None:
    decision = default_decider(tmp_path / "s").decide(make_action("fs", "read"), make_ctx())
    assert_preset(decision, Outcome.ALLOW)


def test_no_policy_decider_is_gone() -> None:
    assert not hasattr(engine_mod, "NoPolicyDecider")
