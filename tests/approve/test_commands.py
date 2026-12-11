"""6.C The Approve CLI handlers (AP-25, AP-26, AP-27, AP-40; design/approve.md §13, §14.3).

``pending``, ``approve`` and ``deny`` on a terminal (stdin and stdout both report a tty, the keys come from a
scripted terminal), ``channels`` and ``conformance approvals``. The non-interactive side of the same commands
(exit 4 and 5, JSON, nothing decided) is ``tests/approve/channels/test_pending_cli.py``.
"""

from __future__ import annotations

import io
import json
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from agentgovern.approve import commands
from agentgovern.approve.channels import terminal
from agentgovern.approve.channels.base import ASSURANCE
from agentgovern.approve.contract import State
from agentgovern.cli import main
from agentgovern.errors import REASON_CODES, ExitCode
from agentgovern.testing.conformance import approvals
from tests.approve.channels.rig import Rig, make_rig, serve
from tests.approve.channels.scripted import Script

pytestmark = pytest.mark.req("AP-25", "AP-26", "AP-27", "AP-40")

GONE = "req_0000000000000000"


class Tty(io.StringIO):
    """A stream that says it is a terminal."""

    encoding = "utf-8"

    def isatty(self) -> bool:
        return True


class Interrupting(Script):
    """A terminal on which the approver presses ctrl-c at the first line prompt."""

    def read_line(self, prompt: str) -> str | None:
        raise KeyboardInterrupt


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Rig]:
    monkeypatch.setattr(terminal, "attest_tty", lambda _i, _o: {"path": "/dev/ttys004", "owned": True})
    with make_rig(tmp_path) as made:
        yield made


def on_a_terminal(monkeypatch: pytest.MonkeyPatch, script: Script) -> Tty:
    """Make stdin and stdout terminals and the keys come from ``script``; return what stdout received."""
    out = Tty()
    monkeypatch.setattr(sys, "stdin", Tty())
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(commands, "TtyTerminal", lambda _stdin, _stdout: script)
    return out


def state(rig: Rig, request_id: str) -> State:
    record = rig.store.read(request_id)
    assert record is not None
    return record.state


# ---------------------------------------------------------------------------- pending on a terminal


