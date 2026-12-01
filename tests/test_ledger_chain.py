"""Pure chain verification and the golden vectors (design/ledger.md §13.2, §14; WBS 1.1)."""

from __future__ import annotations

import json
from collections.abc import Callable
from copy import deepcopy
from typing import Any

import pytest

from agentgovern import canonical
from agentgovern.errors import REASON_CODES, ExitCode
from agentgovern.record.ledger import chain
from agentgovern.record.ledger.envelope import GAP_TYPE, GENESIS_PREV, TOMBSTONED_TYPE
from agentgovern.record.ledger.sink import MemorySink
from tests import ledger_vectors as vec

pytestmark = pytest.mark.req("RE-1")


def _kinds(res: chain.ChainResult) -> list[tuple[int, str]]:
    return sorted((b.seq, b.kind) for b in res.breaks)


# --- golden vectors ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(vec.SPECS))
def test_golden_vector_verdict(name: str) -> None:
    lines, expected = vec.load_vector(vec.VECTOR_DIR / name)
    registered = expected.get("registered_types")
    res = chain.verify_chain(lines, is_registered=None if registered is None else registered.__contains__)
    assert res.intact is expected["intact"]
    assert res.first_bad_seq == expected["first_bad_seq"]
    assert _kinds(res) == sorted(tuple(b) for b in expected["breaks"])
    assert res.tombstones == expected["tombstones"]
    assert res.purges == expected["purges"]
    assert res.gaps == expected["gaps"]
    assert sorted((w.seq, w.kind) for w in res.warnings) == sorted(tuple(w) for w in expected["warnings"])
    assert res.complete == expected["complete"]
    assert int(res.exit_code) == expected["exit"]


@pytest.mark.parametrize("name", sorted(vec.SPECS))
def test_committed_vectors_are_reproducible(name: str) -> None:
    for filename, data in vec.vector_files(name).items():
        assert (vec.VECTOR_DIR / name / filename).read_bytes() == data, (
            f"stale vector {name}/{filename}: run `uv run python -m tests.ledger_vectors`"
        )


def test_no_stray_vector_directories() -> None:
    # chain vectors (run here, chain only) and store vectors (checkpoints or a torn tail; run by verify)
    assert sorted(p.name for p in vec.VECTOR_DIR.iterdir() if p.is_dir()) == sorted(
        [*vec.SPECS, *vec.STORE_SPECS]
    )


def test_tombstoned_record_still_verifies() -> None:
    lines, _ = vec.load_vector(vec.VECTOR_DIR / "tombstoned")
    res = chain.verify_chain(lines)
    assert res.intact
    assert res.tombstones == [4]
    assert res.exit_code is ExitCode.OK


def test_tombstoning_keeps_every_hash() -> None:
    plain = vec.build_chain()
    nulled = deepcopy(plain)
    vec._tombstone(nulled[4], "2026-01-02T00:00:00.000000Z")
    assert [r["hash"] for r in plain] == [r["hash"] for r in nulled]


# --- stream behaviour -------------------------------------------------------------------------


def test_verifies_dicts_str_lines_and_a_sink() -> None:
    records = vec.build_chain()
    assert chain.verify_chain(records).intact
    assert chain.verify_chain([json.dumps(r) for r in records]).intact
    sink = MemorySink()
    sink.append([canonical.canonical_bytes(r) + b"\n" for r in records], sync=False)
    res = chain.verify_chain(sink.read())
    assert res.intact
    assert res.records == 12
    assert (res.first_seq, res.last_seq) == (0, 11)
    assert res.head_hash == records[-1]["hash"]


def test_empty_stream_is_intact() -> None:
    res = chain.verify_chain([])
    assert res.intact
    assert res.records == 0
    assert res.head_hash is None
    assert res.first_bad_seq is None


def test_segment_start() -> None:
    records = vec.build_chain()
    res = chain.verify_chain(records[5:], first_seq=5, prev_hash=records[4]["hash"])
    assert res.intact
    assert res.first_seq == 5
    assert chain.verify_chain(records[5:]).first_bad_seq == 5  # without the seal it is a gap


def test_unparseable_line_is_invalid_record() -> None:
    records = vec.build_chain(3)
    res = chain.verify_chain([records[0], b"{not json", records[2]])
    assert (1, "invalid_record") in _kinds(res)
    assert chain.verify_chain([b"[1, 2]"]).breaks[0].kind == "invalid_record"
    assert chain.verify_chain([b"\xff\xfe"]).breaks[0].kind == "invalid_record"


def _drop_hash(r: dict[str, Any]) -> None:
    del r["hash"]


