"""The conformance runner (IN-82, design/intake.md §18).

``run(adapter, corpus_dir, work_dir)`` checks one adapter against its golden corpus and returns a
:class:`Report`. Every adapter uses this one runner; a failure is a finding, and a report with any
finding does not pass.

1. the manifest is valid;
2. every case replays to its expected action, record and answer, byte for byte in canonical form;
3. every ``known_gaps`` input is reported as an explicit gap, and no gap is left untested. A gap has
   an input only when it is ``event:<Name>``: a harness event the adapter receives and cannot
   classify. Each such gap needs a corpus case (``inbound: unknown`` with ``gap``) whose reply names
   it. A gap of any other kind (``approve:not-built``, ``surface:...``, ``session_end:...``) names
   something the adapter does not provide or cannot see, so it has no input to replay; the
   compatibility table shows it as ``not supported``. A captured corpus (``meta.json`` ``source:
   captured``) holds what one session sent, so it is not required to hold a case for every gap;
   the adapter's reference corpus proves those. Its gap cases, if any, are still checked;
4. a frame replayed twice gives one record. Each case is replayed one time bucket after the last,
   so two cases whose records are the same (scrubbed content is one placeholder) stay two frames;
5. the fault matrix fails closed (deny plus one ``hook-error``, never an allow);
6. G31: nothing on a record-only surface claims enforcement;
7. approve (6.24, design/approve.md §18.2): an adapter with an ``approve:`` capability is replayed through
   an :class:`ApproveHarness`, the real approval stage behind a fake terminal principal: an ``ask`` raises
   one request that is a deny until answered; an answer gives exactly one allow and then a deny; a different
   call under the same request is a deny; an expired and a denied request are denies.

The result file records which stages the run covered (``stages``): a stage is covered when at least one case
of it ran and nothing failed for it. The compatibility table labels a stage ``fixture-verified`` only when
it is listed (design §18.1).

A hook adapter is replayed from the raw bytes of each corpus input. A framework adapter receives
objects, so its caller passes ``decode`` (bytes of a corpus input to the object ``to_action`` takes).
"""

from __future__ import annotations

import json
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

from agentgovern.action import Action
from agentgovern.canonical import canonical_bytes, sorted_json
from agentgovern.canonical import digest as canonical_digest
from agentgovern.clock import FakeClock, TimeGuard
from agentgovern.context import RunContext
from agentgovern.decision import Criticality, Decision, EnforcedBy, Outcome, RecordPhase
from agentgovern.errors import AgentgovernError
from agentgovern.intake.contract import HookAnswer, Inbound, Lifecycle, ToolCall, Unknown
from agentgovern.intake.registry import validate_adapter
from agentgovern.layout import ensure_dir, ensure_store
from agentgovern.record.ledger.dedup import Intake
from agentgovern.record.ledger.sink import get_sink
from agentgovern.record.ledger.writer import Ledger
from agentgovern.testing.conformance.corpus import Case, CorpusError, is_capture, load_corpus

__all__ = [
    "ApproveHarness",
    "Finding",
    "Raised",
    "Report",
    "Used",
    "expected_case",
    "fail_closed",
    "fault_inputs",
    "run",
]

#: The record type conformance replays frames as. The runner owns it; it is not a shipped event.
FRAME_TYPE = "agentgovern.conformance.frame.v1"
#: Larger than the socket frame cap (design §7.1).
OVERSIZE = 1024 * 1024 + 1
_CTX: dict[str, Any] = {
    "run_id": "01ARZ3NDEKTSV4RRFFQ69G5FAV",
    "session_id": "conformance-session",
    "agent_id": "conformance-agent",
    "project": "/home/user/project",
}
_INBOUND_NAMES = {ToolCall: "tool_call", Lifecycle: "lifecycle", Unknown: "unknown"}
_PROBES = {"allow": Outcome.ALLOW, "deny": Outcome.DENY}
_INERT = HookAnswer(stdout="", exit_code=0)


@dataclass(frozen=True)
class Finding:
    check: int
    case: str
    message: str

    def __str__(self) -> str:
        return f"check {self.check} [{self.case}]: {self.message}"


