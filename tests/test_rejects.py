"""The rejects store: bounded, owner-only, chained, never exported (design/ledger.md §9, WBS 1.8)."""

from __future__ import annotations

import json
import os
import re
import stat
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agentgovern import layout
from agentgovern.clock import FakeClock, TimeGuard
from agentgovern.context import ULID_PATTERN
from agentgovern.errors import AgentgovernError
from agentgovern.record import rejects
from agentgovern.record.events import registry
from agentgovern.record.ledger.chain import verify_chain
from agentgovern.record.ledger.sink import MemorySink
from agentgovern.record.ledger.writer import Ledger
from agentgovern.redact import DEFAULT
from tests.canary import CANARIES

pytestmark = pytest.mark.req("RE-9")

START = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)
BAD = b"\xff\xfe not json at all"


def _guard() -> TimeGuard:
    return TimeGuard(FakeClock(START))


def _ledger(tmp_path: Path, sink: MemorySink | None = None) -> Ledger:
    lock_dir = tmp_path / "ledger-lock"
    lock_dir.mkdir(mode=0o700, exist_ok=True)
    return Ledger.open(
        lock_dir,
        sink=sink if sink is not None else MemorySink(),
        guard=_guard(),
        is_registered=registry.is_registered,
    )


@pytest.fixture
def store(tmp_path: Path) -> Path:
    path = tmp_path / "store"
    path.mkdir(mode=0o700)
    return path


def _records(sink: MemorySink) -> list[dict[str, object]]:
    return [json.loads(line) for line in sink.lines]


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_put_stores_owner_only_and_chains_a_hook_error(store: Path, tmp_path: Path) -> None:
    sink = MemorySink()
    with _ledger(tmp_path, sink) as ledger:
        entry = rejects.RejectsStore(store, _guard()).put(ledger, BAD, source="hook", reason="not_json")
    assert re.fullmatch(ULID_PATTERN, entry.id)
    folder = store / "rejects"
    assert _mode(folder) == 0o700
    assert _mode(folder / f"{entry.id}.bin") == 0o600
    assert _mode(folder / f"{entry.id}.json") == 0o600
    assert (folder / f"{entry.id}.bin").read_bytes() == BAD
    last = _records(sink)[-1]
    assert last["type"] == "agentgovern.hook-error.v1"
    assert last["payload"] == {
        "reject_id": entry.id,
        "size": len(BAD),
        "digest": entry.digest,
        "reason": "not_json",
    }
    assert verify_chain(sink.lines).intact


def test_the_ledger_never_holds_the_raw_bytes(store: Path, tmp_path: Path) -> None:
    sink = MemorySink()
    with _ledger(tmp_path, sink) as ledger:
        rejects.RejectsStore(store, _guard()).put(ledger, BAD + b"UNIQUE-RAW-MARK", source="s", reason="r")
    assert all(b"UNIQUE-RAW-MARK" not in line for line in sink.lines)


def test_metadata_is_redacted_but_bytes_are_kept_raw(store: Path, tmp_path: Path) -> None:
    secret = CANARIES[0].text
    marker = CANARIES[0].marker
    with _ledger(tmp_path) as ledger:
        entry = rejects.RejectsStore(store, _guard()).put(
            ledger, secret.encode(), source=f"hook {secret}", reason=f"bad {secret}"
        )
    meta = (store / "rejects" / f"{entry.id}.json").read_text()
    assert marker not in meta
    assert (store / "rejects" / f"{entry.id}.bin").read_bytes() == secret.encode()


def test_a_refused_append_leaves_no_files(store: Path, tmp_path: Path) -> None:
    ledger = _ledger(tmp_path)
    ledger.close()
    with pytest.raises(RuntimeError):
        rejects.RejectsStore(store, _guard()).put(ledger, BAD, source="s", reason="r")
    assert list((store / "rejects").iterdir()) == []


def test_a_reject_on_a_fresh_ledger_chains_right_after_the_ledgers_own_genesis(
    store: Path, tmp_path: Path
) -> None:
    with _ledger(tmp_path) as ledger:
        assert ledger.tip is not None
        assert ledger.tip.seq == 0
        entry = rejects.RejectsStore(store, _guard()).put(ledger, BAD, source="s", reason="r")
        assert ledger.tip.seq == 1
    assert (store / "rejects" / f"{entry.id}.bin").read_bytes() == BAD


