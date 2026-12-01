"""Idempotent intake keys: a redelivered frame appends nothing (design/ledger.md §10; WBS 1.19, IN-8)."""

from __future__ import annotations

import json
import os
import sqlite3
import stat
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from agentgovern import canonical
from agentgovern import config as cfgmod
from agentgovern.clock import FakeClock, TimeGuard
from agentgovern.errors import AgentgovernError
from agentgovern.layout import ensure_dir, ensure_store
from agentgovern.record.ledger import dedup
from agentgovern.record.ledger.chain import verify_chain
from agentgovern.record.ledger.dedup import Intake, IntakeResult
from agentgovern.record.ledger.sink import get_sink
from agentgovern.record.ledger.writer import Ledger

pytestmark = pytest.mark.req("IN-8")

START = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)
TYPE = "agentgovern.test.event.v1"
FALLBACK = "agentgovern.test.fallback.v1"
DAY = 86_400


class Rig:
    """One store, reopenable: ledger, intake and a shared FakeClock."""

    def __init__(self, store: Path, sink: str, clock: FakeClock) -> None:
        self.store, self.sink_name, self.clock = store, sink, clock
        self.ledger: Ledger
        self.intake: Intake
        self.is_open = False

    def open(self, window: int = DAY) -> Rig:
        guard = TimeGuard(self.clock)
        self.ledger = Ledger.open(
            ensure_dir(self.store, "ledger"),
            sink=get_sink(self.sink_name),
            guard=guard,
            is_registered=lambda _t: True,
        )
        self.intake = Intake.open(
            self.ledger,
            ensure_dir(self.store, "index"),
            guard=guard,
            window_seconds=window,
            fallback_types=frozenset({FALLBACK}),
        )
        self.is_open = True
        return self

    def close(self) -> None:
        self.intake.close()
        self.ledger.close()
        self.is_open = False

    def send(self, n: int = 1, **kw: Any) -> IntakeResult:
        kw.setdefault("session_id", "s1")
        kw.setdefault("span_id", "sp1")
        kw.setdefault("step_type", "decide")
        return self.intake.append(TYPE, {"n": n}, **kw)

    def lines(self) -> list[bytes]:
        return list(self.ledger.sink.read())

    @property
    def index(self) -> Path:
        return self.store / "index" / dedup.INDEX_NAME


@pytest.fixture(params=["jsonl", "sqlite"])
def rig(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Rig]:
    store = tmp_path / "store"
    ensure_store(store)
    r = Rig(store, request.param, FakeClock(START)).open()
    yield r
    if r.is_open:
        r.close()


def test_first_delivery_appends_and_second_appends_nothing(rig: Rig) -> None:
    first = rig.send()
    before = rig.lines()
    again = rig.send()
    assert (first.duplicate, again.duplicate) == (False, True)
    assert (again.seq, again.hash) == (first.seq, first.hash)
    assert rig.lines() == before
    assert verify_chain(before).intact


def test_a_redelivery_with_a_different_payload_still_appends_nothing(rig: Rig) -> None:
    first = rig.send(1)
    assert rig.send(2).seq == first.seq


def test_each_key_part_distinguishes_frames(rig: Rig) -> None:
    seqs = {
        rig.send().seq,
        rig.send(session_id="s2").seq,
        rig.send(span_id="sp2").seq,
        rig.send(step_type="approve").seq,
    }
    assert len(seqs) == 4


def test_the_key_is_stored_in_the_payload(rig: Rig) -> None:
    rig.send()
    stored = json.loads(rig.lines()[-1])["payload"]
    assert stored["n"] == 1
    assert stored["intake"] == {"session_id": "s1", "span_id": "sp1", "step_type": "decide"}


def test_redelivery_after_a_restart_appends_nothing(rig: Rig) -> None:
    first = rig.send()
    rig.close()
    rig.open()
    again = rig.send()
    assert again.duplicate
    assert (again.seq, again.hash) == (first.seq, first.hash)
    assert sum(1 for line in rig.lines() if b'"sp1"' in line) == 1


