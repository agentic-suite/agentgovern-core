"""Policy events reach the ledger and a forced reload reaches the engine (design/decide.md §9.5, §10.4, §20).

The loader queues ``policy-loaded``, ``policy-load-failed`` and ``policy-changed``; the holder of the ledger
writes them, oldest first, before the decision record that used the policy. Each path is tested through the
pipeline the daemon runs, through the daemon's socket, and through library mode.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

import agentgovern
from agentgovern import sdk
from agentgovern.action import Action
from agentgovern.config import Config
from agentgovern.decide.engine import Engine, PolicySource, Settings, default_decider
from agentgovern.decide.policy import load as load_mod
from agentgovern.decide.policy.load import PolicyLoader
from agentgovern.decide.policy.root import PolicyRoot
from agentgovern.decision import Outcome
from agentgovern.errors import AgentgovernError
from agentgovern.intake import pipeline as pipeline_mod
from agentgovern.intake.langgraph.recorder import LedgerRecorder
from agentgovern.intake.pipeline import Pipeline, Reply, last_policy_version
from agentgovern.intake.registry import AdapterRegistry
from agentgovern.record.events.registry import default_registry
from agentgovern.record.verify import verify_dir
from tests.decide.signing_support import content_only  # noqa: F401 - a fixture: these tests write unsigned policy
from tests.intake.hook_support import FixedDecider, Rig, no_policy, payload, rig, tool_raw
from tests.test_sdk import make_action

pytestmark = [pytest.mark.req("DE-11", "DE-12", "IN-8"), pytest.mark.usefixtures("content_only")]

GOOD = Path(__file__).resolve().parents[1] / "fixtures" / "decide" / "policy" / "good"
LOADED = "agentgovern.policy-loaded.v1"
FAILED = "agentgovern.policy-load-failed.v1"
CHANGED = "agentgovern.policy-changed.v1"
POLICY_TYPES = (LOADED, FAILED, CHANGED)
GAP = "agentgovern.recording-gap.v1"
DECISION_TYPES = ("agentgovern.decision.evaluated.v1", "agentgovern.denied.v1")
#: A 64 KiB record ceiling (4 x max_record_bytes): a load error list of a few hundred rules is above it.
SMALL = Config.model_validate({"capture": {"max_record_bytes": 16_384}})
#: Flips the read rule from allow to deny; the same length, so an in-place edit keeps the file's size.
ALLOW_READS = (b"permit (principal, action in", b"forbid (principal, action in")
#: A parse error at rules.cedar:9.
BREAK = (b"forbid (principal, action ==", b"forbid (principle, action ==")


# ---- helpers ------------------------------------------------------------------------------------


def policy_store(tmp_path: Path, name: str = "store") -> Path:
    store = tmp_path / name
    shutil.copytree(GOOD, store / "policy")
    return store


def edit(store: Path, change: tuple[bytes, bytes]) -> None:
    """Change the rules and move the mtime on, as an editor does."""
    path = store / "policy" / "rules.cedar"
    data = path.read_bytes()
    assert change[0] in data
    path.write_bytes(data.replace(*change))
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))


def edit_unseen(store: Path, change: tuple[bytes, bytes]) -> None:
    """Change the rules in place keeping size, inode and mtime: the stat fingerprint does not move."""
    path = store / "policy" / "rules.cedar"
    before = path.stat()
    data = path.read_bytes()
    assert change[0] in data
    assert len(change[0]) == len(change[1])
    with path.open("r+b") as handle:
        handle.write(data.replace(*change))
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    after = path.stat()
    assert (after.st_size, after.st_mtime_ns, after.st_ino) == (
        before.st_size,
        before.st_mtime_ns,
        before.st_ino,
    )


def engine_for(store: Path) -> Engine:
    """A fresh engine for ``store``: what a new process would open (no cached loader)."""
    return Engine(store, settings=Settings(), env={})


def sequence(records: list[dict[str, Any]]) -> list[str]:
    """Policy events, recording gaps and decisions in ledger order, short names."""
    out = []
    for r in records:
        t = r["type"]
        if t in (*POLICY_TYPES, GAP):
            out.append(t.removeprefix("agentgovern.").removesuffix(".v1"))
        elif t in DECISION_TYPES:
            out.append("decision:" + r["payload"]["decision"]["outcome"])
    return out


def policy_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [r for r in records if r["type"] in POLICY_TYPES]


def decisions(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [r for r in records if r["type"] in DECISION_TYPES]


def check_events(records: list[dict[str, Any]]) -> None:
    """Every policy event validates against its schema and is a system event (``ctx`` null)."""
    for r in policy_records(records):
        default_registry().validate_payload(r["type"], r["payload"])
        assert r.get("ctx") is None


def check_used(records: list[dict[str, Any]]) -> None:
    """Every decision is preceded by the event that explains the policy it names (§20)."""
    known: set[str] = set()
    for r in records:
        if r["type"] == LOADED:
            known.add(r["payload"]["policy"]["hash"])
        elif r["type"] == FAILED:
            known.add(r["payload"]["hash"])
        elif r["type"] in DECISION_TYPES:
            used = r["payload"]["decision"]["policy"]
            assert used is not None
            assert used["hash"] in known, (used, known)


def with_policy(r: Rig, opener: Callable[[], PolicySource | None]) -> None:
    """Rebuild the rig's pipeline with a policy opener, as the daemon and library mode build theirs."""
    r.pipeline = Pipeline(
        ledger=r.ledger,
        intake=r.intake,
        adapters=AdapterRegistry({"fake_hook": r.hook}),
        decider=r.decider,
        tracker=r.tracker,
        capture=r.config.capture,
        guard=r.guard,
        home=r.store / "home",
        policy=opener,
    )


