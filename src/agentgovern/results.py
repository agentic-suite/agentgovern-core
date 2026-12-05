"""Results files (``agentgovern.results.v1``, PRD 14 §10, IV-19; design/decide.md Q26).

Every public number comes from a results file (PRD 18 C1), and every results file says what it does
not prove (C2): ``does_not_prove`` is required and holds at least one non-blank line. The decide
benchmark (3.19, ``scripts/bench_decide.py``) is the first producer. This module defines the shape and
its one text form, :func:`to_text`.

Numbers are ``Decimal`` and are written as decimal strings, never as floats (the canonical encoder
refuses floats, design/base.md §4.1). Times are strings the producer formats from its clock, so a run
under the fake clock gives the same bytes.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field, PlainSerializer, StringConstraints, WithJsonSchema

from agentgovern._model import Model
from agentgovern.canonical import sorted_json

SCHEMA: Literal["agentgovern.results.v1"] = "agentgovern.results.v1"


def _decimal_text(value: Decimal) -> str:
    """Plain positional form: ``1E+3`` is ``1000`` and ``1E-7`` is ``0.0000001``, never an exponent."""
    return format(value, "f")


#: A number written as a decimal string. Reading also takes a JSON number; writing never makes a float.
DecimalText = Annotated[
    Decimal,
    PlainSerializer(_decimal_text, return_type=str, when_used="json"),
    WithJsonSchema({"type": "string", "pattern": r"^-?[0-9]+(\.[0-9]+)?$"}),
]
NonNegInt = Annotated[int, Field(ge=0)]
#: A line of text that is not blank (leading and trailing spaces do not count).
Line = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Metric(Model):
    """One measured number with its unit, sample size and, when computed, its confidence interval."""

    name: str
    value: DecimalText
    unit: str
    ci_low: DecimalText | None = None
    ci_high: DecimalText | None = None
    ci_method: str | None = None
    n: NonNegInt


class Baseline(Model):
    """A named comparison point and its metrics."""

    name: str
    metrics: list[Metric] = Field(default_factory=list)


class Cost(Model):
    """What the run cost: model tokens and money (a decimal amount)."""

    tokens: NonNegInt = 0
    money: DecimalText = Decimal(0)


class Results(Model):
    """One results file (PRD 14 §10). ``does_not_prove`` is required and non-empty (invariant 8)."""

    SCHEMA_ID = SCHEMA

    schema_: Literal["agentgovern.results.v1"] = Field(default=SCHEMA, alias="schema")
    experiment: str
    version: str
    generated_at: str
    code_rev: str
    manifest_ref: str | None = None
    models: list[str] = Field(default_factory=list)
    seeds: list[int] = Field(default_factory=list)
    n: NonNegInt
    metrics: list[Metric]
    baselines: list[Baseline] = Field(default_factory=list)
    cost: Cost | None = None
    does_not_prove: list[Line] = Field(min_length=1)


def to_text(results: Results) -> str:
    """The file text of ``results``: sorted keys, two-space indent, decimal strings, a final newline.

    Every producer writes this form, so the same results give the same bytes.
    """
    return sorted_json(results.model_dump(mode="json"), indent=2) + "\n"
