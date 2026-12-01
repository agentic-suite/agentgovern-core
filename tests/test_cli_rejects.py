"""`agentgovern rejects list | inspect | requeue | clear` end to end (WBS 1.8, PRD 19)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agentgovern import cli
from agentgovern.cli import main
from agentgovern.clock import FakeClock, TimeGuard
from agentgovern.config import Config
from agentgovern.errors import AgentgovernError, ExitCode
from agentgovern.record import rejects
from agentgovern.record.ledger.chain import verify_chain
from agentgovern.record.ledger.writer import open_ledger
from agentgovern.record.verify import SEGMENT_GLOB
from tests.canary import CANARIES

pytestmark = pytest.mark.req("RE-9")

START = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)
BAD = b"\xff\xfe broken"


def _guard() -> TimeGuard:
    return TimeGuard(FakeClock(START))


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.delenv("AGENTGOVERN_HOME", raising=False)
    store = tmp_path / "store"
    store.mkdir(mode=0o700)
    with open_ledger(store, Config(), guard=_guard()):  # opening an empty ledger writes its genesis
        pass
    return store


def _put(home: Path, data: bytes = BAD, reason: str = "not_json") -> str:
    with open_ledger(home, Config(), guard=_guard()) as ledger:
        return rejects.RejectsStore(home, _guard()).put(ledger, data, source="hook", reason=reason).id


def _lines(home: Path) -> list[bytes]:
    lines: list[bytes] = []
    for seg in sorted((home / "ledger").glob(SEGMENT_GLOB)):
        lines += seg.read_bytes().splitlines()
    return lines


def test_registered_with_handlers() -> None:
    for name in ("rejects list", "rejects inspect", "rejects requeue", "rejects clear"):
        cmd = next(c for c in cli.COMMANDS if c.name == name)
        assert cmd.handler is not None


def test_list_empty_json_and_plain(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["rejects", "list", "--home", str(home)]) == ExitCode.OK
    assert "no rejected input" in capsys.readouterr().out
    rid = _put(home)
    assert main(["rejects", "list", "--home", str(home), "--json"]) == ExitCode.OK
    doc = json.loads(capsys.readouterr().out)
    assert doc["schema"] == "agentgovern.rejects.v1"
    assert [e["id"] for e in doc["entries"]] == [rid]
    assert doc["entries"][0]["size"] == len(BAD)
    assert main(["rejects", "list", "--home", str(home), "--plain"]) == ExitCode.OK
    assert rid in capsys.readouterr().out


def test_list_redacts_metadata(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _put(home, reason=f"bad {CANARIES[0].text}")
    assert main(["rejects", "list", "--home", str(home), "--json"]) == ExitCode.OK
    assert CANARIES[0].marker not in capsys.readouterr().out


def test_inspect_shows_a_redacted_preview_and_writes_nothing(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rid = _put(home, CANARIES[0].text.encode())
    before = _lines(home)
    assert main(["rejects", "inspect", rid, "--home", str(home)]) == ExitCode.OK
    out = capsys.readouterr().out
    assert rid in out
    assert CANARIES[0].marker not in out
    assert main(["rejects", "inspect", rid, "--home", str(home), "--json"]) == ExitCode.OK
    assert json.loads(capsys.readouterr().out)["entry"]["id"] == rid
    assert _lines(home) == before


def test_inspect_unknown_id_is_usage(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["rejects", "inspect", "nope", "--home", str(home)]) == ExitCode.USAGE
    assert "not a rejects id" in capsys.readouterr().err


def test_raw_needs_a_tty_confirmation(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    rid = _put(home, CANARIES[0].text.encode())
    before = _lines(home)
    monkeypatch.setattr(cli, "_stdin_is_tty", lambda: False)
    assert main(["rejects", "inspect", rid, "--raw", "--home", str(home)]) == ExitCode.FAIL_CLOSED
    captured = capsys.readouterr()
    assert CANARIES[0].marker not in captured.out
    assert "confirmation was not given" in captured.err
    assert _lines(home) == before


def test_raw_declined_prints_nothing_and_records_nothing(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    rid = _put(home, CANARIES[0].text.encode())
    before = _lines(home)
    monkeypatch.setattr(cli, "_stdin_is_tty", lambda: True)
    monkeypatch.setattr(cli, "_confirm", lambda question: False)
    assert main(["rejects", "inspect", rid, "--raw", "--home", str(home)]) == ExitCode.FAIL_CLOSED
    assert CANARIES[0].marker not in capsys.readouterr().out
    assert _lines(home) == before


def test_raw_confirmed_prints_bytes_and_chains_store_access(
    home: Path, monkeypatch: pytest.MonkeyPatch, capfdbinary: pytest.CaptureFixture[bytes]
) -> None:
    rid = _put(home, CANARIES[0].text.encode())
    monkeypatch.setattr(cli, "_stdin_is_tty", lambda: True)
    monkeypatch.setattr(cli, "_confirm", lambda question: True)
    assert main(["rejects", "inspect", rid, "--raw", "--home", str(home)]) == ExitCode.OK
    assert CANARIES[0].text.encode() in capfdbinary.readouterr().out
    last = json.loads(_lines(home)[-1])
    assert last["type"] == "agentgovern.store-access.v1"
    assert last["payload"] == {"reject_id": rid, "action": "raw-inspect"}
    assert verify_chain(_lines(home)).intact


def test_requeue_twice_returns_the_same_seq(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rid = _put(home)
    assert main(["rejects", "requeue", rid, "--home", str(home), "--json"]) == ExitCode.OK
    first = json.loads(capsys.readouterr().out)
    count = len(_lines(home))
    assert main(["rejects", "requeue", rid, "--home", str(home), "--json"]) == ExitCode.OK
    second = json.loads(capsys.readouterr().out)
    assert first["already"] is False
    assert second == {**first, "already": True}
    assert len(_lines(home)) == count


def test_requeue_dry_run_changes_nothing(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rid = _put(home)
    before = _lines(home)
    assert main(["rejects", "requeue", rid, "--dry-run", "--home", str(home)]) == ExitCode.OK
    assert _lines(home) == before
    assert "would" in capsys.readouterr().out


def test_appending_commands_fail_fast_while_another_writer_holds_the_lock(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rid = _put(home)
    with open_ledger(home, Config(), guard=_guard()):
        assert main(["rejects", "requeue", rid, "--home", str(home)]) == ExitCode.FAIL_CLOSED
        assert "Another writer holds the ledger lock" in capsys.readouterr().err
        assert main(["rejects", "list", "--home", str(home)]) == ExitCode.OK


def test_clear_needs_a_reason_and_a_confirmation(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _put(home)
    before = _lines(home)
    assert main(["rejects", "clear", "--home", str(home), "--yes"]) == ExitCode.USAGE
    capsys.readouterr()
    monkeypatch.setattr(cli, "_stdin_is_tty", lambda: False)
    assert main(["rejects", "clear", "--reason", "x", "--home", str(home)]) == ExitCode.FAIL_CLOSED
    assert "confirmation was not given" in capsys.readouterr().err
    assert _lines(home) == before
    assert len(list((home / "rejects").glob("*.bin"))) == 1


def test_clear_dry_run_counts_and_changes_nothing(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _put(home)
    _put(home)
    before = _lines(home)
    assert main(["rejects", "clear", "--reason", "x", "--dry-run", "--home", str(home)]) == ExitCode.OK
    assert "2" in capsys.readouterr().out
    assert _lines(home) == before


def test_clear_with_yes_removes_entries_and_chains_them(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    a, b = _put(home), _put(home)
    argv = ["rejects", "clear", "--reason", "tidy", "--yes", "--home", str(home), "--json"]
    assert main(argv) == ExitCode.OK
    assert json.loads(capsys.readouterr().out)["cleared"] == 2
    assert list((home / "rejects").iterdir()) == []
    tail = json.loads(_lines(home)[-1])["payload"]
    assert (tail["action"], tail["count"], tail["reason"], len(tail["digests"])) == ("clear", 2, "tidy", 2)
    assert a != b
    assert verify_chain(_lines(home)).intact


def test_clear_confirmed_at_a_tty(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _put(home)
    monkeypatch.setattr(cli, "_stdin_is_tty", lambda: True)
    monkeypatch.setattr(cli, "_confirm", lambda question: True)
    assert main(["rejects", "clear", "--reason", "x", "--home", str(home)]) == ExitCode.OK
    assert list((home / "rejects").iterdir()) == []


def test_clear_declined_at_a_tty_changes_nothing(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _put(home)
    monkeypatch.setattr(cli, "_stdin_is_tty", lambda: True)
    monkeypatch.setattr(cli, "_confirm", lambda question: False)
    assert main(["rejects", "clear", "--reason", "x", "--home", str(home)]) == ExitCode.FAIL_CLOSED
    assert len(list((home / "rejects").glob("*.bin"))) == 1


def test_clear_of_an_empty_store_is_a_no_op(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    before = _lines(home)
    assert main(["rejects", "clear", "--reason", "x", "--yes", "--home", str(home)]) == ExitCode.OK
    assert "nothing" in capsys.readouterr().out
    assert _lines(home) == before


# ---------------------------------------------------------------- M1-CR-VER-14 / 08


def test_requeue_dry_run_honours_json(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rid = _put(home)
    argv = ["rejects", "requeue", rid, "--dry-run", "--json", "--home", str(home)]
    before = _lines(home)
    assert main(argv) == ExitCode.OK
    out = json.loads(capsys.readouterr().out)
    assert (out["id"], out["dry_run"], out["would_requeue"], out["seq"]) == (rid, True, True, None)
    assert _lines(home) == before
    assert main(["rejects", "requeue", rid, "--home", str(home)]) == ExitCode.OK
    capsys.readouterr()
    assert main(argv) == ExitCode.OK
    out = json.loads(capsys.readouterr().out)
    assert out["would_requeue"] is False
    assert isinstance(out["seq"], int)


@pytest.mark.parametrize("dry", [["--dry-run"], []], ids=["dry-run", "real"])
def test_requeue_of_a_dropped_entry_is_refused(
    home: Path, capsys: pytest.CaptureFixture[str], dry: list[str]
) -> None:
    with open_ledger(home, Config(), guard=_guard()) as ledger:
        rs = rejects.RejectsStore(home, _guard(), max_bytes=1)
        rid = rs.put(ledger, b"too big", source="hook", reason="r").id
    argv = ["rejects", "requeue", rid, *dry, "--json", "--home", str(home)]
    assert main(argv) == ExitCode.USAGE
    got = capsys.readouterr()
    assert got.out == ""
    assert json.loads(got.err)["error"]["reason"] == "reject_not_found"


@pytest.mark.parametrize(
    "reason", [[], ["--reason", ""], ["--reason", "  \t\n "]], ids=["none", "empty", "blank"]
)
def test_clear_refuses_a_missing_or_blank_reason_with_the_envelope(
    home: Path, capsys: pytest.CaptureFixture[str], reason: list[str]
) -> None:
    _put(home)
    before = _lines(home)
    assert main(["rejects", "clear", *reason, "--yes", "--json", "--home", str(home)]) == ExitCode.USAGE
    assert json.loads(capsys.readouterr().err)["error"]["reason"] == "reason_required"
    assert _lines(home) == before


def test_clear_dry_run_honours_json(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _put(home)
    argv = ["rejects", "clear", "--reason", "x", "--dry-run", "--json", "--home", str(home)]
    assert main(argv) == ExitCode.OK
    out = json.loads(capsys.readouterr().out)
    assert (out["dry_run"], out["would_clear"]) == (True, 1)


def test_clear_counts_only_while_holding_the_lock(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _put(home)
    asked: list[str] = []
    refused: list[str] = []

    def confirm(question: str) -> bool:
        asked.append(question)
        try:
            _put(home)  # nobody can add a reject while the question is open
        except AgentgovernError as err:
            refused.append(err.reason)
        return True

    monkeypatch.setattr(cli, "_stdin_is_tty", lambda: True)
    monkeypatch.setattr(cli, "_confirm", confirm)
    assert main(["rejects", "clear", "--reason", "x", "--home", str(home)]) == ExitCode.OK
    assert asked == ["Delete 1 rejected input(s) for good?"]
    assert refused == ["ledger_locked"]


def test_a_bad_entry_is_reported_and_the_rest_still_work(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad, good = _put(home), _put(home)
    (home / "rejects" / f"{bad}.json").write_text('{"size": 1e999}')
    assert main(["rejects", "list", "--home", str(home), "--json"]) == ExitCode.OK
    out = json.loads(capsys.readouterr().out)
    assert [e["id"] for e in out["entries"]] == [good]
    assert [p["file"] for p in out["problems"]] == [f"{bad}.json"]
    assert main(["rejects", "list", "--home", str(home), "--plain"]) == ExitCode.OK
    got = capsys.readouterr()
    assert got.out.split() == [good]
    assert f"{bad}.json" in got.err
    assert main(["rejects", "clear", "--reason", "x", "--yes", "--home", str(home)]) == ExitCode.OK
    got = capsys.readouterr()
    assert "cleared 1 " in got.out
    assert f"{bad}.json" in got.err
