"""Verify report, run filter and store reading (design/ledger.md §13; WBS 1.9a, chain part)."""

from __future__ import annotations

import json
import shutil
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from agentgovern import canonical
from agentgovern.clock import FakeClock
from agentgovern.errors import AgentgovernError, ExitCode
from agentgovern.record import verify
from agentgovern.record.ledger.checkpoint import Sidecars
from agentgovern.record.ledger.envelope import GENESIS_PREV, GENESIS_TYPE, Envelope
from agentgovern.record.ledger.sink import MemorySink
from agentgovern.record.sign.trust import TrustStore
from tests import ledger_vectors as vec
from tests import signature_vectors as sigvec
from tests.test_schema_conformance import valid
from tests.verify_support import build_store

pytestmark = pytest.mark.req("RE-10")

RUN_A = "01JRUNAAAAAAAAAAAAAAAAAAAA"
RUN_CHILD = "01JRUNBBBBBBBBBBBBBBBBBBBB"
RUN_GRANDCHILD = "01JRUNCCCCCCCCCCCCCCCCCCCC"
RUN_OTHER = "01JRUNDDDDDDDDDDDDDDDDDDDD"


def _lines(records: list[dict[str, Any]]) -> list[bytes]:
    return [canonical.canonical_bytes(r) for r in records]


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
    assert doc["verdicts"]["checkpoints"] == "none"
    assert doc["signature_result"] == "unsigned"  # no checkpoint: nothing anchors the chain
    assert doc["checkpoints"] == []
    assert doc["recorder_state"] == []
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
    assert "signature_result: unsigned" in text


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
    assert facts["signature_result"] == "unsigned"


def test_render_torn_tail_run_and_warnings() -> None:
    lines = _lines(_chain_with_runs())
    text = verify.render(verify.verify_lines(lines, tail=b"xx", run=RUN_A))
    assert "truncated tail: 2 bytes after seq 6" in text
    assert "run: " in text
    known = {GENESIS_TYPE}
    warned = verify.render(verify.verify_lines(lines, is_registered=known.__contains__))
    assert "unregistered_type" in warned


# --- 1.9b: store vectors, checkpoints, windows, signatures, the schema ----------------------------

pytestmark = pytest.mark.req("RE-10", "RE-21", "RE-22")

STATE = "agentgovern.{}.v1"


def _typed_chain(kinds: list[str]) -> list[bytes]:
    """genesis, then one record per name in ``kinds`` (a bare name becomes ``agentgovern.<name>.v1``)."""
    clock = FakeClock(datetime(2026, 1, 1, tzinfo=UTC))
    records: list[dict[str, Any]] = []
    prev = GENESIS_PREV
    for seq, kind in enumerate([GENESIS_TYPE, *kinds]):
        clock.advance(1)
        payload: dict[str, Any] = (
            {"format": 1}
            if seq == 0
            else ({} if "window" in kind else {"key": "privacy.mode", "old": "a", "new": "b"})
        )
        env = Envelope.build(
            seq=seq,
            ts=clock.now(),
            type=kind if seq == 0 else STATE.format(kind),
            payload=payload,
            prev_hash=prev,
            ctx=None,
        )
        records.append(env.to_dict())
        prev = env.hash
    return _lines(records)


@pytest.mark.parametrize("name", sorted(vec.STORE_SPECS))
def test_store_vectors_are_reproducible_and_complete(name: str) -> None:
    files = vec.store_vector_files(name)
    for relative, data in files.items():
        assert (vec.VECTOR_DIR / name / relative).read_bytes() == data, (
            f"stale vector {name}/{relative}: run `uv run python -m tests.ledger_vectors`"
        )
    found = {
        p.relative_to(vec.VECTOR_DIR / name).as_posix()
        for p in (vec.VECTOR_DIR / name).rglob("*")
        if p.is_file()
    }
    assert found == set(files)


def test_a_rewrite_with_recomputed_hashes_passes_the_chain_and_is_caught_by_the_checkpoint() -> None:
    directory = vec.VECTOR_DIR / "tampered-rewrite"
    lines = (directory / "ledger.jsonl").read_bytes().splitlines()
    assert verify.verify_lines(lines).intact, "the chain alone cannot see the rewrite"
    report = verify.verify_dir(_dir_of(directory))
    assert report.first_bad_seq == 7
    assert [b["window"] for b in report.to_dict()["breaks"]] == [
        {"after_seq": 3, "through_seq": 7},
        {"after_seq": 3, "through_seq": 11},
    ]
    assert "a single record cannot be named" in verify.render(report)