def test_entries_are_listed_oldest_first_and_unknown_ids_are_not_found(store: Path, tmp_path: Path) -> None:
    clock = FakeClock(START)
    with _ledger(tmp_path) as ledger:
        rs = rejects.RejectsStore(store, TimeGuard(clock))
        first = rs.put(ledger, b"a", source="s", reason="r")
        clock.advance(1)
        second = rs.put(ledger, b"b", source="s", reason="r")
    assert [e.id for e in rs.entries()] == [first.id, second.id]
    assert rs.get(first.id) == first
    for bad in ("../../etc/passwd", "01ARZ3NDEKTSV4RRFFQ69G5FAV", "", "x" * 40):
        with pytest.raises(AgentgovernError) as err:
            rs.get(bad)
        assert err.value.reason == "reject_not_found"


def test_a_store_without_rejects_lists_nothing(store: Path) -> None:
    assert rejects.RejectsStore(store, _guard()).entries() == []


def test_corrupt_metadata_is_reported_and_does_not_disable_the_store(store: Path, tmp_path: Path) -> None:
    with _ledger(tmp_path) as ledger:
        rs = rejects.RejectsStore(store, _guard())
        entry = rs.put(ledger, b"a", source="s", reason="r")
        (store / "rejects" / f"{entry.id}.json").write_text("{not json")
        assert rs.entries() == []
        assert [p.name for p in rs.scan().problems] == [f"{entry.id}.json"]
        with pytest.raises(AgentgovernError) as err:
            rs.get(entry.id)
        assert err.value.reason == "store_unreadable"
        new = rs.put(ledger, b"b", source="s", reason="r")  # the new reject is not lost
        assert [e.id for e in rs.clear(ledger, reason="tidy")] == [new.id]
    assert (store / "rejects" / f"{entry.id}.json").exists()  # left for a human
    assert (store / "rejects" / f"{entry.id}.bin").exists()


def test_the_count_bound_evicts_the_oldest_and_says_so(store: Path, tmp_path: Path) -> None:
    clock = FakeClock(START)
    sink = MemorySink()
    with _ledger(tmp_path, sink) as ledger:
        rs = rejects.RejectsStore(store, TimeGuard(clock), max_entries=2)
        ids = []
        for i in range(3):
            clock.advance(1)
            ids.append(rs.put(ledger, f"x{i}".encode(), source="s", reason="r").id)
    entries = {e.id: e for e in rs.entries()}
    assert entries[ids[0]].dropped
    assert not (store / "rejects" / f"{ids[0]}.bin").exists()
    assert not entries[ids[1]].dropped
    assert not entries[ids[2]].dropped
    marker = [r["payload"] for r in _records(sink) if r["type"] == "agentgovern.store-access.v1"]
    assert marker == [{"reject_id": ids[0], "action": "evicted"}]
    assert verify_chain(sink.lines).intact


def test_the_byte_bound_evicts_until_the_new_entry_fits(store: Path, tmp_path: Path) -> None:
    clock = FakeClock(START)
    with _ledger(tmp_path) as ledger:
        rs = rejects.RejectsStore(store, TimeGuard(clock), max_bytes=10)
        a = rs.put(ledger, b"1234", source="s", reason="r")
        clock.advance(1)
        b = rs.put(ledger, b"1234", source="s", reason="r")
        clock.advance(1)
        c = rs.put(ledger, b"123456", source="s", reason="r")
    by_id = {e.id: e for e in rs.entries()}
    assert by_id[a.id].dropped
    assert not by_id[c.id].dropped
    assert sum(e.size for e in by_id.values() if not e.dropped) <= 10
    assert b.id in by_id


def test_an_input_over_the_byte_cap_keeps_only_its_stub(store: Path, tmp_path: Path) -> None:
    sink = MemorySink()
    with _ledger(tmp_path, sink) as ledger:
        rs = rejects.RejectsStore(store, _guard(), max_bytes=8)
        entry = rs.put(ledger, b"0123456789", source="s", reason="r")
        assert entry.dropped
        assert not (store / "rejects" / f"{entry.id}.bin").exists()
        assert _records(sink)[-1]["type"] == "agentgovern.hook-error.v1"
        with pytest.raises(AgentgovernError) as err:
            rs.read_raw(ledger, entry.id)
    assert err.value.reason == "reject_not_found"