MUTATIONS: dict[str, Callable[[dict[str, Any]], None]] = {
    "missing-hash": _drop_hash,
    "seq-string": lambda r: r.update(seq="1"),
    "seq-bool": lambda r: r.update(seq=True),
    "seq-negative": lambda r: r.update(seq=-1),
    "ts-text": lambda r: r.update(ts="yesterday"),
    "ts-int": lambda r: r.update(ts=5),
    "type-empty": lambda r: r.update(type=""),
    "ctx-string": lambda r: r.update(ctx="x"),
    "hash-short": lambda r: r.update(hash="abc"),
    "payload-string": lambda r: r.update(payload="x"),
    "tombstone-partial": lambda r: r.update(tombstone={"reason": "x"}),
}


@pytest.mark.parametrize("mutate", MUTATIONS.values(), ids=MUTATIONS.keys())
def test_malformed_field_is_invalid_record(mutate: Callable[[dict[str, Any]], None]) -> None:
    records = vec.build_chain(3)
    mutate(records[1])
    res = chain.verify_chain(records)
    assert not res.intact
    assert "invalid_record" in {b.kind for b in res.breaks}
    assert int(res.exit_code) == 6


def test_malformed_seq_uses_stream_position() -> None:
    records = vec.build_chain(3)
    records[1]["seq"] = "x"
    assert chain.verify_chain(records).breaks[0].seq == 1


def test_live_record_with_null_payload_is_payload_mismatch() -> None:
    records = vec.build_chain(3)
    records[1]["payload"] = None
    assert (1, "payload_mismatch") in _kinds(chain.verify_chain(records))


def test_tombstone_with_payload_kept_is_invalid() -> None:
    records = vec.build_chain(3)
    records[1]["tombstone"] = {"reason": "x", "at": "t", "hold_checked": False}
    assert "tombstone_invalid" in {b.kind for b in chain.verify_chain(records).breaks}


def test_event_before_the_record_does_not_justify_a_tombstone() -> None:
    records = vec.build_chain(5, types={1: TOMBSTONED_TYPE}, extra=lambda s: {"seq": 3} if s == 1 else {})
    vec._tombstone(records[3], "t")
    assert (3, "tombstone_without_event") in _kinds(chain.verify_chain(records))


def test_genesis_rules() -> None:
    wrong_type = vec.build_chain(2, types={0: "agentgovern.decision.v1"})
    assert (0, "genesis_invalid") in _kinds(chain.verify_chain(wrong_type))
    bad_payload = vec.build_chain(2)
    bad_payload[0]["payload"] = {"format": 1, "extra": 1}
    assert (0, "genesis_invalid") in _kinds(chain.verify_chain(bad_payload))
    bad_format = vec.build_chain(2)
    bad_format[0]["payload"] = {"format": "1"}
    assert (0, "genesis_invalid") in _kinds(chain.verify_chain(bad_format))
    nonzero = vec.build_chain(2)
    nonzero[0]["prev_hash"] = "sha256:" + "1" * 64
    assert (0, "genesis_invalid") in _kinds(chain.verify_chain(nonzero))
    assert chain.verify_chain(vec.build_chain(2)).intact
    assert vec.build_chain(2)[0]["prev_hash"] == GENESIS_PREV


def test_unknown_format_exits_4_and_names_it() -> None:
    res = chain.verify_chain(vec.build_chain(2, genesis_format=2))
    assert res.breaks[0].kind == "store_format_unsupported"
    assert "2" in res.breaks[0].detail
    assert res.exit_code is ExitCode.FAIL_CLOSED


def test_integrity_outranks_fail_closed_and_incomplete() -> None:
    records = vec.build_chain(4, genesis_format=2, types={2: GAP_TYPE})
    records[3]["payload"]["n"] = 99
    assert chain.verify_chain(records).exit_code is ExitCode.INTEGRITY
    gap_only = chain.verify_chain(vec.build_chain(4, types={2: GAP_TYPE}))
    assert gap_only.exit_code is ExitCode.INCOMPLETE
    assert gap_only.intact


def test_ts_regression_is_a_warning_and_an_unrehashed_edit_still_breaks() -> None:
    records = vec.build_chain(3)
    records[2]["ts"] = "2026-01-01T00:00:00.500000Z"
    res = chain.verify_chain(records)
    assert [w.kind for w in res.warnings] == ["ts_regression"]
    assert (2, "hash_mismatch") in _kinds(res)


def test_every_break_kind_maps_to_a_registered_reason() -> None:
    assert set(chain.BREAK_REASONS.values()) <= set(REASON_CODES)


# --- totality: tampered input is a break, never a raw exception (M1-CR-CORE-03) ----------------