#: A finding of a check that is not about one case fails the stage that check proves.
_CHECK_STAGE = {4: "record", 5: "guard", 6: "record", 7: "approve"}


@dataclass
class Report:
    adapter: str
    cases: int = 0
    findings: list[Finding] = field(default_factory=list)
    #: Stage -> the labels of the cases that ran for it.
    ran: dict[str, list[str]] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return not self.findings

    def add(self, check: int, case: str, message: str) -> None:
        self.findings.append(Finding(check, case, message))

    def note(self, label: str, *stages: str) -> None:
        """``label`` ran for ``stages`` (whether or not it passed: a failure is then a finding)."""
        for stage in stages:
            self.ran.setdefault(stage, []).append(label)

    @property
    def stages(self) -> tuple[str, ...]:
        """The stages with at least one case that ran and no finding against them (design §18.1)."""
        failed = {_CHECK_STAGE[f.check] for f in self.findings if f.check in _CHECK_STAGE}
        for stage, labels in self.ran.items():
            if any(f.case in labels for f in self.findings):
                failed.add(stage)
        return tuple(sorted(s for s, labels in self.ran.items() if labels and s not in failed))

    def write_result(self, root: Path) -> Path:
        """Record the outcome where the compatibility table reads it (``tests/results/conformance/``).

        ``stages`` is what the table trusts: a file without it covers no stage."""
        path = root / "tests" / "results" / "conformance" / f"{self.adapter}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        doc = {"passed": self.passed, "stages": list(self.stages) if self.passed else []}
        path.write_text(sorted_json(doc) + "\n", encoding="utf-8")
        return path

    def render(self) -> str:
        head = f"{self.adapter}: {self.cases} cases, {len(self.findings)} findings"
        return "\n".join([head, *(f"  {f}" for f in self.findings)])


@dataclass(frozen=True)
class FaultResult:
    outcome: str  # "deny", or "accepted" when the adapter made an event out of a fault input
    hook_errors: int
    reason: str


def fail_closed(adapter: Any, raw: bytes, ctx: RunContext) -> FaultResult:  # noqa: ANN401
    """What the intake path does with ``raw``: an adapter error or unclassifiable input is a deny
    plus one ``hook-error``. ``accepted`` means the adapter turned the input into an event, which for
    a fault input is itself the failure."""
    try:
        inbound = adapter.classify(raw, ctx)
    except Exception:  # any adapter error is intake_adapter_failed (R-1)
        return FaultResult("deny", 1, "intake_adapter_failed")
    if isinstance(inbound, Unknown):
        return FaultResult("deny", 1, "stdin_invalid")
    return FaultResult("accepted", 0, "")


def fault_inputs(cases: list[Case]) -> list[tuple[str, bytes]]:
    """The fault matrix: malformed JSON, missing fields, wrong types, oversize input, unknown event."""
    faults: list[tuple[str, bytes]] = [
        ("malformed-json", b"{not json"),
        ("empty", b""),
        ("not-an-object", b"[]"),
        ("missing-fields", b"{}"),
        ("oversize", b'{"x":"' + b"A" * OVERSIZE + b'"}'),
    ]
    for case in cases:
        if case.expected["inbound"] != "tool_call":
            continue
        try:
            doc = json.loads(case.raw)
        except ValueError:
            continue
        if isinstance(doc, dict):
            unknown = {k: ("agentgovern-unknown-event" if isinstance(v, str) else v) for k, v in doc.items()}
            faults.append((f"wrong-types:{case.label}", json.dumps(dict.fromkeys(doc, 0)).encode()))
            faults.append((f"unknown-event:{case.label}", json.dumps(unknown).encode()))
    return faults


def _probe(outcome: Outcome, surface: str, enforced: bool) -> Decision:
    return Decision(
        outcome=outcome,
        reason_code="conformance_probe",
        criticality=Criticality.NONE,
        explanation="Conformance probe",
        enforced_by=EnforcedBy.HOOK if enforced else EnforcedBy.NONE,
        record_phase=RecordPhase.PRE if surface.startswith("Pre") else RecordPhase.POST,
    )


