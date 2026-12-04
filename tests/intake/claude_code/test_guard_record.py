"""2.7 Guard vs record per event and ``enforced_by`` (IN-12a, IN-12b; gate G31; journey J22).

Inputs are SYNTHETIC (see ``synthetic.py``).
"""

from __future__ import annotations

import io
import json
import time
from pathlib import Path
from typing import Any

import pytest

from agentgovern.decision import Criticality, Decision, EnforcedBy, Outcome, RecordPhase
from agentgovern.intake import hookclient
from agentgovern.intake.claude_code import events
from agentgovern.intake.claude_code.adapter import ADAPTER
from tests.intake.claude_code import synthetic as syn
from tests.intake.claude_code.support import Daemon, spooled

pytestmark = pytest.mark.req("IN-12a", "IN-12b")

MODES = ("guard", "record")


def decision(outcome: Outcome = Outcome.ALLOW) -> Decision:
    return Decision(outcome=outcome, reason_code="policy_match", criticality=Criticality.LOW, explanation="x")


def test_the_capability_table_and_the_manifest_agree() -> None:
    guards = {c.split(":", 1)[1] for c in ADAPTER.manifest.capabilities if c.startswith("guard:")}
    assert guards == set(events.GUARDABLE) == {"PreToolUse"}
    for name, spec in events.EVENTS.items():
        assert ADAPTER.manifest.can_guard(name) is spec.guardable


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("outcome", list(Outcome))
def test_no_decision_is_shown_as_enforced_when_it_was_not(mode: str, outcome: Outcome) -> None:  # G31
    for name in events.EVENTS:
        settled = ADAPTER.settle(decision(outcome), name, mode)
        enforced_here = settled.enforced_by is EnforcedBy.HOOK
        assert enforced_here == (mode == "guard" and name in events.GUARDABLE), (name, mode)
        if not events.EVENTS[name].guardable:
            assert settled.enforced_by is EnforcedBy.NONE


def test_record_only_events_are_still_decided_and_recorded_as_none() -> None:
    deny = decision(Outcome.DENY)
    for name in ("PostToolUse", "SessionEnd", "UserPromptSubmit", "Stop", "PermissionRequest"):
        settled = ADAPTER.settle(deny, name, "guard")
        assert settled.outcome is Outcome.DENY  # the decision is not changed
        assert settled.reason_code == deny.reason_code
        assert settled.enforced_by is EnforcedBy.NONE


def test_pretooluse_is_hook_only_in_guard_mode() -> None:
    assert ADAPTER.settle(decision(), "PreToolUse", "guard").enforced_by is EnforcedBy.HOOK
    assert ADAPTER.settle(decision(Outcome.DENY), "PreToolUse", "record").enforced_by is EnforcedBy.NONE


@pytest.mark.parametrize("surface", ["Bogus", "", "pretooluse"])
def test_an_unknown_surface_is_never_enforced(surface: str) -> None:
    assert ADAPTER.settle(decision(), surface, "guard").enforced_by is EnforcedBy.NONE
    assert events.enforced_by(None, "guard") == "none"
    assert events.enforced_by("PreToolUse", "nonsense") == "none"


def test_record_phase_follows_the_table() -> None:
    expected = {"PreToolUse": RecordPhase.PRE, "PostToolUse": RecordPhase.POST,
                "PostToolUseFailure": RecordPhase.POST, "PermissionDenied": RecordPhase.PRE,
                "PermissionRequest": RecordPhase.PRE}  # fmt: skip
    for name, spec in events.EVENTS.items():
        phase = ADAPTER.settle(decision(), name, "record").record_phase
        assert phase is expected.get(name, RecordPhase.UNKNOWN), (name, spec)


def test_the_no_enforcement_value_is_none_not_not_enforced() -> None:  # Q26
    assert EnforcedBy.NONE.value == "none"
    assert "not_enforced" not in {e.value for e in EnforcedBy}


def test_every_settled_decision_dumps_a_registered_value() -> None:
    for name in events.EVENTS:
        for mode in MODES:
            dumped: dict[str, Any] = ADAPTER.settle(decision(), name, mode).model_dump(mode="json")
            assert dumped["enforced_by"] in {"hook", "none"}


# ---------------------------------------------------------------- latency budget (§6.4)


def test_the_default_deadline_is_the_decision_budget() -> None:
    assert hookclient.DEFAULT_DEADLINE_MS == 100


def test_a_timeout_denies_inside_the_budget_and_spools_the_deny(
    env: dict[str, str],
    daemon: Daemon,
    store: Path,
) -> None:
    daemon.delay = 2.0
    start = time.monotonic()
    out, err = io.StringIO(), io.StringIO()
    code = hookclient.main(
        ["claude_code", "guard", "--store", str(store), "--deadline-ms", "100"],
        stdin=io.BytesIO(json.dumps(syn.EVENTS["PreToolUse"]).encode()),
        stdout=out,
        stderr=err,
        env=env,
    )
    elapsed = time.monotonic() - start
    assert (code, out.getvalue()) == (0, hookclient.STATIC_DENY)
    assert elapsed < 1.0  # 100 ms deadline plus start-up slack; nowhere near the 2 s the daemon took
    (frame,) = spooled(store)
    assert frame["payload"]["hook_answer"]["deny_reason"] == "engine_unavailable"
    assert frame["payload"]["spooled"] is True


def test_a_fast_daemon_answer_is_within_the_deadline(
    env: dict[str, str],
    daemon: Daemon,
    store: Path,
) -> None:
    daemon.reply = lambda f: {"v": 1, "id": f["id"], "ok": True, "payload": {"answer": "", "exit": 0}}
    start = time.monotonic()
    out = io.StringIO()
    code = hookclient.main(
        ["claude_code", "guard", "--store", str(store)],
        stdin=io.BytesIO(json.dumps(syn.EVENTS["PreToolUse"]).encode()),
        stdout=out,
        stderr=io.StringIO(),
        env=env,
    )
    assert (code, out.getvalue()) == (0, "")
    assert time.monotonic() - start < hookclient.DEFAULT_DEADLINE_MS / 1000 + 0.5
    assert spooled(store) == []


def test_record_mode_spool_carries_no_deny(
    env: dict[str, str],
    store: Path,
) -> None:
    out = io.StringIO()
    hookclient.main(
        ["claude_code", "record", "--store", str(store)],
        stdin=io.BytesIO(json.dumps(syn.EVENTS["PostToolUse"]).encode()),
        stdout=out,
        stderr=io.StringIO(),
        env=env,
    )
    (frame,) = spooled(store)
    assert "hook_answer" not in frame["payload"]
    assert out.getvalue() == ""