@contextmanager
def policy_rig(store: Path, engine: Engine | None = None, config: Config | None = None) -> Iterator[Rig]:
    """The daemon's pipeline on ``store`` with a real engine and its policy loader."""
    chosen = engine or engine_for(store)
    with rig(store, decider=chosen, config=config) as r:
        with_policy(r, chosen.policy_source)
        yield r


def pre(r: Rig, n: int) -> Reply:
    return r.pipeline.handle("pre", payload(tool_raw(n)))


# ---- the pipeline the daemon runs ---------------------------------------------------------------


def test_the_first_decision_is_preceded_by_policy_loaded(tmp_path: Path) -> None:
    with policy_rig(policy_store(tmp_path)) as r:
        assert pre(r, 1).ok
        records = r.records()
    assert sequence(records) == ["policy-loaded", "decision:allow"]
    check_events(records)
    check_used(records)


def test_an_edit_between_two_decisions_writes_one_unreviewed_change_before_the_second(tmp_path: Path) -> None:
    store = policy_store(tmp_path)
    with policy_rig(store) as r:
        pre(r, 1)
        edit(store, ALLOW_READS)
        pre(r, 2)
        pre(r, 3)
        records = r.records()
    assert sequence(records) == [
        "policy-loaded",
        "decision:allow",
        "policy-loaded",
        "policy-changed",
        "decision:deny",
        "decision:deny",
    ]
    (changed,) = [r for r in records if r["type"] == CHANGED]
    first, second, _ = decisions(records)
    assert changed["payload"]["from"]["hash"] == first["payload"]["decision"]["policy"]["hash"]
    assert changed["payload"]["to"]["hash"] == second["payload"]["decision"]["policy"]["hash"]
    assert (changed["payload"]["reviewed"], changed["payload"]["review"]) == (False, "unsigned")
    check_events(records)
    check_used(records)


def test_a_malformed_edit_writes_one_load_failure_and_every_decision_denies(tmp_path: Path) -> None:
    store = policy_store(tmp_path)
    with policy_rig(store) as r:
        pre(r, 1)
        edit(store, BREAK)
        pre(r, 2)
        pre(r, 3)
        records = r.records()
    assert sequence(records) == [
        "policy-loaded",
        "decision:allow",
        "policy-load-failed",
        "decision:deny",
        "decision:deny",
    ]
    failed = policy_records(records)[1]["payload"]
    assert [(e["file"], e["line"], e["code"]) for e in failed["errors"]] == [
        ("rules.cedar", 9, "policy_invalid")
    ]
    assert {d["payload"]["decision"]["reason_code"] for d in decisions(records)[1:]} == {"policy_unavailable"}
    check_events(records)
    check_used(records)


@pytest.mark.parametrize("same_process", [False, True])
def test_a_restart_with_a_changed_policy_writes_the_change_on_the_first_decision(
    tmp_path: Path, same_process: bool
) -> None:
    store = policy_store(tmp_path)
    engine = engine_for(store)
    with policy_rig(store, engine) as r:
        pre(r, 1)
    edit(store, ALLOW_READS)  # changed while nothing ran
    # a new process opens a new engine; a pipeline reopened in this process keeps the engine and its loader
    with policy_rig(store, engine if same_process else None) as r:
        pre(r, 2)
        records = r.records()
    assert sequence(records) == [
        "policy-loaded",
        "decision:allow",
        "policy-loaded",
        "policy-changed",
        "decision:deny",
    ]
    loaded = [r for r in records if r["type"] == LOADED]
    (changed,) = [r for r in records if r["type"] == CHANGED]
    assert changed["payload"]["from"]["hash"] == loaded[0]["payload"]["policy"]["hash"]
    assert changed["payload"]["to"]["hash"] == loaded[1]["payload"]["policy"]["hash"]
    check_used(records)


def test_a_restart_with_the_same_policy_is_no_change(tmp_path: Path) -> None:
    store = policy_store(tmp_path)
    with policy_rig(store) as r:
        pre(r, 1)
    with policy_rig(store) as r:
        pre(r, 2)
        records = r.records()
    assert sequence(records) == ["policy-loaded", "decision:allow", "policy-loaded", "decision:allow"]