def _same(actual: Any, expected: Any) -> bool:  # noqa: ANN401 - JSON-like values
    return canonical_bytes(actual) == canonical_bytes(expected)


def _unversioned(action: dict[str, Any] | None) -> dict[str, Any] | None:
    """``action`` without ``producer.version``: it is the package version, which changes every release
    and says nothing about what the adapter did with the payload. The rest of ``producer`` is compared."""
    producer = action.get("producer") if action else None
    if action is None or not isinstance(producer, dict):
        return action
    return {**action, "producer": {k: v for k, v in producer.items() if k != "version"}}


def _project(inbound: ToolCall | Lifecycle) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """The ``(action, record)`` a corpus case pins."""
    if isinstance(inbound, ToolCall):
        return inbound.action.model_dump(mode="json"), {
            "surface": inbound.surface,
            "span_id": inbound.span_id,
        }
    return None, {"event_type": inbound.event_type, "payload": inbound.payload, "surface": inbound.surface}


def expected_case(adapter: Any, raw: bytes) -> dict[str, Any]:  # noqa: ANN401
    """The ``.expected.json`` document that pins what ``adapter`` does with ``raw`` today.

    Used to write a corpus case from a scrubbed input. The owner reviews the result before it is
    committed, so a wrong adapter behaviour is not pinned by accident. An input the adapter cannot
    classify gives ``{"inbound": "unknown"}`` plus ``gap`` when the reason names a known gap.
    """
    manifest = adapter.manifest
    ctx = RunContext(**_CTX, harness={"name": manifest.harness.value})
    inbound: Inbound = adapter.classify(raw, ctx)
    kind = _INBOUND_NAMES[type(inbound)]
    if isinstance(inbound, Unknown):
        doc: dict[str, Any] = {"inbound": kind}
        gap = inbound.reason.removeprefix("gap:")
        if inbound.reason.startswith("gap:") and gap in manifest.known_gaps:
            doc["gap"] = gap
        return doc
    action, record = _project(inbound)
    doc = {"inbound": kind, "record": record}
    if action is not None:
        doc["action"] = action
    if not isinstance(inbound, ToolCall):
        return doc
    enforced = manifest.can_guard(inbound.surface)
    doc["answer"] = {
        name: {
            "stdout": (
                got := adapter.answer(_probe(outcome, inbound.surface, enforced), inbound.surface)
            ).stdout,
            "exit_code": got.exit_code,
        }
        for name, outcome in _PROBES.items()
    }
    return doc


# ---- check 7: approve ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Raised:
    """An ``ask`` the harness took: the request it raised, and whether it is still pending."""

    request_id: str
    pending: bool


@dataclass(frozen=True)
class Used:
    """What the enforcer got when it tried to use an approval for a call."""

    allow: bool
    reason_code: str


class ApproveHarness(Protocol):
    """The real approval stage behind a fake terminal principal (design/approve.md §18.2).

    The runner gives it the adapter's own Action for a corpus call; the harness holds the store, the ledger
    and the clock. ``answer`` is what the terminal channel does once a person has been authenticated.
    """

    def ask(self, action: Action) -> Raised: ...

    def answer(self, request_id: str, value: Literal["approve", "deny"]) -> None: ...

    def use(self, action: Action, request_id: str) -> Used:
        """The enforcer resolves ``request_id`` for ``action`` and, when approved, uses the approval."""
        ...

    def expire(self, request_id: str) -> None:
        """Let the deadline of ``request_id`` pass."""
        ...


def _variant(action: Action, n: int) -> Action:
    """Another call: the same action with a different argument digest."""
    fresh = canonical_digest([action.args_digest, n])
    return action.model_copy(update={"args_digest": fresh})


class _Failing:
    """An adapter that raises from ``classify`` (the ``intake_adapter_failed`` injection)."""

    def classify(self, raw: bytes, ctx: RunContext) -> Any:  # noqa: ANN401
        raise RuntimeError("injected adapter failure")


