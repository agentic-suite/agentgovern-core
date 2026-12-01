"""Verify report, run filter and store reading (design/ledger.md §13; WBS 1.9a, chain part)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from agentgovern.clock import FakeClock
from agentgovern.errors import AgentgovernError, ExitCode
from agentgovern.record import verify
from agentgovern.record.ledger.envelope import GENESIS_PREV, GENESIS_TYPE, Envelope
from agentgovern.record.ledger.sink import MemorySink
from tests import ledger_vectors as vec

pytestmark = pytest.mark.req("RE-10")

RUN_A = "01JRUNAAAAAAAAAAAAAAAAAAAA"
RUN_CHILD = "01JRUNBBBBBBBBBBBBBBBBBBBB"
RUN_GRANDCHILD = "01JRUNCCCCCCCCCCCCCCCCCCCC"
RUN_OTHER = "01JRUNDDDDDDDDDDDDDDDDDDDD"


def _lines(records: list[dict[str, Any]]) -> list[bytes]:
    return [json.dumps(r).encode() for r in records]


def _chain_with_runs() -> list[dict[str, Any]]:
    """genesis, then events of A, child of A, grandchild, an unrelated run, A again and a run-less event."""
    clock = FakeClock(datetime(2026, 1, 1, tzinfo=UTC))
    plan: list[dict[str, Any] | None] = [
        {"run_id": RUN_A, "parent_run_id": None},
        {"run_id": RUN_CHILD, "parent_run_id": RUN_A},
        {"run_id": RUN_GRANDCHILD, "parent_run_id": RUN_CHILD},
        {"run_id": RUN_OTHER, "parent_run_id": None},
        {"run_id": RUN_A, "parent_run_id": None},
        None,
    ]
    records: list[dict[str, Any]] = []
    prev = GENESIS_PREV
    for seq in range(len(plan) + 1):
        clock.advance(1)
        ctx = None if seq == 0 else plan[seq - 1]
        env = Envelope.build(
            seq=seq,
            ts=clock.now(),
            type=GENESIS_TYPE if seq == 0 else "agentgovern.decision.v1",
            payload={"format": 1} if seq == 0 else {"n": seq, "marker": "PAYLOAD-VALUE"},
            prev_hash=prev,
            ctx=ctx,
        )
        records.append(env.to_dict())
        prev = env.hash
    return records


def _vector(name: str) -> list[bytes]:
    return vec.load_vector(vec.VECTOR_DIR / name)[0]


# --- the golden vectors through the report ----------------------------------------------------


@pytest.mark.parametrize("name", sorted(vec.SPECS))
def test_report_matches_each_vector(name: str) -> None:
    lines, expected = vec.load_vector(vec.VECTOR_DIR / name)
    known = set(expected.get("registered_types", []))
    report = verify.verify_lines(lines, is_registered=(known.__contains__ if known else None))
    doc = report.to_dict()
    assert (doc["verdicts"]["intact"] == "yes") is expected["intact"]
    assert doc["verdicts"]["complete"] == expected["complete"]
    assert doc["first_bad_seq"] == expected["first_bad_seq"]
    assert sorted([b["seq"], b["kind"]] for b in doc["breaks"]) == expected["breaks"]
    assert doc["tombstones"] == expected["tombstones"]
    assert doc["purges"] == expected["purges"]
    assert doc["gaps"] == expected["gaps"]
    assert [[w["seq"], w["kind"]] for w in doc["warnings"]] == expected["warnings"]
    assert int(report.exit_code) == expected["exit"]
    assert doc["exit"] == expected["exit"]


# --- the report shape -------------------------------------------------------------------------


def test_report_fields_and_honest_not_checked() -> None:
    lines = _vector("valid")
    doc = verify.verify_lines(lines).to_dict()
    assert doc["schema"] == "agentgovern.verify.v1"
    assert doc["records"] == 12
    assert doc["range"] == {"first_seq": 0, "last_seq": 11}
    assert doc["format"] == 1
    assert doc["verdicts"]["leak_free"] == "not_checked"
    assert doc["verdicts"]["checkpoints"] == "not_checked"
    assert doc["signature_result"] == "not_checked"
    assert doc["checkpoints"] == []
    assert doc["recorder_state"] is None
    assert doc["truncated_tail"] is None
    assert doc["run"] is None
    assert doc["not_covered"]
    assert "does not prove" in doc["forensic_statement"]
    assert doc["ledger_id"] == json.loads(lines[0])["hash"].removeprefix("sha256:")[:16]
    assert doc["head_hash"] == json.loads(lines[-1])["hash"]


def test_report_carries_no_payload_content() -> None:
    text = json.dumps(verify.verify_lines(_lines(_chain_with_runs())).to_dict())
    assert "PAYLOAD-VALUE" not in text


def test_break_has_detail_and_no_window_yet() -> None:
    doc = verify.verify_lines(_vector("tampered-payload")).to_dict()
    assert len(doc["breaks"]) == 1
    assert doc["breaks"][0]["window"] is None
    assert doc["breaks"][0]["detail"]


def test_empty_stream_is_unreadable() -> None:
    with pytest.raises(AgentgovernError) as err:
        verify.verify_lines([])
    assert err.value.reason == "store_unreadable"
    assert err.value.code == ExitCode.FAIL_CLOSED


def test_unparseable_first_line_has_no_ledger_id() -> None:
    doc = verify.verify_lines([b"not json"]).to_dict()
    assert doc["ledger_id"] is None
    assert doc["format"] is None
    assert doc["breaks"][0]["kind"] == "invalid_record"


# --- torn tail --------------------------------------------------------------------------------


def test_torn_tail_is_incomplete_not_broken() -> None:
    report = verify.verify_lines(_vector("valid"), tail=b'{"seq": 12, "ty')
    doc = report.to_dict()
    assert doc["verdicts"]["intact"] == "yes"
    assert doc["verdicts"]["complete"] == "no"
    assert doc["truncated_tail"] == {"bytes": 15, "after_seq": 11}
    assert report.exit_code == ExitCode.INCOMPLETE


def test_break_outranks_torn_tail() -> None:
    assert verify.verify_lines(_vector("tampered-payload"), tail=b"{").exit_code == ExitCode.INTEGRITY


# --- sink reader ------------------------------------------------------------------------------


def test_verify_sink_reads_through_the_protocol() -> None:
    sink = MemorySink()
    sink.append([line + b"\n" for line in _vector("valid")], sync=False)
    assert verify.verify_sink(sink).exit_code == ExitCode.OK


# --- store directory reader -------------------------------------------------------------------


def _write_segments(ledger: Path, chunks: list[bytes]) -> None:
    ledger.mkdir(parents=True, exist_ok=True)
    for i, chunk in enumerate(chunks, start=1):
        (ledger / f"seg-{i:08d}.jsonl").write_bytes(chunk)


def test_verify_dir_joins_segments_in_order(tmp_path: Path) -> None:
    lines = _vector("valid")
    _write_segments(tmp_path, [b"\n".join(lines[:5]) + b"\n", b"\n".join(lines[5:]) + b"\n"])
    report = verify.verify_dir(tmp_path)
    assert report.to_dict()["records"] == 12
    assert report.exit_code == ExitCode.OK


def test_verify_dir_reports_torn_tail(tmp_path: Path) -> None:
    _write_segments(tmp_path, [b"\n".join(_vector("valid")) + b'\n{"seq": 12, "ty'])
    report = verify.verify_dir(tmp_path)
    assert report.to_dict()["truncated_tail"] == {"bytes": 15, "after_seq": 11}
    assert report.exit_code == ExitCode.INCOMPLETE


def test_verify_dir_sealed_segment_without_newline_is_not_a_torn_tail(tmp_path: Path) -> None:
    lines = _vector("valid")
    _write_segments(tmp_path, [b"\n".join(lines[:5]), b"\n".join(lines[5:]) + b"\n"])
    report = verify.verify_dir(tmp_path)
    assert report.to_dict()["truncated_tail"] is None
    assert report.exit_code == ExitCode.OK  # only the last segment's partial line is a torn tail
    assert report.to_dict()["records"] == 12


def test_verify_dir_missing_or_empty_is_fail_closed(tmp_path: Path) -> None:
    with pytest.raises(AgentgovernError) as err:
        verify.verify_dir(tmp_path / "nope")
    assert err.value.reason == "store_unreadable"
    (tmp_path / "ledger").mkdir()
    with pytest.raises(AgentgovernError) as err2:
        verify.verify_dir(tmp_path / "ledger")
    assert err2.value.code == ExitCode.FAIL_CLOSED


def test_verify_dir_unreadable_file(tmp_path: Path) -> None:
    ledger = tmp_path / "ledger"
    ledger.mkdir()
    (ledger / "seg-00000001.jsonl").mkdir()  # a directory where a file belongs: reading it fails
    with pytest.raises(AgentgovernError) as err:
        verify.verify_dir(ledger)
    assert err.value.reason == "store_unreadable"


def test_verify_dir_never_writes(tmp_path: Path) -> None:
    _write_segments(tmp_path, [b"\n".join(_vector("valid")) + b"\n"])
    before = sorted((p.name, p.stat().st_mtime_ns, p.read_bytes()) for p in tmp_path.iterdir())
    verify.verify_dir(tmp_path)
    assert sorted((p.name, p.stat().st_mtime_ns, p.read_bytes()) for p in tmp_path.iterdir()) == before


# --- --run filter -----------------------------------------------------------------------------


def test_run_includes_children_by_default() -> None:
    doc = verify.verify_lines(_lines(_chain_with_runs()), run=RUN_A).to_dict()
    assert doc["run"]["id"] == RUN_A
    assert doc["run"]["include_children"] is True
    assert doc["run"]["run_ids"] == sorted([RUN_A, RUN_CHILD, RUN_GRANDCHILD])
    assert doc["run"]["records"] == 4
    assert doc["run"]["first_seq"] == 1
    assert doc["run"]["last_seq"] == 5
    assert doc["run"]["types"] == {"agentgovern.decision.v1": 4}


def test_run_no_children() -> None:
    doc = verify.verify_lines(_lines(_chain_with_runs()), run=RUN_A, children=False).to_dict()
    assert doc["run"]["include_children"] is False
    assert doc["run"]["run_ids"] == [RUN_A]
    assert doc["run"]["records"] == 2


def test_run_is_a_filter_not_a_partial_verify() -> None:
    chain = _chain_with_runs()
    chain[4]["payload"]["n"] = 999  # a record of another run is edited
    report = verify.verify_lines(_lines(chain), run=RUN_A)
    assert report.exit_code == ExitCode.INTEGRITY
    assert report.to_dict()["first_bad_seq"] == 4
    assert report.to_dict()["records"] == 7


def test_unknown_run_is_usage() -> None:
    with pytest.raises(AgentgovernError) as err:
        verify.verify_lines(_lines(_chain_with_runs()), run="01JNOSUCHRUN0000000000000A")
    assert err.value.code == ExitCode.USAGE


# --- rendering --------------------------------------------------------------------------------


def test_render_lists_gaps_before_the_not_covered_line() -> None:
    text = verify.render(verify.verify_lines(_vector("gap")))
    assert text.index("gaps") < text.index("not covered")
    assert "6" in text.split("gaps:")[1].splitlines()[0]
    assert "leak_free: not checked" in text
    assert "signature_result: not checked" in text


def test_render_names_the_first_bad_seq() -> None:
    text = verify.render(verify.verify_lines(_vector("tampered-payload")))
    assert "first bad seq: 5" in text
    assert "payload_mismatch" in text


def test_render_plain_is_one_fact_per_line() -> None:
    plain = verify.render(verify.verify_lines(_vector("purged")), plain=True)
    facts = dict(line.split("=", 1) for line in plain.splitlines())
    assert facts["intact"] == "yes"
    assert facts["purges"] == "12"
    assert facts["tombstones"] == "3,4"
    assert facts["signature_result"] == "not_checked"


def test_render_torn_tail_run_and_warnings() -> None:
    lines = _lines(_chain_with_runs())
    text = verify.render(verify.verify_lines(lines, tail=b"xx", run=RUN_A))
    assert "truncated tail: 2 bytes after seq 6" in text
    assert "run: " in text
    known = {GENESIS_TYPE}
    warned = verify.render(verify.verify_lines(lines, is_registered=known.__contains__))
    assert "unregistered_type" in warned
