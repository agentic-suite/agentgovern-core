"""6.2 The session tail over the raw lines of a sink: shapes a ledger never writes but a file can hold
(IN-61, AP-10; design/approve.md §5.6, §11.2).

The tail reads back from the tip and skips what it cannot use: a card is better with a shorter list than not
shown. A stub ledger hands the reader exact lines, so each skip rule is hit by the line that triggers it.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, cast

import pytest

from agentgovern.record.ledger.writer import Ledger
from agentgovern.record.tail import RecentDecision, recent_decisions

pytestmark = pytest.mark.req("IN-61", "AP-10")

DECISION = "agentgovern.decision.evaluated.v1"


def good(verb: str = "drop", *, session: str = "s1", outcome: str = "allow", **over: Any) -> dict[str, Any]:
    record: dict[str, Any] = {
        "type": DECISION,
        "ctx": {"session_id": session},
        "payload": {
            "action": {"action": {"domain": "db", "verb": verb}, "resource": {"tool": "psql"}},
            "decision": {"outcome": outcome},
        },
    }
    record.update(over)
    return record


@dataclass
class StubSink:
    lines: list[bytes]
    reads: list[tuple[int, int]] = field(default_factory=list)

    def read(self, lo: int, hi: int) -> Iterator[bytes]:
        self.reads.append((lo, hi))
        return iter(self.lines[lo : hi + 1])


def ledger_of(*lines: bytes | dict[str, Any]) -> tuple[Ledger, StubSink]:
    raw = [ln if isinstance(ln, bytes) else json.dumps(ln).encode() for ln in lines]
    sink = StubSink(raw)
    stub = SimpleNamespace(tip=SimpleNamespace(seq=len(raw) - 1) if raw else None, sink=sink)
    return cast(Ledger, stub), sink


def titles(ledger: Ledger, **kw: Any) -> list[str]:
    return [d.title for d in recent_decisions(ledger, "s1", **kw)]


def test_a_ledger_with_no_tip_has_no_tail() -> None:
    ledger, sink = ledger_of()
    assert recent_decisions(ledger, "s1") == []
    assert sink.reads == []  # nothing is read when there is no tip


@pytest.mark.parametrize("n", [0, -3])
def test_asking_for_fewer_than_one_decision_reads_nothing(n: int) -> None:
    ledger, sink = ledger_of(good())
    assert recent_decisions(ledger, "s1", n) == []
    assert sink.reads == []


def test_a_line_that_is_not_json_is_skipped_and_the_scan_goes_on() -> None:
    broken = b'{"type": "agentgovern.decision.evaluated.v1", "ctx": '  # passes the prefilter, fails to parse
    ledger, _ = ledger_of(good("old"), broken, good("new"))
    assert titles(ledger) == ["db.old (psql)", "db.new (psql)"]


def test_a_line_that_is_json_but_not_an_object_is_skipped() -> None:
    ledger, _ = ledger_of(good("kept"), b'["agentgovern.denied.v1"]')
    assert titles(ledger) == ["db.kept (psql)"]


def test_a_line_that_only_mentions_a_decision_type_is_not_a_decision() -> None:
    """The byte prefilter lets it through; the type check is what decides."""
    other = {
        "type": "agentgovern.approval.requested.v1",
        "ctx": {"session_id": "s1"},
        "payload": {"n": DECISION},
    }
    ledger, _ = ledger_of(good("real"), other)
    assert titles(ledger) == ["db.real (psql)"]


def test_a_line_that_names_a_decision_in_another_type_is_not_one_of_the_two() -> None:
    other = good(type="agentgovern.decision.evaluated.v2")
    ledger, _ = ledger_of(other)
    assert recent_decisions(ledger, "s1") == []


@pytest.mark.parametrize(
    "bad",
    [
        pytest.param({"ctx": None}, id="ctx-missing"),
        pytest.param({"ctx": "s1"}, id="ctx-not-an-object"),
        pytest.param({"ctx": {"session_id": "s2"}}, id="other-session"),
        pytest.param({"payload": None}, id="payload-missing"),
        pytest.param({"payload": ["action"]}, id="payload-not-an-object"),
        pytest.param({"payload": {"decision": {"outcome": "allow"}}}, id="no-action"),
        pytest.param({"payload": {"action": {"action": {}, "resource": {}}}}, id="no-decision"),
        pytest.param(
            {"payload": {"action": {"resource": {}}, "decision": {"outcome": "allow"}}}, id="no-action-name"
        ),
        pytest.param(
            {"payload": {"action": {"action": {"domain": "db", "verb": "x"}}, "decision": {"outcome": "a"}}},
            id="no-resource",
        ),
        pytest.param(
            {"payload": {"action": {"action": "db.x", "resource": {}}, "decision": {"outcome": "allow"}}},
            id="action-name-not-an-object",
        ),
    ],
)
def test_a_record_missing_a_part_of_the_decision_is_left_out(bad: dict[str, Any]) -> None:
    ledger, _ = ledger_of(good("kept"), good("lost", **bad))
    assert titles(ledger) == ["db.kept (psql)"]


@pytest.mark.parametrize(
    ("action", "decision"),
    [
        pytest.param({"domain": "", "verb": "x"}, {"outcome": "allow"}, id="empty-domain"),
        pytest.param({"domain": "db", "verb": 3}, {"outcome": "allow"}, id="verb-not-text"),
        pytest.param({"domain": "db"}, {"outcome": "allow"}, id="no-verb"),
        pytest.param({"domain": "db", "verb": "x"}, {"outcome": ""}, id="empty-outcome"),
        pytest.param({"domain": "db", "verb": "x"}, {}, id="no-outcome"),
    ],
)
def test_a_decision_without_a_domain_verb_or_outcome_is_not_shown(
    action: dict[str, Any], decision: dict[str, Any]
) -> None:
    body = {"action": {"action": action, "resource": {"tool": "psql"}}, "decision": decision}
    ledger, _ = ledger_of(good(payload=body))
    assert recent_decisions(ledger, "s1") == []


def test_a_call_with_no_tool_is_titled_by_domain_and_verb_alone() -> None:
    body = {
        "action": {"action": {"domain": "fs", "verb": "read"}, "resource": {"tool": ""}},
        "decision": {"outcome": "deny"},
    }
    ledger, _ = ledger_of(good(payload=body))
    assert recent_decisions(ledger, "s1") == [RecentDecision("fs.read", "deny")]


def test_the_scan_bound_stops_a_read_in_the_middle_of_a_step() -> None:
    """A scan of 3 reads 3 lines from the tip, not a whole step of 256."""
    lines = [good(f"v{n}") for n in range(10)]
    ledger, sink = ledger_of(*lines)
    assert titles(ledger, scan=3) == ["db.v7 (psql)", "db.v8 (psql)", "db.v9 (psql)"]
    assert sink.reads == [(7, 9)]


def test_the_reader_steps_back_through_a_long_ledger_until_it_has_enough() -> None:
    lines = [good("old", session="s1")] + [good("noise", session="s2") for _ in range(600)]
    ledger, sink = ledger_of(*lines)
    assert titles(ledger, scan=4096) == ["db.old (psql)"]
    assert len(sink.reads) == 3  # 256 + 256 + the 89 left, one step at a time
    assert sink.reads[0] == (345, 600)
