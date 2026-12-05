"""The statement splitter gives every Cedar statement its file position (design/decide.md §9.4, 3.6).

``cedarpy`` reports no line or column, so the splitter finds where each statement starts, and the
token an error names is looked up inside the failing statement. Cedar stays the only parser that
decides validity: the last tests check that the splitter agrees with Cedar on the statement count.
"""

from __future__ import annotations

import json
from pathlib import Path

import cedarpy
import pytest

from agentgovern.decide.policy.split import Statement, find, locate, position, split

pytestmark = pytest.mark.req("DE-11")

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "decide" / "policy"


def _starts(text: str) -> list[tuple[int, int]]:
    return [(s.line, s.column) for s in split(text)]


def test_each_statement_ends_at_a_semicolon_and_starts_at_its_first_token() -> None:
    text = "permit (principal, action, resource);\n\n  forbid (principal, action, resource);\n"
    stmts = split(text)
    assert [s.text for s in stmts] == [
        "permit (principal, action, resource);",
        "forbid (principal, action, resource);",
    ]
    assert _starts(text) == [(1, 1), (3, 3)]
    assert all(s.terminated for s in stmts)


def test_annotations_belong_to_the_statement_they_precede() -> None:
    text = '// header\n@id("a")\n@reason_code("policy_match")\npermit (principal, action, resource);\n'
    (stmt,) = split(text)
    assert (stmt.line, stmt.column) == (2, 1)
    assert stmt.text.startswith('@id("a")')


def test_semicolons_in_strings_and_comments_do_not_end_a_statement() -> None:
    text = (
        "permit (principal, action, resource) // a; comment\n"
        '  when { context.target == "a;b" && context.harness == "q\\";" };\n'
    )
    (stmt,) = split(text)
    assert stmt.text.endswith('"q\\";" };')


def test_a_trailing_statement_without_semicolon_is_kept_unterminated() -> None:
    stmts = split("permit (principal, action, resource);\npermit (principal, action, resource)\n")
    assert [s.terminated for s in stmts] == [True, False]
    assert stmts[1].text == "permit (principal, action, resource)"
    assert (stmts[1].line, stmts[1].column) == (2, 1)


@pytest.mark.parametrize("ending", ["\n", "\r", "\r\n"])
def test_a_comment_ends_at_a_carriage_return_as_in_cedar(ending: str) -> None:
    """Cedar ends a ``//`` comment at ``\\r`` as well as ``\\n``; so does the splitter, or a rule after
    a lone ``\\r`` would be hidden in a comment the splitter never ends."""
    text = f"permit (principal, action, resource); // c{ending}forbid (principal, action, resource);\n"
    assert [s.text for s in split(text)] == [
        "permit (principal, action, resource);",
        "forbid (principal, action, resource);",
    ]
    assert len(split(text)) == _cedar_count(text)


@pytest.mark.parametrize("text", ["", "   \n\t\n", "// only a comment\n// and another", "\n// x;\n"])
def test_whitespace_and_comments_alone_are_no_statement(text: str) -> None:
    assert split(text) == []


def test_columns_count_characters_and_lines_count_newlines() -> None:
    text = (
        'permit (principal, action, resource) when { context.target == "é" };'
        "  forbid (principal, action, resource);"
    )
    assert _starts(text) == [(1, 1), (1, 71)]
    assert position("ab\r\ncd\nef", 4) == (2, 1)
    assert position("ab\ncd", 0) == (1, 1)
    assert position("ab\ncd", 5) == (2, 3)  # the end of the text is a valid position


def test_statement_offsets_slice_the_file_text() -> None:
    text = "  // c\n  permit (principal, action, resource);\nforbid (principal, action, resource);"
    for stmt in split(text):
        assert text[stmt.start : stmt.end] == stmt.text


def test_an_unterminated_string_runs_to_the_end_of_the_text() -> None:
    text = (
        'permit (principal, action, resource) when { context.target == "x };\n'
        "forbid (principal, action, resource);"
    )
    (stmt,) = split(text)
    assert not stmt.terminated
    assert stmt.end == len(text)


# ---- locate: the column of the token an error names ---------------------------------------------


def _reparse(text: str) -> str | None:
    try:
        cedarpy.policies_to_json_str(text)
    except ValueError as exc:
        return str(exc)
    return None


def _column(stmt: Statement, message: str) -> int:
    return position(stmt.text, locate(stmt, message, _reparse))[1]


def test_locate_finds_the_bad_token_not_an_earlier_valid_one() -> None:
    (stmt,) = split("permit (principal, action, resource resource);")
    assert _column(stmt, "unexpected token `resource`") == 37


