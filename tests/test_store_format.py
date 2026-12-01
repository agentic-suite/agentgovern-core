"""Store format version: one check, every entry point (design/ledger.md §3.7; WBS 1.5, RE-5)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from agentgovern.errors import AgentgovernError, ExitCode
from agentgovern.record import verify
from agentgovern.record.ledger import format as store_format
from agentgovern.record.ledger.chain import parse_line, verify_chain
from agentgovern.record.ledger.envelope import STORE_FORMAT, SUPPORTED_FORMATS
from agentgovern.record.ledger.jsonl import JsonlSink
from agentgovern.record.ledger.sink import MemorySink, Sink
from agentgovern.record.ledger.sqlite import SqliteSink
from tests import ledger_vectors as vec

pytestmark = pytest.mark.req("RE-5")


def _lines(version: int, count: int = 3) -> list[bytes]:
    return [
        __import__("json").dumps(r, separators=(",", ":")).encode() + b"\n"
        for r in vec.build_chain(count, genesis_format=version)
    ]


def test_this_build_writes_format_1_and_reads_only_format_1() -> None:
    assert STORE_FORMAT == 1
    assert sorted(SUPPORTED_FORMATS) == [1]
    assert store_format.is_supported(1)


@pytest.mark.parametrize("version", [0, 2, 99, -1])
def test_unknown_version_is_refused_naming_it(version: int) -> None:
    with pytest.raises(AgentgovernError) as err:
        store_format.require_supported(version)
    assert err.value.reason == "store_format_unsupported"
    assert f"format {version}" in err.value.message
    assert err.value.code is ExitCode.FAIL_CLOSED


@pytest.mark.parametrize("value", [True, 1.0, "1", None])
def test_only_a_real_integer_counts_as_a_version(value: object) -> None:
    assert not store_format.is_supported(value)


def test_genesis_format_reads_the_payload_of_a_stored_line() -> None:
    assert store_format.genesis_format(parse_line(_lines(2)[0])) == 2
    assert store_format.genesis_format(None) is None
    assert store_format.genesis_format({"payload": 3}) is None


@pytest.mark.parametrize("sink_cls", [JsonlSink, SqliteSink])
def test_a_sink_refuses_a_store_whose_genesis_names_an_unknown_version(
    tmp_path: Path, sink_cls: type[Sink]
) -> None:
    sink = sink_cls()
    sink.open(tmp_path)
    sink.append(_lines(7), sync=True)
    sink.close()
    with pytest.raises(AgentgovernError) as err:
        sink_cls().open(tmp_path)
    assert err.value.reason == "store_format_unsupported"
    assert "format 7" in err.value.message


@pytest.mark.parametrize("sink_cls", [JsonlSink, SqliteSink])
def test_a_sink_opens_a_format_1_store_and_an_empty_one(tmp_path: Path, sink_cls: type[Sink]) -> None:
    sink = sink_cls()
    sink.open(tmp_path)  # empty: no genesis yet
    sink.append(_lines(1), sync=True)
    sink.close()
    again = sink_cls()
    again.open(tmp_path)
    assert len(list(again.read())) == 3
    again.close()


def test_sqlite_meta_naming_an_unknown_version_is_refused(tmp_path: Path) -> None:
    sink = SqliteSink()
    sink.open(tmp_path)
    sink.close()
    con = sqlite3.connect(tmp_path / "ledger.db")
    con.execute("UPDATE meta SET value='3' WHERE key='format'")
    con.commit()
    con.close()
    with pytest.raises(AgentgovernError) as err:
        SqliteSink().open(tmp_path)
    assert err.value.reason == "store_format_unsupported"
    assert "format 3" in err.value.message


def test_sqlite_meta_that_is_not_a_number_is_refused(tmp_path: Path) -> None:
    SqliteSink().open(tmp_path)
    con = sqlite3.connect(tmp_path / "ledger.db")
    con.execute("UPDATE meta SET value='one' WHERE key='format'")
    con.commit()
    con.close()
    with pytest.raises(AgentgovernError) as err:
        SqliteSink().open(tmp_path)
    assert err.value.reason == "store_format_unsupported"
    assert "one" in err.value.message


def test_a_refused_store_is_not_rewritten(tmp_path: Path) -> None:
    sink = JsonlSink()
    sink.open(tmp_path)
    sink.append(_lines(5), sync=True)
    sink.close()
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()}
    with pytest.raises(AgentgovernError):
        JsonlSink().open(tmp_path)
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()} == before


def test_verify_chain_names_the_unknown_version_and_exits_4() -> None:
    res = verify_chain(vec.build_chain(3, genesis_format=4))
    assert [b.kind for b in res.breaks] == ["store_format_unsupported"]
    assert "format 4" in res.breaks[0].detail
    assert res.exit_code is ExitCode.FAIL_CLOSED


def test_verify_sink_and_verify_dir_exit_4_naming_the_version(tmp_path: Path) -> None:
    mem = MemorySink()
    for line in _lines(6):
        mem.append([line], sync=True)
    report = verify.verify_sink(mem)
    assert report.exit_code is ExitCode.FAIL_CLOSED
    assert "format 6" in report.chain.breaks[0].detail

    (tmp_path / "seg-00000001.jsonl").write_bytes(b"".join(_lines(6)))
    report = verify.verify_dir(tmp_path)
    assert report.exit_code is ExitCode.FAIL_CLOSED
    assert "format 6" in report.chain.breaks[0].detail


def test_the_check_lives_in_one_place() -> None:
    root = Path(store_format.__file__).parent
    for name in ("chain.py", "jsonl.py", "sqlite.py"):
        assert "SUPPORTED_FORMATS" not in (root / name).read_text(), name