def test_a_slow_policy_read_is_not_counted_in_the_decision_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pipeline checks the files before deciding, so the read never makes ``evaluation_timeout``."""
    real = load_mod.load

    def slow(*args: Any, **kwargs: Any) -> Any:
        time.sleep(0.08)  # past the 50 ms decision budget (decide §8.3)
        return real(*args, **kwargs)

    monkeypatch.setattr(load_mod, "load", slow)
    store = policy_store(tmp_path)
    with policy_rig(store) as r:
        pre(r, 1)  # the first read
        edit(store, ALLOW_READS)
        pre(r, 2)  # a read after an edit
        found = [d["payload"]["decision"]["reason_code"] for d in decisions(r.records())]
    assert found == ["policy_match", "policy_match"]


def test_the_pipeline_reads_the_policy_before_it_asks_the_decider(tmp_path: Path) -> None:
    """M3-CR-T49-7: the read happens outside the decision (decide §8.3): when the decider is asked, the
    loader already holds the policy that decision uses, also right after an edit."""
    store = policy_store(tmp_path)
    engine = engine_for(store)
    opened = engine.policy_source()
    assert isinstance(opened, PolicyLoader)
    source: PolicyLoader = opened
    held: list[str | None] = []

    class Spy:
        def decide(self, action: Action, ctx: Any) -> Any:
            now = source.result
            held.append(None if now is None else now.policy.hash)
            return engine.decide(action, ctx)

    with rig(store, decider=Spy()) as r:
        with_policy(r, engine.policy_source)
        pre(r, 1)
        edit(store, ALLOW_READS)
        pre(r, 2)
        records = r.records()
    used = [d["payload"]["decision"]["policy"]["hash"] for d in decisions(records)]
    assert len(set(used)) == 2
    assert held == used


def test_the_last_version_is_found_behind_many_records(tmp_path: Path) -> None:
    store = policy_store(tmp_path)
    with policy_rig(store) as r:
        pre(r, 1)
        for n in range(2, 700):  # more records than the first chunk of the backward read
            r.pipeline.handle("post", payload(tool_raw(n, event="PostToolUse"), mode="record"))
        loaded = policy_records(r.records())[0]["payload"]["policy"]
        found = last_policy_version(r.ledger)
    assert found is not None
    assert (found.version, found.hash) == (loaded["version"], loaded["hash"])


def test_an_empty_ledger_has_no_last_version(tmp_path: Path) -> None:
    with policy_rig(policy_store(tmp_path)) as r:
        assert last_policy_version(r.ledger) is None


def test_reload_reads_the_policy_even_when_its_fingerprint_did_not_move(tmp_path: Path) -> None:
    store = policy_store(tmp_path)
    with policy_rig(store) as r:
        pre(r, 1)
        edit_unseen(store, ALLOW_READS)
        pre(r, 2)  # the fingerprint did not move: the old policy still decides
        reply = r.pipeline.handle("reload", {})
        after_reload = sequence(r.records())
        pre(r, 3)
        records = r.records()
    assert reply.ok
    assert reply.payload["reloaded"] is True
    assert reply.payload["loaded"] is True
    assert reply.payload["events"] == [LOADED, CHANGED]
    assert reply.payload["policy"]["hash"] == policy_records(records)[-1]["payload"]["to"]["hash"]
    # written by the reload itself, not held until the next decision
    assert after_reload[-2:] == ["policy-loaded", "policy-changed"]
    assert sequence(records) == [
        "policy-loaded",
        "decision:allow",
        "decision:allow",
        "policy-loaded",
        "policy-changed",
        "decision:deny",
    ]
    check_used(records)


def test_reload_of_a_malformed_policy_says_so_and_names_the_place(tmp_path: Path) -> None:
    store = policy_store(tmp_path)
    with policy_rig(store) as r:
        pre(r, 1)
        edit_unseen(store, BREAK)
        reply = r.pipeline.handle("reload", {})
        again = r.pipeline.handle("reload", {})  # the same failing bytes: reported once
        records = r.records()
    assert reply.ok
    assert (reply.payload["loaded"], reply.payload["code"]) == (False, "policy_unavailable")
    assert [(e["file"], e["line"]) for e in reply.payload["errors"]] == [("rules.cedar", 9)]
    assert reply.payload["events"] == [FAILED]
    assert again.payload["events"] == []
    assert sequence(records) == ["policy-loaded", "decision:allow", "policy-load-failed"]


def test_reload_before_any_decision_loads_the_policy(tmp_path: Path) -> None:
    with policy_rig(policy_store(tmp_path)) as r:
        reply = r.pipeline.handle("reload", {})
        records = r.records()
    assert reply.payload["events"] == [LOADED]
    assert sequence(records) == ["policy-loaded"]


def test_a_decider_with_no_policy_files_has_nothing_to_reload(tmp_path: Path) -> None:
    with rig(tmp_path / "s") as r:
        plain = r.pipeline.handle("reload", {})
        with_policy(r, lambda: None)  # library mode with an injected decider
        none = r.pipeline.handle("reload", {})
        with_policy(r, no_policy().policy_source)  # an engine given a fixed source
        fixed = r.pipeline.handle("reload", {})
    assert plain.payload == none.payload == fixed.payload == {"reloaded": False}


@pytest.mark.parametrize("fails", [2, 1000])
def test_a_failed_read_of_the_last_policy_version_refuses_decisions_until_it_is_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fails: int
) -> None:
    """M3-CR-T49-4: the engine still decides, so an unseeded loader must not let a decision be recorded
    with no policy event before it, and a late seed must not drop the events that decision used."""
    store = policy_store(tmp_path)
    real = pipeline_mod.last_policy_version
    calls = {"n": 0}

    def flaky(ledger: Any) -> Any:
        calls["n"] += 1
        if calls["n"] <= fails:
            raise OSError(5, "Input/output error")  # a failed read of an old ledger segment
        return real(ledger)

    monkeypatch.setattr(pipeline_mod, "last_policy_version", flaky)
    with policy_rig(store) as r:
        replies = [pre(r, n) for n in (1, 2, 3)]
        reload = r.pipeline.handle("reload", {})
        records = r.records()
    answers = [json.loads(x.payload["answer"] or "{}").get("deny") for x in replies]
    if fails == 2:  # at construction and before the first decision: only that decision is refused
        assert [x.recorded for x in replies] == [False, True, True]
        assert answers == ["audit_sink_error", None, None]
        assert sequence(records) == ["policy-loaded", "decision:allow", "decision:allow"]
        assert reload.ok
    else:
        assert [x.recorded for x in replies] == [False, False, False]
        assert answers == ["audit_sink_error"] * 3
        assert sequence(records) == []
        assert (reload.ok, reload.reason) == (False, "audit_sink_error")
    check_used(records)


def test_a_policy_that_cannot_be_opened_is_engine_unavailable_and_is_tried_again(tmp_path: Path) -> None:
    store = policy_store(tmp_path)
    engine = engine_for(store)
    calls = {"n": 0}

    def opener() -> PolicySource | None:
        calls["n"] += 1
        if calls["n"] <= 2:  # at construction and at the reload
            raise RuntimeError("the config could not be read")
        return engine.policy_source()

    with rig(store, decider=engine) as r:
        with_policy(r, opener)
        refused = r.pipeline.handle("reload", {})
        reply = r.pipeline.handle("reload", {})
    assert (refused.ok, refused.reason) == (False, "engine_unavailable")
    assert reply.payload["events"] == [LOADED]


def library_frame(op: str, action: Action, **body: Any) -> dict[str, Any]:
    return {
        "library": {
            "op": op,
            "observed_at": 1_764_000_000_001,
            "ctx": action.ctx.model_dump(mode="json"),
            "action": action.model_dump(mode="json"),
            **body,
        }
    }


def test_a_library_evaluate_is_preceded_by_its_policy_events(tmp_path: Path) -> None:
    store = policy_store(tmp_path)
    with policy_rig(store) as r:
        r.pipeline.handle("pre", library_frame("evaluate", make_action()))
        edit(store, ALLOW_READS)
        r.pipeline.handle("pre", library_frame("evaluate", make_action(call_id="c2")))
        records = r.records()
    assert sequence(records) == [
        "policy-loaded",
        "decision:allow",
        "policy-loaded",
        "policy-changed",
        "decision:deny",
    ]
    check_used(records)


def test_a_decision_made_elsewhere_is_preceded_by_the_event_for_its_policy(tmp_path: Path) -> None:
    """A library frame sent to the daemon: the LangGraph guard decided in its own process (§13.3)."""
    store = policy_store(tmp_path)
    elsewhere = engine_for(store)  # the other process's engine; its events are not this ledger's
    with policy_rig(store) as r:
        pre(r, 1)
        edit(store, ALLOW_READS)
        action = make_action()
        made = elsewhere.decide(action, action.ctx)
        reply = r.pipeline.handle(
            "pre", library_frame("decision", action, decision=made.model_dump(mode="json"), stage="pre")
        )
        again = r.pipeline.handle(
            "pre", library_frame("decision", action, decision=made.model_dump(mode="json"), stage="post")
        )
        records = r.records()
    assert reply.ok, reply
    assert again.ok, again
    assert sequence(records) == [
        "policy-loaded",
        "decision:allow",
        "policy-loaded",
        "policy-changed",
        "decision:deny",
        "decision:deny",
    ]
    check_used(records)


#: A second same-length edit: the hash changes again (v1 -> v2).
DEMOTE = (b'@criticality("critical")', b'@criticality("high")    ')


def test_a_decision_made_with_a_policy_this_ledger_never_loaded_is_preceded_by_a_gap(tmp_path: Path) -> None:
    """M3-CR-T49-6: the guard decided with v1, the files moved on to v2 before its frame reached the
    daemon. Catching up writes v2; v1 is then said to be missing, never left unexplained."""
    store = policy_store(tmp_path)
    elsewhere = engine_for(store)  # the guard's engine in its own process
    with policy_rig(store) as r:
        pre(r, 1)  # the daemon holds v0
        edit(store, ALLOW_READS)  # v1
        action = make_action()
        made = elsewhere.decide(action, action.ctx)  # decided with v1 in the other process
        edit(store, DEMOTE)  # v2, before the frame reaches the daemon
        decided = made.model_dump(mode="json")
        reply = r.pipeline.handle("pre", library_frame("decision", action, decision=decided, stage="pre"))
        again = r.pipeline.handle("pre", library_frame("decision", action, decision=decided, stage="post"))
        records = r.records()
    assert made.policy is not None
    assert (reply.ok, again.ok) == (True, True)
    assert sequence(records) == [
        "policy-loaded",
        "decision:allow",
        "policy-loaded",
        "policy-changed",
        "recording-gap",  # once: the second decision with v1 is explained by it
        "decision:deny",
        "decision:deny",
    ]
    gap = next(x for x in records if x["type"] == GAP)["payload"]
    assert gap["cause"] == "policy_not_recorded"
    assert gap["policy"] == {"version": made.policy.version, "hash": made.policy.hash}
    loaded = {x["payload"]["policy"]["hash"] for x in records if x["type"] == LOADED}
    assert made.policy.hash not in loaded
    default_registry().validate_payload(GAP, gap)


def test_a_decision_with_a_policy_loaded_earlier_needs_no_gap(tmp_path: Path) -> None:
    """The guard lags: it decided with v1, which this ledger already explained before v2 came."""
    store = policy_store(tmp_path)
    elsewhere = engine_for(store)
    with policy_rig(store) as r:
        pre(r, 1)
        edit(store, ALLOW_READS)  # v1
        pre(r, 2)  # the daemon loads and records v1
        action = make_action()
        made = elsewhere.decide(action, action.ctx)  # v1
        edit(store, DEMOTE)  # v2
        pre(r, 3)  # the daemon records v2
        decided = made.model_dump(mode="json")
        reply = r.pipeline.handle("pre", library_frame("decision", action, decision=decided, stage="pre"))
        records = r.records()
    assert reply.ok
    assert GAP not in [x["type"] for x in records]
    check_used(records)


def test_a_policy_explained_before_a_restart_needs_no_gap(tmp_path: Path) -> None:
    """A version recorded by an earlier daemon, not the last one, is found in the ledger."""
    store = policy_store(tmp_path)
    elsewhere = engine_for(store)
    action = make_action()
    with policy_rig(store) as r:
        pre(r, 1)  # v0
        made = elsewhere.decide(action, action.ctx)  # the guard decides with v0
        edit(store, ALLOW_READS)
        pre(r, 2)  # v1 is the last version on record
    with policy_rig(store) as r:  # a new daemon process: it knows only the last version
        edit(store, DEMOTE)  # v2
        decided = made.model_dump(mode="json")
        reply = r.pipeline.handle("pre", library_frame("decision", action, decision=decided, stage="pre"))
        records = r.records()
    assert reply.ok
    assert GAP not in [x["type"] for x in records]
    check_used(records)


def test_a_policy_said_missing_before_a_restart_gets_no_second_gap(tmp_path: Path) -> None:
    """The gap is on record: a new daemon finds it in the ledger and writes no second one."""
    store = policy_store(tmp_path)
    elsewhere = engine_for(store)
    action = make_action()
    with policy_rig(store) as r:
        pre(r, 1)  # v0
        edit(store, ALLOW_READS)  # v1
        made = elsewhere.decide(action, action.ctx)
        edit(store, DEMOTE)  # v2
        decided = made.model_dump(mode="json")
        assert r.pipeline.handle("pre", library_frame("decision", action, decision=decided, stage="pre")).ok
    with policy_rig(store) as r:  # a new daemon process
        reply = r.pipeline.handle("pre", library_frame("decision", action, decision=decided, stage="post"))
        records = r.records()
    assert reply.ok
    assert sequence(records) == [
        "policy-loaded",
        "decision:allow",
        "policy-loaded",
        "policy-changed",
        "recording-gap",
        "decision:deny",
        "policy-loaded",  # the new daemon's load of v2: the version it was seeded with
        "decision:deny",  # v1 again: the gap on record explains it
    ]


def test_a_decision_made_while_the_policy_failed_is_explained_by_the_failure_on_record(
    tmp_path: Path,
) -> None:
    """A guard decided while the files did not load; the daemon recorded that failure, then restarted
    with the files fixed. The failure it finds in the ledger explains the decision: no gap."""
    store = policy_store(tmp_path)
    elsewhere = engine_for(store)
    action = make_action()
    with policy_rig(store) as r:
        pre(r, 1)
        edit(store, BREAK)
        made = elsewhere.decide(action, action.ctx)  # fail closed, with the failed files' digest
        r.pipeline.handle("reload", {})  # the daemon records the same failure
    edit(store, (BREAK[1], BREAK[0]))  # fixed again
    with policy_rig(store) as r:  # a new daemon process: it knows only the last good version
        decided = made.model_dump(mode="json")
        reply = r.pipeline.handle("pre", library_frame("decision", action, decision=decided, stage="pre"))
        records = r.records()
    assert made.policy is not None
    assert made.policy.version == "unavailable"
    assert reply.ok
    assert GAP not in [x["type"] for x in records]
    assert sequence(records)[-1] == "decision:deny"
    check_used(records)


def test_a_gap_that_cannot_be_written_refuses_the_decision_and_the_next_try_writes_both(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = policy_store(tmp_path)
    elsewhere = engine_for(store)
    action = make_action()
    with policy_rig(store) as r:
        pre(r, 1)
        edit(store, ALLOW_READS)
        made = elsewhere.decide(action, action.ctx)
        edit(store, DEMOTE)
        frame = library_frame("decision", action, decision=made.model_dump(mode="json"), stage="pre")

        def disk_full(*_args: Any, **_kwargs: Any) -> Any:
            raise OSError("disk full")

        monkeypatch.setattr(r.ledger, "append_reserved", disk_full)
        refused = r.pipeline.handle("pre", frame)
        monkeypatch.undo()
        reply = r.pipeline.handle("pre", frame)
        records = r.records()
    assert (refused.ok, refused.reason, refused.recorded) == (False, "audit_sink_error", False)
    assert reply.ok
    assert sequence(records) == [
        "policy-loaded",
        "decision:allow",
        "policy-loaded",
        "policy-changed",
        "recording-gap",
        "decision:deny",
    ]


@pytest.mark.parametrize("failing", ["policy events", "decision record"])
def test_a_library_decision_the_ledger_cannot_take_is_refused_and_written_once_later(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    store = policy_store(tmp_path)
    elsewhere = engine_for(store)
    action = make_action()
    made = elsewhere.decide(action, action.ctx)
    frame = library_frame("decision", action, decision=made.model_dump(mode="json"), stage="pre")
    with policy_rig(store) as r:
        target = r.ledger if failing == "policy events" else r.intake
        name = "append_batch" if failing == "policy events" else "append"

        def disk_full(*_args: Any, **_kwargs: Any) -> Any:
            raise OSError("disk full")

        monkeypatch.setattr(target, name, disk_full)
        refused = r.pipeline.handle("pre", frame)
        monkeypatch.undo()
        reply = r.pipeline.handle("pre", frame)
        records = r.records()
    assert (refused.ok, refused.reason) == (False, "audit_sink_error")
    assert reply.ok
    assert sequence(records) == ["policy-loaded", "decision:allow"]
    check_used(records)


def test_the_last_good_version_is_found_behind_a_load_failure(tmp_path: Path) -> None:
    """A failure at the tip is no version: a restart is seeded with the last policy that loaded."""
    store = policy_store(tmp_path)
    with policy_rig(store) as r:
        pre(r, 1)
        edit(store, BREAK)
        r.pipeline.handle("reload", {})
        found = last_policy_version(r.ledger)
        records = r.records()
    assert sequence(records) == ["policy-loaded", "decision:allow", "policy-load-failed"]
    good = policy_records(records)[0]["payload"]["policy"]
    assert found is not None
    assert (found.version, found.hash) == (good["version"], good["hash"])


@pytest.mark.parametrize(
    "record",
    [
        {"type": LOADED, "payload": None},
        {"type": LOADED, "payload": {"policy": {"version": 1, "hash": None}}},
        {"type": CHANGED, "payload": {"to": "v1"}},
        {"type": FAILED, "payload": {"hash": 5}},
        {"type": GAP, "payload": {"cause": "spool_overflow", "policy": {"hash": "sha256:ab"}}},
        {"type": GAP, "payload": {"cause": "policy_not_recorded", "policy": "sha256:ab"}},
        {"type": "agentgovern.denied.v1", "payload": {"decision": {"policy": {"hash": "sha256:ab"}}}},
    ],
    ids=["no-payload", "not-text", "no-to", "failed-not-text", "other-gap", "gap-no-policy", "decision"],
)
def test_a_record_that_names_no_policy_in_the_expected_place_explains_none(record: dict[str, Any]) -> None:
    """The ledger is read line by line (a tampered or foreign line included): only a policy event or a
    policy gap, in the shape its schema gives, explains a policy."""
    assert pipeline_mod._explained(record) is None
    assert pipeline_mod._policy_version(record) is None


#: Failures that pass: the next record may be taken, so the events stay queued.
TRANSIENT = (
    OSError("disk full"),
    AgentgovernError(
        "store_full", what="The store is full", now="Nothing was written", next_step="Free space"
    ),
)


@pytest.mark.parametrize("failure", TRANSIENT, ids=["oserror", "store_full"])
def test_events_the_ledger_could_not_take_are_written_with_the_next_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: Exception
) -> None:
    store = policy_store(tmp_path)
    with policy_rig(store) as r:
        real = r.ledger.append_batch
        calls = {"n": 0}

        def flaky(records: Any) -> Any:
            calls["n"] += 1
            if calls["n"] == 1:
                raise failure
            return real(records)

        monkeypatch.setattr(r.ledger, "append_batch", flaky)
        refused = pre(r, 1)
        assert json.loads(refused.payload["answer"])["deny"] == "audit_sink_error"
        assert refused.recorded is False
        monkeypatch.undo()
        pre(r, 2)
        records = r.records()
    assert sequence(records) == ["policy-loaded", "decision:allow"]  # once: not lost, not twice


def add_bad_rules(store: Path, n: int) -> bytes:
    """Append ``n`` rules with no annotations (two load errors each); returns the bytes before."""
    path = store / "policy" / "rules.cedar"
    before = path.read_bytes()
    path.write_bytes(before + b"\n" + b"permit (principal, action, resource);\n" * n)
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    return before


def restore_rules(store: Path, data: bytes) -> None:
    path = store / "policy" / "rules.cedar"
    path.write_bytes(data)
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))


def test_a_load_with_many_errors_writes_a_bounded_failure_and_later_decisions_are_recorded(
    tmp_path: Path,
) -> None:
    """M3-CR-T49-2: an event listing every error is above the ledger ceiling and would block the queue."""
    store = policy_store(tmp_path)
    with policy_rig(store, config=SMALL) as r:
        pre(r, 1)
        good = add_bad_rules(store, 400)
        full = load_mod.load(PolicyRoot(store / "policy", "store"), Settings())
        denied = pre(r, 2)
        reloaded = r.pipeline.handle("reload", {})
        restore_rules(store, good)
        allowed = pre(r, 3)
        records = r.records()
    assert denied.recorded
    assert json.loads(denied.payload["answer"])["deny"] == "policy_unavailable"
    assert allowed.recorded
    assert allowed.payload["answer"] == ""  # an allow: the fixed policy decides again
    assert isinstance(full, load_mod.Failed)
    total = len(full.errors)
    listed = load_mod.EVENT_ERRORS
    assert total > listed
    assert sequence(records) == [
        "policy-loaded",
        "decision:allow",
        "policy-load-failed",
        "decision:deny",
        "policy-loaded",
        "decision:allow",
    ]
    errors = policy_records(records)[1]["payload"]["errors"]
    assert errors[:listed] == [e.model_dump(mode="json") for e in full.errors[:listed]]
    (summary,) = errors[listed:]  # every error left out has one code here
    assert summary["code"] == "policy_invalid"
    assert summary["file"] is None
    assert summary["message"].startswith(f"{total - listed} more policy_invalid errors are not listed")
    assert f"({total} errors in all)" in summary["message"]
    # the reload reply is bounded the same way, so it fits a socket frame
    assert reloaded.ok
    assert reloaded.payload["errors"] == errors
    check_events(records)
    check_used(records)


def test_a_policy_event_the_ledger_refuses_for_good_becomes_a_gap_and_decisions_go_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M3-CR-T49-2: a refusal that the same record always gets (too large, invalid) is not kept queued."""
    store = policy_store(tmp_path)
    with policy_rig(store) as r:
        real = r.ledger.append_batch

        def refuse_loaded(records: Any) -> Any:
            if any(x.type == LOADED for x in records):
                raise AgentgovernError(
                    "record_too_large", what="Too large", now="Nothing was written", next_step="Cut it"
                )
            return real(records)

        monkeypatch.setattr(r.ledger, "append_batch", refuse_loaded)
        first = pre(r, 1)
        second = pre(r, 2)
        records = r.records()
    assert (first.recorded, second.recorded) == (True, True)
    assert sequence(records) == ["recording-gap", "decision:allow", "decision:allow"]
    gap = next(x for x in records if x["type"] == GAP)["payload"]
    used = decisions(records)[0]["payload"]["decision"]["policy"]
    assert gap["cause"] == "policy_event_refused"
    assert (gap["event"], gap["reason"]) == (LOADED, "record_too_large")
    assert gap["policy"] == {"version": used["version"], "hash": used["hash"]}
    default_registry().validate_payload(GAP, gap)


