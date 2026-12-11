"""Loader for the poisoned-request corpus (design/approve.md §11.5, G6).

The corpus lives in ``tests/fixtures/approve/poisoned/``: one JSON file per case, so M7 (7.10, 7.13) reuses it
as data. Each file holds

* ``case`` and ``covers``: the name and what it attacks;
* ``expect``: ``render`` (intake accepts it and the card is shown) or ``rejected`` (intake refuses it, naming
  ``rejected_field``, so nothing is stored and nothing can be approved);
* ``request``: the fields that replace the ones of :func:`tests.approve.support.good_request`; ``ctx`` is
  merged key by key;
* ``markers``: strings that must never appear on a card outside a quoted untrusted value;
* ``stored_extra`` (optional): fields the contract does not define, added to the stored record.

A later ticket (the answer pipeline, 6.13) feeds :meth:`PoisonedCase.raw_request` through the real intake
and the pipeline to assert the other half of G6: zero ``approval.decided`` events and no state leaving
``pending``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agentgovern.approve.contract import ApprovalRecord
from tests.approve.card_support import make_record
from tests.approve.support import good_request

CORPUS_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "approve" / "poisoned"


@dataclass(frozen=True)
class PoisonedCase:
    name: str
    covers: str
    expect: str
    request: dict[str, Any]
    markers: tuple[str, ...] = ()
    rejected_field: str | None = None
    stored_extra: dict[str, Any] = field(default_factory=dict)

    def raw_request(self) -> dict[str, Any]:
        """The producer's ``approval-request/1.0`` object for this case."""
        over = dict(self.request)
        base = good_request()
        if "ctx" in over:
            over["ctx"] = {**base["ctx"], **over["ctx"]}
        return good_request(**over)

    def record(self, state: str = "pending") -> ApprovalRecord:
        """The stored record intake would keep, plus any ``stored_extra`` fields."""
        over = dict(self.request)
        if "ctx" in over:
            over["ctx"] = {**good_request()["ctx"], **over["ctx"]}
        record = make_record(state=state, request=over)
        if not self.stored_extra:
            return record
        stored: ApprovalRecord = ApprovalRecord.model_validate(
            {**record.model_dump(by_alias=True), **self.stored_extra}
        )
        return stored


def load_corpus() -> list[PoisonedCase]:
    cases = []
    for path in sorted(CORPUS_DIR.glob("*.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        assert doc["case"] == path.stem, f"{path.name}: the case name must be the file name"
        cases.append(
            PoisonedCase(
                name=doc["case"],
                covers=doc["covers"],
                expect=doc["expect"],
                request=doc["request"],
                markers=tuple(doc.get("markers", ())),
                rejected_field=doc.get("rejected_field"),
                stored_extra=doc.get("stored_extra", {}),
            )
        )
    return cases
