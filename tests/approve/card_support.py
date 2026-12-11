"""Builders for the card tests (design/approve.md §11): a stored record to render, and the two channel shapes.

``TerminalSink`` and ``MemoryCardChannel`` stand in for the terminal and the ``MemoryChannel`` fake of 6.16.
Each turns a :class:`Card` into bytes with the one formatter and nothing else, which is the contract: a
channel never builds a card (AP-14).
"""

from __future__ import annotations

import io
from datetime import UTC, datetime
from typing import Any

from agentgovern.approve.card import Card, TextOptions, format_text
from agentgovern.approve.contract import ApprovalRecord, BlastRadius, TrustSource, validate_request
from tests.approve.support import good_request, make_action, make_decision

REQ = "req_00112233445566ff"
NOW = datetime(2030, 1, 1, 0, 0, 0, tzinfo=UTC)
CREATED = "2030-01-01T00:00:00+00:00"


def make_record(
    *,
    source: TrustSource | None = None,
    state: str = "pending",
    request: dict[str, Any] | None = None,
    **over: Any,
) -> ApprovalRecord:
    """A stored record built the way intake builds it: validated, redacted, with its computed trust."""
    got = validate_request(good_request(**(request or {})), source=source)
    base: dict[str, Any] = {
        **got.request.model_dump(exclude={"schema_"}),
        "request_id": REQ,
        "state": state,
        "trust": {k: v.value for k, v in got.trust.items()},
        "created_at": CREATED,
        "session_id": got.request.ctx.session_id,
        "run_id": got.request.ctx.run_id,
        "graph_version": 1,
    }
    base.update(over)
    return ApprovalRecord(**base)


def stage_source(radius: BlastRadius | None = None) -> TrustSource:
    return TrustSource.from_decision(
        make_decision(), make_action(), approval_class="irreversible", blast_radius=radius
    )


def trusted_record(radius: BlastRadius | None = None, **over: Any) -> ApprovalRecord:
    """A record whose trusted fields are exactly what the decision stage vouches for."""
    src = stage_source(radius)
    request = dict(src.fields())
    if radius is not None:
        request["blast_radius"] = radius.model_dump()
    return make_record(source=src, request=request, **over)


class TerminalSink:
    """The terminal path: format the card and write it to a stream."""

    def __init__(self, options: TextOptions) -> None:
        self.options = options
        self.stream = io.StringIO()

    def deliver(self, card: Card) -> None:
        self.stream.write(format_text(card, self.options))

    @property
    def text(self) -> str:
        return self.stream.getvalue()


class MemoryCardChannel:
    """A ``MemoryChannel``-style fake: keeps what it was given, as the text a person would read."""

    def __init__(self, options: TextOptions) -> None:
        self.options = options
        self.delivered: list[str] = []

    def deliver(self, card: Card) -> None:
        self.delivered.append(format_text(card, self.options))
