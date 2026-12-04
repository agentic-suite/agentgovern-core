"""2.2 Producer check and record limits (IN-6, IN-7)."""

from __future__ import annotations

from typing import Any

import pytest

from agentgovern.action import Producer, ProducerKind
from agentgovern.canonical import canonical_bytes
from agentgovern.config import Capture
from agentgovern.errors import AgentgovernError
from agentgovern.intake.limits import (
    MARKER,
    RULE_DEPTH,
    RULE_FIELD,
    RULE_LINE,
    RULE_LIST,
    RULE_RECORD,
    Limits,
    apply_limits,
    check_producer,
)

pytestmark = pytest.mark.req("IN-6", "IN-7")

BIG = 10**9


def limits(**kw: int) -> Limits:
    base = {
        "max_record_bytes": BIG,
        "max_field_bytes": BIG,
        "max_depth": BIG,
        "max_list_items": BIG,
        "max_line_bytes": BIG,
    }
    return Limits(**{**base, **kw})


# ---------------------------------------------------------------------------- producer (IN-6)


@pytest.mark.parametrize("kind", [k.value for k in ProducerKind])
def test_every_known_kind_is_accepted(kind: str) -> None:
    p = check_producer({"kind": kind, "name": "claude_code", "version": "1.0"})
    assert p == Producer(kind=ProducerKind(kind), name="claude_code", version="1.0")


def test_a_producer_object_passes_through() -> None:
    p = Producer(kind=ProducerKind.SDK, name="agentgovern", version="0.1.0")
    assert check_producer(p) is p


@pytest.mark.parametrize("kind", ["plugin", "HOOK", "", None, 3])
def test_unknown_kind_is_rejected_as_event_invalid(kind: object) -> None:
    with pytest.raises(AgentgovernError) as err:
        check_producer({"kind": kind, "name": "x", "version": "1"})
    assert err.value.reason == "event_invalid"


@pytest.mark.parametrize("raw", [None, "hook", 5, [], ["hook", "x", "1"]])
def test_missing_or_non_object_producer_is_rejected(raw: object) -> None:
    with pytest.raises(AgentgovernError) as err:
        check_producer(raw)
    assert err.value.reason == "event_invalid"


@pytest.mark.parametrize(
    "raw",
    [
        {"kind": "hook", "version": "1"},
        {"kind": "hook", "name": "x"},
        {"kind": "hook", "name": "", "version": "1"},
        {"kind": "hook", "name": "x", "version": ""},
        {"kind": "hook", "name": 1, "version": "1"},
        {"kind": "hook", "name": "x", "version": "1", "extra": "y"},
    ],
)
def test_incomplete_or_extended_producer_is_rejected(raw: dict[str, Any]) -> None:
    with pytest.raises(AgentgovernError) as err:
        check_producer(raw)
    assert err.value.reason == "event_invalid"


# ---------------------------------------------------------------------------- config


def test_limits_come_from_capture_config() -> None:
    lim = Limits.from_capture(
        Capture(max_field_bytes=7, max_record_bytes=9, max_depth=3, max_list_items=4, max_line_bytes=5)
    )
    assert lim == Limits(
        max_record_bytes=9, max_field_bytes=7, max_depth=3, max_list_items=4, max_line_bytes=5
    )


# ---------------------------------------------------------------------------- field size


def test_under_limit_record_is_untouched() -> None:
    rec = {"a": "x" * 10, "b": [1, 2, {"c": None}], "d": 15, "e": True}
    out = apply_limits(rec, limits(max_field_bytes=10))
    assert out.value == rec
    assert out.truncated == ()


def test_input_is_not_modified() -> None:
    rec = {"a": "x" * 50, "b": [1, 2, 3]}
    apply_limits(rec, limits(max_field_bytes=20, max_list_items=1))
    assert rec == {"a": "x" * 50, "b": [1, 2, 3]}


@pytest.mark.parametrize(("n", "cut"), [(19, False), (20, False), (21, True)])
def test_field_boundary(n: int, cut: bool) -> None:
    out = apply_limits({"a": "x" * n}, limits(max_field_bytes=20))
    assert (len(out.truncated) == 1) is cut
    if cut:
        t = out.truncated[0]
        assert (t.field, t.original_bytes, t.rule) == ("$.a", n, RULE_FIELD)
        assert out.value["a"].endswith(MARKER)
        assert len(out.value["a"].encode()) <= 20
    else:
        assert out.value["a"] == "x" * n