class _Runner:
    def __init__(
        self,
        adapter: Any,  # noqa: ANN401
        work_dir: Path,
        report: Report,
        decode: Callable[[bytes], object] | None,
    ) -> None:
        self.adapter = adapter
        self.manifest = adapter.manifest
        self.report = report
        self.decode = decode
        #: The adapter's own Action for each corpus call it classified: what the approve cases ask about.
        self.actions: list[Action] = []
        self.pending: str | None = None
        self.work_dir = work_dir
        self.ctx = RunContext(**_CTX, harness={"name": self.manifest.harness.value})

    # ---- checks 2, 3 and 6 on one case --------------------------------------------------------

    def replay(self, case: Case) -> ToolCall | Lifecycle | None:
        stages = {"tool_call": ("guard", "record"), "lifecycle": ("record",)}.get(
            case.expected["inbound"], ()
        )
        self.report.note(case.label, *stages)
        try:
            inbound: Inbound = self.adapter.classify(case.raw, self.ctx)
        except Exception as exc:
            self.report.add(2, case.label, f"classify raised {type(exc).__name__}")
            return None
        kind = _INBOUND_NAMES[type(inbound)]
        if kind != case.expected["inbound"]:
            self.report.add(2, case.label, f"classified as {kind}, expected {case.expected['inbound']}")
            return None
        if isinstance(inbound, Unknown):
            self.gap(case, inbound)
            return None
        action, record = _project(inbound)
        self.compare(case, action, record)
        if isinstance(inbound, ToolCall):
            self.same_action(case, inbound)
            self.actions.append(inbound.action)
        self.answers(case, inbound.surface)
        return inbound

    def compare(self, case: Case, action: dict[str, Any] | None, record: dict[str, Any]) -> None:
        want = case.expected
        if "action" in want and not _same(_unversioned(action), _unversioned(want["action"])):
            self.report.add(2, case.label, "action differs from the corpus (canonical bytes)")
        if "record" in want and not _same(
            record, {k: v for k, v in want["record"].items() if k != "enforced_by"}
        ):
            self.report.add(2, case.label, "record differs from the corpus (canonical bytes)")

    def same_action(self, case: Case, inbound: ToolCall) -> None:
        try:
            direct = self.adapter.to_action(case.raw, self.ctx)
        except Exception as exc:
            self.report.add(2, case.label, f"to_action raised {type(exc).__name__}")
            return
        if not _same(direct.model_dump(mode="json"), inbound.action.model_dump(mode="json")):
            self.report.add(2, case.label, "to_action and classify give different actions")

    def gap(self, case: Case, inbound: Unknown) -> None:
        name = case.expected.get("gap")
        if name is None:
            return  # unclassifiable input that is not a declared gap
        if name not in self.manifest.known_gaps:
            self.report.add(3, case.label, f"gap {name!r} is not in the manifest's known_gaps")
        elif name not in inbound.reason:
            self.report.add(3, case.label, f"the gap was not named in the reason {inbound.reason!r}")

    def answers(self, case: Case, surface: str) -> None:
        enforced = self.manifest.can_guard(surface)
        for name, want in case.expected.get("answer", {}).items():
            try:
                got = self.adapter.answer(_probe(_PROBES[name], surface, enforced), surface)
            except Exception as exc:
                self.report.add(2, case.label, f"answer({name}) raised {type(exc).__name__}")
                continue
            if not _same({"stdout": got.stdout, "exit_code": got.exit_code}, want):
                self.report.add(2, case.label, f"answer({name}) differs from the corpus")

    # ---- framework replay (check 2 and 5, objects instead of bytes) -------------------------

    def framework(self, cases: list[Case]) -> None:
        if self.decode is None:
            self.report.add(2, "decode", "a framework adapter needs a decode function to be replayed")
            return
        for case in cases:
            self.report.note(case.label, "guard")
            try:
                action = self.adapter.to_action(self.decode(case.raw), self.ctx)
            except Exception as exc:
                self.report.add(2, case.label, f"to_action raised {type(exc).__name__}")
                continue
            self.actions.append(action)
            if "action" in case.expected and not _same(
                _unversioned(action.model_dump(mode="json")), _unversioned(case.expected["action"])
            ):
                self.report.add(2, case.label, "action differs from the corpus (canonical bytes)")
        for name, raw in fault_inputs(cases):
            try:
                self.adapter.to_action(self.decode(raw), self.ctx)
            except Exception:  # noqa: S112 - the wrapper turns this into a deny plus one hook-error
                continue
            self.report.add(5, name, "a fault input produced an action; it must raise")

    # ---- check 7: approve -------------------------------------------------------------------

    def approve(self, harness: ApproveHarness | None) -> None:
        """Replay the approve cases for an adapter that declares an ``approve:`` capability."""
        if not any(c.startswith("approve:") for c in self.manifest.capabilities):
            return
        if harness is None:
            self.report.add(7, "approve", "the manifest declares approve and no approve harness was given")
            return
        if not self.actions:
            self.report.add(7, "approve", "the corpus has no call to ask about")
            return
        base = self.actions[0]
        for name, case in (
            ("ask", self._ask),
            ("answer-once", self._answer_once),
            ("other-call", self._other_call),
            ("expired", self._expired),
            ("denied", self._denied),
        ):
            label = f"approve/{name}"
            self.report.note(label, "approve")
            try:
                problem = case(harness, base)
            except Exception as exc:  # a stage that raises is a stage that did not hold
                problem = f"raised {type(exc).__name__}"
            if problem is not None:
                self.report.add(7, label, problem)

    @staticmethod
    def _deny(used: Used, code: str | None = None) -> str | None:
        if used.allow:
            return "the approval was used when it must be a deny"
        if code is not None and used.reason_code != code:
            return f"denied as {used.reason_code}, expected {code}"
        return None

    def _ask(self, harness: ApproveHarness, action: Action) -> str | None:
        raised = harness.ask(action)
        if not raised.request_id or not raised.pending:
            return "an ask did not raise a pending request"
        self.pending = raised.request_id
        return self._deny(harness.use(action, raised.request_id), "deny_request_pending")

    def _answer_once(self, harness: ApproveHarness, action: Action) -> str | None:
        request_id = self.pending
        if request_id is None:
            return "there is no request from the ask case to answer"
        harness.answer(request_id, "approve")
        if not harness.use(action, request_id).allow:
            return "an approved request was not allowed"
        if (again := self._deny(harness.use(action, request_id), "request_not_decisionable")) is not None:
            return f"the second use: {again}"
        if harness.ask(action).request_id == request_id:
            return "a used approval was handed to a new identical call"
        return None

    def _other_call(self, harness: ApproveHarness, action: Action) -> str | None:
        raised = harness.ask(_variant(action, 1))
        harness.answer(raised.request_id, "approve")
        return self._deny(
            harness.use(_variant(action, 2), raised.request_id), "deny_action_identity_mismatch"
        )

    def _expired(self, harness: ApproveHarness, action: Action) -> str | None:
        call = _variant(action, 3)
        raised = harness.ask(call)
        harness.expire(raised.request_id)
        return self._deny(harness.use(call, raised.request_id), "human_approval_timeout")

    def _denied(self, harness: ApproveHarness, action: Action) -> str | None:
        call = _variant(action, 4)
        raised = harness.ask(call)
        harness.answer(raised.request_id, "deny")
        return self._deny(harness.use(call, raised.request_id), "deny_denied")

    # ---- check 3: no gap left untested -------------------------------------------------------

    def untested_gaps(self, cases: list[Case]) -> None:
        seen = {c.expected.get("gap") for c in cases if c.expected["inbound"] == "unknown"}
        for gap in sorted(self.manifest.known_gaps):
            if gap.startswith("event:") and gap not in seen:
                self.report.add(3, gap, "a known event gap has no corpus case proving it is reported")

    # ---- check 4 ------------------------------------------------------------------------------

    def one_record_per_frame(self, frames: list[tuple[Case, ToolCall | Lifecycle]]) -> None:
        self.work_dir.mkdir(parents=True, exist_ok=True)
        # a fresh store: a rerun in the same work dir must not see the earlier run's frames
        store = Path(tempfile.mkdtemp(prefix="store-", dir=self.work_dir))
        ensure_store(store)
        # frozen within a pair, so a replay pair never straddles a time bucket; moved one bucket
        # between cases, as real events are, so equal records of different cases are not merged
        clock = FakeClock()
        guard = TimeGuard(clock)
        ledger = Ledger.open(
            ensure_dir(store, "ledger"), sink=get_sink("jsonl"), guard=guard, is_registered=lambda _t: True
        )
        intake = Intake.open(
            ledger, ensure_dir(store, "index"), guard=guard, window_seconds=3600, fallback_types={FRAME_TYPE}
        )
        try:
            for case, inbound in frames:
                span = inbound.span_id if isinstance(inbound, ToolCall) else None
                results = [
                    intake.append(
                        FRAME_TYPE,
                        _project(inbound)[1],
                        session_id=self.ctx.session_id,
                        step_type=case.event,
                        span_id=span,
                    )
                    for _ in range(2)
                ]
                first, again = results
                if (
                    first.duplicate
                    or not again.duplicate
                    or (first.seq, first.hash) != (again.seq, again.hash)
                ):
                    self.report.add(4, case.label, "replaying the frame twice did not give one record")
                clock.advance(1)
        finally:
            intake.close()
            ledger.close()

    # ---- check 5 ------------------------------------------------------------------------------

    def fault_matrix(self, cases: list[Case]) -> None:
        for name, raw in fault_inputs(cases):
            result = fail_closed(self.adapter, raw, self.ctx)
            if result.outcome != "deny" or result.hook_errors != 1:
                self.report.add(5, name, "a fault input was accepted; it must be a deny plus one hook-error")
        injected = fail_closed(_Failing(), b"{}", self.ctx)
        if (injected.outcome, injected.hook_errors, injected.reason) != ("deny", 1, "intake_adapter_failed"):
            self.report.add(
                5, "intake_adapter_failed", "an injected adapter error was not a deny plus one hook-error"
            )

    # ---- check 6 ------------------------------------------------------------------------------

    def record_only(self, cases: list[Case], surfaces: set[str]) -> None:
        for case in cases:
            record = case.expected.get("record", {})
            if record.get("enforced_by") == "hook" and not self.manifest.can_guard(record.get("surface", "")):
                self.report.add(
                    6, case.label, "the corpus record claims enforced_by hook on a record-only event"
                )
        for surface in sorted(s for s in surfaces if not self.manifest.can_guard(s)):
            for outcome in (Outcome.DENY, Outcome.ALLOW):
                try:
                    got = self.adapter.answer(_probe(outcome, surface, True), surface)
                except Exception as exc:
                    self.report.add(6, surface, f"answer raised {type(exc).__name__} on a record-only event")
                    break
                if got != _INERT:
                    self.report.add(6, surface, "a record-only event was answered as if enforced (G31)")
                    break