@pytest.mark.parametrize("failure", TRANSIENT, ids=["oserror", "store_full"])
def test_a_transient_refusal_in_a_refused_batch_keeps_the_rest_queued(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: Exception
) -> None:
    """After a permanent refusal each event is written alone; a transient failure there loses nothing."""
    store = policy_store(tmp_path)
    with policy_rig(store) as r:
        pre(r, 1)
        edit(store, BREAK)
        r.pipeline.handle("reload", {})  # the failure is written
        edit(store, (BREAK[1], BREAK[0]))
        edit(store, ALLOW_READS)  # loaded and changed are queued together
        real = r.ledger.append_batch
        calls = {"n": 0}

        def batch_too_large_then_disk_full(records: Any) -> Any:
            calls["n"] += 1
            if calls["n"] == 1:
                raise AgentgovernError(
                    "record_too_large", what="Too large", now="Nothing was written", next_step="Cut it"
                )
            if calls["n"] == 3:
                raise failure  # the second event alone: transient
            return real(records)

        monkeypatch.setattr(r.ledger, "append_batch", batch_too_large_then_disk_full)
        refused = pre(r, 2)
        monkeypatch.undo()
        pre(r, 3)
        records = r.records()
    assert refused.recorded is False
    assert sequence(records) == [
        "policy-loaded",
        "decision:allow",
        "policy-load-failed",
        "policy-loaded",  # written alone before the disk filled
        "policy-changed",  # kept queued, written once with the next record
        "decision:deny",
    ]
    check_used(records)