def test_locate_uses_the_token_after_the_colon() -> None:
    (stmt,) = split("permitt (principal, action, resource);")
    assert _column(stmt, "invalid policy effect: permitt") == 1
    (dup,) = split('@id("a") @reason_code("policy_match") @id("b") permit (principal, action, resource);')
    assert _column(dup, "duplicate annotation: @id") == 39  # the second @id


def test_locate_finds_a_validation_attribute_and_an_action_id() -> None:
    (stmt,) = split('permit (principal, action, resource) when { context.session.agent_statuss == "x" };')
    assert _column(stmt, "attribute `session.agent_statuss` in context not found") == 61
    (act,) = split('permit (principal, action == Agentgovern::Action::"fs.reed", resource);')
    assert _column(act, 'unrecognized action `Agentgovern::Action::"fs.reed"`') == 30


def test_locate_end_of_input_points_after_the_last_token() -> None:
    (stmt,) = split("permit (principal, action, resource)")
    assert _column(stmt, "unexpected end of input") == len(stmt.text) + 1


def test_locate_falls_back_to_the_statement_start() -> None:
    (stmt,) = split('permit (principal, action, resource) when { context.risk == "high" };')
    assert locate(stmt, "the types Long and String are not compatible", _reparse) == 0
    assert locate(stmt, "unexpected token `nowhere`", _reparse) == 0


def test_locate_reparses_a_bounded_number_of_prefixes() -> None:
    """The bad token is the last of many: found with a binary search, not one parse per occurrence
    (the loader holds its lock while it places an error)."""
    conditions = " && ".join(["context.risk > 1"] * 1000)
    (stmt,) = split(f"permit (principal, action, resource) when {{ {conditions} 1 }};")
    calls: list[str] = []

    def counting(text: str) -> str | None:
        calls.append(text)
        return _reparse(text)

    message = _reparse(stmt.text)
    assert message == "unexpected token `1`"
    assert locate(stmt, message, counting) == stmt.text.rindex(" 1 }") + 1
    assert len(calls) <= 12


def test_locate_without_reparse_takes_the_first_occurrence() -> None:
    """A validation message is never a parse error, so the loader places it without reparsing."""
    (stmt,) = split(
        "permit (principal, action, resource) "
        'when { context.enviroment == "a" || context.enviroment == "b" };'
    )
    message = "attribute `enviroment` in context for policy `policy0` not found"
    assert locate(stmt, message, None) == stmt.text.index("enviroment")


def test_locate_ignores_tokens_inside_comments() -> None:
    (stmt,) = split("permit (principal, action, // resource\n resource resource);")
    assert position(stmt.text, locate(stmt, "unexpected token `resource`", _reparse)) == (2, 11)


@pytest.mark.parametrize(
    ("text", "message", "column"),
    [
        ('gate.@id("a") @reason_code("policy_match")\npermit (principal, action, resource);', "`.`", 5),
        ('x. @id("a")\npermit (principal, action, resource);', "`.`", 2),
    ],
)
def test_locate_places_a_token_that_ends_in_a_dot(text: str, message: str, column: int) -> None:
    """A token such as ``.`` has nothing after its last dot; that empty part is not a spelling to
    search for (found by the fault-matrix fuzz run, where it raised IndexError)."""
    (stmt,) = split(text)
    reason = _reparse(stmt.text)
    assert reason is not None
    assert message in reason
    assert _column(stmt, reason) == column


# ---- agreement with Cedar (§9.4: the statement count must equal Cedar's policy count) ----------


def _cedar_count(text: str) -> int:
    parsed = json.loads(cedarpy.policies_to_json_str(text))
    return len(parsed["staticPolicies"]) + len(parsed["templates"])


def _valid_cedar_fixtures() -> list[Path]:
    return sorted(p for p in FIXTURES.rglob("*.cedar") if _reparse(p.read_text(encoding="utf-8")) is None)


def test_there_are_fixtures_to_compare() -> None:
    assert len(_valid_cedar_fixtures()) >= 5


@pytest.mark.parametrize("path", _valid_cedar_fixtures(), ids=lambda p: p.relative_to(FIXTURES).as_posix())
def test_splitter_agrees_with_cedar_on_every_fixture(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    stmts = split(text)
    assert len(stmts) == _cedar_count(text)
    for stmt in stmts:  # each statement alone is exactly one Cedar policy
        assert _cedar_count(stmt.text) == 1


def test_find_gives_the_first_occurrence_outside_comments_or_the_start() -> None:
    text = (
        '// @reason_code here\n@id("a") @idx("b") @reason_code("policy_match")'
        " permit (principal, action, resource);"
    )
    (stmt,) = split(text)
    assert find(stmt.text, "@reason_code") == stmt.text.index("@reason_code")
    assert find(stmt.text, "@idx") == 9
    assert find(stmt.text, "@id") == 0  # not @idx
    assert find(stmt.text, "@criticality") == 0
