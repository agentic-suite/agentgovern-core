"""The ledger holder's seam: the engine's policy source and the loader's seed (design/decide.md §9.5, §10.4).

The holder of the ledger opens the loader the engine decides with, seeds it with the last good version the
ledger holds (so a policy changed while nothing ran writes ``policy-changed``), drains its events and forces
a reload through it.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from agentgovern.decide import failure
from agentgovern.decide.engine import Engine, FixedSource, Settings, Unavailable
from agentgovern.decide.policy.load import PolicyLoader, Snapshot
from agentgovern.decide.policy.root import PolicyRoot
from agentgovern.record.events.definitions_decide import PolicyChanged, PolicyLoaded, PolicyVersion
from agentgovern.record.events.registry import EventPayload
from tests.decide.signing_support import content_only  # noqa: F401 - a fixture: these tests write unsigned policy
from tests.decide.test_engine import make_action, make_ctx

pytestmark = [pytest.mark.req("DE-11", "DE-12"), pytest.mark.usefixtures("content_only")]

GOOD = Path(__file__).resolve().parents[1] / "fixtures" / "decide" / "policy" / "good"
OTHER = PolicyVersion(version="0", hash="sha256:" + "0" * 64)


def _loader(tmp_path: Path) -> PolicyLoader:
    root = tmp_path / "policy"
    shutil.copytree(GOOD, root)
    return PolicyLoader(PolicyRoot(root, "env"), Settings())


def _types(events: list[EventPayload]) -> list[str]:
    return [type(e).__name__ for e in events]


def test_a_seed_before_any_load_is_what_the_first_load_is_compared_with(tmp_path: Path) -> None:
    loader = _loader(tmp_path)
    loader.seed(OTHER)
    now = loader.current()
    events = loader.drain_events()
    assert _types(events) == ["PolicyLoaded", "PolicyChanged"]
    changed = events[1]
    assert isinstance(changed, PolicyChanged)
    assert (changed.from_, changed.to.hash) == (OTHER, now.policy.hash)
    assert (changed.reviewed, changed.review) == (False, "unsigned")


def test_a_seed_with_the_same_hash_is_no_change(tmp_path: Path) -> None:
    probe = _loader(tmp_path / "a")
    same = probe.current().policy
    loader = _loader(tmp_path / "b")
    loader.seed(PolicyVersion(version=same.version, hash=same.hash))
    loader.current()
    assert _types(loader.drain_events()) == ["PolicyLoaded"]


def test_a_loader_that_loaded_before_the_seed_starts_over(tmp_path: Path) -> None:
    loader = _loader(tmp_path)
    first = loader.current()
    loader.seed(OTHER)
    assert loader.drain_events() == []  # what it queued before the ledger was read is dropped ...
    again = loader.current()  # ... and the next call loads again, compared with the seed
    assert isinstance(again, Snapshot)
    assert again.policy.hash == first.policy.hash
    assert _types(loader.drain_events()) == ["PolicyLoaded", "PolicyChanged"]


def test_no_seed_after_a_load_still_starts_over_without_a_change(tmp_path: Path) -> None:
    loader = _loader(tmp_path)
    loader.current()
    loader.seed(None)
    loader.current()
    events = loader.drain_events()
    assert _types(events) == ["PolicyLoaded"]
    assert isinstance(events[0], PolicyLoaded)


def test_the_engine_opens_its_policy_source_once_and_decides_with_it(tmp_path: Path) -> None:
    store = tmp_path / "store"
    shutil.copytree(GOOD, store / "policy")
    engine = Engine(store, settings=Settings(), env={})
    source = engine.policy_source()
    assert isinstance(source, PolicyLoader)
    assert engine.policy_source() is source
    assert source.result is None  # opened, not loaded: the seed can still come first
    engine.decide(make_action("fs", "read"), make_ctx())
    assert isinstance(source.result, Snapshot)


def test_an_injected_source_is_the_policy_source() -> None:
    fixed = FixedSource(Unavailable(failure.unavailable_policy("balanced")))
    assert Engine(settings=Settings(), source=fixed).policy_source() is fixed
