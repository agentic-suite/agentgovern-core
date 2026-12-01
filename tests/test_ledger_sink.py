"""Sink protocol, capability refusal and MemorySink (design/ledger.md §4; WBS 1.1)."""

from __future__ import annotations

from pathlib import Path

import pytest

from agentgovern.errors import AgentgovernError
from agentgovern.record.ledger import sink as sk
from agentgovern.record.ledger.envelope import GENESIS_PREV, Envelope

pytestmark = pytest.mark.req("RE-3")


def _lines(n: int) -> list[bytes]:
    out: list[bytes] = []
    prev = GENESIS_PREV
    for seq in range(n):
        rec = Envelope.build(seq=seq, ts="2026-01-01T00:00:00.000000Z", type="t", payload={}, prev_hash=prev)
        out.append(rec.to_line())
        prev = rec.hash
    return out


def test_memory_sink_satisfies_protocol() -> None:
    assert isinstance(sk.MemorySink(), sk.Sink)


def test_memory_sink_round_trip(tmp_path: Path) -> None:
    sink = sk.MemorySink()
    assert not sink.is_open
    sink.open(tmp_path)
    assert sink.is_open
    assert sink.tip() is None
    assert sink.recover() == sk.RecoveryReport()
    lines = _lines(4)
    sink.append(lines[:2], sync=True)
    sink.append(lines[2:], sync=False)
    assert list(sink.read()) == lines
    assert list(sink.read(1, 2)) == lines[1:3]
    assert list(sink.read(2)) == lines[2:]
    tip = sink.tip()
    assert tip is not None
    assert tip.seq == 3
    assert sink.fingerprint() == sk.Fingerprint(records=4, size=sum(len(x) for x in lines))
    sink.close()
    assert not sink.is_open


def test_replace_line() -> None:
    sink = sk.MemorySink()
    sink.append(_lines(2), sync=True)
    before = sink.fingerprint()
    sink.replace_line(1, b"{}\n")
    assert sink.fingerprint() != before
    with pytest.raises(IndexError):
        sink.replace_line(2, b"{}\n")
    with pytest.raises(IndexError):
        sink.replace_line(-1, b"{}\n")


def test_requirements_pass_for_memory_sink() -> None:
    sk.check_requirements("memory", sk.MemorySink.capabilities, sk.Requirements(atomic_issue=True))


@pytest.mark.parametrize(
    ("caps", "need", "flag"),
    [
        (sk.Capabilities(True, False, False), sk.Requirements(atomic_issue=True), "atomic_issue"),
        (sk.Capabilities(True, True, False), sk.Requirements(cluster_safe=True), "cluster_safe"),
        (sk.Capabilities(False, True, True), sk.Requirements(), "single_writer"),
    ],
)
def test_shortfall_refuses_naming_the_flag(caps: sk.Capabilities, need: sk.Requirements, flag: str) -> None:
    with pytest.raises(AgentgovernError) as err:
        sk.check_requirements("fake", caps, need)
    assert err.value.reason == "ledger_unsupported"
    assert int(err.value.code) == 4
    assert flag in err.value.message


def test_all_false_fake_sink_refuses_every_requirement() -> None:
    none = sk.Capabilities(False, False, False)
    with pytest.raises(AgentgovernError) as err:
        sk.check_requirements("fake", none, sk.Requirements(atomic_issue=True, cluster_safe=True))
    for flag in ("atomic_issue", "cluster_safe", "single_writer"):
        assert flag in err.value.message


def test_sink_registry() -> None:
    assert isinstance(sk.get_sink("memory"), sk.MemorySink)
    sk.register_sink("custom-test", sk.MemorySink)
    assert isinstance(sk.get_sink("custom-test"), sk.MemorySink)


def test_postgres_is_declared_not_built() -> None:
    with pytest.raises(AgentgovernError, match=r"not built in 0\.1\.0") as err:
        sk.get_sink("postgres")
    assert err.value.reason == "ledger_unsupported"


def test_unknown_sink_refused() -> None:
    with pytest.raises(AgentgovernError, match="unknown") as err:
        sk.get_sink("nope")
    assert err.value.reason == "ledger_unsupported"