def test_restart_survives_a_deleted_index(rig: Rig) -> None:
    first = rig.send()
    rig.close()
    rig.index.unlink()
    rig.open()
    assert rig.send().seq == first.seq


def test_restart_catches_up_when_the_index_is_behind_the_chain(rig: Rig) -> None:
    rig.send(span_id="a")
    # Crash between the append and the index write: the record is in the ledger, not in the index.
    lost = {"session_id": "s1", "span_id": "lost", "step_type": "decide"}
    rig.ledger.append(TYPE, {"n": 9, "intake": lost})
    rig.close()
    rig.open()
    assert rig.send(span_id="lost").duplicate
    assert rig.send(span_id="a").duplicate


def test_restart_rebuilds_when_the_index_is_ahead_of_the_chain(rig: Rig) -> None:
    rig.send(span_id="a")
    rig.close()
    con = sqlite3.connect(rig.index)
    con.execute("INSERT INTO dedup VALUES ('ahead', 999, 'sha256:00', ?)", (START.timestamp(),))
    con.commit()
    con.close()
    rig.open()
    assert rig.send(span_id="a").duplicate


def test_inside_the_window_is_a_duplicate_outside_it_appends_again(rig: Rig) -> None:
    first = rig.send()
    rig.clock.advance(DAY - 1)
    assert rig.send().duplicate
    rig.clock.advance(2)
    fresh = rig.send()
    assert not fresh.duplicate
    assert fresh.seq > first.seq
    assert rig.send().seq == fresh.seq  # the new record now holds the key


def test_the_window_holds_across_a_restart_and_expires_across_one(rig: Rig) -> None:
    first = rig.send()
    rig.close()
    rig.clock.advance(DAY - 5)
    rig.open()
    assert rig.send().seq == first.seq
    rig.close()
    rig.clock.advance(10)
    rig.open()
    assert not rig.send().duplicate


def test_rebuild_ignores_records_older_than_the_window(rig: Rig) -> None:
    rig.send(span_id="old")
    rig.clock.advance(DAY + 10)
    rig.send(span_id="new")
    rig.close()
    rig.index.unlink()
    rig.open()
    assert rig.send(span_id="new").duplicate
    assert not rig.send(span_id="old").duplicate


def test_the_index_is_bounded_by_the_window(rig: Rig) -> None:
    for i in range(5):
        rig.send(span_id=f"a{i}")
    rig.clock.advance(DAY + 1)
    rig.send(span_id="b")
    con = sqlite3.connect(rig.index)
    rows = con.execute("SELECT count(*) FROM dedup").fetchone()[0]
    con.close()
    assert rows == 1


def test_rebuild_scans_back_in_chunks(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dedup, "_CHUNK", 3)
    for i in range(10):
        rig.send(span_id=f"a{i}")
    rig.clock.advance(DAY + 10)
    for i in range(4):
        rig.send(span_id=f"n{i}")
    rig.close()
    rig.index.unlink()
    rig.open()
    assert all(rig.send(span_id=f"n{i}").duplicate for i in range(4))
    assert not rig.send(span_id="a0").duplicate


def test_a_rebuild_skips_records_without_a_valid_key(rig: Rig) -> None:
    rig.ledger.append(TYPE, {"n": 1})
    rig.ledger.append(TYPE, {"n": 2, "intake": "not-a-mapping"})
    rig.ledger.append(TYPE, {"n": 3, "intake": {"session_id": 1}})
    rig.send()
    rig.close()
    rig.index.unlink()
    rig.open()
    assert rig.send().duplicate


# -- fallback ---------------------------------------------------------------------------------


def _fb(rig: Rig, payload: dict[str, Any] | None = None, **kw: Any) -> IntakeResult:
    session = kw.pop("session_id", "s1")
    return rig.intake.append(
        FALLBACK, payload if payload is not None else {"x": 1}, session_id=session, step_type="tool", **kw
    )