def test_nested_field_path_is_named() -> None:
    out = apply_limits({"args": {"list": ["ok", "y" * 40]}}, limits(max_field_bytes=20))
    assert [t.field for t in out.truncated] == ["$.args.list[1]"]


@pytest.mark.parametrize("char", ["é", "€", "😀"])
@pytest.mark.parametrize("budget", range(11, 24))
def test_cut_is_on_a_utf8_boundary(char: str, budget: int) -> None:
    out = apply_limits({"a": char * 40}, limits(max_field_bytes=budget))
    text = out.value["a"]
    text.encode("utf-8")  # no lone surrogate, no replacement of a split character
    assert "�" not in text
    assert text.endswith(MARKER)
    assert set(text[: -len(MARKER)]) <= {char}
    assert len(text.encode()) <= max(budget, len(MARKER))


def test_limit_smaller_than_the_marker_still_marks() -> None:
    out = apply_limits({"a": "x" * 30}, limits(max_field_bytes=3))
    assert out.value["a"] == MARKER
    assert out.truncated[0].rule == RULE_FIELD


# ---------------------------------------------------------------------------- line length


@pytest.mark.parametrize(("n", "cut"), [(19, False), (20, False), (21, True)])
def test_line_boundary(n: int, cut: bool) -> None:
    out = apply_limits({"a": "ok\n" + "y" * n + "\nend"}, limits(max_line_bytes=20))
    assert (len(out.truncated) == 1) is cut
    lines = out.value["a"].split("\n")
    assert lines[0] == "ok"
    assert lines[2] == "end"
    if cut:
        assert (out.truncated[0].rule, out.truncated[0].original_bytes) == (RULE_LINE, n)
        assert lines[1].endswith(MARKER)
        assert len(lines[1].encode()) <= 20


def test_each_long_line_is_marked() -> None:
    out = apply_limits({"a": "\n".join(["z" * 30] * 3)}, limits(max_line_bytes=15))
    assert [t.rule for t in out.truncated] == [RULE_LINE] * 3


def test_line_cut_respects_utf8() -> None:
    out = apply_limits({"a": "€" * 20}, limits(max_line_bytes=14))
    assert "�" not in out.value["a"]
    assert out.value["a"].endswith(MARKER)


def test_field_and_line_rules_can_both_apply() -> None:
    out = apply_limits({"a": "q" * 100}, limits(max_field_bytes=50, max_line_bytes=20))
    assert [t.rule for t in out.truncated] == [RULE_FIELD, RULE_LINE]
    assert len(out.value["a"].encode()) <= 20


# ---------------------------------------------------------------------------- depth


def nest(levels: int) -> dict[str, Any]:
    """A record whose deepest container is at depth ``levels`` (the record itself is depth 1)."""
    node: Any = {"leaf": "v"}
    for _ in range(levels - 2):
        node = {"n": node}
    return {"n": node} if levels >= 2 else {"leaf": "v"}


def depth_of(obj: Any) -> int:
    if isinstance(obj, dict):
        return 1 + max((depth_of(v) for v in obj.values()), default=0)
    if isinstance(obj, list):
        return 1 + max((depth_of(v) for v in obj), default=0)
    return 0


@pytest.mark.parametrize(("levels", "cut"), [(3, False), (4, False), (5, True), (6, True)])
def test_depth_boundary(levels: int, cut: bool) -> None:
    rec = nest(levels)
    assert depth_of(rec) == levels
    out = apply_limits(rec, limits(max_depth=4))
    assert (len(out.truncated) == 1) is cut
    if cut:
        assert out.truncated[0].rule == RULE_DEPTH
        assert depth_of(out.value) <= 4
        assert MARKER in canonical_bytes(out.value).decode()
        assert out.truncated[0].original_bytes > 0
    else:
        assert out.value == rec


def test_depth_applies_through_lists() -> None:
    out = apply_limits({"a": [[[["deep"]]]]}, limits(max_depth=3))
    assert out.truncated[0].rule == RULE_DEPTH
    assert out.truncated[0].field == "$.a[0][0]"
    assert out.value == {"a": [[MARKER]]}


# ---------------------------------------------------------------------------- list length


@pytest.mark.parametrize(("n", "cut"), [(4, False), (5, False), (6, True)])
def test_list_boundary(n: int, cut: bool) -> None:
    out = apply_limits({"a": list(range(n))}, limits(max_list_items=5))
    assert (len(out.truncated) == 1) is cut
    if cut:
        assert out.truncated[0].rule == RULE_LIST
        assert out.truncated[0].field == "$.a"
        assert out.value["a"] == [0, 1, 2, 3, 4, MARKER]
        assert out.truncated[0].original_bytes == len(canonical_bytes([5]))
    else:
        assert out.value["a"] == list(range(n))


