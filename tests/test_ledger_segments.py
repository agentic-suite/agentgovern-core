"""Segments: rotation at a checkpoint boundary, seals, crash recovery (design §8.2, Q6; WBS 1.6)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from agentgovern.record.ledger import checkpoint as cp
from agentgovern.record.ledger.chain import verify_chain
from agentgovern.record.ledger.envelope import GENESIS_PREV
from agentgovern.record.ledger.sqlite import DB_NAME
from agentgovern.record.ledger.writer import NewRecord
from tests.checkpoint_support import SINKS, TYPE, fill, open_ledger, segment_file

pytestmark = pytest.mark.req("RE-7")


def _lines(ledger_dir: Path, kind: str) -> list[bytes]:
    if kind == "jsonl":
        return [ln for p in sorted(ledger_dir.glob("seg-*.jsonl")) for ln in p.read_bytes().splitlines()]
    con = sqlite3.connect(ledger_dir / DB_NAME)
    try:
        return [bytes(r[0]) for r in con.execute("SELECT line FROM records ORDER BY seq")]
    finally:
        con.close()


@pytest.mark.parametrize("kind", SINKS)
def test_the_segment_is_sealed_at_the_checkpoint_that_fills_it(tmp_path: Path, kind: str) -> None:
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=2) as ledger:
        fill(ledger, 9)
        assert cp.read_sidecars(tmp_path).seals == []  # one checkpoint, not yet two
        fill(ledger, 10)
        tip = ledger.tip
    assert tip is not None
    (seal,) = cp.read_sidecars(tmp_path).seals
    assert (seal.id, seal.first_seq, seal.last_seq) == ("00000001", 0, 9)
    assert seal.head_hash == tip.hash
    assert seal.anchor_prev == GENESIS_PREV
    assert seal.sig is None


@pytest.mark.parametrize("kind", SINKS)
def test_the_chain_is_one_chain_across_segments(tmp_path: Path, kind: str) -> None:
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=2) as ledger:
        fill(ledger, 27)
    seals = cp.read_sidecars(tmp_path).seals
    assert [(s.id, s.first_seq, s.last_seq) for s in seals] == [("00000001", 0, 9), ("00000002", 10, 19)]
    assert seals[1].anchor_prev == seals[0].head_hash  # a later segment anchors to its predecessor's head
    lines = _lines(tmp_path, kind)
    assert len(lines) == 27
    assert verify_chain(lines).intact
    if kind == "jsonl":
        assert len(segment_file(tmp_path, 1).read_bytes().splitlines()) == 10
        assert len(segment_file(tmp_path, 2).read_bytes().splitlines()) == 10
        assert len(segment_file(tmp_path, 3).read_bytes().splitlines()) == 7


def test_a_sealed_jsonl_segment_is_not_written_again(tmp_path: Path) -> None:
    with open_ledger(tmp_path, "jsonl", every=5, segment_checkpoints=2) as ledger:
        fill(ledger, 10)
        before = segment_file(tmp_path, 1).read_bytes()
        fill(ledger, 14)
    assert segment_file(tmp_path, 1).read_bytes() == before
    assert segment_file(tmp_path, 2).is_file()


def test_the_seal_file_is_owner_only_and_named_for_its_segment(tmp_path: Path) -> None:
    import stat  # noqa: PLC0415

    with open_ledger(tmp_path, "jsonl", every=5, segment_checkpoints=2) as ledger:
        fill(ledger, 10)
    path = tmp_path / "seg-00000001.seal.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


@pytest.mark.parametrize("kind", SINKS)
def test_rotation_by_size(tmp_path: Path, kind: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cp, "SEGMENT_MAX_BYTES", 1)
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=99) as ledger:
        fill(ledger, 10)
    assert [(s.first_seq, s.last_seq) for s in cp.read_sidecars(tmp_path).seals] == [(0, 4), (5, 9)]


@pytest.mark.parametrize("kind", SINKS)
def test_a_batch_that_crosses_the_boundary_rotates_at_its_end(tmp_path: Path, kind: str) -> None:
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=1) as ledger:
        fill(ledger, 3)
        ledger.append_batch([NewRecord(TYPE, {"n": i}) for i in (3, 4, 5, 6)])  # boundary 4 is mid-batch
        tip = ledger.tip
    assert tip is not None
    (seal,) = cp.read_sidecars(tmp_path).seals
    assert (seal.first_seq, seal.last_seq, seal.head_hash) == (0, 6, tip.hash)  # never splits a batch


@pytest.mark.parametrize("kind", SINKS)
def test_reopening_appends_to_the_open_segment(tmp_path: Path, kind: str) -> None:
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=2) as ledger:
        fill(ledger, 13)
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=2) as ledger:
        assert ledger.health.state == "recording"
        fill(ledger, 21)
        assert ledger.health.state == "recording"
    assert [(s.first_seq, s.last_seq) for s in cp.read_sidecars(tmp_path).seals] == [(0, 9), (10, 19)]
    assert verify_chain(_lines(tmp_path, kind)).intact


def test_a_seal_lost_after_the_new_segment_was_made_is_rebuilt_at_start(tmp_path: Path) -> None:
    """kill -9 between creating the next segment file and writing the seal."""
    with open_ledger(tmp_path, "jsonl", every=5, segment_checkpoints=2) as ledger:
        fill(ledger, 12)
    seal_path = tmp_path / "seg-00000001.seal.json"
    original = seal_path.read_bytes()
    seal_path.unlink()
    with open_ledger(tmp_path, "jsonl", every=5, segment_checkpoints=2) as ledger:
        assert ledger.health.state == "recording"
    assert seal_path.read_bytes() == original


def test_a_seal_written_before_the_new_segment_file_gets_its_file_at_start(tmp_path: Path) -> None:
    with open_ledger(tmp_path, "jsonl", every=5, segment_checkpoints=2) as ledger:
        fill(ledger, 10)
    segment_file(tmp_path, 2).unlink()
    with open_ledger(tmp_path, "jsonl", every=5, segment_checkpoints=2) as ledger:
        assert ledger.health.state == "recording"
        fill(ledger, 12)
    assert len(segment_file(tmp_path, 2).read_bytes().splitlines()) == 2
    assert verify_chain(_lines(tmp_path, "jsonl")).intact


@pytest.mark.parametrize("kind", SINKS)
def test_a_seal_that_disagrees_with_the_chain_stops_the_writer(tmp_path: Path, kind: str) -> None:
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=2) as ledger:
        fill(ledger, 12)
    _edit_seal(tmp_path, kind, head_hash="sha256:" + "c" * 64)
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=2) as ledger:
        assert ledger.health.state == "stopped"
        assert "segment_head_mismatch" in ledger.health.detail


@pytest.mark.parametrize("kind", SINKS)
def test_a_seal_with_a_wrong_anchor_stops_the_writer(tmp_path: Path, kind: str) -> None:
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=2) as ledger:
        fill(ledger, 22)
    _edit_seal(tmp_path, kind, anchor_prev="sha256:" + "d" * 64, which=2)
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=2) as ledger:
        assert ledger.health.state == "stopped"
        assert "segment_anchor_mismatch" in ledger.health.detail


def test_a_jsonl_segment_that_lost_a_line_no_longer_matches_its_seal(tmp_path: Path) -> None:
    with open_ledger(tmp_path, "jsonl", every=5, segment_checkpoints=2) as ledger:
        fill(ledger, 12)
    path = segment_file(tmp_path, 1)
    path.write_bytes(b"".join(ln + b"\n" for ln in path.read_bytes().splitlines()[:-1]))
    with open_ledger(tmp_path, "jsonl", every=5, segment_checkpoints=2) as ledger:
        assert ledger.health.state == "stopped"


def test_seals_that_do_not_follow_each_other_stop_the_writer(tmp_path: Path) -> None:
    with open_ledger(tmp_path, "jsonl", every=5, segment_checkpoints=2) as ledger:
        fill(ledger, 22)
    (tmp_path / "seg-00000001.seal.json").unlink()
    (tmp_path / "seg-00000001.seal.json").write_bytes(
        cp.Segment(
            id="00000001",
            first_seq=0,
            last_seq=8,
            head_hash="sha256:" + "e" * 64,
            anchor_prev=GENESIS_PREV,
            sealed_at="2026-11-30T12:00:00.000000Z",
        ).to_body()
    )
    with open_ledger(tmp_path, "jsonl", every=5, segment_checkpoints=2) as ledger:
        assert ledger.health.state == "stopped"


def test_a_segment_file_nobody_sealed_in_the_middle_is_sealed_from_the_chain(tmp_path: Path) -> None:
    with open_ledger(tmp_path, "jsonl", every=5, segment_checkpoints=2) as ledger:
        fill(ledger, 22)
    sealed = [(tmp_path / f"seg-0000000{n}.seal.json").read_bytes() for n in (1, 2)]
    for n in (1, 2):
        (tmp_path / f"seg-0000000{n}.seal.json").unlink()
    with open_ledger(tmp_path, "jsonl", every=5, segment_checkpoints=2) as ledger:
        assert ledger.health.state == "recording"
    assert [(tmp_path / f"seg-0000000{n}.seal.json").read_bytes() for n in (1, 2)] == sealed


def test_the_reader_returns_seals_in_order(tmp_path: Path) -> None:
    with open_ledger(tmp_path, "jsonl", every=5, segment_checkpoints=2) as ledger:
        fill(ledger, 22)
    side = cp.read_sidecars(tmp_path)
    assert [s.id for s in side.seals] == ["00000001", "00000002"]
    assert side.problems == []


def test_a_seal_with_a_bad_name_or_body_is_a_problem(tmp_path: Path) -> None:
    with open_ledger(tmp_path, "jsonl", every=5, segment_checkpoints=2) as ledger:
        fill(ledger, 10)
    (tmp_path / "seg-00000001.seal.json").write_bytes(b"[]")
    side = cp.read_sidecars(tmp_path)
    assert side.seals == []
    assert len(side.problems) == 1


def _edit_seal(
    root: Path,
    kind: str,
    *,
    head_hash: str | None = None,
    anchor_prev: str | None = None,
    which: int = 1,
) -> None:
    changes = {k: v for k, v in (("head_hash", head_hash), ("anchor_prev", anchor_prev)) if v}
    if kind == "jsonl":
        path = root / f"seg-{which:08d}.seal.json"
        path.write_bytes(cp.parse_segment(path.read_bytes()).model_copy(update=changes).to_body())
        return
    con = sqlite3.connect(root / DB_NAME)
    try:
        (body,) = con.execute("SELECT body FROM segments WHERE id = ?", (f"{which:08d}",)).fetchone()
        new = cp.parse_segment(bytes(body)).model_copy(update=changes).to_body()
        con.execute("UPDATE segments SET body = ? WHERE id = ?", (new, f"{which:08d}"))
        con.commit()
    finally:
        con.close()
