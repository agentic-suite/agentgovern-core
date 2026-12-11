"""2.16 Conformance runner (IN-82, design/intake.md §18).

The runner is shared by every adapter. Real adapters (Claude Code 2.5, LangGraph 2.12) add themselves to
``PASSING`` in their own items; here a well-behaved sample passes and a deliberately broken one fails.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from agentgovern.action import Action
from agentgovern.context import HarnessName, RunContext
from agentgovern.decision import Decision
from agentgovern.intake.claude_code.adapter import ADAPTER
from agentgovern.intake.contract import Inbound, Lifecycle, ToolCall, Unknown
from agentgovern.intake.langgraph.adapter import LangGraphAdapter
from agentgovern.intake.registry import load_adapters, validate_adapter
from agentgovern.record.ledger.dedup import Intake, IntakeResult
from agentgovern.testing.conformance import CorpusError, fail_closed, fault_inputs, load_corpus, run
from agentgovern.testing.conformance.runner import Finding, Report
from tests.approve.stage_harness import StageHarness
from tests.fixtures.adapters.broken.adapter import BrokenAdapter
from tests.fixtures.adapters.good.adapter import GoodAdapter
from tests.fixtures.langgraph.decode import decode as decode_langgraph
from tests.intake.sample_adapters import SampleFramework, make_manifest

pytestmark = pytest.mark.req("IN-82")

CORPUS = Path(__file__).resolve().parent.parent / "fixtures" / "adapters" / "corpus"
LANGGRAPH_CORPUS = Path(__file__).resolve().parent.parent / "fixtures" / "langgraph" / "corpus"
#: The golden harness corpus (2.17): ``<harness>/<harness-version>/``, one directory per version.
HARNESS_CORPUS = Path(__file__).resolve().parent.parent / "fixtures" / "harness"
#: Adapters that must pass on their corpus. A real adapter adds a row in the item that builds it.
PASSING: list[tuple[Any, Path]] = [
    (GoodAdapter(), CORPUS),
    (LangGraphAdapter(), LANGGRAPH_CORPUS),
    *((ADAPTER, version) for version in sorted((HARNESS_CORPUS / "claude_code").iterdir())),
]
#: A framework adapter receives objects, so its row needs a function from corpus bytes to its input.
DECODERS: dict[str, Callable[[bytes], object]] = {"langgraph": decode_langgraph}


def checks(report: Report) -> set[int]:
    return {f.check for f in report.findings}


@contextmanager
def harness_for(adapter: Any, work: Path) -> Iterator[StageHarness | None]:
    """The real approval stage for an adapter that declares an ``approve:`` capability, else nothing."""
    if not any(c.startswith("approve:") for c in adapter.manifest.capabilities):
        yield None
        return
    stage = StageHarness(work / "approve-store")
    try:
        yield stage
    finally:
        stage.close()


@pytest.fixture
def corpus(tmp_path: Path) -> Path:
    """A private copy of the sample corpus that a test may change."""
    dest = tmp_path / "corpus"
    shutil.copytree(CORPUS, dest)
    return dest


def edit(corpus: Path, case: str, **changes: Any) -> None:
    path = corpus / f"{case}.expected.json"
    doc = json.loads(path.read_text())
    doc.update(changes)
    path.write_text(json.dumps(doc))


@pytest.mark.parametrize(
    ("adapter", "corpus_dir"),
    PASSING,
    ids=[f"{a.manifest.name}:{c.name}" for a, c in PASSING],
)
def test_conforming_adapters_pass(adapter: Any, corpus_dir: Path, tmp_path: Path) -> None:
    with harness_for(adapter, tmp_path) as stage:
        report = run(adapter, corpus_dir, tmp_path, decode=DECODERS.get(adapter.manifest.name), approve=stage)
    assert report.passed, report.render()
    assert report.cases == len(load_corpus(corpus_dir))
    wants_approve = any(c.startswith("approve:") for c in adapter.manifest.capabilities)
    assert ("approve" in report.stages) is wants_approve  # IN-81: only a run that asked about approve says so


def test_broken_sample_fails_on_faults_and_g31(tmp_path: Path) -> None:
    report = run(BrokenAdapter(), CORPUS, tmp_path)
    assert not report.passed
    assert {5, 6} <= checks(report)
    assert "sample_broken: 4 cases" in report.render()
    assert "check 6 [PostToolUse]" in report.render()


def test_broken_sample_allows_malformed_input(tmp_path: Path) -> None:
    ctx = RunContext(
        run_id="01ARZ3NDEKTSV4RRFFQ69G5FAV",
        session_id="s",
        agent_id="a",
        harness={"name": "raw"},
        project="/p",
    )
    assert fail_closed(GoodAdapter(), b"{nope", ctx).outcome == "deny"
    assert fail_closed(BrokenAdapter(), b"{nope", ctx).outcome == "accepted"


def test_fault_matrix_covers_the_listed_faults() -> None:
    names = [n for n, _ in fault_inputs(load_corpus(CORPUS))]
    assert {"malformed-json", "empty", "not-an-object", "missing-fields", "oversize"} <= set(names)
    assert "wrong-types:PreToolUse/bash-ls" in names
    assert "unknown-event:PreToolUse/bash-ls" in names
    assert max(len(raw) for _, raw in fault_inputs(load_corpus(CORPUS))) > 1024 * 1024


def test_fault_inputs_skip_unreadable_tool_cases(tmp_path: Path) -> None:
    case = tmp_path / "E"
    case.mkdir()
    (case / "a.input.json").write_bytes(b"not json")
    (case / "a.expected.json").write_text('{"inbound": "tool_call"}')
    (case / "b.input.json").write_bytes(b"[1]")
    (case / "b.expected.json").write_text('{"inbound": "tool_call"}')
    assert [n for n, _ in fault_inputs(load_corpus(tmp_path))] == [
        "malformed-json",
        "empty",
        "not-an-object",
        "missing-fields",
        "oversize",
    ]


def test_injected_adapter_failure_is_deny_plus_one_hook_error(tmp_path: Path) -> None:
    class Raises(GoodAdapter):
        def classify(self, raw: bytes, ctx: RunContext) -> Inbound:
            raise RuntimeError("boom")

    ctx = RunContext(
        run_id="01ARZ3NDEKTSV4RRFFQ69G5FAV",
        session_id="s",
        agent_id="a",
        harness={"name": "raw"},
        project="/p",
    )
    result = fail_closed(Raises(), b"{}", ctx)
    assert (result.outcome, result.hook_errors, result.reason) == ("deny", 1, "intake_adapter_failed")
    assert run(Raises(), CORPUS, tmp_path).findings  # it also fails every replay


# ---- check 1 ------------------------------------------------------------------------------------


def test_invalid_adapter_fails_check_1(tmp_path: Path) -> None:
    report = run(object(), CORPUS, tmp_path)
    assert checks(report) == {1}
    assert report.cases == 0


# ---- corpus errors ------------------------------------------------------------------------------


def test_empty_corpus_fails(tmp_path: Path) -> None:
    report = run(GoodAdapter(), tmp_path, tmp_path)
    assert checks(report) == {2}
    assert "no cases" in report.findings[0].message


@pytest.mark.parametrize(
    ("write", "message"),
    [
        (None, "no .expected.json"),
        ("{bad", "not JSON"),
        ('{"inbound": "nope"}', "needs 'inbound'"),
        ("[]", "needs 'inbound'"),
    ],
)
def test_corpus_errors_fail_the_run(tmp_path: Path, write: str | None, message: str) -> None:
    case = tmp_path / "E"
    case.mkdir()
    (case / "x.input.json").write_text("{}")
    if write is not None:
        (case / "x.expected.json").write_text(write)
    with pytest.raises(CorpusError, match=message):
        load_corpus(tmp_path)
    assert not run(GoodAdapter(), tmp_path, tmp_path / "w").passed


# ---- check 2 ------------------------------------------------------------------------------------


def test_wrong_inbound_kind_fails(corpus: Path, tmp_path: Path) -> None:
    edit(corpus, "SessionEnd/completed", inbound="tool_call")
    assert checks(run(GoodAdapter(), corpus, tmp_path)) == {2}


def test_action_and_record_differences_fail(corpus: Path, tmp_path: Path) -> None:
    edit(corpus, "PreToolUse/bash-ls", action={"id": "other"}, record={"surface": "Nope"})
    messages = [f.message for f in run(GoodAdapter(), corpus, tmp_path).findings]
    assert any("action differs" in m for m in messages)
    assert any("record differs" in m for m in messages)


def test_answer_difference_fails(corpus: Path, tmp_path: Path) -> None:
    edit(corpus, "PreToolUse/bash-ls", answer={"deny": {"stdout": "", "exit_code": 0}})
    assert any("answer(deny) differs" in f.message for f in run(GoodAdapter(), corpus, tmp_path).findings)


class Raising(GoodAdapter):
    def __init__(self, **what: bool) -> None:
        self.what = what

    def classify(self, raw: bytes, ctx: RunContext) -> Inbound:
        if self.what.get("classify") and b"SessionEnd" in raw:
            raise RuntimeError("x")
        return super().classify(raw, ctx)

    def to_action(self, raw: bytes, ctx: RunContext) -> Action:
        if self.what.get("to_action"):
            raise RuntimeError("x")
        return super().to_action(raw, ctx)

    def answer(self, decision: Decision, surface: str) -> Any:
        if self.what.get("answer"):
            raise RuntimeError("x")
        return super().answer(decision, surface)


def test_classify_raising_on_a_case_fails(tmp_path: Path) -> None:
    findings = run(Raising(classify=True), CORPUS, tmp_path).findings
    assert any("classify raised RuntimeError" in f.message for f in findings)


def test_to_action_raising_fails(tmp_path: Path) -> None:
    findings = run(Raising(to_action=True), CORPUS, tmp_path).findings
    assert any("to_action raised" in f.message for f in findings)


def test_answer_raising_fails_checks_2_and_6(tmp_path: Path) -> None:
    report = run(Raising(answer=True), CORPUS, tmp_path)
    assert {2, 6} <= checks(report)


def test_to_action_that_differs_from_classify_fails(tmp_path: Path) -> None:
    class Differs(GoodAdapter):
        def to_action(self, raw: bytes, ctx: RunContext) -> Action:
            return super().to_action(raw, ctx.model_copy(update={"agent_id": "other"}))

    assert any("different actions" in f.message for f in run(Differs(), CORPUS, tmp_path).findings)


def _claude_corpus(tmp_path: Path) -> Path:
    dest = tmp_path / "claude-corpus"
    shutil.copytree(next(iter(sorted((HARNESS_CORPUS / "claude_code").iterdir()))), dest)
    return dest


def _set_producer(corpus: Path, **changes: str) -> None:
    for path in corpus.glob("*/*.expected.json"):
        doc = json.loads(path.read_text())
        if "action" in doc:
            doc["action"]["producer"].update(changes)
            path.write_text(json.dumps(doc))


def test_the_producer_version_is_not_compared(tmp_path: Path) -> None:
    corpus = _claude_corpus(tmp_path)
    _set_producer(corpus, version="9.9.9-pinned-in-the-corpus")
    with harness_for(ADAPTER, tmp_path) as stage:  # the manifest declares approve, so check 7 needs a stage
        report = run(ADAPTER, corpus, tmp_path / "w", approve=stage)
    assert report.passed, report.render()


def test_the_rest_of_the_producer_is_still_compared(tmp_path: Path) -> None:
    corpus = _claude_corpus(tmp_path)
    _set_producer(corpus, name="someone-else")
    assert any("action differs" in f.message for f in run(ADAPTER, corpus, tmp_path / "w").findings)


# ---- check 3 ------------------------------------------------------------------------------------


def test_gap_not_in_manifest_fails(corpus: Path, tmp_path: Path) -> None:
    edit(corpus, "PostToolBatch/batch", gap="event:Other")
    assert any("not in the manifest" in f.message for f in run(GoodAdapter(), corpus, tmp_path).findings)


def test_silently_ignored_gap_fails(tmp_path: Path) -> None:
    class Quiet(GoodAdapter):
        def classify(self, raw: bytes, ctx: RunContext) -> Inbound:
            if b"PostToolBatch" in raw:
                return Unknown(reason="ignored")
            return super().classify(raw, ctx)

    assert any("was not named" in f.message for f in run(Quiet(), CORPUS, tmp_path).findings)


def test_gap_without_a_corpus_case_fails(corpus: Path, tmp_path: Path) -> None:
    shutil.rmtree(corpus / "PostToolBatch")
    assert any("no corpus case" in f.message for f in run(GoodAdapter(), corpus, tmp_path).findings)


def test_a_gap_on_a_case_that_is_not_unknown_does_not_count_as_tested(corpus: Path, tmp_path: Path) -> None:
    shutil.rmtree(corpus / "PostToolBatch")
    edit(corpus, "SessionEnd/completed", gap="event:PostToolBatch")  # inbound stays "lifecycle"
    findings = run(GoodAdapter(), corpus, tmp_path).findings
    assert any(f.check == 3 and "no corpus case" in f.message for f in findings)


def test_a_gap_that_is_not_an_event_needs_no_corpus_case(tmp_path: Path) -> None:
    class Gappy(GoodAdapter):
        manifest = GoodAdapter.manifest.model_copy(
            update={
                "known_gaps": GoodAdapter.manifest.known_gaps
                | {"approve:not-built", "session_end:errored", "surface:elsewhere"}
            }
        )

    report = run(Gappy(), CORPUS, tmp_path)
    assert report.passed, report.render()


def test_a_captured_corpus_needs_no_gap_cases(corpus: Path, tmp_path: Path) -> None:
    """A capture holds what one session sent (#244); gap cases are proved by the reference corpus."""
    shutil.rmtree(corpus / "PostToolBatch")
    (corpus / "meta.json").write_text('{"source": "captured"}')
    report = run(GoodAdapter(), corpus, tmp_path)
    assert report.passed, report.render()
    (corpus / "meta.json").write_text('{"source": "synthetic-from-hooks-reference"}')
    assert any(f.check == 3 for f in run(GoodAdapter(), corpus, tmp_path / "w").findings)


def test_unknown_case_without_gap_is_allowed(corpus: Path, tmp_path: Path) -> None:
    case = corpus / "Nope"
    case.mkdir()
    (case / "x.input.json").write_text('{"event": "Nope"}')
    (case / "x.expected.json").write_text('{"inbound": "unknown"}')
    assert run(GoodAdapter(), corpus, tmp_path).passed


# ---- check 4 ------------------------------------------------------------------------------------


def test_a_replay_that_appends_twice_fails(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    counter = iter(range(100))

    def append(self: Intake, *_a: Any, **_k: Any) -> IntakeResult:
        return IntakeResult(next(counter), "h", False)

    monkeypatch.setattr(Intake, "append", append)
    assert 4 in checks(run(GoodAdapter(), CORPUS, tmp_path))


def test_two_cases_with_the_same_record_are_two_frames(corpus: Path, tmp_path: Path) -> None:
    """Scrubbing gives different events of one capture the same record (#244). Each case is replayed
    at its own time, so a second case is not taken for the first one delivered again."""
    for part in ("input", "expected"):
        src = corpus / "SessionEnd" / f"completed.{part}.json"
        shutil.copy(src, src.with_name(f"completed-again.{part}.json"))
    report = run(GoodAdapter(), corpus, tmp_path)
    assert report.passed, report.render()


# ---- check 6 ------------------------------------------------------------------------------------


def test_corpus_record_claiming_hook_on_record_only_event_fails(corpus: Path, tmp_path: Path) -> None:
    edit(
        corpus,
        "PostToolUse/bash-ls",
        record={"surface": "PostToolUse", "span_id": "tu_pre_1", "enforced_by": "hook"},
    )
    report = run(GoodAdapter(), corpus, tmp_path)
    assert checks(report) == {6}
    assert "enforced_by hook" in report.findings[0].message


# ---- framework adapters -------------------------------------------------------------------------


class Framework(SampleFramework):
    manifest = make_manifest(
        name="sample_framework",
        kind="framework",
        harness=HarnessName.RAW,
        capabilities=frozenset({"guard:tool_call"}),
    )

    def to_action(self, call: object, ctx: RunContext) -> Action:
        assert isinstance(call, dict)
        return GoodAdapter().to_action(json.dumps(call).encode(), ctx)


def decode(raw: bytes) -> object:
    return json.loads(raw)


def test_framework_adapter_needs_decode(tmp_path: Path) -> None:
    assert any("decode" in f.message for f in run(Framework(), CORPUS, tmp_path).findings)


def test_framework_adapter_replays_with_decode(corpus: Path, tmp_path: Path) -> None:
    shutil.rmtree(corpus / "SessionEnd")
    shutil.rmtree(corpus / "PostToolBatch")
    shutil.rmtree(corpus / "PostToolUse")
    report = run(Framework(), corpus, tmp_path, decode=decode)
    assert report.passed, report.render()


def test_framework_adapter_failures(corpus: Path, tmp_path: Path) -> None:
    class Lax(Framework):
        def to_action(self, call: object, ctx: RunContext) -> Action:
            if isinstance(call, dict) and call.get("event") == "SessionEnd":
                raise ValueError("x")
            return super().to_action(call, ctx).model_copy()

    edit(corpus, "PreToolUse/bash-ls", action={"id": "other"})
    messages = [f.message for f in run(Lax(), corpus, tmp_path, decode=decode).findings]
    assert any("action differs" in m for m in messages)
    assert any("to_action raised" in m for m in messages)


def test_framework_fault_input_that_makes_an_action_fails(tmp_path: Path) -> None:
    class Accepts(Framework):
        def to_action(self, call: object, ctx: RunContext) -> Action:
            return GoodAdapter().to_action(
                b'{"event":"PreToolUse","tool_use_id":"t","tool":"x","command":"y"}', ctx
            )

    report = run(Accepts(), CORPUS, tmp_path, decode=decode)
    assert 5 in checks(report)


def test_finding_and_report_render() -> None:
    report = Report("a", cases=2, findings=[Finding(3, "c", "m")])
    assert str(report.findings[0]) == "check 3 [c]: m"
    assert report.render() == "a: 2 cases, 1 findings\n  check 3 [c]: m"


def test_lifecycle_and_toolcall_are_replayed(tmp_path: Path) -> None:
    kinds = {type(GoodAdapter().classify(c.raw, _ctx())) for c in load_corpus(CORPUS)}
    assert kinds == {ToolCall, Lifecycle, Unknown}


def _ctx() -> RunContext:
    return RunContext(
        run_id="01ARZ3NDEKTSV4RRFFQ69G5FAV",
        session_id="s",
        agent_id="a",
        harness={"name": "raw"},
        project="/p",
    )


def test_write_result_uses_the_compatibility_table_shape(tmp_path: Path) -> None:
    good = run(GoodAdapter(), CORPUS, tmp_path / "w1").write_result(tmp_path)
    bad = run(BrokenAdapter(), CORPUS, tmp_path / "w2").write_result(tmp_path)
    assert good == tmp_path / "tests" / "results" / "conformance" / "sample_good.json"
    assert json.loads(good.read_text()) == {"passed": True, "stages": ["guard", "record"]}
    assert json.loads(bad.read_text()) == {"passed": False, "stages": []}  # nothing a failing run covers


# ---- committed results ---------------------------------------------------------------------------

ROOT = Path(__file__).resolve().parent.parent.parent
RESULTS = ROOT / "tests" / "results" / "conformance"


def test_committed_results_match_a_fresh_run(tmp_path: Path) -> None:
    """``tests/results/conformance/<adapter>.json`` feeds the compatibility table (``fixture-verified``).
    Nothing writes it automatically, so a committed ``passed`` could outlive the adapter that earned it.
    Every registered adapter has a result, every result has a registered adapter, and each is what a
    fresh run over all of that adapter's corpora gives. To refresh one: ``Report.write_result(ROOT)``."""
    registered = set(load_adapters().names())
    fresh: dict[str, dict[str, Any]] = {}
    for index, (adapter, corpus_dir) in enumerate(PASSING):
        name = adapter.manifest.name
        if name not in registered:
            continue  # the sample adapters are test fixtures, not shipped adapters
        with harness_for(adapter, tmp_path / str(index)) as stage:
            report = run(adapter, corpus_dir, tmp_path / str(index), decode=DECODERS.get(name), approve=stage)
        # across an adapter's corpora a stage is covered only when every corpus covered it
        before = fresh.get(name, {"passed": True, "stages": set(report.stages)})
        fresh[name] = {
            "passed": before["passed"] and report.passed,
            "stages": before["stages"] & set(report.stages),
        }
    committed = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in RESULTS.glob("*.json")}
    assert committed == {
        name: {"passed": got["passed"], "stages": sorted(got["stages"]) if got["passed"] else []}
        for name, got in fresh.items()
    }
    assert set(fresh) == registered, "a registered adapter has no corpus in PASSING"


def test_running_twice_in_one_work_dir_gives_the_same_report(tmp_path: Path) -> None:
    first = run(GoodAdapter(), CORPUS, tmp_path)
    second = run(GoodAdapter(), CORPUS, tmp_path)
    assert first.passed, first.render()
    assert second.passed, second.render()


# ---- check 7: approve (6.24, IN-81, G18) -------------------------------------------------------


class Approving(GoodAdapter):
    manifest = GoodAdapter.manifest.model_copy(
        update={"capabilities": GoodAdapter.manifest.capabilities | {"approve:retry"}}
    )


class AlwaysAllows(StageHarness):
    """A stage that lets any request through: the runner must see it."""

    def use(self, action: Any, request_id: str) -> Any:
        used = super().use(action, request_id)
        return type(used)(True, "allow_approved")


@pytest.mark.req("IN-81", "G18")
def test_an_approve_capability_without_a_harness_is_a_finding(tmp_path: Path) -> None:
    report = run(Approving(), CORPUS, tmp_path)
    assert checks(report) == {7}
    assert "approve" not in report.stages


@pytest.mark.req("IN-81", "G18")
def test_an_approve_capability_is_covered_when_the_real_stage_holds(tmp_path: Path) -> None:
    with harness_for(Approving(), tmp_path) as stage:
        report = run(Approving(), CORPUS, tmp_path, approve=stage)
    assert report.passed, report.render()
    assert set(report.stages) == {"approve", "guard", "record"}
    assert report.ran["approve"] == [
        "approve/ask",
        "approve/answer-once",
        "approve/other-call",
        "approve/expired",
        "approve/denied",
    ]


@pytest.mark.req("IN-81", "G18")
def test_a_stage_that_allows_an_unanswered_request_fails_the_approve_cases(tmp_path: Path) -> None:
    stage = AlwaysAllows(tmp_path / "store")
    try:
        report = run(Approving(), CORPUS, tmp_path, approve=stage)
    finally:
        stage.close()
    assert checks(report) == {7}
    assert "approve" not in report.stages
    assert report.write_result(tmp_path).read_text() == '{"passed":false,"stages":[]}\n'


@pytest.mark.req("IN-81")
def test_an_adapter_without_an_approve_capability_runs_no_approve_case(tmp_path: Path) -> None:
    report = run(GoodAdapter(), CORPUS, tmp_path)
    assert "approve" not in report.ran
    assert "approve" not in report.stages


def test_registry_validation_is_public() -> None:
    assert validate_adapter("sample_good", GoodAdapter()).manifest.name == "sample_good"
