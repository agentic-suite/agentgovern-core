"""Shadow mode: ``lets_through``, ``audit query --shadow`` and the calibration report (4.3, DE-52, J13).

Design: ``docs/design/decision-controls.md`` §4.2 (semantics), §4.5 (the would-have-blocked report), §4.6
(calibration), owner decisions C3 (what shadow lets through), C6 (the command) and C7 (labels).
"""

from __future__ import annotations

import json
import sqlite3
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from agentgovern import results
from agentgovern.cli import main
from agentgovern.config import Config, Ledger
from agentgovern.decide import shadow
from agentgovern.decision import Outcome
from agentgovern.errors import AgentgovernError, ExitCode
from tests.decide.shadow_support import decision, ledger_records, make_ledger

pytestmark = pytest.mark.req("DE-52")

SINCE_ALL = "2000-01-01"


# ---- lets_through -------------------------------------------------------------------------------


@pytest.mark.parametrize("outcome", list(Outcome))
@pytest.mark.parametrize("flag", [True, False])
def test_lets_through_is_true_only_for_a_shadow_deny_or_ask(outcome: Outcome, flag: bool) -> None:
    expected = flag and outcome in (Outcome.DENY, Outcome.ASK)
    assert shadow.lets_through(decision(outcome, shadow=flag)) is expected


# ---- a ledger of shadow and ordinary decisions ------------------------------------------------------


@pytest.fixture
def store(tmp_path: Path) -> Path:
    path = tmp_path / "store"
    make_ledger(path)
    return path