def test_reload_returns_the_load_errors_even_when_the_events_cannot_be_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = policy_store(tmp_path)
    with policy_rig(store) as r:
        pre(r, 1)
        edit_unseen(store, BREAK)

        def disk_full(records: Any) -> Any:
            raise OSError("disk full")

        monkeypatch.setattr(r.ledger, "append_batch", disk_full)
        reply = r.pipeline.handle("reload", {})
        monkeypatch.undo()
        pre(r, 2)
        records = r.records()
    assert reply.ok, reply
    assert (reply.payload["loaded"], reply.payload["code"]) == (False, "policy_unavailable")
    assert [(e["file"], e["line"]) for e in reply.payload["errors"]] == [("rules.cedar", 9)]
    assert (reply.payload["events"], reply.payload["refused"]) == ([], "audit_sink_error")
    # the events stayed queued and went with the next record
    assert sequence(records) == ["policy-loaded", "decision:allow", "policy-load-failed", "decision:deny"]


def test_the_resulting_ledger_verifies(tmp_path: Path) -> None:
    store = policy_store(tmp_path)
    with policy_rig(store) as r:
        pre(r, 1)
        edit(store, BREAK)
        pre(r, 2)
        edit(store, (BREAK[1], BREAK[0]))
        edit(store, ALLOW_READS)
        pre(r, 3)
        r.pipeline.handle("reload", {})
    report = verify_dir(store / "ledger", is_registered=default_registry().is_registered)
    assert report.breaks == []
    assert report.exit_code == 0, report.to_json()


