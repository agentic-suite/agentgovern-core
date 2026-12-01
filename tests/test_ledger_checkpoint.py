"""Checkpoints: shape, cadence, storage on both sinks, the reader 1.9b and 1.13 use (design §8.1, WBS 1.6)."""

from __future__ import annotations

import json
import stat
from pathlib import Path

import pytest
from pydantic import ValidationError

from agentgovern.errors import AgentgovernError
from agentgovern.record.ledger import checkpoint as cp
from agentgovern.record.ledger.envelope import GENESIS_PREV
from agentgovern.record.ledger.sqlite import DB_NAME
from agentgovern.record.ledger.writer import NewRecord
from tests.checkpoint_support import SINKS, TYPE, corrupt, fill, open_ledger, segment_file

pytestmark = pytest.mark.req("RE-7")

HEAD = "sha256:" + "a" * 64
AT = "2026-11-30T12:00:00.000000Z"


# ------------------------------------------------------- models


def test_checkpoint_model_is_unsigned_by_default() -> None:
    point = cp.Checkpoint(seq=4, head_hash=HEAD, count=5, at=AT)
    assert point.sig is None
    assert point.key_id is None
    assert point.attestation == "self"
    assert json.loads(point.to_body()) == {
        "attestation": "self",
        "at": AT,
        "count": 5,
        "head_hash": HEAD,
        "seq": 4,
    }


def test_checkpoint_subject_is_what_1_13_signs() -> None:
    point = cp.Checkpoint(seq=4, head_hash=HEAD, count=5, at=AT, key_id="k", alg="ed25519", sig="s")
    assert point.subject() == {
        "seq": 4,
        "head_hash": HEAD,
        "count": 5,
        "at": AT,
        "key_id": "k",
        "alg": "ed25519",
        "attestation": "self",
    }


@pytest.mark.parametrize(
    "bad",
    [
        {"seq": -1, "head_hash": HEAD, "count": 0, "at": AT},
        {"seq": 4, "head_hash": "nope", "count": 5, "at": AT},
        {"seq": 4, "head_hash": HEAD, "count": 5, "at": "yesterday"},
        {"seq": 4, "head_hash": HEAD, "count": 5, "at": AT, "extra": 1},
        {"seq": 4, "head_hash": HEAD, "count": 5, "at": AT, "attestation": "maybe"},
    ],
)
def test_checkpoint_model_refuses_a_malformed_body(bad: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        cp.Checkpoint.model_validate(bad)


def test_segment_model_round_trips() -> None:
    seg = cp.Segment(
        id="00000001", first_seq=0, last_seq=9, head_hash=HEAD, anchor_prev=GENESIS_PREV, sealed_at=AT
    )
    assert cp.Segment.model_validate(json.loads(seg.to_body())) == seg
    assert seg.sig is None


def test_parse_reports_a_body_that_is_not_json() -> None:
    with pytest.raises(ValueError, match="checkpoint"):
        cp.parse_checkpoint(b"{not json")
    with pytest.raises(ValueError, match="segment"):
        cp.parse_segment(b"[]")


# ------------------------------------------------------- cadence and storage


@pytest.mark.parametrize("kind", SINKS)
def test_a_checkpoint_is_written_when_seq_plus_one_is_a_multiple(tmp_path: Path, kind: str) -> None:
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=99) as ledger:
        fill(ledger, 4)
        assert cp.read_sidecars(tmp_path).checkpoints == []
        fill(ledger, 5)
        fill(ledger, 12)
        tip = ledger.tip
    assert tip is not None
    points = cp.read_sidecars(tmp_path).checkpoints
    assert [p.seq for p in points] == [4, 9]
    assert [p.count for p in points] == [5, 10]


@pytest.mark.parametrize("kind", SINKS)
def test_a_checkpoint_names_the_head_and_time_of_its_record(tmp_path: Path, kind: str) -> None:
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=99) as ledger:
        fill(ledger, 4)
        env = ledger.append(TYPE, {"n": 4})
    (point,) = cp.read_sidecars(tmp_path).checkpoints
    assert (point.seq, point.head_hash, point.at) == (4, env.hash, env.ts)
    assert point.sig is None


def test_jsonl_checkpoints_are_sidecar_files_owner_only(tmp_path: Path) -> None:
    with open_ledger(tmp_path, "jsonl", every=5, segment_checkpoints=99) as ledger:
        fill(ledger, 5)
    folder = tmp_path / "checkpoints"
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    (path,) = folder.iterdir()
    assert path.name == "cp-000000000004.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    # the checkpoint is not a chain record: the segment holds exactly five lines
    assert len(segment_file(tmp_path).read_bytes().splitlines()) == 5