def test_the_preview_is_redacted_and_bounded(store: Path, tmp_path: Path) -> None:
    secret = CANARIES[0].text
    marker = CANARIES[0].marker
    with _ledger(tmp_path) as ledger:
        rs = rejects.RejectsStore(store, _guard())
        entry = rs.put(ledger, (secret + "z" * 5000).encode(), source="s", reason="r")
    text = rs.preview(entry.id)
    assert marker not in text
    assert len(text) <= rejects.PREVIEW_CHARS + 64


def test_a_raw_read_is_chained_and_returns_the_bytes(store: Path, tmp_path: Path) -> None:
    sink = MemorySink()
    with _ledger(tmp_path, sink) as ledger:
        rs = rejects.RejectsStore(store, _guard())
        entry = rs.put(ledger, BAD, source="s", reason="r")
        assert rs.read_raw(ledger, entry.id) == BAD
    last = _records(sink)[-1]
    assert last["type"] == "agentgovern.store-access.v1"
    assert last["payload"] == {"reject_id": entry.id, "action": "raw-inspect"}


def test_a_raw_read_of_an_unknown_id_records_nothing(store: Path, tmp_path: Path) -> None:
    sink = MemorySink()
    with _ledger(tmp_path, sink) as ledger:
        before = len(sink.lines)
        with pytest.raises(AgentgovernError):
            rejects.RejectsStore(store, _guard()).read_raw(ledger, "0" * 26)
        assert len(sink.lines) == before


def test_requeue_is_idempotent(store: Path, tmp_path: Path) -> None:
    sink = MemorySink()
    with _ledger(tmp_path, sink) as ledger:
        rs = rejects.RejectsStore(store, _guard())
        entry = rs.put(ledger, BAD, source="s", reason="r")
        first = rs.requeue(ledger, entry.id)
        count = len(sink.lines)
        second = rs.requeue(ledger, entry.id)
        third = rs.requeue(ledger, entry.id)
    assert first == rejects.Requeued(seq=count - 1, already=False)
    assert second == rejects.Requeued(seq=first.seq, already=True) == third
    assert len(sink.lines) == count
    assert rs.get(entry.id).requeued_seq == first.seq
    assert _mode(store / "rejects" / f"{entry.id}.json") == 0o600


def test_requeue_uses_the_intake_hook_when_given(store: Path, tmp_path: Path) -> None:
    seen: list[bytes] = []

    def intake(data: bytes) -> int:
        seen.append(data)
        return 42

    with _ledger(tmp_path) as ledger:
        rs = rejects.RejectsStore(store, _guard())
        entry = rs.put(ledger, BAD, source="s", reason="r")
        out = rs.requeue(ledger, entry.id, resubmit=intake)
        again = rs.requeue(ledger, entry.id, resubmit=intake)
    assert out == rejects.Requeued(seq=42, already=False)
    assert again == rejects.Requeued(seq=42, already=True)
    assert seen == [BAD]


def test_requeue_of_a_dropped_entry_is_refused(store: Path, tmp_path: Path) -> None:
    with _ledger(tmp_path) as ledger:
        rs = rejects.RejectsStore(store, _guard(), max_bytes=1)
        entry = rs.put(ledger, b"abc", source="s", reason="r")
        with pytest.raises(AgentgovernError) as err:
            rs.requeue(ledger, entry.id)
    assert err.value.reason == "reject_not_found"


def test_clear_removes_files_and_chains_one_record(store: Path, tmp_path: Path) -> None:
    sink = MemorySink()
    with _ledger(tmp_path, sink) as ledger:
        rs = rejects.RejectsStore(store, _guard())
        put = sorted(
            (rs.put(ledger, f"b{i}".encode(), source="s", reason="r") for i in range(3)), key=lambda e: e.id
        )
        before = len(sink.lines)
        cleared = rs.clear(ledger, reason="tidy up")
        assert rs.clear(ledger, reason="again") == []
    assert [e.id for e in cleared] == [e.id for e in put]
    assert list((store / "rejects").iterdir()) == []
    assert len(sink.lines) == before + 1
    last = _records(sink)[-1]
    assert last["type"] == "agentgovern.store-access.v1"
    assert last["payload"] == {
        "action": "clear",
        "count": 3,
        "digests": [e.digest for e in put],
        "reason": "tidy up",
    }
    assert verify_chain(sink.lines).intact