def test_a_flush_writes_what_is_still_queued(tmp_path: Path) -> None:
    store = policy_store(tmp_path)
    engine = engine_for(store)
    with policy_rig(store, engine) as r:
        source = engine.policy_source()
        assert isinstance(source, PolicyLoader)
        source.current()  # a load with no decision recorded after it
        r.pipeline.flush_policy_events()
        records = r.records()
    assert sequence(records) == ["policy-loaded"]


# ---- library mode (the SDK and the LangGraph recorder, design/intake.md §13.3) --------------------


@pytest.fixture
def clean() -> Iterator[None]:
    sdk.configure()
    yield
    sdk.configure()


def ledger_records(store: Path) -> list[dict[str, Any]]:
    """Every record on disk, in order (the SDK's library is closed first, so the lines are there)."""
    sdk.configure()
    lines: list[dict[str, Any]] = []
    for path in sorted((store / "ledger").glob("seg-*.jsonl")):
        lines += [json.loads(x) for x in path.read_text().splitlines() if x.strip()]
    return lines


def evaluate(store: Path, call_id: str) -> Outcome:
    if sdk._STATE.store != store:
        sdk.configure(store=store)
    return agentgovern.evaluate(make_action(call_id=call_id)).outcome


def test_library_an_edit_between_two_evaluates_writes_one_change(tmp_path: Path, clean: None) -> None:
    store = policy_store(tmp_path)
    assert evaluate(store, "c1") is Outcome.ALLOW
    edit(store, ALLOW_READS)
    assert evaluate(store, "c2") is Outcome.DENY
    records = ledger_records(store)
    assert sequence(records) == [
        "policy-loaded",
        "decision:allow",
        "policy-loaded",
        "policy-changed",
        "decision:deny",
    ]
    (changed,) = [r for r in records if r["type"] == CHANGED]
    assert (changed["payload"]["reviewed"], changed["payload"]["review"]) == (False, "unsigned")
    check_events(records)
    check_used(records)