def test_sqlite_checkpoints_are_rows_not_chain_records(tmp_path: Path) -> None:
    import sqlite3  # noqa: PLC0415

    with open_ledger(tmp_path, "sqlite", every=5, segment_checkpoints=99) as ledger:
        fill(ledger, 5)
    con = sqlite3.connect(tmp_path / DB_NAME)
    try:
        assert con.execute("SELECT seq FROM checkpoints").fetchall() == [(4,)]
        assert con.execute("SELECT COUNT(*) FROM records").fetchone() == (5,)
    finally:
        con.close()


@pytest.mark.parametrize("kind", SINKS)
def test_a_batch_that_crosses_a_boundary_gets_its_checkpoint(tmp_path: Path, kind: str) -> None:
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=99) as ledger:
        fill(ledger, 3)
        batch = ledger.append_batch([NewRecord(TYPE, {"n": i}) for i in (3, 4, 5, 6)])
    (point,) = cp.read_sidecars(tmp_path).checkpoints
    assert point.seq == 4
    assert point.head_hash == batch[1].hash


@pytest.mark.parametrize("kind", SINKS)
def test_reopening_continues_the_cadence(tmp_path: Path, kind: str) -> None:
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=99) as ledger:
        fill(ledger, 7)
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=99) as ledger:
        assert ledger.health.state == "recording"
        fill(ledger, 11)
    assert [p.seq for p in cp.read_sidecars(tmp_path).checkpoints] == [4, 9]


@pytest.mark.parametrize("kind", SINKS)
def test_a_checkpoint_lost_between_record_and_file_is_written_at_start(tmp_path: Path, kind: str) -> None:
    """kill -9 between the record and its checkpoint file (design §5.4 fixtures)."""
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=99) as ledger:
        fill(ledger, 5)
        before = cp.read_sidecars(tmp_path).checkpoints
    if kind == "jsonl":
        (tmp_path / "checkpoints" / "cp-000000000004.json").unlink()
    else:
        import sqlite3  # noqa: PLC0415

        con = sqlite3.connect(tmp_path / DB_NAME)
        con.execute("DELETE FROM checkpoints")
        con.commit()
        con.close()
    assert cp.read_sidecars(tmp_path).checkpoints == []
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=99) as ledger:
        assert ledger.health.state == "recording"
    assert cp.read_sidecars(tmp_path).checkpoints == before


class _Signer:
    """Stands in for 1.13: adds key_id, alg, attestation and a sig."""

    def sign_checkpoint(self, point: cp.Checkpoint) -> cp.Checkpoint:
        return point.model_copy(update={"key_id": "k1", "alg": "ed25519", "sig": "c2ln"})

    def sign_segment(self, seg: cp.Segment) -> cp.Segment:
        return seg.model_copy(update={"key_id": "k1", "alg": "ed25519", "sig": "c2ln"})


@pytest.mark.parametrize("kind", SINKS)
def test_the_signer_hook_signs_before_the_write_once_file_is_made(tmp_path: Path, kind: str) -> None:
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=1, signer=_Signer()) as ledger:
        fill(ledger, 5)
        assert ledger.health.state == "recording"
    side = cp.read_sidecars(tmp_path)
    assert (side.checkpoints[0].key_id, side.checkpoints[0].sig) == ("k1", "c2ln")
    assert (side.seals[0].key_id, side.seals[0].sig) == ("k1", "c2ln")
    # reopening re-checks the signed sidecars against the chain without writing them again
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=1, signer=_Signer()) as ledger:
        assert ledger.health.state == "recording"


# ------------------------------------------------------- tampered or damaged sidecars


@pytest.mark.parametrize("kind", SINKS)
def test_a_checkpoint_that_disagrees_with_the_chain_stops_the_writer(tmp_path: Path, kind: str) -> None:
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=99) as ledger:
        fill(ledger, 5)
    _rewrite_checkpoint(tmp_path, kind, head_hash="sha256:" + "b" * 64)
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=99) as ledger:
        assert ledger.health.state == "stopped"
        assert ledger.health.reason == "chain_broken"
        assert "checkpoint_head_mismatch" in ledger.health.detail
        with pytest.raises(AgentgovernError):
            ledger.append(TYPE, {"n": 99})