def _dir_of(vector: Path) -> Path:
    """A ledger directory holding a vector's ledger and checkpoints (what ``verify_dir`` reads)."""
    root = Path(tempfile.mkdtemp())
    (root / "ledger").mkdir()
    shutil.copy(vector / "ledger.jsonl", root / "ledger" / "seg-00000001.jsonl")
    if (vector / "checkpoints").is_dir():
        shutil.copytree(vector / "checkpoints", root / "ledger" / "checkpoints")
    return root / "ledger"


def test_a_rewrite_before_any_good_checkpoint_has_an_open_window() -> None:
    original = vec.build_chain()
    rewritten = vec._rewrite(original, 2, "edited")
    point = vec._cp(original, 7)
    side = Sidecars(checkpoints=[point])
    report = verify.verify_lines(_lines(rewritten), anchors=verify.Anchors(side))
    assert report.to_dict()["breaks"][0]["window"] == {"after_seq": None, "through_seq": 7}


def test_coverage_windows_that_open_and_close_in_turn_are_complete_yes() -> None:
    lines = _typed_chain(
        ["coverage-window-open", "config-changed", "coverage-window-close", "coverage-window-open"]
    )
    doc = verify.verify_lines(lines).to_dict()
    assert doc["verdicts"]["complete"] == "yes"
    assert doc["exit"] == 0
    assert [(s["kind"], s["key"]) for s in doc["recorder_state"]] == [
        ("coverage-window-open", None),
        ("config-changed", "privacy.mode"),
        ("coverage-window-close", None),
        ("coverage-window-open", None),
    ]
    assert "old" not in json.dumps(doc["recorder_state"])  # no values, only the key


def test_no_windows_means_complete_unknown_never_yes() -> None:
    assert (
        verify.verify_lines(_typed_chain(["config-changed"])).to_dict()["verdicts"]["complete"] == "unknown"
    )


def test_a_window_opened_twice_is_incomplete_even_without_a_gap_record() -> None:
    doc = verify.verify_lines(_typed_chain(["coverage-window-open", "coverage-window-open"])).to_dict()
    assert doc["verdicts"]["complete"] == "no"
    assert doc["exit"] == int(ExitCode.INCOMPLETE)
    assert [w["kind"] for w in doc["warnings"]] == ["coverage_window_unclosed"]


def test_a_window_closed_that_was_never_opened_is_incomplete() -> None:
    doc = verify.verify_lines(_typed_chain(["coverage-window-close"])).to_dict()
    assert (doc["verdicts"]["complete"], doc["exit"]) == ("no", int(ExitCode.INCOMPLETE))


def test_a_broken_chain_is_never_complete_yes() -> None:
    lines = _typed_chain(["coverage-window-open"])
    lines[1] = lines[1].replace(b'"payload"', b'"payloaX"')
    assert verify.verify_lines(lines).to_dict()["verdicts"]["complete"] == "unknown"


def test_the_worst_exit_wins_over_key_unavailable() -> None:
    """Key unavailable alone is 7; with a chain break it is 6 (PRD 19 §2 precedence)."""
    unavailable = sigvec.VECTOR_DIR / "key-unavailable"
    assert verify.verify_dir(_dir_of(unavailable)).exit_code == ExitCode.INCOMPLETE
    store = _dir_of(unavailable)
    segment = store / "seg-00000001.jsonl"
    segment.write_bytes(segment.read_bytes().replace(b'"note":"event 3"', b'"note":"event X"'))
    assert verify.verify_dir(store).exit_code == ExitCode.INTEGRITY


def test_every_prd_20_result_appears_in_verify_output_from_a_fixture() -> None:
    wanted = {
        "verified (keyed)": "checkpoint",
        "integrity only (self-attested)": "self-attested",
        "untrusted key": "untrusted-key",
        "key unavailable": "key-unavailable",
        "invalid": "bad-signature",
        "unsigned": "unsigned",
    }
    for result, name in wanted.items():
        directory = sigvec.VECTOR_DIR / name
        store = _dir_of(directory)
        shutil.copytree(directory / "keys", store.parent / "keys") if (directory / "keys").is_dir() else None
        trust = (
            TrustStore.load(None, None, pin=directory / "trust.toml")
            if (directory / "trust.toml").exists()
            else None
        )
        report = verify.verify_dir(store, trust=trust)
        assert report.to_dict()["signature_result"] == result, name
        assert f"signature_result: {result}" in verify.render(report)
        assert f"signature_result={result}" in verify.render(report, plain=True)