def test_pending_on_a_terminal_opens_a_row_and_the_keys_answer_it(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = rig.raise_request()
    script = Script(keys=["a"], lines=["1", "db.drop"])
    on_a_terminal(monkeypatch, script)
    with serve(rig):
        assert main(["pending", "--plain"]) == 0
    assert state(rig, record.request_id) is State.APPROVED
    assert [call[0]["value"] for call in rig.answers.calls] == ["approve"]
    assert rig.answers.calls[0][0]["confirmation"] == "db.drop"
    assert "request.1.id: " + record.request_id in script.text
    assert "nothing is pending" in script.text


def test_pending_on_a_terminal_with_nothing_pending_exits_0(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = Script()
    on_a_terminal(monkeypatch, script)
    with serve(rig):
        assert main(["pending", "--plain"]) == 0
    assert "nothing is pending" in script.text


def test_leaving_the_list_decides_nothing(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    record = rig.raise_request()
    on_a_terminal(monkeypatch, Script(lines=["q"]))
    with serve(rig):
        assert main(["pending", "--plain"]) == 0
    assert state(rig, record.request_id) is State.PENDING
    assert rig.answers.calls == []


def test_ctrl_c_in_pending_exits_5_and_decides_nothing(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    record = rig.raise_request()
    on_a_terminal(monkeypatch, Interrupting())
    with serve(rig):
        code = main(["pending", "--plain"])
    assert code == int(ExitCode.PENDING) == 5
    assert "interrupted; nothing was decided" in capsys.readouterr().err
    assert state(rig, record.request_id) is State.PENDING
    assert rig.answers.calls == []


def test_json_on_a_terminal_is_still_the_non_interactive_output(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = rig.raise_request()
    script = Script(keys=["a"], lines=["1", "db.drop"])
    out = on_a_terminal(monkeypatch, script)
    with serve(rig):
        code = main(["pending", "--json"])
    doc = json.loads(out.getvalue())
    assert code == 5
    assert (doc["decided"], doc["reason_code"]) == (False, "human_approval_required")
    assert [r["request_id"] for r in doc["requests"]] == [record.request_id]
    assert script.out == []  # no key was asked for
    assert state(rig, record.request_id) is State.PENDING


# ---------------------------------------------------------------------------- approve and deny on a terminal


def test_approve_on_a_terminal_with_the_typed_phrase_commits_and_exits_0(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = rig.raise_request()
    script = Script(keys=["a"], lines=["db.drop"])
    on_a_terminal(monkeypatch, script)
    with serve(rig):
        assert main(["approve", record.request_id, "--plain"]) == 0
    assert state(rig, record.request_id) is State.APPROVED
    answer = rig.answers.calls[0][0]
    assert (answer["value"], answer["confirmation"]) == ("approve", "db.drop")
    assert "approved" in script.text


def test_approve_of_a_class_that_needs_only_a_key_asks_for_no_phrase(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = rig.raise_request("b", **{"class": "external-send"})
    script = Script(keys=["a"])
    on_a_terminal(monkeypatch, script)
    with serve(rig):
        assert main(["approve", record.request_id, "--plain"]) == 0
    assert state(rig, record.request_id) is State.APPROVED
    assert "confirmation" not in rig.answers.calls[0][0]


def test_a_wrong_phrase_on_a_terminal_does_not_approve(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    record = rig.raise_request()
    script = Script(keys=["a", "q"], lines=["yes"])
    on_a_terminal(monkeypatch, script)
    with serve(rig):
        code = main(["approve", record.request_id, "--plain"])
    assert code == 5
    assert state(rig, record.request_id) is State.PENDING
    assert rig.answers.calls == []


def test_q_on_the_card_leaves_the_request_pending_with_exit_5(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = rig.raise_request()
    script = Script(keys=["q"])
    on_a_terminal(monkeypatch, script)
    with serve(rig):
        assert main(["approve", record.request_id, "--plain"]) == 5
    assert "left pending; nothing was decided" in script.text
    assert state(rig, record.request_id) is State.PENDING
    assert rig.answers.calls == []


def test_deny_takes_the_reason_from_the_command_line(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    record = rig.raise_request()
    script = Script(keys=["d"])
    on_a_terminal(monkeypatch, script)
    with serve(rig):
        assert main(["deny", record.request_id, "--reason", "not this week", "--plain"]) == 0
    assert state(rig, record.request_id) is State.DENIED
    answer = rig.answers.calls[0][0]
    assert (answer["value"], answer["reason"]) == ("deny", "not this week")
    assert "reason (required)" not in script.text


def test_deny_of_an_irreversible_class_asks_for_a_reason_when_none_is_given(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = rig.raise_request()
    script = Script(keys=["d"], lines=["too risky"])
    on_a_terminal(monkeypatch, script)
    with serve(rig):
        assert main(["deny", record.request_id, "--plain"]) == 0
    assert rig.answers.calls[0][0]["reason"] == "too risky"
    assert state(rig, record.request_id) is State.DENIED


def test_approve_never_takes_the_deny_reason(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    record = rig.raise_request("b", **{"class": "external-send"})
    on_a_terminal(monkeypatch, Script(keys=["a"]))
    with serve(rig):
        assert main(["approve", record.request_id, "--plain"]) == 0
    assert "reason" not in rig.answers.calls[0][0]


def test_ctrl_c_on_the_card_exits_5_and_decides_nothing(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    record = rig.raise_request()
    on_a_terminal(monkeypatch, Interrupting(keys=["a"]))
    with serve(rig):
        assert main(["approve", record.request_id, "--plain"]) == 5
    assert "interrupted; nothing was decided" in capsys.readouterr().err
    assert state(rig, record.request_id) is State.PENDING
    assert rig.answers.calls == []


def test_a_refusal_by_the_daemon_is_the_exit_code_of_its_reason(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(terminal, "attest_tty", lambda _i, _o: {"path": "", "owned": False})
    record = rig.raise_request()
    on_a_terminal(monkeypatch, Script(keys=["a"], lines=["db.drop"]))
    with serve(rig):
        code = main(["approve", record.request_id, "--plain"])
    assert REASON_CODES["claim_invalid"].exit is not None
    assert code == int(REASON_CODES["claim_invalid"].exit)
    assert "daemon refused" in capsys.readouterr().err
    assert state(rig, record.request_id) is State.PENDING
    assert rig.answers.calls == []


def test_an_unknown_request_on_a_terminal_is_exit_3_and_asks_for_no_key(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = Script(keys=["a"])
    on_a_terminal(monkeypatch, script)
    with serve(rig):
        assert main(["approve", GONE, "--plain"]) == 3
    assert script.keys == ["a"]
    assert rig.answers.calls == []


def test_dry_run_of_an_unknown_request_is_exit_3(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    on_a_terminal(monkeypatch, Script())
    with serve(rig):
        assert main(["deny", GONE, "--dry-run"]) == 3
    assert "no approval request" in capsys.readouterr().err


# ---------------------------------------------------------------------------- channels (AP-27)


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty home for the channels command, so the user's own config is never read."""
    path = tmp_path / "ag-home"
    path.mkdir()
    monkeypatch.delenv("AGENTGOVERN_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "no-such-user-home"))
    return path


def test_channels_json_lists_every_row_of_the_assurance_table(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["channels", "--json", "--home", str(home)]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["schema"] == "channels/1.0"
    assert [c["channel"] for c in doc["channels"]] == [row.channel for row in ASSURANCE]
    terminal_row = doc["channels"][0]
    assert (terminal_row["can_answer"], terminal_row["assurance_tier"], terminal_row["built"]) == (
        True,
        "T1",
        True,
    )
    assert terminal_row["enabled"] is True
    assert terminal_row["limit"] == ASSURANCE[0].limit
    by_name = {c["channel"]: c for c in doc["channels"]}
    assert by_name["desktop"]["built"] is False
    assert by_name["desktop"]["can_answer"] is False
    assert by_name["webhook"]["assurance_tier"] is None


def test_channels_in_text_names_each_channel_and_what_it_gives(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["channels", "--home", str(home)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert "terminal" in out
    assert "  answers: yes" in out
    assert "  tier: T1" in out
    assert "  release: 0.1.0 (built)" in out
    assert "  enabled: yes" in out
    assert "  tier: none defined" in out  # the webhook row has no tier in 0.1.0
    assert "  release: 0.1.1 (not built)" in out
    assert "  answers: no" in out


def test_channels_plain_is_one_fact_per_line_with_the_channel_in_front(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["channels", "--plain", "--home", str(home)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert "terminal.answers: yes" in out
    assert "terminal.tier: T1" in out
    assert "desktop.answers: no" in out
    assert "webhook.tier: none defined" in out
    assert "terminal" not in out  # no heading line in the plain form
    assert all(line.split(".", 1)[0] in {row.channel for row in ASSURANCE} for line in out)


def test_a_channel_the_config_turns_off_is_shown_as_not_enabled(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (home / "config.toml").write_text("[channels.terminal]\nenabled = false\n", encoding="utf-8")
    code = main(["channels", "--json", "--home", str(home)])
    out = capsys.readouterr().out
    assert code == 0
    assert json.loads(out)["channels"][0]["enabled"] is False


def test_channels_reads_the_home_from_the_environment_when_there_is_no_flag(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (home / "config.toml").write_text("[channels.terminal]\nenabled = false\n", encoding="utf-8")
    monkeypatch.setenv("AGENTGOVERN_HOME", str(home))
    assert main(["channels", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["channels"][0]["enabled"] is False


def test_channels_falls_back_to_the_user_directory_in_the_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    user_home = tmp_path / "user-home"
    (user_home / ".agentgovern").mkdir(parents=True)
    (user_home / ".agentgovern" / "config.toml").write_text(
        "[channels.terminal]\nenabled = false\n", encoding="utf-8"
    )
    monkeypatch.delenv("AGENTGOVERN_HOME", raising=False)
    monkeypatch.setenv("HOME", str(user_home))
    assert main(["channels", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["channels"][0]["enabled"] is False


# ---------------------------------------------------------------------------- conformance approvals


def test_conformance_approvals_runs_every_shipped_driver_and_exits_0(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["conformance", "approvals"]) == 0
    out = capsys.readouterr().out
    assert "store sqlite:" in out
    assert "bus inproc:" in out
    assert "bus spool:" in out
    assert "0 findings" in out


def test_conformance_approvals_json_names_each_report(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["conformance", "approvals", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["schema"] == "approval-conformance/1.0"
    assert doc["passed"] is True
    assert [(r["suite"], r["subject"]) for r in doc["reports"]] == [
        ("store", "sqlite"),
        ("bus", "inproc"),
        ("bus", "spool"),
    ]
    assert all(r["findings"] == [] and r["cases"] > 0 for r in doc["reports"])
    assert "store.multi-writer-cas" in doc["reports"][0]["skipped"]


@pytest.mark.parametrize("as_json", [False, True])
def test_a_finding_fails_the_conformance_run_with_exit_14(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], as_json: bool
) -> None:
    def failing(driver: Any, work_dir: Path | None = None) -> approvals.Report:
        report = approvals.Report("store", driver.name, cases=1)
        report.findings.append(approvals.Finding("store.cas", "two writers both won"))
        return report

    monkeypatch.setattr(approvals, "run_store_suite", failing)
    code = main(["conformance", "approvals", *(["--json"] if as_json else [])])
    out = capsys.readouterr().out
    assert code == int(ExitCode.LINT_FINDINGS) == 14
    if as_json:
        doc = json.loads(out)
        assert doc["passed"] is False
        assert doc["reports"][0]["findings"] == ["[store.cas] two writers both won"]
    else:
        assert "[store.cas] two writers both won" in out