def test_a_large_clear_is_split_so_no_record_is_oversized(
    store: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rejects, "CLEAR_DIGESTS_PER_RECORD", 2)
    sink = MemorySink()
    with _ledger(tmp_path, sink) as ledger:
        rs = rejects.RejectsStore(store, _guard())
        for _ in range(3):
            rs.put(ledger, b"x", source="s", reason="r")
        before = len(sink.lines)
        rs.clear(ledger, reason="tidy")
    tail = [r["payload"] for r in _records(sink)[before:]]
    assert [p["count"] for p in tail] == [2, 1]  # type: ignore[index]
    assert verify_chain(sink.lines).intact


def test_nothing_under_rejects_is_exportable(store: Path, tmp_path: Path) -> None:
    with _ledger(tmp_path) as ledger:
        entry = rejects.RejectsStore(store, _guard()).put(ledger, BAD, source="s", reason="r")
    assert not rejects.is_exportable(store, store / "rejects")
    assert not rejects.is_exportable(store, store / "rejects" / f"{entry.id}.bin")
    assert not rejects.is_exportable(store, store / "rejects" / ".." / "rejects" / "x")
    assert rejects.is_exportable(store, store / "ledger" / "seg-00000001.jsonl")


def test_only_the_rejects_module_names_the_rejects_directory() -> None:
    root = Path(rejects.__file__).resolve().parents[1]
    allowed = {"rejects.py", "layout.py", "cli.py"}
    offenders = [
        str(p.relative_to(root))
        for p in root.rglob("*.py")
        if p.name not in allowed and re.search(r"""["']rejects["']""", p.read_text())
    ]
    assert offenders == []


# ---------------------------------------------------------------- M1-CR-VER-03

STRADDLE_CLASSES = (
    "aws-access-key",
    "aws-secret-key",
    "github-token",
    "openai-key",
    "jwt",
    "private-key",
    "bearer-token",
    "connection-string",
    "credential",
    "email",
    "credit-card",
)


@pytest.mark.parametrize("cls", STRADDLE_CLASSES)
def test_a_secret_straddling_the_cut_never_shows(store: Path, tmp_path: Path, cls: str) -> None:
    canary = next(c for c in CANARIES if c.cls == cls)
    rs = rejects.RejectsStore(store, _guard())
    whole = r"(?:secret|pii):[a-z0-9-]+\[redacted(?: x\d+)?\]"
    with _ledger(tmp_path) as ledger:
        for inside in range(1, len(canary.text)):  # every position of the cut inside the secret's text
            pad = "." * (rejects.PREVIEW_CHARS - inside - 1) + " "
            entry = rs.put(ledger, (pad + canary.text + " tail" * 50).encode(), source="s", reason="r")
            shown = rs.preview(entry.id).split("\n[")[0]
            for start in range(len(canary.marker) - 5):
                assert canary.marker[start : start + 6] not in shown, inside
            # a placeholder is shown whole or not at all
            full = DEFAULT.text(pad + canary.text + " tail" * 50).value
            assert full.startswith(shown), inside
            assert not any(m.start() < len(shown) < m.end() for m in re.finditer(whole, full)), inside


# ---------------------------------------------------------------- M1-CR-VER-06


@pytest.mark.parametrize("bad_id", ["../victim", "..", "01ARZ3NDEKTSV4RRFFQ69G5FAV", 7, None])
def test_the_id_comes_from_the_filename_and_the_body_must_match(
    store: Path, tmp_path: Path, bad_id: object
) -> None:
    (store / "victim.bin").write_bytes(b"keep me")
    (store / "victim.json").write_text("{}")
    with _ledger(tmp_path) as ledger:
        rs = rejects.RejectsStore(store, _guard())
        entry = rs.put(ledger, b"a", source="s", reason="r")
        meta = store / "rejects" / f"{entry.id}.json"
        meta.write_text(json.dumps(json.loads(meta.read_text()) | {"id": bad_id}))
        assert rs.entries() == []
        assert [p.name for p in rs.scan().problems] == [meta.name]
        assert rs.clear(ledger, reason="tidy") == []
    assert (store / "victim.bin").read_bytes() == b"keep me"
    assert (store / "victim.json").exists()