def test_library_a_malformed_edit_writes_one_failure_and_denies(tmp_path: Path, clean: None) -> None:
    store = policy_store(tmp_path)
    evaluate(store, "c1")
    edit(store, BREAK)
    found = [agentgovern.evaluate(make_action(call_id=c)) for c in ("c2", "c3")]
    assert {(d.outcome, d.reason_code) for d in found} == {(Outcome.DENY, "policy_unavailable")}
    records = ledger_records(store)
    assert sequence(records) == [
        "policy-loaded",
        "decision:allow",
        "policy-load-failed",
        "decision:deny",
        "decision:deny",
    ]
    check_events(records)


def test_library_a_reopen_with_a_changed_policy_writes_the_change_first(tmp_path: Path, clean: None) -> None:
    store = policy_store(tmp_path)
    evaluate(store, "c1")
    sdk.configure()  # the library closes and frees the writer; the process keeps its engine
    edit(store, ALLOW_READS)
    evaluate(store, "c2")
    assert sequence(ledger_records(store)) == [
        "policy-loaded",
        "decision:allow",
        "policy-loaded",
        "policy-changed",
        "decision:deny",
    ]


EVALUATE_ONCE = """
import sys
import agentgovern
from agentgovern.decide.policy import load
from tests.test_sdk import make_action
load.signing_gate = lambda store, env, home=None: None  # these tests write unsigned policy (4.11)
print(agentgovern.evaluate(make_action(call_id=sys.argv[1])).reason_code)
"""


