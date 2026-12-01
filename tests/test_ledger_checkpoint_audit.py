"""The cross-check on its own, and start-up catch-up and write-once edge cases (design §8, §13.2; WBS 1.6)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from agentgovern.record.ledger import checkpoint as cp
from agentgovern.record.ledger.envelope import GENESIS_PREV, GENESIS_TYPE, Envelope
from agentgovern.record.ledger.jsonl import JsonlSink
from agentgovern.record.ledger.sqlite import DB_NAME, SqliteSink
from tests.checkpoint_support import SINKS, TYPE, fill, open_ledger

pytestmark = pytest.mark.req("RE-7")

AT = "2026-01-01T00:00:00.000000Z"
OTHER = "sha256:" + "9" * 64


def _chain_lines(n: int) -> list[bytes]:
    out: list[bytes] = []
    prev = GENESIS_PREV
    for seq in range(n):
        env = Envelope.build(
            seq=seq,
            ts=AT,
            type=GENESIS_TYPE if seq == 0 else TYPE,
            payload={"format": 1} if seq == 0 else {"n": seq},
            prev_hash=prev,
        )
        out.append(env.to_line().rstrip(b"\n"))
        prev = env.hash
    return out


def _hash_at(lines: list[bytes], seq: int) -> str:
    return str(json.loads(lines[seq])["hash"])


def _seal(ident: str, first: int, last: int, head: str, anchor: str) -> cp.Segment:
    return cp.Segment(
        id=ident, first_seq=first, last_seq=last, head_hash=head, anchor_prev=anchor, sealed_at=AT
    )


# ---------------------------------------------------------------- audit


def test_audit_accepts_seals_that_match_the_chain() -> None:
    lines = _chain_lines(6)
    seals = [
        _seal("00000001", 0, 2, _hash_at(lines, 2), GENESIS_PREV),
        _seal("00000002", 3, 5, _hash_at(lines, 5), _hash_at(lines, 2)),
    ]
    found = cp.audit(lines, cp.Sidecars(seals=seals), [("00000001", 3), ("00000002", 3)])
    assert found.breaks == []


def test_audit_names_a_seal_without_a_file_and_a_seal_beyond_the_chain() -> None:
    lines = _chain_lines(3)
    seals = [_seal("00000002", 3, 9, OTHER, _hash_at(lines, 2))]
    found = cp.audit(lines, cp.Sidecars(seals=seals), [("00000001", 3)])
    assert {"segment_missing", "chain_shorter_than_seal"} <= {b.kind for b in found.breaks}


def test_audit_checks_that_logical_seals_run_on_without_a_gap() -> None:
    lines = _chain_lines(6)
    seals = [_seal("00000002", 3, 5, _hash_at(lines, 5), _hash_at(lines, 2))]  # no segment 1
    found = cp.audit(lines, cp.Sidecars(seals=seals))
    assert "segment_range_mismatch" in {b.kind for b in found.breaks}


def test_audit_names_a_checkpoint_count_that_is_not_seq_plus_one() -> None:
    lines = _chain_lines(3)
    point = cp.Checkpoint(seq=2, head_hash=_hash_at(lines, 2), count=9, at=AT)
    found = cp.audit(lines, cp.Sidecars(checkpoints=[point]))
    assert [b.kind for b in found.breaks] == ["checkpoint_count_mismatch"]


def test_audit_reports_a_stored_line_that_is_not_json_and_keeps_going() -> None:
    lines = _chain_lines(3)
    lines[1] = b"not json"
    found = cp.audit(lines, cp.Sidecars())
    assert found.breaks[0].kind == "invalid_record"


def test_a_seal_whose_name_and_body_disagree_is_a_problem() -> None:
    body = _seal("00000002", 0, 1, OTHER, GENESIS_PREV).to_body()
    side = cp.parse_sidecars([], [("00000001", body)])
    assert side.seals == []
    assert "the body says id 00000002" in side.problems[0]


def test_segment_subject_and_core() -> None:
    seg = _seal("00000001", 0, 1, OTHER, GENESIS_PREV)
    assert seg.subject()["id"] == "00000001"
    assert seg.core()[:3] == ("00000001", 0, 1)


def test_a_body_that_is_json_but_not_a_checkpoint_names_the_field() -> None:
    with pytest.raises(ValueError, match="checkpoint is not valid: head_hash"):
        cp.parse_checkpoint(b'{"seq":1,"head_hash":"x","count":2,"at":"y"}')


def test_an_unreadable_database_is_a_problem_not_a_crash(tmp_path: Path) -> None:
    (tmp_path / DB_NAME).write_bytes(b"this is not a database" * 100)
    assert cp.read_sidecars(tmp_path).problems[0].startswith("store_unreadable")
    assert cp.check_directory(tmp_path).unreadable


# ---------------------------------------------------------------- start-up catch-up and write-once


def test_a_segment_already_full_at_start_is_sealed_at_the_tip(tmp_path: Path) -> None:
    """kill -9 after the checkpoint that filled the segment, before the rotation."""
    with open_ledger(tmp_path, "jsonl", every=5, segment_checkpoints=99) as ledger:
        fill(ledger, 10)
        tip = ledger.tip
    assert tip is not None
    assert cp.read_sidecars(tmp_path).seals == []
    with open_ledger(tmp_path, "jsonl", every=5, segment_checkpoints=2) as ledger:
        assert ledger.health.state == "recording"
    (seal,) = cp.read_sidecars(tmp_path).seals
    assert (seal.first_seq, seal.last_seq, seal.head_hash) == (0, 9, tip.hash)


@pytest.mark.parametrize("kind", SINKS)
def test_a_checkpoint_already_stored_with_the_same_content_is_accepted(
    tmp_path: Path, kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=99) as ledger:
        fill(ledger, 4)
        real = ledger.sink.put_checkpoint  # type: ignore[attr-defined]

        def put_then_report_existing(seq: int, body: bytes) -> bytes | None:
            real(seq, body)
            return body

        monkeypatch.setattr(ledger.sink, "put_checkpoint", put_then_report_existing)
        fill(ledger, 5)
        assert ledger.health.state == "recording"


@pytest.mark.parametrize("kind", SINKS)
@pytest.mark.parametrize("stored", [b"{broken", None])
def test_a_checkpoint_stored_with_other_content_stops_the_writer(
    tmp_path: Path, kind: str, monkeypatch: pytest.MonkeyPatch, stored: bytes | None
) -> None:
    other = cp.Checkpoint(seq=4, head_hash=OTHER, count=5, at=AT).to_body()
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=99) as ledger:
        fill(ledger, 4)
        monkeypatch.setattr(ledger.sink, "put_checkpoint", lambda seq, body: stored or other)
        fill(ledger, 5)
        assert ledger.health.state == "stopped"
        assert "checkpoint_head_mismatch" in ledger.health.detail


@pytest.mark.parametrize("kind", SINKS)
@pytest.mark.parametrize("stored", [b"{broken", None])
def test_a_seal_stored_with_other_content_stops_the_writer(
    tmp_path: Path, kind: str, monkeypatch: pytest.MonkeyPatch, stored: bytes | None
) -> None:
    other = _seal("00000001", 0, 9, OTHER, GENESIS_PREV).to_body()
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=2) as ledger:
        fill(ledger, 9)
        monkeypatch.setattr(ledger.sink, "put_seal", lambda ident, body: stored or other)
        fill(ledger, 10)
        assert ledger.health.state == "stopped"
        assert "segment_head_mismatch" in ledger.health.detail


def test_a_seal_stored_with_other_content_at_start_stops_the_writer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with open_ledger(tmp_path, "jsonl", every=5, segment_checkpoints=2) as ledger:
        fill(ledger, 12)
    (tmp_path / "seg-00000001.seal.json").unlink()
    other = _seal("00000001", 0, 9, OTHER, GENESIS_PREV).to_body()
    monkeypatch.setattr(JsonlSink, "put_seal", lambda self, ident, body: other)
    with open_ledger(tmp_path, "jsonl", every=5, segment_checkpoints=2) as ledger:
        assert ledger.health.state == "stopped"


@pytest.mark.parametrize("kind", SINKS)
def test_a_sidecar_that_cannot_be_written_at_start_degrades(
    tmp_path: Path, kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=99) as ledger:
        fill(ledger, 5)
    if kind == "jsonl":
        (tmp_path / "checkpoints" / "cp-000000000004.json").unlink()
    else:
        con = sqlite3.connect(tmp_path / DB_NAME)
        con.execute("DELETE FROM checkpoints")
        con.commit()
        con.close()

    def boom(self: object, seq: int, body: bytes) -> bytes | None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(JsonlSink if kind == "jsonl" else SqliteSink, "put_checkpoint", boom)
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=99) as ledger:
        assert (ledger.health.state, ledger.health.reason) == ("degraded", "store_full")
