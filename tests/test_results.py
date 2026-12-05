"""Results files as text (``agentgovern.results.v1``, PRD 14 §10; design/decide.md §18.2, Q26)."""

from __future__ import annotations

import json
from decimal import Decimal

import pytest

from agentgovern import results
from agentgovern.results import Baseline, Metric, Results

pytestmark = pytest.mark.req("X-6", "DE-8")


def _results() -> Results:
    return Results(
        experiment="decide-latency",
        version="0.1.0",
        generated_at="2026-12-04T00:00:00Z",
        code_rev="0" * 40,
        seeds=[7],
        n=3,
        metrics=[Metric(name="total_p99", value=Decimal("0.1235"), unit="ms", n=3)],
        baselines=[
            Baseline(name="budget", metrics=[Metric(name="total_p99", value=Decimal(100), unit="ms", n=0)])
        ],
        does_not_prove=["latency on other hardware"],
    )


def test_text_is_sorted_json_with_decimal_strings_and_a_final_newline() -> None:
    text = results.to_text(_results())
    assert text.endswith("}\n")
    doc = json.loads(text)
    assert list(doc) == sorted(doc)  # sorted keys
    assert doc["schema"] == results.SCHEMA
    assert doc["metrics"][0]["value"] == "0.1235"  # a decimal string, never a float
    assert doc["baselines"][0]["metrics"][0]["value"] == "100"
    assert "\n  " in text  # indented, one key per line


def test_text_reads_back_as_the_same_results() -> None:
    first = _results()
    again = Results.model_validate_json(results.to_text(first))
    assert again == first
    assert results.to_text(again) == results.to_text(first)
