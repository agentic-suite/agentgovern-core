"""The ledger writes its own genesis record (design/ledger.md §3.7; WBS 1.5; RE-5)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agentgovern import config as cfgmod
from agentgovern.clock import FakeClock, TimeGuard
from agentgovern.errors import AgentgovernError, ExitCode
from agentgovern.layout import ensure_store
from agentgovern.record.ledger.chain import verify_chain
from agentgovern.record.ledger.envelope import GENESIS_PREV, GENESIS_TYPE, STORE_FORMAT
from agentgovern.record.ledger.sink import Sink, get_sink
from agentgovern.record.ledger.writer import Ledger, NewRecord, open_ledger

pytestmark = pytest.mark.req("RE-5")

START = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)
TYPE = "agentgovern.test.event.v1"
SINKS = ["memory", "jsonl", "sqlite"]


def _open(path: Path, sink: Sink, *, registered: bool = True) -> Ledger:
    return Ledger.open(
        path, sink=sink, guard=TimeGuard(FakeClock(START)), is_registered=lambda _t: registered
    )


def _records(sink: Sink) -> list[dict[str, object]]:
    return [json.loads(line) for line in sink.read()]


@pytest.mark.parametrize("name", SINKS)
def test_opening_an_empty_store_writes_the_genesis_record(tmp_path: Path, name: str) -> None:
    sink = get_sink(name)
    with _open(tmp_path, sink) as ledger:
        assert ledger.tip is not None
        assert ledger.tip.seq == 0
        records = _records(sink)
    assert len(records) == 1
    genesis = records[0]
    assert genesis["seq"] == 0
    assert genesis["type"] == GENESIS_TYPE
    assert genesis["payload"] == {"format": STORE_FORMAT}
    assert genesis["ctx"] is None
    assert genesis["prev_hash"] == GENESIS_PREV
    assert genesis["tombstone"] is None
    assert genesis["ts"] == "2026-11-30T12:00:00.000000Z"


@pytest.mark.parametrize("name", SINKS)
def test_the_first_caller_record_is_seq_1_and_the_chain_verifies(tmp_path: Path, name: str) -> None:
    sink = get_sink(name)
    with _open(tmp_path, sink) as ledger:
        env = ledger.append(TYPE, {"n": 1})
        lines = list(sink.read())
    assert env.seq == 1
    assert verify_chain(lines).intact


@pytest.mark.parametrize("name", ["jsonl", "sqlite"])
def test_reopening_a_store_does_not_write_a_second_genesis(tmp_path: Path, name: str) -> None:
    with _open(tmp_path, get_sink(name)) as ledger:
        ledger.append(TYPE, {"n": 1})
    sink = get_sink(name)
    with _open(tmp_path, sink) as ledger:
        assert ledger.tip is not None
        assert ledger.tip.seq == 1
        kinds = [r["type"] for r in _records(sink)]
    assert kinds == [GENESIS_TYPE, TYPE]


def test_the_genesis_does_not_depend_on_the_registry_hook(tmp_path: Path) -> None:
    sink = get_sink("memory")
    with _open(tmp_path, sink, registered=False) as ledger:
        assert ledger.tip is not None
        assert ledger.tip.seq == 0


@pytest.mark.parametrize("name", SINKS)
def test_a_caller_cannot_append_a_genesis_record(tmp_path: Path, name: str) -> None:
    sink = get_sink(name)
    with _open(tmp_path, sink) as ledger:
        with pytest.raises(AgentgovernError) as err:
            ledger.append(GENESIS_TYPE, {"format": 1})
        assert err.value.reason == "genesis_reserved"
        assert err.value.code == ExitCode.USAGE
        with pytest.raises(AgentgovernError) as batch:
            ledger.append_batch([NewRecord(TYPE, {}), NewRecord(GENESIS_TYPE, {"format": 1})])
        assert batch.value.reason == "genesis_reserved"
        assert len(_records(sink)) == 1  # the ledger's own genesis only; nothing of the batch
        assert ledger.append(TYPE, {}).seq == 1


def test_open_ledger_writes_the_genesis_too(tmp_path: Path) -> None:
    store = tmp_path / "store"
    ensure_store(store)
    cfg = cfgmod.Config()
    with open_ledger(store, cfg, guard=TimeGuard(FakeClock(START))) as ledger:
        assert ledger.tip is not None
        assert ledger.tip.seq == 0
        first = next(iter(ledger.sink.read()))
    assert json.loads(first)["type"] == GENESIS_TYPE
