"""One set of vectors through every sink; the verdict must be identical (design/ledger.md §4.5; WBS 1.3)."""

from __future__ import annotations

from pathlib import Path

import pytest

from agentgovern.errors import AgentgovernError, ExitCode
from agentgovern.record.ledger import chain
from agentgovern.record.ledger import sink as sk
from agentgovern.record.ledger.envelope import GENESIS_PREV, Envelope
from tests import ledger_vectors as vec

pytestmark = pytest.mark.req("RE-3")

SINK_NAMES = ["memory", "jsonl", "sqlite"]
FILE_SINKS = ["jsonl", "sqlite"]


def _fresh(name: str, root: Path) -> sk.Sink:
    sink = sk.get_sink(name)
    sink.open(root)
    return sink


def _kinds(res: chain.ChainResult) -> list[tuple[int, str]]:
    return sorted((b.seq, b.kind) for b in res.breaks)


def _bare(lines: list[bytes]) -> list[bytes]:
    return [line.rstrip(b"\n") for line in lines]


@pytest.mark.parametrize("name", sorted(vec.SPECS))
@pytest.mark.parametrize("sink_name", SINK_NAMES)
def test_vector_verdict_through_sink(sink_name: str, name: str, tmp_path: Path) -> None:
    lines, expected = vec.load_vector(vec.VECTOR_DIR / name)
    sink = _fresh(sink_name, tmp_path)
    for start in range(0, len(lines), 500):  # several appends, as a writer would
        sink.append(lines[start : start + 500], sync=False)
    registered = expected.get("registered_types")
    res = chain.verify_chain(
        sink.read(), is_registered=None if registered is None else registered.__contains__
    )
    sink.close()
    assert res.intact is expected["intact"]
    assert res.first_bad_seq == expected["first_bad_seq"]
    assert _kinds(res) == sorted(tuple(b) for b in expected["breaks"])
    assert res.tombstones == expected["tombstones"]
    assert res.purges == expected["purges"]
    assert res.gaps == expected["gaps"]
    assert res.complete == expected["complete"]
    assert int(res.exit_code) == expected["exit"]


@pytest.mark.parametrize("name", ["valid", "tombstoned", "gap"])
def test_file_sinks_serve_identical_bytes(name: str, tmp_path: Path) -> None:
    lines, _ = vec.load_vector(vec.VECTOR_DIR / name)
    served = []
    for sink_name in FILE_SINKS:
        root = tmp_path / sink_name
        root.mkdir(mode=0o700)
        sink = _fresh(sink_name, root)
        sink.append(lines, sync=True)
        served.append(list(sink.read()))
        sink.close()
    assert served[0] == served[1] == lines


# --- behaviour every sink shares -------------------------------------------------------------


def _chain(n: int) -> list[bytes]:
    out: list[bytes] = []
    prev = GENESIS_PREV
    for seq in range(n):
        rec = Envelope.build(
            seq=seq, ts="2026-01-01T00:00:00.000000Z", type="t", payload={"n": seq}, prev_hash=prev
        )
        out.append(rec.to_line())
        prev = rec.hash
    return out


@pytest.mark.parametrize("sink_name", SINK_NAMES)
def test_sink_contract(sink_name: str, tmp_path: Path) -> None:
    sink = _fresh(sink_name, tmp_path)
    assert isinstance(sink, sk.Sink)
    assert sink.tip() is None
    assert sink.recover() == sk.RecoveryReport()
    before = sink.fingerprint()
    lines = _chain(5)
    sink.append(lines[:2], sync=True)
    sink.append(lines[2:], sync=False)
    sink.append([], sync=True)
    assert _bare(list(sink.read())) == _bare(lines)
    assert _bare(list(sink.read(1, 3))) == _bare(lines[1:4])
    assert _bare(list(sink.read(3))) == _bare(lines[3:])
    tip = sink.tip()
    assert tip is not None
    assert tip.seq == 4
    last = chain.parse_line(lines[-1])
    assert last is not None
    assert tip.hash == last["hash"]
    after = sink.fingerprint()
    assert after.records == 5
    assert after != before
    sink.close()


@pytest.mark.parametrize("sink_name", SINK_NAMES)
def test_replace_line_is_atomic_and_visible(sink_name: str, tmp_path: Path) -> None:
    sink = _fresh(sink_name, tmp_path)
    lines = _chain(4)
    sink.append(lines, sync=True)
    other = Envelope.build(
        seq=2, ts="2026-01-01T00:00:00.000000Z", type="t", payload={"x": 1}, prev_hash="sha256:" + "1" * 64
    )
    sink.replace_line(2, other.to_line())
    got = _bare(list(sink.read()))
    assert got[2] == _bare([other.to_line()])[0]
    assert got[:2] == _bare(lines[:2])
    assert got[3:] == _bare(lines[3:])
    sink.append(_chain(5)[4:], sync=True)  # still appendable after a replace
    assert len(list(sink.read())) == 5
    for bad in (9, -1):
        with pytest.raises(IndexError):
            sink.replace_line(bad, b"{}")
    sink.close()


@pytest.mark.parametrize("sink_name", FILE_SINKS)
def test_reopen_keeps_data(sink_name: str, tmp_path: Path) -> None:
    lines = _chain(3)
    first = _fresh(sink_name, tmp_path)
    first.append(lines, sync=True)
    first.close()
    second = _fresh(sink_name, tmp_path)
    assert _bare(list(second.read())) == _bare(lines)
    tip = second.tip()
    assert tip is not None
    assert tip.seq == 2
    second.close()


# --- capability flags and refusal at load ----------------------------------------------------


@pytest.mark.parametrize("sink_name", FILE_SINKS)
def test_built_sinks_declare_the_design_flags(sink_name: str) -> None:
    expected = sk.Capabilities(single_writer=True, atomic_issue=True, cluster_safe=False)
    assert sk.get_sink(sink_name).capabilities == expected
    sk.check_requirements(sink_name, expected, sk.Requirements(atomic_issue=True))


@pytest.mark.parametrize("sink_name", FILE_SINKS)
def test_cluster_requirement_is_refused_at_load(sink_name: str) -> None:
    declared = sk.get_sink(sink_name).capabilities
    with pytest.raises(AgentgovernError) as err:
        sk.check_requirements(sink_name, declared, sk.Requirements(cluster_safe=True))
    assert err.value.reason == "ledger_unsupported"
    assert err.value.code is ExitCode.FAIL_CLOSED
    assert "cluster_safe" in err.value.message


def test_fake_sink_with_every_flag_false_is_refused() -> None:
    flags = sk.Capabilities(single_writer=False, atomic_issue=False, cluster_safe=False)
    with pytest.raises(AgentgovernError) as err:
        sk.check_requirements("fake", flags, sk.Requirements(atomic_issue=True, cluster_safe=True))
    assert err.value.reason == "ledger_unsupported"
    for flag in ("single_writer", "atomic_issue", "cluster_safe"):
        assert flag in err.value.message


@pytest.mark.parametrize("name", ["postgres", "nope"])
def test_postgres_and_unknown_sinks_are_refused(name: str) -> None:
    with pytest.raises(AgentgovernError) as err:
        sk.get_sink(name)
    assert err.value.reason == "ledger_unsupported"


@pytest.mark.parametrize("name", SINK_NAMES)
def test_registered_names_build_fresh_instances(name: str) -> None:
    assert sk.get_sink(name) is not sk.get_sink(name)
