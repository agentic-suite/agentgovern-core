"""6.17 Non-interactive ``pending``, ``approve`` and ``deny``: structured JSON and the Q11 (a) exit code.

Without a terminal on stdin and stdout nothing is decided (AP-26): 5 when a keypress would have been enough,
4 when a typed confirmation or a reason was required. No flag, variable or config key changes that.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from agentgovern.approve.contract import State
from agentgovern.approve.lifecycle import transition
from agentgovern.cli import main
from tests.approve.channels.rig import Rig, make_rig, serve

pytestmark = pytest.mark.req("AP-26", "AP-40")

GONE = "req_0000000000000000"


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[Rig]:
    with make_rig(tmp_path) as made:
        yield made


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, dict[str, Any] | None, str]:
    code = main(list(argv))
    captured = capsys.readouterr()
    return code, (json.loads(captured.out) if captured.out.strip().startswith("{") else None), captured.err


def untouched(rig: Rig, request_id: str) -> None:
    record = rig.store.read(request_id)
    assert record is not None
    assert record.state is State.PENDING
    assert rig.answers.calls == []


# ---------------------------------------------------------------------------- pending


def test_pending_without_a_terminal_prints_json_and_exits_5(
    rig: Rig, capsys: pytest.CaptureFixture[str]
) -> None:
    record = rig.raise_request()
    with serve(rig):
        code, doc, _ = run(capsys, "pending")
    assert code == 5
    assert doc is not None
    assert (doc["schema"], doc["decided"], doc["reason_code"]) == (
        "approval-pending/1.0",
        False,
        "human_approval_required",
    )
    assert [r["request_id"] for r in doc["requests"]] == [record.request_id]
    assert "claim" not in json.dumps(doc)
    untouched(rig, record.request_id)


def test_pending_json_is_the_same_non_interactive_output(
    rig: Rig, capsys: pytest.CaptureFixture[str]
) -> None:
    rig.raise_request()
    with serve(rig):
        code, doc, _ = run(capsys, "pending", "--json")
    assert code == 5
    assert doc is not None
    assert len(doc["requests"]) == 1


def test_pending_with_nothing_pending_exits_0(rig: Rig, capsys: pytest.CaptureFixture[str]) -> None:
    with serve(rig):
        code, doc, _ = run(capsys, "pending")
    assert code == 0
    assert doc is not None
    assert doc["requests"] == []


def test_no_daemon_is_exit_4(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    empty = Path(tempfile.mkdtemp(dir="/tmp", prefix="ag"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(empty))
    try:
        code, doc, err = run(capsys, "pending")
    finally:
        shutil.rmtree(empty, ignore_errors=True)
    assert (code, doc) == (4, None)
    assert "No daemon answered" in err


# ---------------------------------------------------------------------------- approve and deny


def test_approve_of_a_class_that_needs_typing_exits_4(rig: Rig, capsys: pytest.CaptureFixture[str]) -> None:
    record = rig.raise_request()
    with serve(rig):
        code, doc, err = run(capsys, "approve", record.request_id)
    assert code == 4
    assert doc is not None
    assert doc["reason_code"] == "confirmation_required"
    assert doc["decided"] is False
    assert doc["requests"][0]["record"]["request_id"] == record.request_id
    assert "no terminal" in err
    untouched(rig, record.request_id)


def test_approve_of_a_class_that_needs_only_a_key_exits_5(
    rig: Rig, capsys: pytest.CaptureFixture[str]
) -> None:
    record = rig.raise_request("b", **{"class": "external-send"})
    with serve(rig):
        code, doc, _ = run(capsys, "approve", record.request_id)
    assert code == 5
    assert doc is not None
    assert doc["reason_code"] == "human_approval_required"
    untouched(rig, record.request_id)


def test_deny_with_a_reason_still_needs_a_terminal(rig: Rig, capsys: pytest.CaptureFixture[str]) -> None:
    irreversible = rig.raise_request()
    external = rig.raise_request("b", **{"class": "external-send"})
    with serve(rig):
        assert run(capsys, "deny", irreversible.request_id, "--reason", "no")[0] == 4
        assert run(capsys, "deny", external.request_id, "--reason", "no")[0] == 5
    for record in (irreversible, external):
        untouched(rig, record.request_id)


def test_a_resolved_request_prints_its_resolution(rig: Rig, capsys: pytest.CaptureFixture[str]) -> None:
    record = rig.raise_request()
    assert transition(rig.store, record.request_id, "cancel")
    with serve(rig):
        code, doc, _ = run(capsys, "approve", record.request_id)
    assert code == 3
    assert doc is not None
    assert doc["decided"] is True
    assert doc["resolution"]["status"] == "cancelled"


def test_an_unknown_request_is_exit_3(rig: Rig, capsys: pytest.CaptureFixture[str]) -> None:
    with serve(rig):
        code, doc, err = run(capsys, "approve", GONE)
    assert (code, doc) == (3, None)
    assert "no approval request" in err


def test_dry_run_opens_nothing(rig: Rig, capsys: pytest.CaptureFixture[str]) -> None:
    record = rig.raise_request()
    with serve(rig):
        code = main(["approve", record.request_id, "--dry-run"])
    assert code == 0
    assert "would open" in capsys.readouterr().out
    untouched(rig, record.request_id)


@pytest.mark.parametrize("flag", ["--yes", "--force", "--assume-approved", "--auto-approve", "-y"])
def test_no_flag_turns_the_requirement_off(rig: Rig, flag: str) -> None:
    record = rig.raise_request("b", **{"class": "external-send"})
    with serve(rig), pytest.raises(SystemExit):
        main(["approve", record.request_id, flag])
    untouched(rig, record.request_id)


def test_no_environment_variable_turns_it_off(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    record = rig.raise_request("b", **{"class": "external-send"})
    for name in ("CI", "AGENTGOVERN_YES", "AGENTGOVERN_ASSUME_APPROVED", "AGENTGOVERN_NON_INTERACTIVE"):
        monkeypatch.setenv(name, "1")
    with serve(rig):
        assert run(capsys, "approve", record.request_id)[0] == 5
    untouched(rig, record.request_id)


# ---------------------------------------------------------------------------- a real process, a real stdin


@pytest.mark.parametrize("stdin_kind", ["devnull", "pipe"])
def test_a_process_with_no_terminal_changes_nothing(rig: Rig, stdin_kind: str) -> None:
    record = rig.raise_request()
    with serve(rig) as runtime:
        env = {**os.environ, "XDG_RUNTIME_DIR": str(runtime), "NO_COLOR": "1"}
        done = subprocess.run(
            [sys.executable, "-m", "agentgovern", "approve", record.request_id],
            input=b"a\ndb.drop\n" if stdin_kind == "pipe" else None,
            stdin=subprocess.DEVNULL if stdin_kind == "devnull" else None,
            capture_output=True,
            env=env,
            timeout=60,
            check=False,
        )
    assert done.returncode == 4
    doc = json.loads(done.stdout)
    assert doc["reason_code"] == "confirmation_required"
    untouched(rig, record.request_id)
