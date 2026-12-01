"""Start-up recovery refuses what it cannot read and skips what it must not touch (design §5.4, §3.6)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from agentgovern import canonical
from agentgovern.errors import AgentgovernError
from agentgovern.record.ledger import recovery
from agentgovern.record.ledger.envelope import GENESIS_TYPE, TOMBSTONED_TYPE
from agentgovern.record.ledger.sink import MemorySink, RecoveryReport

pytestmark = pytest.mark.req("RE-2")


class _Sink(MemorySink):
    """Holds the given lines; ``broken`` makes the tip unreadable."""

    def __init__(self, *records: dict[str, Any], broken: bool = False) -> None:
        super().__init__()
        self.stored = [canonical.canonical_bytes(r) for r in records]
        self.broken = broken
        self.replaced: list[int] = []

    def read(self, first_seq: int = 0, last_seq: int | None = None) -> Any:
        stop = None if last_seq is None else last_seq + 1
        return iter(self.stored[first_seq:stop])

    def recover(self) -> RecoveryReport:
        return RecoveryReport()

    def tip(self) -> Any:
        if self.broken:
            raise KeyError("hash")
        return None

    def replace_line(self, seq: int, line: bytes) -> None:
        self.replaced.append(seq)


def _record(seq: int, kind: str, payload: Any, **more: Any) -> dict[str, Any]:
    return {"seq": seq, "type": kind, "payload": payload, "tombstone": None, "ts": "t", **more}


def _event(seq: Any, *, own: Any = 2, reason: Any = "r", held: Any = True) -> dict[str, Any]:
    return _record(own, TOMBSTONED_TYPE, {"seq": seq, "reason": reason, "hold_checked": held})


def test_an_unreadable_tip_is_a_broken_chain() -> None:
    with pytest.raises(AgentgovernError) as info:
        recovery.start_up(_Sink(broken=True))
    assert info.value.reason == "chain_broken"


@pytest.mark.parametrize("line", [b"{", b"[1]", b"[" * 100_000])
def test_an_unreadable_record_is_a_broken_chain(line: bytes) -> None:
    with pytest.raises(AgentgovernError) as info:
        recovery.load_record(line)
    assert info.value.reason == "chain_broken"


def test_an_unreadable_torn_fragment_has_an_unknown_digest(tmp_path: Path) -> None:
    report = RecoveryReport(torn_bytes=3, saved_to=tmp_path / "missing")
    assert recovery._torn_tail(report) == {"bytes": 3, "digest": "unknown"}


@pytest.mark.parametrize(
    "event",
    [
        _record(2, "agentgovern.other.v1", {"seq": 1}),
        _event("1"),
        _event(True),
        _event(1, reason=None),
        _event(1, held="yes"),
        _event(1, own=None),
        _event(2),
        _event(5),
        _event(0),
    ],
    ids=["other", "seq-text", "seq-bool", "no-reason", "held-text", "no-own", "self", "later", "genesis"],
)
def test_a_malformed_or_disallowed_tombstone_event_changes_nothing(event: dict[str, Any]) -> None:
    sink = _Sink(_record(0, GENESIS_TYPE, {"format": 1}), _record(1, "agentgovern.x.v1", {"n": 1}))
    assert recovery.null_target(sink, event) is False
    assert sink.replaced == []


@pytest.mark.parametrize(
    ("target", "why"),
    [
        (None, "no record"),
        (_record(0, GENESIS_TYPE, {"format": 1}), "genesis"),
        (_record(1, TOMBSTONED_TYPE, {"seq": 0}), "names tombstoned"),
        (_record(1, "agentgovern.x.v1", None), "already"),
    ],
)
def test_what_may_not_be_tombstoned_says_why(target: dict[str, Any] | None, why: str) -> None:
    found = recovery.why_not_tombstonable(target, 1)
    assert found is not None
    assert why in found


def test_a_target_that_cannot_be_re_encoded_is_a_broken_chain() -> None:
    sink = _Sink(_record(0, GENESIS_TYPE, {"format": 1}))
    sink.stored.append(b'{"seq":1,"type":"agentgovern.x.v1","payload":{},"tombstone":null,"x":1.5}')
    with pytest.raises(AgentgovernError) as info:
        recovery.null_target(sink, _event(1))
    assert info.value.reason == "chain_broken"