def _line(record: Any) -> bytes:
    return canonical.canonical_bytes(record)


def _with_line(seq: int, line: bytes, count: int = 5) -> list[bytes]:
    lines = [_line(r) for r in vec.build_chain(count)]
    lines[seq] = line
    return lines


def _edited(field: str, text: bytes, seq: int = 2) -> bytes:
    """Record ``seq`` with the raw JSON ``text`` put in place of ``field``'s value."""
    record = vec.build_chain(5)[seq]
    record[field] = "@@"
    return _line(record).replace(b'"@@"', text)


HOSTILE: dict[str, bytes] = {
    "float-payload": _edited("payload", b'{"n":1.5}'),
    "nan-ctx": _edited("ctx", b'{"n":NaN}'),
    "infinity": _edited("payload", b'{"n":Infinity}'),
    "lone-surrogate": _edited("payload", b'{"n":"\\ud800"}'),
    "surrogate-key": _edited("ctx", b'{"\\ud800":1}'),
    "surrogate-type": _edited("type", b'"\\udfff"'),
    "deep-payload": _edited("payload", b'{"n":' + b"[" * 100_000 + b"]" * 100_000 + b"}"),
    "deep-parsable": _edited("payload", b'{"n":' + b"[" * 3_000 + b"]" * 3_000 + b"}"),
    "deep-line": b"[" * 200_000,
    "huge-int": _edited("payload", b'{"n":' + b"9" * 10_000 + b"}"),
    "huge-seq": _edited("seq", b"9" * 4_300),
}


@pytest.mark.parametrize("line", HOSTILE.values(), ids=HOSTILE.keys())
def test_hostile_line_is_an_invalid_record_and_never_raises(line: bytes) -> None:
    res = chain.verify_chain(_with_line(2, line))
    assert (2, "invalid_record") in _kinds(res)
    assert res.first_bad_seq == 2
    assert res.exit_code == ExitCode.INTEGRITY
    assert res.records == 5


def test_a_float_in_a_dict_record_is_a_break_too() -> None:
    records = vec.build_chain(5)
    records[2]["payload"] = {"n": 1.5}
    res = chain.verify_chain(records)
    assert _kinds(res) == [(2, "invalid_record")]  # one edit, one break: the next record still links


# --- smuggled fields and forged tombstones (M1-CR-VER-02) ------------------------------------


def test_an_unknown_top_level_field_is_a_break() -> None:
    records = vec.build_chain(5)
    records[2]["smuggled"] = "data"
    for stream in (records, [_line(r) for r in records]):
        res = chain.verify_chain(stream)
        assert _kinds(res) == [(2, "invalid_record")]
        assert "data" not in res.breaks[0].detail  # no content in the report


def _tombstoned_chain() -> list[dict[str, Any]]:
    """A tombstoned record whose event states reason and hold_checked (the shipped vector omits the flag)."""
    records = vec.build_chain()
    vec._append_event(records, TOMBSTONED_TYPE, {"seq": 4, "reason": "retention", "hold_checked": True})
    vec._tombstone(records[4], records[-1]["ts"])
    return records


FORGED_TOMBSTONES: dict[str, dict[str, Any]] = {
    "reason": {"reason": "something else"},
    "at": {"at": "2026-01-05T00:00:00.000000Z"},
    "hold-checked": {"hold_checked": False},
    "hold-checked-int": {"hold_checked": 1},
    "extra-field": {"smuggled": "data"},
}


@pytest.mark.parametrize("change", FORGED_TOMBSTONES.values(), ids=FORGED_TOMBSTONES.keys())
def test_a_tombstone_that_differs_from_its_event_is_invalid(change: dict[str, Any]) -> None:
    records = _tombstoned_chain()
    assert chain.verify_chain(records).intact
    records[4]["tombstone"].update(change)
    assert _kinds(chain.verify_chain(records)) == [(4, "tombstone_invalid")]


# --- bounded lines (M1-CR-VER-16) ---------------------------------------------------------------


def test_a_line_above_the_bound_is_a_break(monkeypatch: pytest.MonkeyPatch) -> None:
    lines = [_line(r) for r in vec.build_chain(5)]
    monkeypatch.setattr(chain, "MAX_LINE_BYTES", max(len(line) for line in lines))
    assert chain.verify_chain(lines).intact
    lines[2] = b" " * (chain.MAX_LINE_BYTES + 1)
    res = chain.verify_chain(lines)
    assert (2, "invalid_record") in _kinds(res)
    assert "longer than" in res.breaks[0].detail
    assert chain.parse_line(lines[2]) is None
