"""Read a golden corpus for the conformance runner (design/intake.md §19).

Layout::

    <root>/<event>/<case>.input.json      the raw payload, byte for byte
    <root>/<event>/<case>.expected.json   {inbound, action?, record, answer?, gap?}

``inbound`` is ``tool_call``, ``lifecycle`` or ``unknown``. ``answer`` maps ``allow`` / ``deny`` to the
``{stdout, exit_code}`` the adapter must give for a decision with that outcome. ``gap`` names the
``known_gaps`` entry an ``unknown`` case stands for (check 3).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

INBOUND_KINDS = frozenset({"tool_call", "lifecycle", "unknown"})


class CorpusError(ValueError):
    """The corpus on disk is not usable; the runner reports it as a failure, never skips it."""


@dataclass(frozen=True)
class Case:
    event: str
    name: str
    raw: bytes
    expected: dict[str, Any]

    @property
    def label(self) -> str:
        return f"{self.event}/{self.name}"


def is_capture(root: Path) -> bool:
    """``root`` was captured from a running harness (``meta.json`` ``source: captured``), not written
    from its docs. A capture holds what one session sent, so it cannot hold every gap case."""
    try:
        meta = json.loads((root / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(meta, dict) and meta.get("source") == "captured"


def load_corpus(root: Path) -> list[Case]:
    """Every case under ``root``, in a stable order. An empty or malformed corpus raises."""
    cases: list[Case] = []
    for input_path in sorted(root.glob("*/*.input.json")):
        name = input_path.name.removesuffix(".input.json")
        expected_path = input_path.with_name(f"{name}.expected.json")
        label = f"{input_path.parent.name}/{name}"
        if not expected_path.is_file():
            raise CorpusError(f"{label}: no .expected.json beside the input")
        try:
            expected = json.loads(expected_path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise CorpusError(f"{label}: .expected.json is not JSON ({exc})") from exc
        if not isinstance(expected, dict) or expected.get("inbound") not in INBOUND_KINDS:
            raise CorpusError(f"{label}: .expected.json needs 'inbound' as one of {sorted(INBOUND_KINDS)}")
        cases.append(Case(input_path.parent.name, name, input_path.read_bytes(), expected))
    if not cases:
        raise CorpusError(f"no cases under {root}")
    return cases