# ---------------------------------------------------------------- M1-CR-VER-07


def _one_reject(store: Path, tmp_path: Path) -> str:
    with _ledger(tmp_path) as ledger:
        return rejects.RejectsStore(store, _guard()).put(ledger, BAD, source="s", reason="r").id


def test_links_into_rejects_are_not_exportable(store: Path, tmp_path: Path) -> None:
    rid = _one_reject(store, tmp_path)
    (tmp_path / "dirlink").symlink_to(store / "rejects")
    (tmp_path / "filelink").symlink_to(store / "rejects" / f"{rid}.bin")
    (tmp_path / "storelink").symlink_to(store)
    (tmp_path / "hardlink").hardlink_to(store / "rejects" / f"{rid}.bin")
    for path in (
        tmp_path / "dirlink",
        tmp_path / "dirlink" / "not-yet-there",
        tmp_path / "filelink",
        tmp_path / "hardlink",
        tmp_path / "storelink" / "rejects" / f"{rid}.bin",
    ):
        assert not rejects.is_exportable(store, path), path
    assert not rejects.is_exportable(tmp_path / "storelink", store / "rejects" / f"{rid}.bin")


def test_a_relative_store_or_path_is_resolved(
    store: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rid = _one_reject(store, tmp_path)
    monkeypatch.chdir(tmp_path)
    relative = Path(store.name)
    assert not rejects.is_exportable(relative, store / "rejects" / f"{rid}.bin")
    assert not rejects.is_exportable(store, relative / "rejects" / f"{rid}.bin")
    assert rejects.is_exportable(relative, Path("elsewhere"))


def test_another_spelling_of_rejects_on_a_case_insensitive_disk(store: Path, tmp_path: Path) -> None:
    rid = _one_reject(store, tmp_path)
    other = store / "REJECTS"
    if not other.exists():
        pytest.skip("the filesystem is case-sensitive")
    assert not rejects.is_exportable(store, other / f"{rid}.bin")
    assert not rejects.is_exportable(store, other / "not-yet-there")


def test_two_spellings_of_one_directory_are_caught_by_identity(
    store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Runs on any filesystem: ``samefile`` is made to answer as a case-insensitive disk would."""
    (store / "rejects").mkdir(mode=0o700)
    (store / "ALIAS").mkdir()
    real = os.path.samefile
    monkeypatch.setattr(os.path, "samefile", lambda a, b: Path(a).name == "ALIAS" or real(a, b))
    assert not rejects.is_exportable(store, store / "ALIAS" / "x")


# ---------------------------------------------------------------- M1-CR-VER-08


@pytest.mark.parametrize("kind", ["overflow", "array", "string", "not-utf8", "too-deep", "directory"])
def test_any_bad_metadata_is_one_problem_not_a_failure(store: Path, tmp_path: Path, kind: str) -> None:
    with _ledger(tmp_path) as ledger:
        rs = rejects.RejectsStore(store, _guard(), max_entries=1)
        good = rs.put(ledger, b"a", source="s", reason="r")
        bad = store / "rejects" / "00000000000000000000000000.json"
        doc = json.loads((store / "rejects" / f"{good.id}.json").read_text()) | {"id": bad.stem}
        bodies = {
            "overflow": json.dumps(doc).replace('"size": 1,', '"size": 1e999,').encode(),
            "array": b"[1]",
            "string": b'"text"',
            "not-utf8": b"\xff\xfe",
            "too-deep": b"[" * 100_000 + b"]" * 100_000,
        }
        if kind == "directory":
            bad.mkdir()
        else:
            bad.write_bytes(bodies[kind])
        assert [e.id for e in rs.entries()] == [good.id]
        assert [p.name for p in rs.scan().problems] == [bad.name]
        new = rs.put(ledger, b"b", source="s", reason="r")
        assert new.id in {e.id for e in rs.entries()}


# ---------------------------------------------------------------- M1-CR-VER-09


def _actions(sink: MemorySink, action: str) -> list[object]:
    payloads: list[dict[str, object]] = [
        r["payload"]  # type: ignore[misc]
        for r in _records(sink)
        if r["type"] == "agentgovern.store-access.v1"
    ]
    return [p["reject_id"] for p in payloads if p["action"] == action]


@pytest.mark.parametrize("data", [b"x", b"0123456789"], ids=["evicted", "oversize"])
def test_stubs_are_bounded_and_each_pruned_one_is_chained(store: Path, tmp_path: Path, data: bytes) -> None:
    clock = FakeClock(START)
    sink = MemorySink()
    ids = []
    with _ledger(tmp_path, sink) as ledger:
        rs = rejects.RejectsStore(store, TimeGuard(clock), max_entries=2, max_bytes=8, max_stubs=3)
        for _ in range(10):
            clock.advance(1)
            ids.append(rs.put(ledger, data, source="s", reason="r").id)
    entries = rs.entries()
    assert len([e for e in entries if e.dropped]) == 3
    assert len(entries) <= 5
    kept = {e.id for e in entries}
    assert _actions(sink, "pruned") == [i for i in ids if i not in kept]
    assert {p.stem for p in (store / "rejects").iterdir()} == kept
    assert verify_chain(sink.lines).intact


def test_an_entry_evicted_and_pruned_in_one_step_leaves_nothing(store: Path, tmp_path: Path) -> None:
    sink = MemorySink()
    with _ledger(tmp_path, sink) as ledger:
        rs = rejects.RejectsStore(store, _guard(), max_entries=1, max_stubs=0)
        a = rs.put(ledger, b"a", source="s", reason="r")
        b = rs.put(ledger, b"b", source="s", reason="r")
    assert [e.id for e in rs.entries()] == [b.id]
    assert _actions(sink, "evicted") == [a.id]
    assert _actions(sink, "pruned") == [a.id]
    assert {p.stem for p in (store / "rejects").iterdir()} == {b.id}


def test_orphan_bytes_are_counted_and_cleaned_on_the_next_put(store: Path, tmp_path: Path) -> None:
    sink = MemorySink()
    orphan = "00000000000000000000000000"
    (store / "rejects").mkdir(mode=0o700)
    (store / "rejects" / f"{orphan}.bin").write_bytes(b"z" * 100)
    with _ledger(tmp_path, sink) as ledger:
        rs = rejects.RejectsStore(store, _guard())
        assert [p.name for p in rs.scan().orphans] == [f"{orphan}.bin"]
        rs.put(ledger, b"a", source="s", reason="r")
    assert not rs.scan().orphans
    assert not (store / "rejects" / f"{orphan}.bin").exists()
    assert _actions(sink, "orphan-removed") == [orphan]


# ---------------------------------------------------------------- M1-CR-VER-15


class _Crash(BaseException):
    pass


@pytest.mark.parametrize("step", ["create_file", "write_file_atomic"])
def test_a_crash_while_publishing_never_leaves_an_unchained_reject(
    store: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    sink = MemorySink()
    seen: list[object] = []

    def crash(path: Path, data: bytes) -> None:
        seen.extend(r["type"] for r in _records(sink))
        raise _Crash

    with _ledger(tmp_path, sink) as ledger:
        rs = rejects.RejectsStore(store, _guard())
        with monkeypatch.context() as m:
            m.setattr(layout, step, crash)
            # a real crash runs no cleanup: keep whatever was on disk
            m.setattr(Path, "unlink", lambda self, missing_ok=False: None)
            with pytest.raises(_Crash):
                rs.put(ledger, b"a", source="s", reason="r")
        assert "agentgovern.hook-error.v1" in seen  # chained before any file appears
        assert rs.entries() == []
        rs.put(ledger, b"b", source="s", reason="r")
    assert not rs.scan().orphans
    assert len(rs.entries()) == 1


def test_a_directory_posing_as_orphan_bytes_does_not_block_a_put(store: Path, tmp_path: Path) -> None:
    (store / "rejects").mkdir(mode=0o700)
    (store / "rejects" / "00000000000000000000000000.bin").mkdir()
    with _ledger(tmp_path) as ledger:
        rs = rejects.RejectsStore(store, _guard())
        entry = rs.put(ledger, b"a", source="s", reason="r")
    assert [e.id for e in rs.entries()] == [entry.id]