def test_a_rotation_introduces_the_key_that_signs_later_checkpoints() -> None:
    """With no published key file for the new key, the rotation record supplies it (design §11.5)."""
    directory = sigvec.VECTOR_DIR / "rotation"
    store = _dir_of(directory)
    (store.parent / "keys").mkdir()  # only the first key is published
    first = sigvec.make_signer("root")
    shutil.copy(
        directory / "keys" / "published" / f"{first.key_id}.pub",
        store.parent / "keys" / f"{first.key_id}.pub",
    )
    (store.parent / "keys" / "published").mkdir()
    (store.parent / "keys" / f"{first.key_id}.pub").rename(
        store.parent / "keys" / "published" / f"{first.key_id}.pub"
    )
    trust = TrustStore.load(None, None, pin=directory / "trust.toml")
    report = verify.verify_dir(store, trust=trust)
    assert report.to_dict()["signature_result"] == "verified (keyed)"
    assert [r["result"] for r in report.to_dict()["rotations"]] == ["verified (keyed)"]


def test_the_report_matches_its_committed_schema() -> None:
    schema = json.loads((vec.ROOT / "schemas" / "agentgovern.verify.v1.json").read_text())
    docs = [
        verify.verify_lines(_vector(name)).to_dict()
        for name in ("valid", "gap", "tampered-payload", "purged")
    ]
    for directory in (
        *vec.VECTOR_DIR.glob("tampered-rewrite"),
        sigvec.VECTOR_DIR / "rotation",
        sigvec.VECTOR_DIR / "revoked",
    ):
        trust_file = directory / "trust.toml"
        trust = TrustStore.load(None, None, pin=trust_file) if trust_file.exists() else None
        docs.append(verify.verify_dir(_dir_of(directory), trust=trust).to_dict())
    docs.append(verify.verify_lines(_typed_chain(["coverage-window-open"])).to_dict())
    for doc in docs:
        assert valid(schema, doc, schema), doc
    broken = dict(docs[0], signature_result="verified")
    assert not valid(schema, broken, schema)
    assert not valid(schema, {k: v for k, v in docs[0].items() if k != "exit"}, schema)


def test_the_report_holds_no_payload_value() -> None:
    lines = _vector("valid")
    text = verify.verify_lines(lines).to_json() + verify.render(verify.verify_lines(lines))
    assert "event 5" not in text


def test_the_forensic_statement_says_what_the_run_could_check() -> None:
    bare = verify.verify_lines(_vector("valid")).to_dict()["forensic_statement"]
    assert "no checkpoint" in bare
    anchored = verify.verify_dir(_dir_of(sigvec.VECTOR_DIR / "self-attested")).to_dict()["forensic_statement"]
    assert "1 checkpoint(s)" in anchored
    assert "nothing more" in anchored


def test_sqlite_ledger_is_read_without_creating_files(tmp_path: Path) -> None:
    store = build_store(tmp_path, vec.VECTOR_DIR / "valid", "sqlite")
    before = sorted(p.name for p in (store / "ledger").iterdir())
    assert verify.verify_dir(store / "ledger").exit_code == ExitCode.OK
    assert sorted(p.name for p in (store / "ledger").iterdir()) == before


# --- stored bytes must be the canonical record (M1-CR-VER-02) ----------------------------------

REFORMATTED: dict[str, Callable[[bytes], bytes]] = {
    "indented": lambda b: json.dumps(json.loads(b), indent=1).encode(),
    "spaces": lambda b: json.dumps(json.loads(b)).encode(),
    "crlf": lambda b: b + b"\r",
    "bom": lambda b: b"\xef\xbb\xbf" + b,
    "utf16": lambda b: b.decode().encode("utf-16"),
    "duplicate-key": lambda b: b'{"payload":{"smuggled":1},' + b[1:],
    "two-newlines": lambda b: b + b"\n\n",
}


@pytest.mark.parametrize("change", REFORMATTED.values(), ids=REFORMATTED.keys())
def test_a_line_that_is_not_canonical_is_a_break(change: Callable[[bytes], bytes]) -> None:
    lines = _vector("valid")
    lines[2] = change(lines[2])
    report = verify.verify_lines(lines)
    assert [(b.seq, b.kind) for b in report.breaks] == [(2, "invalid_record")]
    assert report.exit_code == ExitCode.INTEGRITY
