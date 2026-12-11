"""The curated alternatives table (0.1.0-M4, 4.14; design/decision-controls.md §6, decision C15).

A denied ``domain.verb`` pair maps to candidate pairs from one hand-written table. Every pair in it must be
in the canonical vocabulary: a table that names an unknown pair is a failure, here and at load time.
"""

from __future__ import annotations

from importlib import resources
from typing import Any

import pytest

from agentgovern.action import load_vocabulary
from agentgovern.config import parse_toml
from agentgovern.decide import alternatives as alt

pytestmark = pytest.mark.req("DE-3", "EN-1")


def raw(**table: list[str]) -> dict[str, Any]:
    return {"schema": alt.SCHEMA, "alternatives": table}


def known(pair: str) -> bool:
    domain, _, verb = pair.partition(".")
    return load_vocabulary().is_known(domain, verb)


# ---- the shipped table ---------------------------------------------------------------------------


def test_the_table_is_packaged_data_next_to_the_decide_package() -> None:
    path = resources.files("agentgovern").joinpath("decide", "data", "alternatives.toml")
    assert path.is_file()
    assert parse_toml(path.read_text(encoding="utf-8"))["schema"] == alt.SCHEMA


def test_the_shipped_table_is_not_empty() -> None:
    assert len(alt.table()) >= 1


def test_every_pair_in_the_shipped_table_is_in_the_vocabulary() -> None:
    for denied, candidates in alt.table().items():
        assert known(denied), denied
        for pair in candidates:
            assert known(pair), (denied, pair)


def test_a_shipped_list_has_no_self_no_duplicate_and_fits_the_try_budget() -> None:
    for denied, candidates in alt.table().items():
        assert candidates, denied
        assert denied not in candidates, denied
        assert len(set(candidates)) == len(candidates), denied
        assert len(candidates) <= alt.MAX_TRIED, denied


def test_the_shipped_file_has_only_the_two_known_top_level_keys() -> None:
    text = resources.files("agentgovern").joinpath("decide", "data", "alternatives.toml").read_text("utf-8")
    assert set(parse_toml(text)) == {"schema", "alternatives"}


def test_the_table_is_read_once_and_is_read_only() -> None:
    assert alt.table() is alt.table()
    with pytest.raises(TypeError):
        alt.table()["fs.read"] = ()  # type: ignore[index]


def test_the_budgets_are_the_design_numbers() -> None:
    assert (alt.MAX_TRIED, alt.MAX_RETURNED) == (8, 3)


# ---- lookup --------------------------------------------------------------------------------------


def test_candidates_for_a_listed_pair_keep_the_table_order() -> None:
    assert alt.candidates_for("db.delete") == ("db.update", "db.query")


def test_candidates_for_an_unlisted_pair_are_empty() -> None:
    assert alt.candidates_for("fs.list") == ()
    assert alt.candidates_for("not a pair") == ()
    assert alt.candidates_for("") == ()


def test_candidates_for_reads_the_table_it_is_given() -> None:
    mine = alt.parse_table(raw(**{"fs.delete": ["fs.copy", "fs.move"]}))
    assert alt.candidates_for("fs.delete", mine) == ("fs.copy", "fs.move")
    assert alt.candidates_for("db.delete", mine) == ()


# ---- a table that names an unknown pair is refused ----------------------------------------------


def test_parse_table_accepts_a_valid_table() -> None:
    got = alt.parse_table(raw(**{"fs.delete": ["fs.move"], "db.drop": ["db.query"]}))
    assert dict(got) == {"fs.delete": ("fs.move",), "db.drop": ("db.query",)}


@pytest.mark.parametrize(
    ("table", "needle"),
    [
        ({"fs.shred": ["fs.read"]}, "fs.shred"),  # unknown denied pair
        ({"fs.delete": ["fs.shred"]}, "fs.shred"),  # unknown candidate
        ({"fs.delete": ["unknown.unknown"]}, "unknown.unknown"),  # the unknown pair is never an alternative
        ({"nodomain.read": ["fs.read"]}, "nodomain.read"),
        ({"fsdelete": ["fs.read"]}, "fsdelete"),  # not a pair
        ({"fs.delete": ["fs.read.x"]}, "fs.read.x"),
        ({"fs.delete": ["fs.delete"]}, "itself"),  # a pair is not its own alternative
        ({"fs.delete": ["fs.move", "fs.move"]}, "twice"),
        ({"fs.delete": []}, "empty"),
    ],
)
def test_parse_table_refuses_what_the_vocabulary_does_not_know(
    table: dict[str, list[str]], needle: str
) -> None:
    with pytest.raises(ValueError, match=needle):
        alt.parse_table(raw(**table))


def test_parse_table_refuses_more_candidates_than_the_try_budget() -> None:
    nine = [
        "fs.read",
        "fs.list",
        "fs.stat",
        "fs.write",
        "fs.append",
        "fs.move",
        "fs.copy",
        "fs.chmod",
        "fs.delete",
    ]
    with pytest.raises(ValueError, match="more than 8"):
        alt.parse_table(raw(**{"shell.exec": nine}))


@pytest.mark.parametrize(
    "bad",
    [
        {"schema": "agentgovern.alternatives.v2", "alternatives": {}},
        {"alternatives": {}},
        {"schema": alt.SCHEMA},
        {"schema": alt.SCHEMA, "alternatives": [], "extra": 1},
        {"schema": alt.SCHEMA, "alternatives": {"fs.delete": "fs.move"}},  # a string, not a list
        {"schema": alt.SCHEMA, "alternatives": {"fs.delete": [1]}},
        {"schema": alt.SCHEMA, "alternatives": {"fs.delete": ["fs.move"], "x": 1, "y": 2}},
    ],
)
def test_parse_table_refuses_a_malformed_document(bad: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="alternatives"):
        alt.parse_table(bad)