def test_library_a_restart_with_a_changed_policy_writes_the_change_on_the_first_decision(
    tmp_path: Path,
) -> None:
    store = policy_store(tmp_path)
    runtime = tmp_path / "run"
    runtime.mkdir(mode=0o700)
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(tmp_path),
        "AGENTGOVERN_HOME": str(store),
        "XDG_RUNTIME_DIR": str(runtime),
    }
    root = Path(__file__).resolve().parents[2]

    def run(call_id: str) -> str:
        done = subprocess.run(  # a new process each time: no engine or loader survives
            [sys.executable, "-c", EVALUATE_ONCE, call_id],
            env=env,
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        assert done.returncode == 0, done.stderr
        return done.stdout.strip()

    assert run("c1") == "policy_match"
    edit(store, ALLOW_READS)  # changed while no process ran
    assert run("c2") == "policy_match"
    records = ledger_records(store)
    assert sequence(records) == [
        "policy-loaded",
        "decision:allow",
        "policy-loaded",
        "policy-changed",
        "decision:deny",
    ]
    loaded = [r for r in records if r["type"] == LOADED]
    (changed,) = [r for r in records if r["type"] == CHANGED]
    assert changed["payload"]["from"]["hash"] == loaded[0]["payload"]["policy"]["hash"]
    assert changed["payload"]["to"]["hash"] == loaded[1]["payload"]["policy"]["hash"]
    report = verify_dir(store / "ledger", is_registered=default_registry().is_registered)
    assert report.exit_code == 0, report.to_json()


@pytest.mark.parametrize("decided_first", [False, True])
def test_library_a_langgraph_decision_is_preceded_by_its_policy_events(
    tmp_path: Path, clean: None, decided_first: bool
) -> None:
    """The guard decides with the store's engine, then records through the shared library (§16)."""
    store = policy_store(tmp_path)
    engine = default_decider(store)
    recorder = LedgerRecorder.for_store(store)
    action = make_action()
    if decided_first:  # the engine loaded before the library opened the ledger
        made = engine.decide(action, action.ctx)
        recorder.execution_state(action.ctx, action.id)
    else:  # the guard's order: look the call up (the library opens), then decide
        recorder.execution_state(action.ctx, action.id)
        made = engine.decide(action, action.ctx)
    recorder.decision(action.ctx, action, made, request_id=None, stage="pre")
    edit(store, ALLOW_READS)
    second = make_action(call_id="c2")
    recorder.decision(second.ctx, second, engine.decide(second, second.ctx), request_id=None, stage="pre")
    recorder.close()
    records = ledger_records(store)
    assert sequence(records) == [
        "policy-loaded",
        "decision:allow",
        "policy-loaded",
        "policy-changed",
        "decision:deny",
    ]
    check_used(records)


def test_library_close_writes_what_is_still_queued(tmp_path: Path, clean: None) -> None:
    store = policy_store(tmp_path)
    recorder = LedgerRecorder.for_store(store)
    action = make_action()
    recorder.execution_state(action.ctx, action.id)  # the library opens
    source = default_decider(store).policy_source()
    assert isinstance(source, PolicyLoader)
    source.current()  # loaded, and no decision recorded after it
    recorder.close()
    assert sequence(ledger_records(store)) == ["policy-loaded"]


def test_library_an_injected_decider_writes_no_policy_events(tmp_path: Path, clean: None) -> None:
    store = policy_store(tmp_path)
    sdk.configure(store=store, decider=FixedDecider())
    agentgovern.evaluate(make_action())
    assert sequence(ledger_records(store)) == ["decision:allow"]