@pytest.mark.parametrize("kind", SINKS)
def test_a_chain_shorter_than_its_checkpoint_stops_the_writer(tmp_path: Path, kind: str) -> None:
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=99) as ledger:
        fill(ledger, 10)
    _truncate_records(tmp_path, kind, keep=7)
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=99) as ledger:
        assert ledger.health.state == "stopped"
        assert "chain_shorter_than_checkpoint" in ledger.health.detail


@pytest.mark.parametrize("kind", SINKS)
def test_an_unreadable_checkpoint_stops_the_writer(tmp_path: Path, kind: str) -> None:
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=99) as ledger:
        fill(ledger, 5)
    _rewrite_checkpoint(tmp_path, kind, raw=b"{broken")
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=99) as ledger:
        assert ledger.health.state == "stopped"
        assert "checkpoint_invalid" in ledger.health.detail


def test_the_reader_reports_problems_instead_of_raising(tmp_path: Path) -> None:
    with open_ledger(tmp_path, "jsonl", every=5, segment_checkpoints=99) as ledger:
        fill(ledger, 5)
    _rewrite_checkpoint(tmp_path, "jsonl", raw=b"{broken")
    (tmp_path / "checkpoints" / "cp-000000000009.json").write_bytes(
        cp.Checkpoint(seq=4, head_hash=HEAD, count=5, at=AT).to_body()
    )
    side = cp.read_sidecars(tmp_path)
    assert side.checkpoints == []
    assert len(side.problems) == 2  # one unparseable, one whose name disagrees with its body
    assert cp.read_sidecars(tmp_path / "missing").problems == []


@pytest.mark.parametrize("kind", SINKS)
def test_the_checkpoint_of_a_different_run_of_the_same_seq_is_not_overwritten(
    tmp_path: Path, kind: str
) -> None:
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=99) as ledger:
        fill(ledger, 5)
        store = ledger.sink
        body = cp.Checkpoint(seq=4, head_hash=HEAD, count=5, at=AT).to_body()
        existing = store.put_checkpoint(4, body)  # type: ignore[attr-defined]
    assert existing is not None
    assert existing != body  # write-once: the stored checkpoint stays what it was
    assert cp.read_sidecars(tmp_path).checkpoints[0].head_hash != HEAD


def test_read_sidecars_ignores_files_that_are_not_sidecars(tmp_path: Path) -> None:
    with open_ledger(tmp_path, "jsonl", every=5, segment_checkpoints=99) as ledger:
        fill(ledger, 5)
    (tmp_path / "checkpoints" / "notes.txt").write_text("hi")
    assert [p.seq for p in cp.read_sidecars(tmp_path).checkpoints] == [4]


# ------------------------------------------------------- helpers


def _rewrite_checkpoint(
    root: Path, kind: str, *, head_hash: str | None = None, raw: bytes | None = None
) -> None:
    if kind == "jsonl":
        path = root / "checkpoints" / "cp-000000000004.json"
        if raw is None:
            point = cp.parse_checkpoint(path.read_bytes())
            raw = point.model_copy(update={"head_hash": head_hash}).to_body()
        path.write_bytes(raw)
        return
    import sqlite3  # noqa: PLC0415

    con = sqlite3.connect(root / DB_NAME)
    try:
        (body,) = con.execute("SELECT body FROM checkpoints WHERE seq = 4").fetchone()
        if raw is None:
            raw = cp.parse_checkpoint(bytes(body)).model_copy(update={"head_hash": head_hash}).to_body()
        con.execute("UPDATE checkpoints SET body = ? WHERE seq = 4", (raw,))
        con.commit()
    finally:
        con.close()


def _truncate_records(root: Path, kind: str, *, keep: int) -> None:
    if kind == "jsonl":
        path = segment_file(root)
        path.write_bytes(b"".join(ln + b"\n" for ln in path.read_bytes().splitlines()[:keep]))
        return
    import sqlite3  # noqa: PLC0415

    con = sqlite3.connect(root / DB_NAME)
    try:
        con.execute("DELETE FROM records WHERE seq >= ?", (keep,))
        con.commit()
    finally:
        con.close()


def test_corrupt_helper_changes_one_record(tmp_path: Path) -> None:
    with open_ledger(tmp_path, "jsonl", every=50) as ledger:
        fill(ledger, 3)
    before = segment_file(tmp_path).read_bytes()
    corrupt(tmp_path, "jsonl", 2)
    after = segment_file(tmp_path).read_bytes()
    assert len(before) == len(after)
    assert before != after
