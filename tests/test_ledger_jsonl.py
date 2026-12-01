"""JSON Lines sink: files, modes, torn tail, segments (design/ledger.md §4.3, §5.4; WBS 1.3)."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from agentgovern.errors import AgentgovernError
from agentgovern.record.ledger import sink as sk
from agentgovern.record.ledger.envelope import GENESIS_PREV, Envelope
from agentgovern.record.ledger.jsonl import JsonlSink

pytestmark = pytest.mark.req("RE-3")


def _chain(n: int, start: int = 0, prev: str = GENESIS_PREV) -> list[bytes]:
    out: list[bytes] = []
    for seq in range(start, start + n):
        rec = Envelope.build(
            seq=seq, ts="2026-01-01T00:00:00.000000Z", type="t", payload={"n": seq}, prev_hash=prev
        )
        out.append(rec.to_line())
        prev = rec.hash
    return out


def _open(root: Path) -> JsonlSink:
    sink = JsonlSink()
    sink.open(root)
    return sink


def _seg(root: Path, n: int = 1) -> Path:
    return root / f"seg-{n:08d}.jsonl"


def test_registered_under_its_config_name() -> None:
    assert isinstance(sk.get_sink("jsonl"), JsonlSink)


def test_open_creates_private_dir_and_first_segment(tmp_path: Path) -> None:
    root = tmp_path / "ledger"
    sink = _open(root)
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    assert stat.S_IMODE(_seg(root).stat().st_mode) == 0o600
    sink.close()


def test_one_record_is_one_canonical_line(tmp_path: Path) -> None:
    sink = _open(tmp_path)
    lines = _chain(3)
    sink.append([ln.rstrip(b"\n") for ln in lines[:1]] + lines[1:], sync=True)  # newline optional
    assert _seg(tmp_path).read_bytes() == b"".join(lines)
    sink.close()


def test_append_is_one_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sink = _open(tmp_path)
    calls: list[int] = []
    real = os.write

    def spy(fd: int, data: bytes) -> int:
        calls.append(len(data))
        return real(fd, data)

    monkeypatch.setattr(os, "write", spy)
    sink.append(_chain(4), sync=True)
    assert len(calls) == 1
    sink.close()


def test_partial_os_write_is_completed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sink = _open(tmp_path)
    real = os.write

    def short(fd: int, data: bytes) -> int:
        return real(fd, bytes(data[:7]))

    monkeypatch.setattr(os, "write", short)
    lines = _chain(2)
    sink.append(lines, sync=False)
    assert _seg(tmp_path).read_bytes() == b"".join(lines)
    sink.close()


def test_append_failure_is_audit_sink_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sink = _open(tmp_path)

    def boom(fd: int, data: bytes) -> int:
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(os, "write", boom)
    with pytest.raises(AgentgovernError) as err:
        sink.append(_chain(1), sync=True)
    assert err.value.reason == "audit_sink_error"


def test_disk_full_is_store_full(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sink = _open(tmp_path)

    def full(fd: int, data: bytes) -> int:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "write", full)
    with pytest.raises(AgentgovernError) as err:
        sink.append(_chain(1), sync=True)
    assert err.value.reason == "store_full"


def test_use_before_open_is_an_error() -> None:
    with pytest.raises(RuntimeError):
        JsonlSink().append(_chain(1), sync=True)


def test_close_is_idempotent_and_blocks_append(tmp_path: Path) -> None:
    sink = _open(tmp_path)
    sink.close()
    sink.close()
    with pytest.raises(RuntimeError):
        sink.append(_chain(1), sync=True)


# --- torn tail -------------------------------------------------------------------------------


def _with_torn(root: Path, cut: int) -> tuple[list[bytes], bytes]:
    sink = _open(root)
    lines = _chain(4)
    sink.append(lines[:3], sync=True)
    sink.close()
    fragment = lines[3][:cut]
    with _seg(root).open("ab") as handle:
        handle.write(fragment)
    return lines, fragment


@pytest.mark.parametrize("cut", [1, 10, 100, -1])
def test_read_and_tip_ignore_a_torn_tail(tmp_path: Path, cut: int) -> None:
    lines, _ = _with_torn(tmp_path, cut)
    sink = _open(tmp_path)
    assert [ln + b"\n" for ln in sink.read()] == lines[:3]
    tip = sink.tip()
    assert tip is not None
    assert tip.seq == 2
    assert sink.fingerprint().records == 3
    sink.close()


def test_append_refuses_to_write_after_a_torn_tail(tmp_path: Path) -> None:
    _with_torn(tmp_path, 20)
    sink = _open(tmp_path)
    with pytest.raises(AgentgovernError) as err:
        sink.append(_chain(1, 3), sync=True)
    assert err.value.reason == "chain_broken"
    sink.close()


def test_recover_saves_the_fragment_and_truncates(tmp_path: Path) -> None:
    lines, fragment = _with_torn(tmp_path, 20)
    sink = _open(tmp_path)
    report = sink.recover()
    assert report.torn_bytes == len(fragment)
    assert report.saved_to is not None
    assert report.saved_to.parent == tmp_path / "torn"
    assert report.saved_to.name.startswith("2-")
    assert report.saved_to.read_bytes() == fragment
    assert stat.S_IMODE(report.saved_to.stat().st_mode) == 0o600
    assert stat.S_IMODE((tmp_path / "torn").stat().st_mode) == 0o700
    assert _seg(tmp_path).read_bytes() == b"".join(lines[:3])
    assert sink.recover() == sk.RecoveryReport()  # nothing left to recover
    sink.append(_chain(4)[3:], sync=True)  # the next append follows a complete record
    assert len(list(sink.read())) == 4
    sink.close()


def test_recover_with_no_complete_record(tmp_path: Path) -> None:
    sink = _open(tmp_path)
    sink.close()
    _seg(tmp_path).write_bytes(b'{"seq":0')
    sink = _open(tmp_path)
    report = sink.recover()
    assert report.torn_bytes == 8
    assert report.saved_to is not None
    assert report.saved_to.name.startswith("none-")
    assert _seg(tmp_path).read_bytes() == b""
    sink.close()


def test_recover_twice_with_the_same_fragment_keeps_one_copy(tmp_path: Path) -> None:
    lines, fragment = _with_torn(tmp_path, 20)
    sink = _open(tmp_path)
    first = sink.recover()
    sink.close()
    with _seg(tmp_path).open("ab") as handle:
        handle.write(fragment)
    sink = _open(tmp_path)
    second = sink.recover()
    assert second.saved_to == first.saved_to
    assert len(list((tmp_path / "torn").iterdir())) == 1
    assert _seg(tmp_path).read_bytes() == b"".join(lines[:3])
    sink.close()


def test_replace_line_keeps_a_torn_fragment_untouched(tmp_path: Path) -> None:
    lines, fragment = _with_torn(tmp_path, 20)
    sink = _open(tmp_path)
    sink.replace_line(1, lines[1])
    assert _seg(tmp_path).read_bytes() == b"".join(lines[:3]) + fragment
    sink.close()


def test_a_complete_line_that_does_not_parse_is_not_torn(tmp_path: Path) -> None:
    sink = _open(tmp_path)
    sink.close()
    _seg(tmp_path).write_bytes(b"not json\n")
    sink = _open(tmp_path)
    assert sink.recover() == sk.RecoveryReport()
    assert list(sink.read()) == [b"not json"]
    assert _seg(tmp_path).read_bytes() == b"not json\n"
    with pytest.raises(AgentgovernError) as err:
        sink.tip()
    assert err.value.reason == "chain_broken"
    sink.close()


def test_tip_of_a_long_last_line(tmp_path: Path) -> None:
    sink = _open(tmp_path)
    rec = Envelope.build(
        seq=0,
        ts="2026-01-01T00:00:00.000000Z",
        type="t",
        payload={"blob": "x" * 200_000},
        prev_hash=GENESIS_PREV,
    )
    sink.append([rec.to_line()], sync=False)
    tip = sink.tip()
    assert tip is not None
    assert tip.hash == rec.hash
    sink.close()


# --- segments --------------------------------------------------------------------------------


def test_reads_span_segments_and_appends_go_to_the_last(tmp_path: Path) -> None:
    lines = _chain(5)
    sink = _open(tmp_path)
    sink.close()
    _seg(tmp_path, 1).write_bytes(b"".join(lines[:2]))
    _seg(tmp_path, 2).write_bytes(b"".join(lines[2:4]))
    sink = _open(tmp_path)
    assert [ln + b"\n" for ln in sink.read()] == lines[:4]
    assert [ln + b"\n" for ln in sink.read(1, 2)] == lines[1:3]
    sink.append(lines[4:], sync=True)
    assert _seg(tmp_path, 2).read_bytes() == b"".join(lines[2:])
    assert _seg(tmp_path, 1).read_bytes() == b"".join(lines[:2])
    sink.replace_line(0, lines[0])
    sink.replace_line(3, lines[3])
    assert [ln + b"\n" for ln in sink.read()] == lines
    sink.close()


def test_tip_skips_an_empty_new_segment(tmp_path: Path) -> None:
    lines = _chain(2)
    sink = _open(tmp_path)
    sink.close()
    _seg(tmp_path, 1).write_bytes(b"".join(lines))
    _seg(tmp_path, 2).write_bytes(b"")
    sink = _open(tmp_path)
    tip = sink.tip()
    assert tip is not None
    assert tip.seq == 1
    sink.close()


def test_other_files_in_the_directory_are_not_segments(tmp_path: Path) -> None:
    sink = _open(tmp_path)
    sink.append(_chain(1), sync=True)
    sink.close()
    (tmp_path / "seg-00000002.seal.json").write_text("{}")
    (tmp_path / "writer.lock").write_text("{}")
    sink = _open(tmp_path)
    assert len(list(sink.read())) == 1
    sink.close()


# --- fingerprint -----------------------------------------------------------------------------


def test_fingerprint_changes_when_bytes_change_behind_the_sink(tmp_path: Path) -> None:
    sink = _open(tmp_path)
    sink.append(_chain(3), sync=True)
    one = sink.fingerprint()
    assert sink.fingerprint() == one
    with _seg(tmp_path).open("r+b") as handle:  # an in-place edit of the same length
        handle.seek(5)
        handle.write(b"Z")
    assert sink.fingerprint() == one  # records and size alone; the checkpoint hash covers content
    with _seg(tmp_path).open("ab") as handle:
        handle.write(b"{}\n")
    two = sink.fingerprint()
    assert two != one
    assert two.records == 4
    sink.close()


def test_fingerprint_counts_sealed_segments_from_cache(tmp_path: Path) -> None:
    lines = _chain(4)
    sink = _open(tmp_path)
    sink.close()
    _seg(tmp_path, 1).write_bytes(b"".join(lines[:2]))
    _seg(tmp_path, 2).write_bytes(b"".join(lines[2:]))
    sink = _open(tmp_path)
    assert sink.fingerprint().records == 4
    assert sink.fingerprint().records == 4  # second call served from the per-file cache
    sink.close()
