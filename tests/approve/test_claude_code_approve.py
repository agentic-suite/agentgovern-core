"""Claude Code approvals by deny-then-retry, fixture-verified.

(6.24; design/approve.md 5.8, 18.2.3; IN-81, G18.)

A captured Claude Code 2.1.337 ``PreToolUse`` payload (an Edit) is classified by the real adapter. The real
approval stage with a fake terminal principal (``stage_harness.py``) then plays the flow Claude Code gets:
the first call is denied with a pending request, a person approves, and the same call retried (Claude Code
sends a new ``tool_use_id``) is allowed exactly once. Claude Code itself is not run, so the compatibility
table can never say ``live-verified`` for it (intake Q24, ``compat.NO_LIVE``).

The hook-client and daemon leg (a deny reason that names the request id) is the pipeline's deny-then-retry
(6.2); it is covered where that ticket lands, not here.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agentgovern.context import RunContext
from agentgovern.errors import AgentgovernError
from agentgovern.intake import compat
from agentgovern.intake.claude_code.adapter import ADAPTER
from agentgovern.intake.contract import ToolCall
from tests.approve.stage_harness import StageHarness

pytestmark = pytest.mark.req("IN-81", "G18", "AP-2", "AP-6")

CAPTURED = Path(__file__).parents[1] / "fixtures" / "harness" / "claude_code" / "2.1.337" / "PreToolUse"
CTX = RunContext(
    run_id="01ARZ3NDEKTSV4RRFFQ69G5FAV",
    session_id="00000000-0000-4000-8000-000000000001",
    agent_id="agent-1",
    project="/home/user/project",
    harness={"name": "claude_code", "version": "2.1.337"},
)


def payload(name: str = "edit-05", *, tool_use_id: str | None = None, file_path: str | None = None) -> bytes:
    doc: dict[str, Any] = json.loads((CAPTURED / f"{name}.input.json").read_bytes())
    if tool_use_id is not None:
        doc["tool_use_id"] = tool_use_id
    if file_path is not None:
        doc["tool_input"]["file_path"] = file_path
    return json.dumps(doc).encode()


def action_of(raw: bytes) -> Any:
    inbound = ADAPTER.classify(raw, CTX)
    assert isinstance(inbound, ToolCall)
    return inbound.action


@pytest.fixture
def stage(tmp_path: Path) -> Any:
    harness = StageHarness(tmp_path / "approve-store")
    yield harness
    harness.close()


def test_the_manifest_declares_approve_and_has_no_gap_for_it() -> None:
    manifest = ADAPTER.manifest
    assert "approve:deny_retry" in manifest.capabilities
    assert "approve:not-built" not in manifest.known_gaps


def test_deny_then_retry_allows_the_same_call_once(stage: StageHarness) -> None:
    first = action_of(payload(tool_use_id="toolu_first"))
    raised = stage.ask(first)
    assert raised.pending
    assert (denied := stage.use(first, raised.request_id)).allow is False
    assert denied.reason_code == "deny_request_pending"
    stage.answer(raised.request_id, "approve")
    retry = action_of(payload(tool_use_id="toolu_retry"))  # Claude Code sends a new call id (AP-2)
    assert retry.id != first.id
    assert stage.ask(retry).request_id == raised.request_id  # the retry finds the same request
    assert stage.use(retry, raised.request_id).allow is True
    again = stage.use(action_of(payload(tool_use_id="toolu_third")), raised.request_id)
    assert (again.allow, again.reason_code) == (False, "request_not_decisionable")


def test_an_approval_does_not_cover_a_call_with_another_argument(stage: StageHarness) -> None:
    asked = action_of(payload())
    raised = stage.ask(asked)
    stage.answer(raised.request_id, "approve")
    other = action_of(payload(file_path="/home/user/project/other.txt"))
    used = stage.use(other, raised.request_id)
    assert (used.allow, used.reason_code) == (False, "deny_action_identity_mismatch")
    assert stage.use(asked, raised.request_id).allow is True  # the approval was not spent by the wrong call


@pytest.mark.parametrize(("answer", "code"), [("deny", "deny_denied"), (None, "human_approval_timeout")])
def test_a_denied_or_expired_request_is_a_deny_on_retry(
    stage: StageHarness, answer: str | None, code: str
) -> None:
    call = action_of(payload())
    raised = stage.ask(call)
    if answer is None:
        stage.expire(raised.request_id)
    else:
        stage.answer(raised.request_id, "deny")
    used = stage.use(action_of(payload(tool_use_id="toolu_retry")), raised.request_id)
    assert (used.allow, used.reason_code) == (False, code)


def test_a_live_record_for_claude_code_is_still_rejected() -> None:
    record = {
        "adapter": "claude_code",
        "harness_version": "2.1.337",
        "ci_run_id": "1",
        "date": "2026-12-10",
        "stages": ["approve"],
    }
    with pytest.raises(AgentgovernError):
        compat.build_table([ADAPTER.manifest], {"claude_code": {"approve"}}, [record])


def test_claude_code_approve_is_fixture_verified_when_the_result_lists_it() -> None:
    (row,) = compat.build_table([ADAPTER.manifest], {"claude_code": {"guard", "record", "approve"}}, [])
    cells = {c.stage: c.label for c in row.cells}
    assert cells["approve"] == "fixture-verified"
    (row,) = compat.build_table([ADAPTER.manifest], {"claude_code": {"guard", "record"}}, [])
    assert {c.stage: c.label for c in row.cells}["approve"] == "documented"