def test_fallback_dedups_same_content_in_the_same_second(rig: Rig) -> None:
    first = _fb(rig)
    again = _fb(rig)
    assert again.duplicate
    assert again.seq == first.seq


def test_fallback_appends_for_other_content_session_or_second(rig: Rig) -> None:
    first = _fb(rig)
    assert _fb(rig, {"x": 2}).seq != first.seq
    assert not _fb(rig, session_id="s2").duplicate
    rig.clock.advance(1)
    assert not _fb(rig).duplicate


def test_fallback_survives_a_restart_and_a_rebuild(rig: Rig) -> None:
    first = _fb(rig)
    rig.close()
    rig.open()
    assert _fb(rig).seq == first.seq
    rig.close()
    rig.index.unlink()
    rig.open()
    assert _fb(rig).seq == first.seq


def test_fallback_is_not_used_when_a_span_id_is_present(rig: Rig) -> None:
    rig.intake.append(FALLBACK, {"x": 1}, session_id="s1", step_type="tool", span_id="p")
    assert rig.intake.append(FALLBACK, {"x": 2}, session_id="s1", step_type="tool", span_id="p").duplicate


def test_a_missing_span_id_on_a_type_that_did_not_opt_in_is_refused(rig: Rig) -> None:
    before = rig.lines()
    with pytest.raises(ValueError, match="span_id"):
        rig.send(span_id=None)
    assert rig.lines() == before


@pytest.mark.parametrize("field", ["session_id", "step_type"])
def test_empty_key_parts_are_refused(rig: Rig, field: str) -> None:
    parts: dict[str, Any] = {"session_id": "s", "step_type": "t", "span_id": "p", field: ""}
    with pytest.raises(ValueError, match=field):
        rig.intake.append(TYPE, {}, **parts)


# -- index file and config --------------------------------------------------------------------


def test_the_index_file_is_owner_only(rig: Rig) -> None:
    rig.send()
    assert stat.S_IMODE(os.stat(rig.index).st_mode) == 0o600


def test_open_intake_reads_the_window_from_config(tmp_path: Path) -> None:
    store = tmp_path / "s"
    ensure_store(store)
    cfg = cfgmod.Config.model_validate({"ledger": {"dedup_window_seconds": 60}})
    guard = TimeGuard(FakeClock(START))
    ledger = Ledger.open(
        ensure_dir(store, "ledger"), sink=get_sink("jsonl"), guard=guard, is_registered=lambda _t: True
    )
    intake = dedup.open_intake(store, cfg, ledger, guard=guard)
    assert intake.window_seconds == 60
    intake.close()
    ledger.close()


def test_the_default_window_is_24_hours() -> None:
    assert cfgmod.Config().ledger.dedup_window_seconds == DAY


def test_an_unreadable_index_is_replaced_and_rebuilt(rig: Rig) -> None:
    first = rig.send()
    rig.close()
    rig.index.write_bytes(b"this is not a database" * 100)
    rig.open()
    assert rig.send().seq == first.seq


def test_an_empty_span_id_is_refused(rig: Rig) -> None:
    with pytest.raises(ValueError, match="span_id"):
        rig.send(span_id="")


def test_an_empty_ledger_opens_an_empty_index(tmp_path: Path) -> None:
    store = tmp_path / "s"
    ensure_store(store)
    guard = TimeGuard(FakeClock(START))
    ledger = Ledger.open(
        ensure_dir(store, "ledger"), sink=get_sink("jsonl"), guard=guard, is_registered=lambda _t: True
    )
    intake = Intake.open(ledger, ensure_dir(store, "index"), guard=guard, window_seconds=DAY)
    assert intake.window_seconds == DAY
    intake.close()
    ledger.close()


