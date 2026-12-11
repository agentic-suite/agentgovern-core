"""``ask()`` and ``wait()`` of the SDK over the real approval stage (M6-CR-REV-2; approve.md §5.8, §9.2).

``test_sdk_ask.py`` answers the frames with an in-memory stand-in. This file sends them through the real
pipeline, where a policy ``ask`` is a request the stage raises and an approval is a row that can be spent.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from agentgovern import sdk
from agentgovern.intake.library import LibraryError
from tests.approve.intake_support import AskRig, approve, ask_rig, flood_ask
from tests.approve.support import make_decision

pytestmark = pytest.mark.req("AP-2", "IN-63")

NOW_MS = 1_800_000_000_000


class PipelineEngine:
    """What ``Library.call`` does, over the rig's pipeline."""

    def __init__(self, rig: AskRig) -> None:
        self._rig = rig
        self.ops: list[str] = []

    def call(self, op: str, **body: Any) -> dict[str, Any]:
        self.ops.append(op)
        reply = self._rig.rig.pipeline.handle("pre", {"library": {"op": op, "observed_at": NOW_MS, **body}})
        if not reply.ok:
            raise LibraryError(reply.reason or "audit_sink_error", reply.message or "")
        payload: dict[str, Any] = reply.payload
        return payload


@pytest.fixture
def engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[PipelineEngine, AskRig]]:
    with ask_rig(tmp_path, make_decision()) as made:
        fake = PipelineEngine(made)
        monkeypatch.setattr(sdk, "_engine", lambda: fake)
        yield fake, made


def test_an_identical_ask_returns_the_approved_request_and_spends_nothing(
    engine: tuple[PipelineEngine, AskRig],
) -> None:
    """M6-CR-REV-2: ask, approve, ask again. The second ask must not use the approval it does not return."""
    _fake, rig = engine
    action, ctx = flood_ask(1)
    first = sdk.ask(action, ctx)
    assert first.has_request
    approve(rig.store, first.request_id)
    again = sdk.ask(action, ctx)
    assert again.request_id == first.request_id  # IN-63: the same request, not a second one
    assert again.resolution.status == "approved"
    stored = rig.store.get(first.request_id)
    assert stored is not None
    assert stored.consumed_at is None  # AP-2: the approval is still unused
    assert len(rig.store.list_pending()) == 0
    used = again.wait_sync()  # and the one that is returned can still be used, once
    assert (used.outcome, used.status) == ("allow", "approved")
    assert again.wait_sync().outcome == "deny"


def test_a_live_pending_request_is_returned_by_an_identical_ask(
    engine: tuple[PipelineEngine, AskRig],
) -> None:
    fake, rig = engine
    action, ctx = flood_ask(2)
    first, second = sdk.ask(action, ctx), sdk.ask(action, ctx)
    assert first.request_id == second.request_id
    assert len(rig.store.list_pending()) == 1
    assert "evaluate" not in fake.ops  # nothing decides and records an allow for a call that did not run
