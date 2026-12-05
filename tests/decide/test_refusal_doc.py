"""docs/reference/refusals.md says what ``decide/refusal.py`` does (3.23, BX-4; design/decide.md §15).

The reference copies the template table, the retryable codes, the fallback sentences and the codes that
keep their failure code on ``ask`` by hand, so these tests fail when the code and the page drift apart.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from agentgovern.decide import refusal as rf
from agentgovern.decide.failure import ON_ERROR_CODES
from agentgovern.decision import Criticality, Decision, Outcome

pytestmark = pytest.mark.req("BX-4", "EN-1")

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs/reference/refusals.md"


def section(heading: str) -> str:
    """The text under ``## heading``, up to the next ``## `` heading."""
    text = DOC.read_text(encoding="utf-8")
    start = text.index(f"\n## {heading}\n")
    end = text.find("\n## ", start + 1)
    return text[start : len(text) if end == -1 else end]


def table(heading: str) -> list[list[str]]:
    """The body rows of the tables under ``## heading``: one list of stripped cells per row."""
    rows = [line for line in section(heading).splitlines() if line.startswith("|")]
    return [[cell.strip() for cell in row.strip().strip("|").split("|")] for row in rows[2:]]


def deny(code: str) -> Decision:
    return Decision(
        outcome=Outcome.DENY,
        reason_code=code,
        criticality=Criticality.HIGH,
        explanation="Denied.",
        matched_rule="deny.x",
    )


def test_the_templates_table_is_the_template_table_in_code() -> None:
    want = [
        [f"`{code}`", message, hint, "yes" if code in rf.RETRYABLE else "no"]
        for code, (message, hint) in rf.TEMPLATES.items()
    ]
    assert table("Templates") == want


def test_the_retryable_table_names_exactly_the_retryable_codes() -> None:
    codes = [row[0] for row in table("`retryable`")]
    assert sorted(codes) == sorted(f"`{code}`" for code in rf.RETRYABLE)


def test_the_fallback_sentences_are_the_renderers() -> None:
    text = " ".join(section("Templates").split())
    registered = rf.refusal_for(deny("lock_drift"))  # registered, no template
    unregistered = rf.refusal_for(deny("conformance_probe"))  # not registered
    assert f'the hint "{registered.hint}"' in text
    assert f'shows "{unregistered.message}" with that hint' in text
    assert unregistered.hint == registered.hint


def test_the_codes_an_on_error_ask_keeps_are_the_on_error_codes() -> None:
    (line,) = [x for x in section("Which code").splitlines() if "These are the codes `on_error`" in x]
    assert set(re.findall(r"`([a-z_]+)`", line.split("applies to:", 1)[1])) == set(ON_ERROR_CODES)