def test_a_fallback_shaped_record_with_a_bad_digest_is_skipped_in_a_rebuild(rig: Rig) -> None:
    bad = {"session_id": "s1", "span_id": None, "step_type": "tool", "content_digest": 5, "bucket": 1}
    rig.ledger.append(TYPE, {"n": 1, "intake": bad})
    rig.ledger.append(TYPE, {"n": 2, "intake": {**bad, "span_id": 7}})
    rig.close()
    rig.index.unlink()
    rig.open()
    assert not rig.send().duplicate


def test_an_index_that_is_a_link_is_refused(rig: Rig, tmp_path: Path) -> None:
    rig.close()
    rig.index.unlink()
    rig.index.symlink_to(tmp_path / "elsewhere")
    with pytest.raises(AgentgovernError) as err:
        rig.open()
    assert err.value.reason == "store_unwritable"
    rig.ledger.close()


# -- M1 review findings (#225) ----------------------------------------------------------------

TOKEN_A = "ghp_" + "a" * 36
TOKEN_B = "ghp_" + "b" * 36


def _sql(rig: Rig, statement: str, *args: Any) -> None:
    con = sqlite3.connect(rig.index)
    con.execute(statement, args)
    con.commit()
    con.close()


def test_a_deleted_index_row_is_restored_at_open(rig: Rig) -> None:
    first = rig.send(span_id="a")
    rig.send(span_id="b")
    rig.close()
    _sql(rig, "DELETE FROM dedup WHERE seq = ?", first.seq)
    rig.open()
    again = rig.send(span_id="a")
    assert again.duplicate
    assert again.seq == first.seq


def test_a_forged_index_row_does_not_swallow_a_new_frame(rig: Rig) -> None:
    first = rig.send(span_id="a")
    rig.close()
    forged = dedup._primary_key("s1", "never-seen", "decide")
    _sql(rig, "INSERT INTO dedup VALUES (?, 99, 'sha256:00', ?)", forged, START.timestamp())
    rig.open()
    assert not rig.send(span_id="never-seen").duplicate
    assert rig.send(span_id="a").seq == first.seq


@pytest.mark.parametrize(
    "change",
    ["UPDATE dedup SET seq = 0", "UPDATE dedup SET hash = 'sha256:00'", "UPDATE dedup SET ts = ts + 9"],
)
def test_a_tampered_index_row_is_corrected_at_open(rig: Rig, change: str) -> None:
    first = rig.send()
    rig.close()
    _sql(rig, change)
    rig.open()
    again = rig.send()
    assert (again.seq, again.hash) == (first.seq, first.hash)


@pytest.mark.parametrize("part", ["session_id", "span_id", "step_type"])
def test_a_secret_shaped_id_keeps_its_key_under_redaction(rig: Rig, part: str) -> None:
    one: dict[str, Any] = {part: TOKEN_A}
    two: dict[str, Any] = {part: TOKEN_B}
    first = rig.send(**one)
    other = rig.send(**two)  # redacts to the same text, still a different frame
    assert not other.duplicate
    assert rig.send(**one).seq == first.seq
    assert TOKEN_A.encode() not in b"".join(rig.lines())
    assert TOKEN_A.encode() not in rig.index.read_bytes()
    rig.close()
    rig.index.unlink()
    rig.open()
    assert rig.send(**one).seq == first.seq
    assert rig.send(**two).seq == other.seq
    assert rig.send(**one).duplicate


def test_an_email_shaped_session_id_in_a_fallback_key_survives_a_rebuild(rig: Rig) -> None:
    first = _fb(rig, session_id="someone@example.com")
    assert not _fb(rig, session_id="other@example.com").duplicate
    rig.close()
    rig.index.unlink()
    rig.open()
    assert _fb(rig, session_id="someone@example.com").seq == first.seq


def test_no_plain_digest_of_an_unredacted_payload_is_stored(rig: Rig) -> None:
    payload = {"token": "hunter2"}
    first = _fb(rig, payload)
    assert not _fb(rig, {"token": "hunter3"}).duplicate
    raw = b"".join(rig.lines()).decode()
    assert canonical.digest(payload).removeprefix("sha256:") not in raw
    rig.close()
    rig.index.unlink()
    rig.open()
    assert _fb(rig, payload).seq == first.seq