def test_tuple_is_treated_as_a_list() -> None:
    out = apply_limits({"a": (1, 2, 3)}, limits(max_list_items=2))
    assert out.value["a"] == [1, 2, MARKER]


# ---------------------------------------------------------------------------- record size


def size(v: Any) -> int:
    return len(canonical_bytes(v))


def test_record_boundary() -> None:
    rec = {"a": "x" * 100}
    exact = size(rec)
    assert apply_limits(rec, limits(max_record_bytes=exact)).truncated == ()
    out = apply_limits(rec, limits(max_record_bytes=exact - 1))
    assert [t.rule for t in out.truncated] == [RULE_RECORD]
    assert size(out.value) <= exact - 1


def test_record_cut_takes_the_largest_string_first() -> None:
    rec = {"small": "s" * 30, "big": "b" * 500, "mid": "m" * 100}
    out = apply_limits(rec, limits(max_record_bytes=400))
    assert size(out.value) <= 400
    assert out.value["small"] == "s" * 30
    assert out.value["mid"] == "m" * 100
    assert out.value["big"].endswith(MARKER)
    assert [(t.field, t.original_bytes) for t in out.truncated] == [("$.big", 500)]


def test_record_cut_keeps_utf8_whole() -> None:
    out = apply_limits({"a": "😀" * 400}, limits(max_record_bytes=301))
    assert "�" not in out.value["a"]
    assert size(out.value) <= 301


def test_record_of_many_small_fields_is_marked_by_container() -> None:
    rec = {"a": {f"k{i}": i for i in range(200)}, "b": 1}
    out = apply_limits(rec, limits(max_record_bytes=100))
    assert size(out.value) <= 100
    assert out.value == {"a": MARKER, "b": 1}
    assert [t.field for t in out.truncated] == ["$.a"]


def test_record_of_many_top_level_keys_drops_keys_last() -> None:
    rec = {f"key{i:03d}": i for i in range(100)}
    out = apply_limits(rec, limits(max_record_bytes=200))
    assert size(out.value) <= 200
    assert out.truncated
    assert {t.rule for t in out.truncated} == {RULE_RECORD}
    assert all(t.original_bytes > 0 for t in out.truncated)


def test_small_empty_containers_are_not_replaced_by_a_bigger_marker() -> None:
    rec = {"a": {}, "b": [], "c": "x" * 400}
    out = apply_limits(rec, limits(max_record_bytes=120))
    assert out.value["a"] == {}
    assert out.value["b"] == []
    assert size(out.value) <= 120


def test_still_recorded_when_everything_is_over() -> None:
    rec = {"a": "x" * 10_000, "b": ["y" * 10_000] * 50, "c": {"d": {"e": "z" * 10_000}}}
    out = apply_limits(rec, limits(max_record_bytes=300, max_field_bytes=100, max_list_items=3))
    assert out.value
    assert size(out.value) <= 300
    assert out.truncated


def test_default_config_limits_on_an_oversize_record() -> None:
    rec = {"arguments": {"command": "echo " + "x" * 200_000}, "n": 1}
    out = apply_limits(rec, Limits.from_capture(Capture()))
    assert size(out.value) <= Capture().max_record_bytes
    assert out.value["n"] == 1
    assert out.truncated[0].field == "$.arguments.command"
    assert out.truncated[0].original_bytes == 200_005


def test_truncation_serialises_as_field_original_bytes_rule() -> None:
    out = apply_limits({"a": "x" * 40}, limits(max_field_bytes=20))
    assert out.truncated[0].model_dump() == {"field": "$.a", "original_bytes": 40, "rule": RULE_FIELD}


# --------------------------------------------------------------- redaction markers (M2-CR-PIPE-11)


@pytest.mark.parametrize("budget", range(20, 60))
def test_a_cut_never_lands_inside_a_redaction_marker(budget: int) -> None:
    marker = "secret:aws-access-key[redacted]"
    text = "a" * 20 + marker + "b" * 40
    out = apply_limits({"a": text}, limits(max_field_bytes=budget)).value["a"]
    kept = out[: -len(MARKER)] if out.endswith(MARKER) else out
    assert "[redacted" not in kept.replace(marker, "")
    assert "secret:aws" not in kept.replace(marker, "")