def run_cli(store: Path, *argv: str, capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    code = main(["audit", "query", "--home", str(store), *argv])
    out = capsys.readouterr()
    return code, out.out, out.err


def doc(store: Path, *argv: str, capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    code, out, err = run_cli(store, "--json", *argv, capsys=capsys)
    assert (code, err) == (0, "")
    parsed = json.loads(out)
    assert isinstance(parsed, dict)
    return parsed


def test_the_ledger_marks_every_shadow_decision_and_only_those(store: Path) -> None:
    kinds = [
        (r["payload"]["decision"]["outcome"], r["payload"]["decision"]["shadow"])
        for r in ledger_records(store)
        if r["type"] in {"agentgovern.decision.evaluated.v1", "agentgovern.denied.v1"}
    ]
    assert kinds == [
        ("deny", True),
        ("ask", True),
        ("allow", True),
        ("deny", False),
        ("allow", False),
        ("deny", True),
    ]


def test_the_would_have_blocked_list_holds_every_shadow_deny_and_ask(
    store: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = doc(store, "--shadow", capsys=capsys)
    assert out["schema"] == "agentgovern.audit-query.v1"
    assert [(r["outcome"], r["matched_rule"], r["action"]) for r in out["rows"]] == [
        ("deny", "deny.writes", "fs.write"),
        ("ask", "ask.shell", "shell.exec_readonly"),
        ("deny", "deny.writes", "fs.write"),
    ]
    assert out["view"] == "would-have-blocked"
    summary = out["summary"]
    assert summary["matched"] == 3
    assert summary["by_outcome"] == {"ask": 1, "deny": 2}
    assert summary["by_rule"] == {"ask.shell": 1, "deny.writes": 2}
    assert summary["by_reason_code"] == {"human_gate_required": 1, "policy_match": 2}
    assert out["records_scanned"] >= 6
    assert out["verified"] is False
    assert "agentgovern verify" in out["note"]


def test_a_row_names_time_session_action_outcome_reason_rule_and_policy(
    store: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first = doc(store, "--shadow", capsys=capsys)["rows"][0]
    assert set(first) == {
        "seq",
        "time",
        "session_id",
        "action",
        "outcome",
        "reason_code",
        "matched_rule",
        "policy_version",
    }
    assert first["session_id"] == "s1"
    assert first["policy_version"] == "7"
    assert first["time"].endswith("Z")
    assert isinstance(first["seq"], int)


def test_all_adds_the_shadow_allows(store: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = doc(store, "--shadow", "--all", capsys=capsys)
    assert out["view"] == "shadow-all"
    assert [r["outcome"] for r in out["rows"]] == ["deny", "ask", "allow", "deny"]
    assert out["summary"]["by_outcome"] == {"allow": 1, "ask": 1, "deny": 2}


def test_a_session_and_a_project_narrow_the_list(store: Path, capsys: pytest.CaptureFixture[str]) -> None:
    only_s2 = doc(store, "--shadow", "--session-id", "s2", capsys=capsys)
    assert [r["session_id"] for r in only_s2["rows"]] == ["s2"]
    here = doc(store, "--shadow", "--project", "/work/p", capsys=capsys)
    assert len(here["rows"]) == 3
    elsewhere = doc(store, "--shadow", "--project", "/elsewhere", capsys=capsys)
    assert elsewhere["rows"] == []
    assert elsewhere["summary"]["matched"] == 0


def test_since_is_inclusive_and_until_is_exclusive(store: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rows = doc(store, "--shadow", capsys=capsys)["rows"]
    second = rows[1]["time"]
    third = rows[2]["time"]
    assert [r["time"] for r in doc(store, "--shadow", "--since", second, capsys=capsys)["rows"]] == [
        second,
        third,
    ]
    assert [r["time"] for r in doc(store, "--shadow", "--until", second, capsys=capsys)["rows"]] == [
        rows[0]["time"]
    ]
    assert (
        len(doc(store, "--shadow", "--since", SINCE_ALL, "--until", "2999-01-01", capsys=capsys)["rows"]) == 3
    )
    assert doc(store, "--shadow", "--since", "2999-01-01", capsys=capsys)["rows"] == []


def test_a_time_may_carry_an_offset(store: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rows = doc(store, "--shadow", capsys=capsys)["rows"]
    assert len(doc(store, "--shadow", "--since", "2026-12-03T05:00:00-07:00", capsys=capsys)["rows"]) == len(
        rows
    )
    assert doc(store, "--shadow", "--since", "2026-12-03T14:00:00+01:00", capsys=capsys)["rows"] == []


def test_limit_shows_the_first_rows_and_the_summary_still_counts_all(
    store: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = doc(store, "--shadow", "--limit", "2", capsys=capsys)
    assert len(out["rows"]) == 2
    assert out["shown"] == 2
    assert out["summary"]["matched"] == 3
    assert out["truncated"] is True


def test_the_text_form_says_it_is_not_verified_and_lists_each_row(
    store: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _ = run_cli(store, "--shadow", capsys=capsys)
    assert code == 0
    assert "not verified; run `agentgovern verify`" in out
    assert "deny.writes" in out
    assert "ask.shell" in out
    assert "fs.write" in out
    assert "3 would have been blocked" in out


def test_the_text_form_of_all_shadow_records_says_when_it_shows_fewer_than_it_found(
    store: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _ = run_cli(store, "--shadow", "--all", "--limit", "1", capsys=capsys)
    assert code == 0
    assert "4 shadow records" in out
    assert "showing 1 of 4" in out
    assert "would have been blocked" not in out


def test_the_store_is_found_by_the_environment_when_no_home_is_given(
    store: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENTGOVERN_HOME", str(store))
    code = main(["audit", "query", "--shadow", "--json"])
    assert code == 0
    assert len(json.loads(capsys.readouterr().out)["rows"]) == 3


def test_the_text_form_of_an_empty_result_says_so(store: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = run_cli(store, "--shadow", "--project", "/elsewhere", capsys=capsys)
    assert code == 0
    assert "No shadow record matched" in out
    assert "not verified" in out


def test_a_ledger_with_no_shadow_record_gives_an_empty_list(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from tests.decide.shadow_support import ScriptedDecider, read_call, send  # noqa: PLC0415
    from tests.intake.hook_support import rig  # noqa: PLC0415

    with rig(tmp_path / "s", decider=ScriptedDecider({})) as r:
        send(r, read_call(1))
    out = doc(tmp_path / "s", "--shadow", capsys=capsys)
    assert out["rows"] == []
    assert out["records_scanned"] >= 1


def test_a_sqlite_ledger_is_read_too(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "store"
    make_ledger(path, Config(ledger=Ledger(sink="sqlite")))
    assert (path / "ledger" / "ledger.db").is_file()
    out = doc(path, "--shadow", capsys=capsys)
    assert [r["outcome"] for r in out["rows"]] == ["deny", "ask", "deny"]


# ---- failures: never a partial list shown as complete ------------------------------------------------


def test_a_store_with_no_ledger_is_exit_4(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, err = run_cli(tmp_path / "nothing", "--shadow", capsys=capsys)
    assert (code, out) == (int(ExitCode.FAIL_CLOSED), "")
    assert err


def test_a_line_that_cannot_be_read_is_exit_4_not_a_short_list(
    store: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    segment = sorted((store / "ledger").glob("seg-*.jsonl"))[0]
    lines = segment.read_bytes().split(b"\n")
    lines.insert(2, b"{not json")
    segment.write_bytes(b"\n".join(lines))
    code, out, err = run_cli(store, "--shadow", capsys=capsys)
    assert (code, out) == (int(ExitCode.FAIL_CLOSED), "")
    assert "could not be read" in err


def test_a_sqlite_ledger_that_cannot_be_read_is_exit_4(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "store"
    make_ledger(path, Config(ledger=Ledger(sink="sqlite")))
    db = path / "ledger" / "ledger.db"
    con = sqlite3.connect(db)
    con.execute("DROP TABLE records")
    con.commit()
    con.close()
    code, _, _ = run_cli(path, "--shadow", capsys=capsys)
    assert code == int(ExitCode.FAIL_CLOSED)


def test_a_record_with_no_decision_in_it_is_skipped_not_an_error(
    store: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = doc(store, "--shadow", capsys=capsys)  # the genesis, session and result records carry none
    assert out["records_scanned"] == len(ledger_records(store))
    assert len(out["rows"]) == 3


@pytest.mark.parametrize(
    "argv",
    [
        [],  # neither --shadow nor --calibration
        ["--all"],
        ["--labels", "x"],
        ["--out", "x"],
        ["--shadow", "--labels", "x"],
        ["--shadow", "--out", "x"],
        ["--shadow", "--since", "yesterday"],
        ["--shadow", "--until", "2026-13-45"],
        ["--shadow", "--since", "2026-12-03T10:00:00"],  # no zone, so no guess
        ["--shadow", "--limit", "0"],
        ["--shadow", "--limit", "many"],
        ["--shadow", "--limit", "\u00b2"],  # a digit to isdigit() that int() refuses (M4-CR-DEC-4)
        ["--calibration", "--limit", "5"],
    ],
)
def test_bad_input_is_exit_2_and_nothing_is_read(
    store: Path, capsys: pytest.CaptureFixture[str], argv: list[str]
) -> None:
    code, out, err = run_cli(store, *argv, capsys=capsys)
    assert (code, out) == (int(ExitCode.USAGE), "")
    assert err


HOSTILE_SESSION = "s\x1b[31m\n999\t2030-01-01\tx\u202ey"


def test_the_text_form_escapes_what_a_terminal_would_act_on(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A session id comes from the harness: a newline or tab in it must not forge a row, an ESC must not
    reach the terminal (M4-CR-DEC-3). ``--json`` already escapes it."""
    from tests.decide.shadow_support import SHADOW_TABLE, ScriptedDecider, send, write_call  # noqa: PLC0415
    from tests.intake.hook_support import rig  # noqa: PLC0415

    store = tmp_path / "store"
    with rig(store, decider=ScriptedDecider(SHADOW_TABLE)) as r:
        send(r, write_call(1, session=HOSTILE_SESSION))
    code, out, err = run_cli(store, "--shadow", capsys=capsys)
    assert (code, err) == (0, "")
    assert all(c.isprintable() or c in "\n\t" for c in out)
    assert "\x1b" not in out
    assert len([line for line in out.splitlines() if line.startswith(("1\t", "999\t"))]) == 1  # one row
    assert "s\\x1b[31m\\n999\\t2030-01-01\\tx\\u202ey" in out
    parsed = doc(store, "--shadow", capsys=capsys)
    assert parsed["rows"][0]["session_id"] == HOSTILE_SESSION


# ---- calibration ---------------------------------------------------------------------------------------


def rows_of(store: Path, capsys: pytest.CaptureFixture[str]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = doc(store, "--shadow", "--all", capsys=capsys)["rows"]
    return rows


def write_labels(path: Path, labels: dict[int, str]) -> Path:
    path.write_text("".join(json.dumps({"record": k, "label": v}) + "\n" for k, v in labels.items()))
    return path


def calibration(store: Path, *argv: str, capsys: pytest.CaptureFixture[str]) -> results.Results:
    code, out, err = run_cli(store, "--calibration", *argv, capsys=capsys)
    assert (code, err) == (0, "")
    parsed: results.Results = results.Results.model_validate_json(out)
    return parsed


def metric(res: results.Results, name: str) -> results.Metric | None:
    found = [m for m in res.metrics if m.name == name]
    return found[0] if found else None


def test_calibration_without_labels_reports_counts_and_omits_the_rates(
    store: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    res = calibration(store, capsys=capsys)
    assert res.schema_ == "agentgovern.results.v1"
    assert res.experiment == "shadow-calibration"
    assert res.n == 4  # the shadow records in range, allows too
    counts = {m.name: m.value for m in res.metrics}
    assert counts["would_block"] == 3
    assert counts["would_allow"] == 1
    assert counts["labelled_would_block"] == 0
    assert counts["labelled_would_allow"] == 0
    assert metric(res, "false_block_rate") is None  # omitted, never 0
    assert metric(res, "miss_rate") is None
    assert res.does_not_prove
    assert any("false_block_rate is not reported" in line for line in res.does_not_prove)


def test_calibration_is_a_results_document_with_does_not_prove(
    store: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    res = calibration(store, capsys=capsys)
    text = results.to_text(res)
    assert json.loads(text)["does_not_prove"]
    assert all(line.strip() for line in res.does_not_prove)
    joined = " ".join(res.does_not_prove)
    assert "label" in joined
    assert "adapt" in joined


def test_calibration_computes_both_rates_from_a_labels_file(
    store: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rows = rows_of(store, capsys)
    by_seq = {r["seq"]: r["outcome"] for r in rows}
    deny1, ask, allow, deny2 = [r["seq"] for r in rows]
    labels = write_labels(
        tmp_path / "labels.jsonl",
        {deny1: "ok", ask: "should_block", deny2: "should_block", allow: "should_block"},
    )
    assert by_seq[allow] == "allow"
    res = calibration(store, "--labels", str(labels), capsys=capsys)
    counts = {m.name: m.value for m in res.metrics}
    assert counts["labelled_would_block"] == 3
    assert counts["labelled_would_allow"] == 1
    false_block = metric(res, "false_block_rate")
    miss = metric(res, "miss_rate")
    assert false_block is not None
    assert miss is not None
    assert (false_block.value, false_block.n) == (Decimal("0.3333"), 3)  # 1 of the 3 blocked calls was fine
    assert (miss.value, miss.n) == (Decimal("1.0000"), 1)  # the one allowed call should have been blocked
    assert false_block.ci_method == "wilson-95"
    assert miss.ci_method == "wilson-95"
    for m in (false_block, miss):
        assert m.ci_low is not None
        assert m.ci_high is not None
        assert Decimal(0) <= m.ci_low <= m.value <= m.ci_high <= Decimal(1)


def test_a_rate_with_nothing_labelled_behind_it_is_omitted(
    store: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rows = rows_of(store, capsys)
    labels = write_labels(tmp_path / "labels.jsonl", {rows[0]["seq"]: "ok"})  # only a would-block call
    res = calibration(store, "--labels", str(labels), capsys=capsys)
    assert metric(res, "false_block_rate") is not None
    assert metric(res, "miss_rate") is None
    only_allow = write_labels(tmp_path / "l2.jsonl", {rows[2]["seq"]: "ok"})
    res = calibration(store, "--labels", str(only_allow), capsys=capsys)
    assert metric(res, "false_block_rate") is None
    miss = metric(res, "miss_rate")
    assert miss is not None
    assert miss.value == Decimal("0.0000")  # labelled, and none was missed: a real 0


def test_a_label_for_a_record_that_is_not_in_range_is_counted_not_applied(
    store: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rows = rows_of(store, capsys)
    labels = write_labels(tmp_path / "labels.jsonl", {rows[0]["seq"]: "ok", 999_999: "should_block"})
    res = calibration(store, "--labels", str(labels), capsys=capsys)
    unmatched = metric(res, "unmatched_labels")
    assert unmatched is not None
    assert unmatched.value == 1
    assert metric(res, "false_block_rate") is not None


def test_calibration_honours_the_range(store: Path, capsys: pytest.CaptureFixture[str]) -> None:
    res = calibration(store, "--session-id", "s2", capsys=capsys)
    counts = {m.name: m.value for m in res.metrics}
    assert res.n == 1
    assert counts["would_block"] == 1
    assert counts["would_allow"] == 0


def test_calibration_of_an_empty_range_has_no_rates_and_still_says_what_it_does_not_prove(
    store: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    res = calibration(store, "--project", "/elsewhere", capsys=capsys)
    assert res.n == 0
    assert metric(res, "false_block_rate") is None
    assert metric(res, "miss_rate") is None
    assert res.does_not_prove


def test_out_writes_the_report_file_and_prints_where(
    store: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "report.json"
    code, out, err = run_cli(store, "--calibration", "--out", str(target), capsys=capsys)
    assert (code, err) == (0, "")
    assert str(target) in out
    written = results.Results.model_validate_json(target.read_text())
    assert written.experiment == "shadow-calibration"
    assert target.read_text() == results.to_text(written)


def test_out_that_cannot_be_written_is_exit_2(
    store: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _, err = run_cli(
        store, "--calibration", "--out", str(tmp_path / "no" / "dir" / "r.json"), capsys=capsys
    )
    assert code == int(ExitCode.USAGE)
    assert "could not be written" in err


@pytest.mark.parametrize(
    "content",
    [
        "not json\n",
        "[1, 2]\n",
        '{"record": 1}\n',
        '{"record": "1", "label": "ok"}\n',
        '{"record": true, "label": "ok"}\n',
        '{"record": 1, "label": "maybe"}\n',
        '{"record": 1, "label": "ok", "extra": 1}\n',
        '{"record": 1, "label": "ok"}\n{"record": 1, "label": "should_block"}\n',
    ],
)
def test_a_bad_labels_file_is_exit_2(
    store: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], content: str
) -> None:
    path = tmp_path / "labels.jsonl"
    path.write_text(content)
    code, out, err = run_cli(store, "--calibration", "--labels", str(path), capsys=capsys)
    assert (code, out) == (int(ExitCode.USAGE), "")
    assert "labels" in err


def test_a_missing_labels_file_is_exit_2(
    store: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _, err = run_cli(store, "--calibration", "--labels", str(tmp_path / "gone"), capsys=capsys)
    assert code == int(ExitCode.USAGE)
    assert "labels" in err


def test_blank_lines_in_a_labels_file_are_fine_and_a_repeat_of_the_same_label_too(
    store: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rows = rows_of(store, capsys)
    seq = rows[0]["seq"]
    path = tmp_path / "labels.jsonl"
    line = json.dumps({"record": seq, "label": "ok"})
    path.write_text(f"\n{line}\n\n{line}\n")
    res = calibration(store, "--labels", str(path), capsys=capsys)
    assert {m.name: m.value for m in res.metrics}["labelled_would_block"] == 1


# ---- the pure parts -------------------------------------------------------------------------------------


def test_calibrate_is_a_pure_function_of_rows_and_labels() -> None:
    rows = [
        shadow.Row(1, "t", "s", "/p", "fs.write", "deny", "policy_match", "r", "1"),
        shadow.Row(2, "t", "s", "/p", "fs.write", "deny", "policy_match", "r", "1"),
        shadow.Row(3, "t", "s", "/p", "fs.read", "allow", "policy_match", "r", "1"),
    ]
    res = shadow.calibrate(rows, {1: "ok", 2: "ok", 3: "ok"}, generated_at="2026-12-10T00:00:00Z")
    assert res.generated_at == "2026-12-10T00:00:00Z"
    fb = metric(res, "false_block_rate")
    assert fb is not None
    assert fb.value == Decimal("1.0000")
    again = shadow.calibrate(rows, {1: "ok", 2: "ok", 3: "ok"}, generated_at="2026-12-10T00:00:00Z")
    assert results.to_text(res) == results.to_text(again)


def test_a_wilson_interval_for_no_hits_and_all_hits_stays_inside_zero_and_one() -> None:
    low, high = shadow.wilson(0, 5)
    assert low == Decimal("0.0000")
    assert Decimal(0) < high < Decimal(1)
    low, high = shadow.wilson(5, 5)
    assert high == Decimal("1.0000")
    assert Decimal(0) < low < Decimal(1)
    low, high = shadow.wilson(1, 3)
    assert (low, high) == (Decimal("0.0615"), Decimal("0.7923"))


def test_parse_time_gives_the_ledger_form() -> None:
    assert shadow.parse_time("2026-12-03") == "2026-12-03T00:00:00.000000Z"
    assert shadow.parse_time("2026-12-03T12:00:00Z") == "2026-12-03T12:00:00.000000Z"
    assert shadow.parse_time("2026-12-03T12:00:00+02:00") == "2026-12-03T10:00:00.000000Z"
    with pytest.raises(ValueError, match="zone"):
        shadow.parse_time("2026-12-03T12:00:00")


def test_scan_of_an_unreadable_line_raises_store_unreadable() -> None:
    with pytest.raises(AgentgovernError) as raised:
        shadow.scan([b"{nope"], shadow.Filters())
    assert raised.value.reason == "store_unreadable"
    assert raised.value.code is ExitCode.FAIL_CLOSED


def test_scan_skips_records_without_a_decision_object() -> None:
    lines = [
        json.dumps(
            {"seq": 0, "ts": "t", "type": "agentgovern.denied.v1", "ctx": None, "payload": None}
        ).encode(),
        json.dumps(
            {"seq": 1, "ts": "t", "type": "agentgovern.denied.v1", "ctx": None, "payload": {}}
        ).encode(),
        json.dumps(
            {"seq": 2, "ts": "t", "type": "other.v1", "ctx": None, "payload": {"decision": {}}}
        ).encode(),
        json.dumps(
            {
                "seq": 3,
                "ts": "t",
                "type": "agentgovern.denied.v1",
                "ctx": None,
                "payload": {"decision": {"shadow": True}},
            }
        ).encode(),
    ]
    found = shadow.scan(lines, shadow.Filters())
    assert found.scanned == 4
    assert found.rows == []  # the last has no outcome, so it is not a decision record


def test_scan_reads_a_row_with_missing_optional_fields() -> None:
    body = {"decision": {"shadow": True, "outcome": "deny", "reason_code": "x"}}
    line = json.dumps(
        {
            "seq": 5,
            "ts": "2026-12-03T12:00:00.000000Z",
            "type": "agentgovern.denied.v1",
            "ctx": None,
            "payload": body,
        }
    )
    (row,) = shadow.scan([line.encode()], shadow.Filters()).rows
    assert (row.action, row.matched_rule, row.policy_version, row.session_id, row.project) == (
        "unknown",
        None,
        None,
        None,
        None,
    )
