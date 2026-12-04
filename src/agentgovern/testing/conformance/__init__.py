"""Conformance runner for adapters (IN-82, design/intake.md §18)."""

from agentgovern.testing.conformance.corpus import Case, CorpusError, load_corpus
from agentgovern.testing.conformance.runner import (
    Finding,
    Report,
    expected_case,
    fail_closed,
    fault_inputs,
    run,
)

__all__ = [
    "Case",
    "CorpusError",
    "Finding",
    "Report",
    "expected_case",
    "fail_closed",
    "fault_inputs",
    "load_corpus",
    "run",
]