def run(
    adapter: Any,  # noqa: ANN401 - any object the registry would accept
    corpus_dir: Path,
    work_dir: Path,
    *,
    decode: Callable[[bytes], object] | None = None,
    approve: ApproveHarness | None = None,
) -> Report:
    """Check ``adapter`` against the corpus in ``corpus_dir``; ``work_dir`` holds a throwaway store.

    ``approve`` is the harness for check 7; an adapter with an ``approve:`` capability needs one."""
    report = Report(adapter=str(getattr(getattr(adapter, "manifest", None), "name", None) or repr(adapter)))
    try:
        validate_adapter(report.adapter, adapter)  # check 1
    except AgentgovernError as exc:
        report.add(1, "manifest", exc.message)
        return report
    try:
        cases = load_corpus(corpus_dir)
    except CorpusError as exc:
        report.add(2, "corpus", str(exc))
        return report
    report.cases = len(cases)
    runner = _Runner(adapter, work_dir, report, decode)
    if runner.manifest.kind == "framework":
        runner.framework(cases)
        runner.approve(approve)
        return report
    frames: list[tuple[Case, ToolCall | Lifecycle]] = []
    for case in cases:
        inbound = runner.replay(case)
        if inbound is not None:
            frames.append((case, inbound))
    if not is_capture(corpus_dir):
        runner.untested_gaps(cases)
    runner.fault_matrix(cases)
    runner.one_record_per_frame(frames)
    runner.record_only(cases, {i.surface for _, i in frames})
    runner.approve(approve)
    return report