def test_without_a_store_layout_the_key_lasts_one_process(tmp_path: Path) -> None:
    guard = TimeGuard(FakeClock(START))
    (tmp_path / "idx").mkdir()
    sink = get_sink("jsonl")
    with Ledger.open(tmp_path, sink=sink, guard=guard, is_registered=lambda _t: True) as ledger:
        intake = Intake.open(ledger, tmp_path / "idx", guard=guard, window_seconds=DAY)
        parts: dict[str, Any] = {"session_id": TOKEN_A, "span_id": "p", "step_type": "t"}
        first = intake.append(TYPE, {}, **parts)
        assert intake.append(TYPE, {}, **parts).seq == first.seq
        intake.close()
    assert not (tmp_path.parent / "secrets").exists()


def test_a_damaged_local_key_is_replaced(rig: Rig) -> None:
    rig.send(span_id=TOKEN_A)
    key = rig.store / "secrets" / "local-digest.key"
    rig.close()
    key.write_bytes(b"short")
    rig.open()
    rig.send(span_id=TOKEN_B)
    assert len(key.read_bytes()) == 32


def test_fallback_identical_frames_across_a_second_boundary_both_append(rig: Rig) -> None:
    rig.clock.advance(0.999)
    first = _fb(rig)
    rig.clock.advance(0.002)
    assert _fb(rig).seq != first.seq  # Q15: the bucket is the whole second, not a sliding second


def test_a_forward_clock_jump_past_the_window_evicts_every_key(rig: Rig) -> None:
    for span in ("a", "b"):
        rig.send(span_id=span)
    rig.clock.advance(DAY * 3)  # the wall clock is the only measure of age (Q15)
    assert not rig.send(span_id="a").duplicate
    assert not rig.send(span_id="b").duplicate


@pytest.mark.parametrize("chunk", [1, 1000])
def test_the_first_record_of_a_key_wins_on_rebuild(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, chunk: int
) -> None:
    monkeypatch.setattr(dedup, "_CHUNK", chunk)
    key = {"session_id": "s1", "span_id": "sp1", "step_type": "decide"}
    original = rig.ledger.append(TYPE, {"n": 1, "intake": key})
    rig.ledger.append(TYPE, {"n": 2, "intake": key})
    rig.close()
    rig.open()
    assert rig.send().seq == original.seq


def test_a_payload_with_its_own_intake_field_is_recorded(rig: Rig) -> None:
    parts: dict[str, Any] = {"session_id": "s", "step_type": "t", "span_id": "p"}
    first = rig.intake.append(TYPE, {"n": 1, "intake": {"from": "caller"}}, **parts)
    stored = json.loads(rig.lines()[-1])["payload"]
    assert stored["n"] == 1
    assert stored["intake"] == {
        "session_id": "s",
        "span_id": "p",
        "step_type": "t",
        "caller": {"from": "caller"},
    }
    rig.close()
    rig.open()
    assert rig.intake.append(TYPE, {"intake": 2}, **parts).seq == first.seq


def test_the_fallback_digest_covers_a_callers_intake_field(rig: Rig) -> None:
    assert not _fb(rig, {"intake": 1}).duplicate
    assert not _fb(rig, {"intake": 2}).duplicate
    assert _fb(rig, {"intake": 1}).duplicate


def test_a_local_key_that_is_a_link_is_refused(rig: Rig, tmp_path: Path) -> None:
    (tmp_path / "elsewhere").write_bytes(b"k" * 32)
    (ensure_dir(rig.store, "secrets") / dedup.LOCAL_KEY_NAME).symlink_to(tmp_path / "elsewhere")
    with pytest.raises(AgentgovernError) as err:
        rig.send(span_id=TOKEN_A)
    assert err.value.reason == "store_unwritable"
